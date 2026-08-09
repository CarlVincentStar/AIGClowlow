import csv
import json
import subprocess
import sys
from pathlib import Path

from app.services.evidence import evaluate_evidence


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
    assert "only 1/10 manifest samples" in result["missing_reasons"]
    assert "only 0/3 external detectors" in result["missing_reasons"]
    assert "only 0/5 blind reviews" in result["missing_reasons"]
    assert "no lawful external detector exports supplied" in result["missing_reasons"]


def test_cli_writes_json_and_markdown_for_template_files(tmp_path):
    manifest = tmp_path / "manifest.csv"
    detector_results = tmp_path / "detectors.csv"
    blind_reviews = tmp_path / "reviews.csv"
    _write_csv(manifest, MANIFEST_HEADERS, [])
    _write_csv(detector_results, DETECTOR_HEADERS, [])
    _write_csv(blind_reviews, REVIEW_HEADERS, [])
    json_output = tmp_path / "report.json"
    markdown_output = tmp_path / "report.md"

    completed = subprocess.run(
        [
            sys.executable,
            "tools/evaluate_corpus.py",
            "--manifest", str(manifest),
            "--detector-results", str(detector_results),
            "--blind-reviews", str(blind_reviews),
            "--json-output", str(json_output),
            "--markdown-output", str(markdown_output),
        ],
        cwd=Path(__file__).parents[1],
        check=True,
        text=True,
        capture_output=True,
    )

    report = json.loads(json_output.read_text(encoding="utf-8"))
    assert report["release_gate"] == "blocked"
    assert "release_gate=blocked" in completed.stdout
    markdown = markdown_output.read_text(encoding="utf-8")
    assert "Release gate: **blocked**" in markdown
    assert "no lawful external detector exports supplied" in markdown
