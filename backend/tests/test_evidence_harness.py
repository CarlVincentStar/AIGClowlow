import csv
import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.services.evidence import evaluate_evidence, render_markdown


MANIFEST_HEADERS = ["sample_id", "origin_type", "field", "language", "source_sha256"]
DETECTOR_HEADERS = [
    "sample_id",
    "detector",
    "measured_at",
    "before_rate",
    "after_rate",
    "evidence_url",
]
REVIEW_HEADERS = ["sample_id", "reviewer_id", "before_score", "after_score", "notes"]


def _write_csv(path: Path, headers: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def _full_corpus(tmp_path: Path) -> tuple[Path, Path, Path]:
    manifest = tmp_path / "manifest.csv"
    detector_results = tmp_path / "detectors.csv"
    blind_reviews = tmp_path / "reviews.csv"
    sample_ids = [f"paper-{index:02d}" for index in range(1, 11)]
    _write_csv(
        manifest,
        MANIFEST_HEADERS,
        [
            {
                "sample_id": sample_id,
                "origin_type": "author-authorized",
                "field": "physics",
                "language": "zh",
                "source_sha256": f"{index:064x}",
            }
            for index, sample_id in enumerate(sample_ids, 1)
        ],
    )
    _write_csv(
        detector_results,
        DETECTOR_HEADERS,
        [
            {
                "sample_id": sample_id,
                "detector": detector,
                "measured_at": "2026-08-09T12:00:00Z",
                "before_rate": str(60 + index),
                "after_rate": str(45 + index),
                "evidence_url": f"https://export.example/{detector}/{sample_id}",
            }
            for detector in ("detector-a", "detector-b", "detector-c")
            for index, sample_id in enumerate(sample_ids, 1)
        ],
    )
    _write_csv(
        blind_reviews,
        REVIEW_HEADERS,
        [
            {
                "sample_id": sample_id,
                "reviewer_id": f"reviewer-{index:02d}",
                "before_score": "3",
                "after_score": "4",
                "notes": "independent blind review",
            }
            for index, sample_id in enumerate(sample_ids[:5], 1)
        ],
    )
    return manifest, detector_results, blind_reviews


def test_evidence_harness_aggregates_real_exports_by_detector(tmp_path):
    manifest, detector_results, blind_reviews = _full_corpus(tmp_path)

    result = evaluate_evidence(manifest, detector_results, blind_reviews)

    assert result["release_gate"] == "ready_for_review"
    assert result["sample_count"] == 10
    assert result["blind_review_count"] == 5
    assert result["missing_reasons"] == []
    assert set(result["detectors"]) == {"detector-a", "detector-b", "detector-c"}
    detector = result["detectors"]["detector-a"]
    assert detector["sample_size"] == 10
    assert detector["missing_value_count"] == 0
    assert detector["mean_percentage_point_change"] == 15.0
    assert detector["median_percentage_point_change"] == 15.0
    assert detector["confidence_interval_95"] == [15.0, 15.0]
    assert all(row["percentage_point_change"] == 15.0 for row in detector["papers"])
    paper = result["papers"]["paper-01"]
    assert paper["sample_size"] == 3
    assert paper["missing_value_count"] == 0
    assert paper["mean_percentage_point_change"] == 15.0
    assert paper["median_percentage_point_change"] == 15.0
    assert paper["confidence_interval_95"] == [15.0, 15.0]
    markdown = render_markdown(result)
    assert "## Per-paper summaries" in markdown
    assert "| paper-01 | 3 | 0 | 15.0 | 15.0 | 15.0 to 15.0 |" in markdown


def test_evidence_harness_accepts_more_than_ten_fully_covered_samples(tmp_path):
    manifest, detector_results, blind_reviews = _full_corpus(tmp_path)
    manifest_rows = list(csv.DictReader(manifest.open(encoding="utf-8")))
    manifest_rows.append(
        {
            "sample_id": "paper-11",
            "origin_type": "author-authorized",
            "field": "physics",
            "language": "zh",
            "source_sha256": f"{11:064x}",
        }
    )
    _write_csv(manifest, MANIFEST_HEADERS, manifest_rows)
    detector_rows = list(csv.DictReader(detector_results.open(encoding="utf-8")))
    detector_rows.extend(
        {
            "sample_id": "paper-11",
            "detector": detector,
            "measured_at": "2026-08-09T12:00:00Z",
            "before_rate": "71",
            "after_rate": "56",
            "evidence_url": f"https://export.example/{detector}/paper-11",
        }
        for detector in ("detector-a", "detector-b", "detector-c")
    )
    _write_csv(detector_results, DETECTOR_HEADERS, detector_rows)

    result = evaluate_evidence(manifest, detector_results, blind_reviews)

    assert result["release_gate"] == "ready_for_review"
    assert result["sample_count"] == 11
    assert result["detector_count"] == 3
    assert result["detectors"]["detector-a"]["sample_size"] == 11
    assert result["missing_reasons"] == []


def test_detector_gap_uses_actual_manifest_sample_count_as_denominator(tmp_path):
    manifest, detector_results, blind_reviews = _full_corpus(tmp_path)
    manifest_rows = list(csv.DictReader(manifest.open(encoding="utf-8")))
    manifest_rows.append(
        {
            "sample_id": "paper-11",
            "origin_type": "author-authorized",
            "field": "physics",
            "language": "zh",
            "source_sha256": f"{11:064x}",
        }
    )
    _write_csv(manifest, MANIFEST_HEADERS, manifest_rows)

    result = evaluate_evidence(manifest, detector_results, blind_reviews)

    assert result["release_gate"] == "blocked"
    assert any("detector-a has 10/11 complete paired samples" in reason for reason in result["missing_reasons"])


def test_evidence_harness_blocks_when_exports_and_reviews_are_below_threshold(tmp_path):
    manifest = tmp_path / "manifest.csv"
    detector_results = tmp_path / "detectors.csv"
    blind_reviews = tmp_path / "reviews.csv"
    _write_csv(manifest, MANIFEST_HEADERS, [
        {"sample_id": "paper-01", "origin_type": "author-authorized", "field": "physics", "language": "zh", "source_sha256": "a" * 64}
    ])
    _write_csv(detector_results, DETECTOR_HEADERS, [])
    _write_csv(blind_reviews, REVIEW_HEADERS, [])

    result = evaluate_evidence(manifest, detector_results, blind_reviews)

    assert result["release_gate"] == "blocked"
    assert "only 1/10 valid manifest samples" in result["missing_reasons"]
    assert "only 0/3 complete external detectors" in result["missing_reasons"]
    assert "only 0/5 valid unique blind reviews" in result["missing_reasons"]
    assert "no lawful external detector exports supplied" in result["missing_reasons"]


def test_cli_writes_json_and_markdown_for_template_files(tmp_path):
    manifest = tmp_path / "manifest.csv"
    detector_results = tmp_path / "detectors.csv"
    blind_reviews = tmp_path / "reviews.csv"
    _write_csv(manifest, MANIFEST_HEADERS, [])
    _write_csv(detector_results, DETECTOR_HEADERS, [])
    _write_csv(blind_reviews, REVIEW_HEADERS, [])
    output_directory = tmp_path / "out"

    completed = subprocess.run(
        [
            sys.executable,
            "tools/evaluate_corpus.py",
            "--manifest", str(manifest),
            "--detectors", str(detector_results),
            "--blind-review", str(blind_reviews),
            "--out", str(output_directory),
        ],
        cwd=Path(__file__).parents[1],
        check=True,
        text=True,
        capture_output=True,
    )

    report = json.loads((output_directory / "evidence_report.json").read_text(encoding="utf-8"))
    assert report["release_gate"] == "blocked"
    assert "release_gate=blocked" in completed.stdout
    markdown = (output_directory / "evidence_report.md").read_text(encoding="utf-8")
    assert "Release gate: **blocked**" in markdown
    assert "no lawful external detector exports supplied" in markdown
    assert "## Per-paper summaries" in markdown


def test_gate_blocks_manifest_rows_missing_required_values_or_hashes(tmp_path):
    manifest, detector_results, blind_reviews = _full_corpus(tmp_path)
    _write_csv(
        manifest,
        MANIFEST_HEADERS,
        [{"sample_id": f"paper-{index:02d}"} for index in range(1, 11)],
    )

    result = evaluate_evidence(manifest, detector_results, blind_reviews)

    assert result["release_gate"] == "blocked"
    assert any("manifest rows have missing required values" in reason for reason in result["missing_reasons"])
    assert any("invalid source_sha256" in reason for reason in result["missing_reasons"])


def test_gate_blocks_detectors_without_ten_complete_pairs(tmp_path):
    manifest, detector_results, blind_reviews = _full_corpus(tmp_path)
    _write_csv(
        detector_results,
        DETECTOR_HEADERS,
        [
            {
                "sample_id": "paper-01",
                "detector": detector,
                "measured_at": "2026-08-09T12:00:00Z",
                "before_rate": "60",
                "after_rate": "45",
                "evidence_url": f"https://export.example/{detector}/paper-01",
            }
            for detector in ("detector-a", "detector-b", "detector-c")
        ],
    )

    result = evaluate_evidence(manifest, detector_results, blind_reviews)

    assert result["release_gate"] == "blocked"
    assert "only 0/3 complete external detectors" in result["missing_reasons"]
    assert any("detector-a has 1/10 complete paired samples" in reason for reason in result["missing_reasons"])
    assert result["detectors"]["detector-a"]["confidence_interval_95"] == [None, None]


def test_gate_blocks_duplicate_unknown_and_invalid_blind_reviews(tmp_path):
    manifest, detector_results, blind_reviews = _full_corpus(tmp_path)
    _write_csv(
        blind_reviews,
        REVIEW_HEADERS,
        [
            {"sample_id": "paper-01", "reviewer_id": "reviewer-01", "before_score": "3", "after_score": "4", "notes": "valid"},
            {"sample_id": "paper-01", "reviewer_id": "reviewer-01", "before_score": "3", "after_score": "4", "notes": "duplicate"},
            {"sample_id": "unknown", "reviewer_id": "reviewer-02", "before_score": "3", "after_score": "4", "notes": "unknown sample"},
            {"sample_id": "paper-02", "reviewer_id": "reviewer-03", "before_score": "not-a-number", "after_score": "4", "notes": "invalid score"},
            {"sample_id": "paper-03", "reviewer_id": "reviewer-04", "before_score": "3", "after_score": "NaN", "notes": "non-finite score"},
        ],
    )

    result = evaluate_evidence(manifest, detector_results, blind_reviews)

    assert result["release_gate"] == "blocked"
    assert result["blind_review_count"] == 1
    assert any("duplicate blind review" in reason for reason in result["missing_reasons"])
    assert any("blind reviews reference sample_id values absent from manifest" in reason for reason in result["missing_reasons"])
    assert any("invalid blind review score" in reason for reason in result["missing_reasons"])


def test_gate_blocks_duplicate_detector_rows_and_invalid_provenance(tmp_path):
    manifest, detector_results, blind_reviews = _full_corpus(tmp_path)
    rows = list(csv.DictReader(detector_results.open(encoding="utf-8")))
    rows.append(dict(rows[0]))
    rows[1]["measured_at"] = "not-a-time"
    rows[2]["evidence_url"] = "file:///not-an-export"
    _write_csv(detector_results, DETECTOR_HEADERS, rows)

    result = evaluate_evidence(manifest, detector_results, blind_reviews)

    assert result["release_gate"] == "blocked"
    assert any("duplicate detector rows" in reason for reason in result["missing_reasons"])
    assert any("invalid measured_at" in reason for reason in result["missing_reasons"])
    assert any("invalid evidence_url" in reason for reason in result["missing_reasons"])


@pytest.mark.parametrize(
    ("headers", "rows"),
    [
        (MANIFEST_HEADERS[::-1], []),
        (MANIFEST_HEADERS + ["extra"], []),
        (DETECTOR_HEADERS[::-1], []),
        (DETECTOR_HEADERS + ["extra"], []),
        (REVIEW_HEADERS[::-1], []),
        (REVIEW_HEADERS + ["extra"], []),
    ],
)
def test_csv_headers_must_exactly_match_contract_in_order(tmp_path, headers, rows):
    manifest, detector_results, blind_reviews = _full_corpus(tmp_path)
    target = (
        manifest
        if headers[0] in {"sample_id", "source_sha256"} and "origin_type" in headers
        else detector_results
        if "detector" in headers
        else blind_reviews
    )
    _write_csv(target, headers, rows)

    with pytest.raises(ValueError, match="columns must exactly match"):
        evaluate_evidence(manifest, detector_results, blind_reviews)
