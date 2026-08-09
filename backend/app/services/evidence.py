"""Offline aggregation for lawful external detector and blind-review exports.

The harness never contacts a detector. It validates and summarizes only CSVs a
user has lawfully exported; Mock output and local heuristics are not evidence.
"""

from __future__ import annotations

import csv
import math
import re
from datetime import datetime
from pathlib import Path
from statistics import mean, median, stdev
from typing import Any
from urllib.parse import parse_qsl, urlparse


MANIFEST_FIELDS = ("sample_id", "origin_type", "field", "language", "source_sha256")
DETECTOR_FIELDS = ("sample_id", "detector", "measured_at", "before_rate", "after_rate", "evidence_url")
BLIND_REVIEW_FIELDS = ("sample_id", "reviewer_id", "before_score", "after_score", "notes")

MIN_SAMPLES = 10
MIN_DETECTORS = 3
MIN_BLIND_REVIEWS = 5
AUTHORIZED_ORIGIN_TYPES = frozenset(
    {"authorized_test_fixture", "user_authorized", "licensed_corpus", "public_domain"}
)
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_SENSITIVE_PARAMETER_SUFFIXES = frozenset(
    {
        "token",
        "apikey",
        "key",
        "accesstoken",
        "auth",
        "authorization",
        "password",
        "secret",
        "credential",
        "credentials",
        "signature",
        "session",
        "sessionid",
        "cookie",
    }
)
_MAX_MARKDOWN_TEXT_LENGTH = 120


def _read_csv(path: str | Path, required_fields: tuple[str, ...]) -> list[dict[str, str]]:
    source = Path(path)
    with source.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        actual_fields = tuple(reader.fieldnames or [])
        if actual_fields != required_fields:
            raise ValueError(
                f"{source.name} columns must exactly match contract in order: {', '.join(required_fields)}"
            )
        rows: list[dict[str, str]] = []
        for row in reader:
            if tuple(row) != required_fields or any(row[field] is None for field in required_fields):
                raise ValueError(
                    f"{source.name} row {reader.line_num} must contain exactly {len(required_fields)} columns"
                )
            rows.append(dict(row))
        return rows


def _finite_number(value: str | None, *, rate: bool = False) -> float | None:
    raw = (value or "").strip()
    if not raw:
        return None
    try:
        parsed = float(raw)
    except ValueError:
        return None
    if not math.isfinite(parsed) or (rate and not 0 <= parsed <= 100):
        return None
    return parsed


