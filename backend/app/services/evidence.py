"""Offline aggregation for lawful external detector and blind-review exports.

This module deliberately does not contact detectors.  It only summarizes CSV
files that a user has lawfully exported, so local heuristic signals cannot be
mistaken for external-detector evidence.
"""

from __future__ import annotations

import csv
import math
from pathlib import Path
from statistics import mean, median, stdev
from typing import Any


MANIFEST_FIELDS = ("sample_id", "origin_type", "field", "language", "source_sha256")
DETECTOR_FIELDS = (
    "sample_id",
    "detector",
    "measured_at",
    "before_rate",
    "after_rate",
    "evidence_url",
)
BLIND_REVIEW_FIELDS = ("sample_id", "reviewer_id", "before_score", "after_score", "notes")

MIN_SAMPLES = 10
MIN_DETECTORS = 3
MIN_BLIND_REVIEWS = 5


def _read_csv(path: str | Path, required_fields: tuple[str, ...]) -> list[dict[str, str]]:
    source = Path(path)
    with source.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        headers = set(reader.fieldnames or [])
        missing_headers = [field for field in required_fields if field not in headers]
        if missing_headers:
            raise ValueError(f"{source.name} missing required columns: {', '.join(missing_headers)}")
        return [dict(row) for row in reader]


def _rate(value: str | None) -> float | None:
    raw = (value or "").strip()
    if not raw:
        return None
    try:
        parsed = float(raw)
    except ValueError as exc:
        raise ValueError(f"rate must be numeric: {raw!r}") from exc
    if not 0 <= parsed <= 100:
        raise ValueError(f"rate must be between 0 and 100: {raw!r}")
    return parsed


def _round(value: float | None) -> float | None:
    return round(value, 2) if value is not None else None


def _confidence_interval(values: list[float]) -> list[float | None]:
    """Return an approximate two-sided 95% confidence interval for the mean.

    The normal 1.96 multiplier is explicitly reported in the output; this keeps
    the harness dependency-free and makes the range an aid to review, not a
    claim of statistical significance.
    """
    if not values:
        return [None, None]
    average = mean(values)
    if len(values) == 1:
        return [_round(average), _round(average)]
    margin = 1.96 * stdev(values) / math.sqrt(len(values))
    return [_round(average - margin), _round(average + margin)]


def _detector_report(
    detector: str, sample_ids: list[str], rows: list[dict[str, str]]
) -> dict[str, Any]:
    by_sample: dict[str, dict[str, str]] = {}
    duplicate_rows: list[str] = []
    for row in rows:
        sample_id = (row.get("sample_id") or "").strip()
        if sample_id in by_sample:
            duplicate_rows.append(sample_id)
        else:
            by_sample[sample_id] = row

    papers: list[dict[str, Any]] = []
    changes: list[float] = []
    missing_value_count = 0
    for sample_id in sample_ids:
        row = by_sample.get(sample_id)
        before = _rate(row.get("before_rate")) if row else None
        after = _rate(row.get("after_rate")) if row else None
        if before is None:
            missing_value_count += 1
        if after is None:
            missing_value_count += 1
        change = before - after if before is not None and after is not None else None
        if change is not None:
            changes.append(change)
        papers.append(
            {
                "sample_id": sample_id,
                "before_rate": _round(before),
                "after_rate": _round(after),
                "percentage_point_change": _round(change),
                "measured_at": (row or {}).get("measured_at") or None,
                "evidence_url": (row or {}).get("evidence_url") or None,
            }
        )

    return {
        "detector": detector,
        "sample_size": len(changes),
        "missing_value_count": missing_value_count,
        "duplicate_sample_rows": sorted(set(duplicate_rows)),
        "mean_percentage_point_change": _round(mean(changes)) if changes else None,
        "median_percentage_point_change": _round(median(changes)) if changes else None,
        "confidence_interval_95": _confidence_interval(changes),
        "confidence_interval_method": "normal approximation (mean ± 1.96 × sample SD / √n)",
        "papers": papers,
    }


def evaluate_evidence(
    sample_manifest: str | Path,
    external_detector_results: str | Path,
    blind_review: str | Path,
) -> dict[str, Any]:
    """Evaluate user-supplied evidence and return a review-oriented report.

    A ``ready_for_review`` result says only that the minimum evidence package is
    present. It does not assert that any product lowers an external detection
    rate, and it never derives evidence from local heuristics or mock results.
    """
    manifest_rows = _read_csv(sample_manifest, MANIFEST_FIELDS)
    detector_rows = _read_csv(external_detector_results, DETECTOR_FIELDS)
    review_rows = _read_csv(blind_review, BLIND_REVIEW_FIELDS)

    sample_ids = [(row.get("sample_id") or "").strip() for row in manifest_rows]
    sample_ids = [sample_id for sample_id in sample_ids if sample_id]
    duplicate_manifest_ids = sorted({sample_id for sample_id in sample_ids if sample_ids.count(sample_id) > 1})
    unique_sample_ids = list(dict.fromkeys(sample_ids))

    rows_by_detector: dict[str, list[dict[str, str]]] = {}
    unknown_detector_sample_ids: list[str] = []
    for row in detector_rows:
        detector = (row.get("detector") or "").strip()
        sample_id = (row.get("sample_id") or "").strip()
        if not detector:
            continue
        if sample_id not in unique_sample_ids:
            unknown_detector_sample_ids.append(sample_id or "<blank>")
        rows_by_detector.setdefault(detector, []).append(row)

    detectors = {
        detector: _detector_report(detector, unique_sample_ids, rows)
        for detector, rows in sorted(rows_by_detector.items())
    }
    valid_detector_count = sum(1 for row in detectors.values() if row["sample_size"] > 0)
    complete_blind_reviews = sum(
        1
        for row in review_rows
        if (row.get("sample_id") or "").strip()
        and (row.get("reviewer_id") or "").strip()
        and (row.get("before_score") or "").strip()
        and (row.get("after_score") or "").strip()
    )

    missing_reasons: list[str] = []
    if len(unique_sample_ids) < MIN_SAMPLES:
        missing_reasons.append(f"only {len(unique_sample_ids)}/{MIN_SAMPLES} manifest samples")
    if valid_detector_count < MIN_DETECTORS:
        missing_reasons.append(f"only {valid_detector_count}/{MIN_DETECTORS} external detectors")
    if complete_blind_reviews < MIN_BLIND_REVIEWS:
        missing_reasons.append(f"only {complete_blind_reviews}/{MIN_BLIND_REVIEWS} blind reviews")
    if not detector_rows:
        missing_reasons.append("no lawful external detector exports supplied")
    if duplicate_manifest_ids:
        missing_reasons.append("duplicate manifest sample_id values: " + ", ".join(duplicate_manifest_ids))
    if unknown_detector_sample_ids:
        missing_reasons.append(
            "detector results reference sample_id values absent from manifest: "
            + ", ".join(sorted(set(unknown_detector_sample_ids)))
        )

    return {
        "release_gate": "blocked" if missing_reasons else "ready_for_review",
        "release_gate_note": (
            "Blocked: the minimum lawful evidence package is incomplete."
            if missing_reasons
            else "Minimum evidence package is present; independent review is still required before any effect claim."
        ),
        "sample_count": len(unique_sample_ids),
        "detector_count": valid_detector_count,
        "blind_review_count": complete_blind_reviews,
        "thresholds": {
            "minimum_samples": MIN_SAMPLES,
            "minimum_detectors": MIN_DETECTORS,
            "minimum_blind_reviews": MIN_BLIND_REVIEWS,
        },
        "missing_reasons": missing_reasons,
        "detectors": detectors,
        "blind_reviews": [
            {
                "sample_id": (row.get("sample_id") or "").strip() or None,
                "reviewer_id": (row.get("reviewer_id") or "").strip() or None,
                "before_score": (row.get("before_score") or "").strip() or None,
                "after_score": (row.get("after_score") or "").strip() or None,
                "notes": (row.get("notes") or "").strip() or None,
            }
            for row in review_rows
        ],
        "disclaimer": (
            "This offline report only summarizes lawfully exported external-detector CSVs and blind reviews. "
            "It does not log into, query, or bypass any detector, and local heuristics or Mock output are not external evidence."
        ),
    }


def render_markdown(report: dict[str, Any]) -> str:
    """Render a compact human-review report without making an efficacy claim."""
    lines = [
        "# External evidence evaluation",
        "",
        f"Release gate: **{report['release_gate']}**",
        "",
        report["release_gate_note"],
        "",
        "## Coverage",
        "",
        f"- Manifest samples: {report['sample_count']}/{report['thresholds']['minimum_samples']}",
        f"- External detectors with paired rates: {report['detector_count']}/{report['thresholds']['minimum_detectors']}",
        f"- Complete blind reviews: {report['blind_review_count']}/{report['thresholds']['minimum_blind_reviews']}",
        "",
        "## Missing or invalid evidence",
        "",
    ]
    if report["missing_reasons"]:
        lines.extend(f"- {reason}" for reason in report["missing_reasons"])
    else:
        lines.append("- No threshold gap found. This is not an efficacy conclusion.")

    lines.extend(["", "## Detector summaries", ""])
    if not report["detectors"]:
        lines.append("No external detector exports supplied.")
    for detector in report["detectors"].values():
        low, high = detector["confidence_interval_95"]
        lines.extend(
            [
                f"### {detector['detector']}",
                "",
                "| Paired samples | Missing rate values | Mean pp change | Median pp change | Approx. 95% CI |",
                "| ---: | ---: | ---: | ---: | ---: |",
                f"| {detector['sample_size']} | {detector['missing_value_count']} | {detector['mean_percentage_point_change']} | {detector['median_percentage_point_change']} | {low} to {high} |",
                "",
                "Percentage-point change is `before_rate - after_rate`; positive values are descriptive only and do not establish a general effect.",
                "",
                "| Sample | Before | After | pp change | Evidence export |",
                "| --- | ---: | ---: | ---: | --- |",
            ]
        )
        for paper in detector["papers"]:
            lines.append(
                f"| {paper['sample_id']} | {paper['before_rate']} | {paper['after_rate']} | "
                f"{paper['percentage_point_change']} | {paper['evidence_url'] or ''} |"
            )
        lines.append("")

    lines.extend(["## Scope", "", report["disclaimer"], ""])
    return "\n".join(lines)