def _valid_measured_at(value: str | None) -> bool:
    raw = (value or "").strip()
    if not raw or "T" not in raw:
        return False
    try:
        datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _valid_evidence_url(value: str | None) -> bool:
    parsed = urlparse((value or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    parameter_keys = {
        re.sub(r"[^a-z0-9]", "", key.casefold())
        for component in (parsed.query, parsed.fragment)
        for key, _ in parse_qsl(component, keep_blank_values=True)
    }
    return not any(
        key.endswith(suffix)
        for key in parameter_keys
        for suffix in _SENSITIVE_PARAMETER_SUFFIXES
    )


def _markdown_text(value: Any) -> str:
    """Restrict untrusted CSV labels to a non-active Markdown character set."""
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(value))
    text = re.sub(r"\s+", " ", text).strip()
    text = "".join(
        character if character.isalnum() or character in " ._:-,=" else "_"
        for character in text
    )
    if len(text) > _MAX_MARKDOWN_TEXT_LENGTH:
        text = text[: _MAX_MARKDOWN_TEXT_LENGTH - 1] + "…"
    return text


def _round(value: float | None) -> float | None:
    return round(value, 2) if value is not None else None


def _confidence_interval(values: list[float]) -> list[float | None]:
    """Approximate two-sided 95% CI for a mean, unestimable for n < 2."""
    if len(values) < 2:
        return [None, None]
    average = mean(values)
    margin = 1.96 * stdev(values) / math.sqrt(len(values))
    return [_round(average - margin), _round(average + margin)]


def _detector_report(
    detector: str, sample_ids: list[str], rows: list[dict[str, str]]
) -> dict[str, Any]:
    rows_by_sample: dict[str, dict[str, str]] = {}
    duplicates: list[str] = []
    invalid_measured_at: list[str] = []
    invalid_evidence_url: list[str] = []
    invalid_rate: list[str] = []
    unknown_samples: list[str] = []
    valid_sample_ids = set(sample_ids)

    for row in rows:
        sample_id = (row.get("sample_id") or "").strip()
        if sample_id not in valid_sample_ids:
            unknown_samples.append(sample_id or "<blank>")
            continue
        if sample_id in rows_by_sample:
            duplicates.append(sample_id)
            continue
        rows_by_sample[sample_id] = row

    papers: list[dict[str, Any]] = []
    raw_change_by_sample: dict[str, float | None] = {}
    changes: list[float] = []
    missing_value_count = 0
    for sample_id in sample_ids:
        row = rows_by_sample.get(sample_id)
        before = _finite_number(row.get("before_rate"), rate=True) if row else None
        after = _finite_number(row.get("after_rate"), rate=True) if row else None
        timestamp_ok = _valid_measured_at(row.get("measured_at")) if row else False
        evidence_ok = _valid_evidence_url(row.get("evidence_url")) if row else False
        if before is None:
            missing_value_count += 1
            if row:
                invalid_rate.append(sample_id)
        if after is None:
            missing_value_count += 1
            if row:
                invalid_rate.append(sample_id)
        if row and not timestamp_ok:
            invalid_measured_at.append(sample_id)
        if row and not evidence_ok:
            invalid_evidence_url.append(sample_id)
        complete_pair = bool(row) and before is not None and after is not None and timestamp_ok and evidence_ok
        change = before - after if complete_pair else None
        raw_change_by_sample[sample_id] = change
        if change is not None:
            changes.append(change)
        papers.append(
            {
                "sample_id": sample_id,
                "before_rate": _round(before),
                "after_rate": _round(after),
                "percentage_point_change": _round(change),
                "measured_at": (row or {}).get("measured_at") or None,
                "evidence_url": (row or {}).get("evidence_url") if evidence_ok else None,
                "complete_pair": complete_pair,
            }
        )

    return {
        "detector": detector,
        "sample_size": len(changes),
        "missing_value_count": missing_value_count,
        "duplicate_sample_rows": sorted(set(duplicates)),
        "unknown_sample_rows": sorted(set(unknown_samples)),
        "invalid_measured_at_rows": sorted(set(invalid_measured_at)),
        "invalid_evidence_url_rows": sorted(set(invalid_evidence_url)),
        "invalid_rate_rows": sorted(set(invalid_rate)),
        "mean_percentage_point_change": _round(mean(changes)) if changes else None,
        "median_percentage_point_change": _round(median(changes)) if changes else None,
        "confidence_interval_95": _confidence_interval(changes),
        "confidence_interval_method": "normal approximation (mean ± 1.96 × sample SD / √n; n >= 2)",
        "papers": papers,
        "_paper_change_index": raw_change_by_sample,
    }


def _valid_manifest_rows(
    rows: list[dict[str, str]],
) -> tuple[list[str], list[str], list[str], list[str], list[str]]:
    valid_ids: list[str] = []
    missing_values: list[str] = []
    invalid_hashes: list[str] = []
    seen: set[str] = set()
    duplicates: list[str] = []
    unauthorized_origins: list[str] = []
    for index, row in enumerate(rows, 1):
        sample_id = (row.get("sample_id") or "").strip()
        label = sample_id or f"row {index}"
        if any(not (row.get(field) or "").strip() for field in MANIFEST_FIELDS):
            missing_values.append(label)
        if not _SHA256_RE.fullmatch((row.get("source_sha256") or "").strip()):
            invalid_hashes.append(label)
        origin_type = (row.get("origin_type") or "").strip()
        if origin_type and origin_type not in AUTHORIZED_ORIGIN_TYPES:
            unauthorized_origins.append(f"{label}={origin_type}")
        if sample_id in seen and sample_id:
            duplicates.append(sample_id)
        seen.add(sample_id)
        if (
            sample_id
            and label not in missing_values
            and label not in invalid_hashes
            and sample_id not in duplicates
            and origin_type in AUTHORIZED_ORIGIN_TYPES
        ):
            valid_ids.append(sample_id)
    return valid_ids, missing_values, invalid_hashes, duplicates, unauthorized_origins


def _blind_review_summary(
    rows: list[dict[str, str]], valid_sample_ids: set[str]
) -> tuple[int, list[str], list[dict[str, Any]]]:
    seen: set[tuple[str, str]] = set()
    duplicates: list[str] = []
    unknown: list[str] = []
    invalid: list[str] = []
    valid_count = 0
    normalized: list[dict[str, Any]] = []
    for index, row in enumerate(rows, 1):
        sample_id = (row.get("sample_id") or "").strip()
        reviewer_id = (row.get("reviewer_id") or "").strip()
        label = f"{sample_id or '<blank>'}/{reviewer_id or '<blank>'}"
        before = _finite_number(row.get("before_score"))
        after = _finite_number(row.get("after_score"))
        normalized.append(
            {
                "sample_id": sample_id or None,
                "reviewer_id": reviewer_id or None,
                "before_score": before,
                "after_score": after,
                "notes": (row.get("notes") or "").strip() or None,
            }
        )
        key = (sample_id, reviewer_id)
        if sample_id and reviewer_id and key in seen:
            duplicates.append(label)
            continue
        if sample_id and reviewer_id:
            seen.add(key)
        if not sample_id or not reviewer_id or before is None or after is None:
            invalid.append(label)
            continue
        if sample_id not in valid_sample_ids:
            unknown.append(sample_id)
            continue
        valid_count += 1

    reasons: list[str] = []
    if duplicates:
        reasons.append("duplicate blind review rows: " + ", ".join(sorted(set(duplicates))))
    if unknown:
        reasons.append("blind reviews reference sample_id values absent from manifest: " + ", ".join(sorted(set(unknown))))
    if invalid:
        reasons.append("invalid blind review score or required value: " + ", ".join(sorted(set(invalid))))
    return valid_count, reasons, normalized


def _paper_summaries(sample_ids: list[str], detectors: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    papers: dict[str, dict[str, Any]] = {}
    for sample_id in sample_ids:
        values: list[float] = []
        missing_detectors: list[str] = []
        detector_values: dict[str, float | None] = {}
        for detector, report in detectors.items():
            change = report["_paper_change_index"].get(sample_id)
            detector_values[detector] = _round(change)
            if change is None:
                missing_detectors.append(detector)
            else:
                values.append(change)
        papers[sample_id] = {
            "sample_id": sample_id,
            "sample_size": len(values),
            "missing_value_count": len(missing_detectors),
            "missing_detectors": missing_detectors,
            "mean_percentage_point_change": _round(mean(values)) if values else None,
            "median_percentage_point_change": _round(median(values)) if values else None,
            "confidence_interval_95": _confidence_interval(values),
            "detector_percentage_point_changes": detector_values,
        }
    return papers


def evaluate_evidence(
    sample_manifest: str | Path,
    external_detector_results: str | Path,
    blind_review: str | Path,
) -> dict[str, Any]:
    """Validate user-supplied exports and return a review-oriented report."""
    manifest_rows = _read_csv(sample_manifest, MANIFEST_FIELDS)
    detector_rows = _read_csv(external_detector_results, DETECTOR_FIELDS)
    review_rows = _read_csv(blind_review, BLIND_REVIEW_FIELDS)
    (
        sample_ids,
        manifest_missing,
        invalid_hashes,
        duplicate_manifest,
        unauthorized_origins,
    ) = _valid_manifest_rows(manifest_rows)
    valid_sample_ids = set(sample_ids)

    rows_by_detector: dict[str, list[dict[str, str]]] = {}
    blank_detector_rows: list[str] = []
    for index, row in enumerate(detector_rows, 1):
        detector = (row.get("detector") or "").strip()
        if not detector:
            blank_detector_rows.append(str(index))
            continue
        rows_by_detector.setdefault(detector, []).append(row)
    detectors = {
        name: _detector_report(name, sample_ids, rows)
        for name, rows in sorted(rows_by_detector.items())
    }
    papers = _paper_summaries(sample_ids, detectors)
    for report in detectors.values():
        report.pop("_paper_change_index", None)
    complete_detectors = [
        name
        for name, report in detectors.items()
        if len(sample_ids) >= MIN_SAMPLES
        and report["sample_size"] == len(sample_ids)
        and not report["duplicate_sample_rows"]
        and not report["unknown_sample_rows"]
    ]
    blind_review_count, blind_reasons, blind_reviews = _blind_review_summary(review_rows, valid_sample_ids)

    missing_reasons: list[str] = []
    if len(sample_ids) < MIN_SAMPLES:
        missing_reasons.append(f"only {len(sample_ids)}/{MIN_SAMPLES} valid manifest samples")
    if manifest_missing:
        missing_reasons.append("manifest rows have missing required values: " + ", ".join(sorted(set(manifest_missing))))
    if invalid_hashes:
        missing_reasons.append("manifest rows have invalid source_sha256: " + ", ".join(sorted(set(invalid_hashes))))
    if duplicate_manifest:
        missing_reasons.append("duplicate manifest sample_id values: " + ", ".join(sorted(set(duplicate_manifest))))
    if unauthorized_origins:
        missing_reasons.append("manifest rows have unauthorized origin_type: " + ", ".join(sorted(set(unauthorized_origins))))
    if len(complete_detectors) < MIN_DETECTORS:
        missing_reasons.append(f"only {len(complete_detectors)}/{MIN_DETECTORS} complete external detectors")
    for name, report in detectors.items():
        if report["sample_size"] < len(sample_ids):
            missing_reasons.append(f"{name} has {report['sample_size']}/{len(sample_ids)} complete paired samples")
        if report["duplicate_sample_rows"]:
            missing_reasons.append(f"{name} has duplicate detector rows: " + ", ".join(report["duplicate_sample_rows"]))
        if report["unknown_sample_rows"]:
            missing_reasons.append(f"{name} references sample_id values absent from manifest: " + ", ".join(report["unknown_sample_rows"]))
        if report["invalid_measured_at_rows"]:
            missing_reasons.append(f"{name} has invalid measured_at: " + ", ".join(report["invalid_measured_at_rows"]))
        if report["invalid_evidence_url_rows"]:
            missing_reasons.append(f"{name} has invalid evidence_url: " + ", ".join(report["invalid_evidence_url_rows"]))
        if report["invalid_rate_rows"]:
            missing_reasons.append(f"{name} has invalid before_rate or after_rate: " + ", ".join(report["invalid_rate_rows"]))
    if blank_detector_rows:
        missing_reasons.append("detector rows have blank detector values: " + ", ".join(blank_detector_rows))
    if not detector_rows:
        missing_reasons.append("no lawful external detector exports supplied")
    if blind_review_count < MIN_BLIND_REVIEWS:
        missing_reasons.append(f"only {blind_review_count}/{MIN_BLIND_REVIEWS} valid unique blind reviews")
    missing_reasons.extend(blind_reasons)

    return {
        "release_gate": "blocked" if missing_reasons else "ready_for_review",
        "release_gate_note": (
            "Blocked: the minimum lawful evidence package is incomplete or invalid."
            if missing_reasons
            else "Minimum evidence package is present; independent review is still required before any effect claim."
        ),
        "sample_count": len(sample_ids),
        "detector_count": len(complete_detectors),
        "blind_review_count": blind_review_count,
        "thresholds": {"minimum_samples": MIN_SAMPLES, "minimum_detectors": MIN_DETECTORS, "minimum_blind_reviews": MIN_BLIND_REVIEWS},
        "missing_reasons": missing_reasons,
        "detectors": detectors,
        "papers": papers,
        "blind_reviews": blind_reviews,
        "disclaimer": "This offline report only summarizes lawfully exported external-detector CSVs and blind reviews. It does not log into, query, or bypass any detector, and local heuristics or Mock output are not external evidence.",
    }


def render_markdown(report: dict[str, Any]) -> str:
    """Render a compact human-review report without making an efficacy claim."""
    lines = [
        "# External evidence evaluation", "", f"Release gate: **{report['release_gate']}**", "", report["release_gate_note"], "",
        "## Coverage", "", f"- Valid manifest samples: {report['sample_count']}/{report['thresholds']['minimum_samples']}",
        f"- Complete external detectors: {report['detector_count']}/{report['thresholds']['minimum_detectors']}",
        f"- Valid unique blind reviews: {report['blind_review_count']}/{report['thresholds']['minimum_blind_reviews']}", "",
        "## Missing or invalid evidence", "",
    ]
    lines.extend(f"- {_markdown_text(reason)}" for reason in report["missing_reasons"]) if report["missing_reasons"] else lines.append("- No threshold gap found. This is not an efficacy conclusion.")
    lines.extend(["", "## Detector summaries", ""])
    if not report["detectors"]:
        lines.append("No external detector exports supplied.")
    for detector in report["detectors"].values():
        low, high = detector["confidence_interval_95"]
        lines.extend([
            f"### {_markdown_text(detector['detector'])}", "", "| Paired samples | Missing rate values | Mean pp change | Median pp change | Approx. 95% CI |",
            "| ---: | ---: | ---: | ---: | ---: |",
            f"| {detector['sample_size']} | {detector['missing_value_count']} | {detector['mean_percentage_point_change']} | {detector['median_percentage_point_change']} | {low} to {high} |", "",
        ])
    lines.extend(["## Per-paper summaries", "", "| Sample | n | Missing values | Mean pp change | Median pp change | Approx. 95% CI |", "| --- | ---: | ---: | ---: | ---: | ---: |"])
    for paper in report["papers"].values():
        low, high = paper["confidence_interval_95"]
        lines.append(f"| {_markdown_text(paper['sample_id'])} | {paper['sample_size']} | {paper['missing_value_count']} | {paper['mean_percentage_point_change']} | {paper['median_percentage_point_change']} | {low} to {high} |")
    lines.extend(["", "Percentage-point change is `before_rate - after_rate`; positive values are descriptive only and do not establish a general effect.", "", "## Scope", "", report["disclaimer"], ""])
    return "\n".join(lines)
