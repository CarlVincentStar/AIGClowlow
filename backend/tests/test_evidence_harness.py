import csv
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.services.evidence import _paper_summaries, evaluate_evidence, render_markdown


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
                "origin_type": "user_authorized",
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
            "origin_type": "user_authorized",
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
            "origin_type": "user_authorized",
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
        {"sample_id": "paper-01", "origin_type": "user_authorized", "field": "physics", "language": "zh", "source_sha256": "a" * 64}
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


def test_gate_blocks_manifest_origin_without_authorized_semantics(tmp_path):
    manifest, detector_results, blind_reviews = _full_corpus(tmp_path)
    rows = list(csv.DictReader(manifest.open(encoding="utf-8")))
    rows[0]["origin_type"] = "UNAUTHORIZED"
    _write_csv(manifest, MANIFEST_HEADERS, rows)

    result = evaluate_evidence(manifest, detector_results, blind_reviews)

    assert result["release_gate"] == "blocked"
    assert result["sample_count"] == 9
    assert any("unauthorized origin_type" in reason for reason in result["missing_reasons"])


@pytest.mark.parametrize(
    ("target_name", "body"),
    [
        (
            "manifest",
            "sample_id,origin_type,field,language,source_sha256\n"
            "paper-x,user_authorized,physics,zh," + "a" * 64 + ",HIDDEN_EXTRA\n",
        ),
        (
            "detectors",
            "sample_id,detector,measured_at,before_rate,after_rate,evidence_url\n"
            "paper-01,detector-a,2026-08-09T12:00:00Z,60,45\n",
        ),
        (
            "reviews",
            "sample_id,reviewer_id,before_score,after_score,notes\n"
            "paper-01,reviewer-x,3,4,ok,HIDDEN_EXTRA\n",
        ),
    ],
)
def test_csv_rows_must_have_exact_contract_width(tmp_path, target_name, body):
    manifest, detector_results, blind_reviews = _full_corpus(tmp_path)
    targets = {"manifest": manifest, "detectors": detector_results, "reviews": blind_reviews}
    targets[target_name].write_text(body, encoding="utf-8")

    with pytest.raises(ValueError, match="row 2 must contain exactly"):
        evaluate_evidence(manifest, detector_results, blind_reviews)


@pytest.mark.parametrize(
    "unsafe_url",
    [
        "https://user:SUPER_SECRET_PASSWORD@export.example/result",
        "https://export.example/result?ToKeN=SUPER_SECRET_TOKEN",
        "https://export.example/result?API_KEY=SUPER_SECRET_KEY",
        "https://export.example/result?authorization=SUPER_SECRET_AUTH",
        "https://export.example/result?x-api-key=SUPER_SECRET_X_API_KEY",
        "https://export.example/result?client_secret=SUPER_SECRET_CLIENT",
        "https://export.example/result?X-Amz-Credential=SUPER_SECRET_CREDENTIAL",
        "https://export.example/result?X-Amz-Signature=SUPER_SECRET_SIGNATURE",
        "https://export.example/result#token=SUPER_SECRET_FRAGMENT",
        "https://export.example/result#section?access_token=SUPER_SECRET_FRAGMENT_TOKEN",
    ],
)
def test_sensitive_evidence_urls_are_blocked_and_redacted(tmp_path, unsafe_url):
    manifest, detector_results, blind_reviews = _full_corpus(tmp_path)
    rows = list(csv.DictReader(detector_results.open(encoding="utf-8")))
    rows[0]["evidence_url"] = unsafe_url
    _write_csv(detector_results, DETECTOR_HEADERS, rows)

    result = evaluate_evidence(manifest, detector_results, blind_reviews)

    serialized = json.dumps(result)
    assert result["release_gate"] == "blocked"
    assert any("invalid evidence_url" in reason for reason in result["missing_reasons"])
    assert "SUPER_SECRET" not in serialized
    assert unsafe_url not in serialized


def test_markdown_escapes_and_limits_untrusted_labels(tmp_path):
    manifest, detector_results, blind_reviews = _full_corpus(tmp_path)
    unsafe_sample_id = "paper|" + "s" * 200 + "\n# injected-sample"
    unsafe_detector = "detector|" + "d" * 200 + "\n# injected-detector"
    manifest_rows = list(csv.DictReader(manifest.open(encoding="utf-8")))
    manifest_rows[0]["sample_id"] = unsafe_sample_id
    _write_csv(manifest, MANIFEST_HEADERS, manifest_rows)
    detector_rows = list(csv.DictReader(detector_results.open(encoding="utf-8")))
    for row in detector_rows:
        if row["sample_id"] == "paper-01":
            row["sample_id"] = unsafe_sample_id
        if row["detector"] == "detector-a":
            row["detector"] = unsafe_detector
    _write_csv(detector_results, DETECTOR_HEADERS, detector_rows)
    review_rows = list(csv.DictReader(blind_reviews.open(encoding="utf-8")))
    review_rows[0]["sample_id"] = unsafe_sample_id
    _write_csv(blind_reviews, REVIEW_HEADERS, review_rows)

    markdown = render_markdown(evaluate_evidence(manifest, detector_results, blind_reviews))

    assert "\n# injected-sample" not in markdown
    assert "\n# injected-detector" not in markdown
    assert "s" * 200 not in markdown
    assert "d" * 200 not in markdown
    assert "paper_" in markdown
    assert "detector_" in markdown
    assert "| --- | ---: | ---: | ---: | ---: | ---: |" in markdown


def test_markdown_labels_cannot_inject_remote_images_or_links(tmp_path):
    manifest, detector_results, blind_reviews = _full_corpus(tmp_path)
    unsafe_sample_id = "paper-![tracking](https://tracker.example/pixel)"
    unsafe_detector = "detector-[remote](https://tracker.example/click)"
    manifest_rows = list(csv.DictReader(manifest.open(encoding="utf-8")))
    manifest_rows[0]["sample_id"] = unsafe_sample_id
    _write_csv(manifest, MANIFEST_HEADERS, manifest_rows)
    detector_rows = list(csv.DictReader(detector_results.open(encoding="utf-8")))
    for row in detector_rows:
        if row["sample_id"] == "paper-01":
            row["sample_id"] = unsafe_sample_id
        if row["detector"] == "detector-a":
            row["detector"] = unsafe_detector
    _write_csv(detector_results, DETECTOR_HEADERS, detector_rows)
    review_rows = list(csv.DictReader(blind_reviews.open(encoding="utf-8")))
    review_rows[0]["sample_id"] = unsafe_sample_id
    _write_csv(blind_reviews, REVIEW_HEADERS, review_rows)

    markdown = render_markdown(evaluate_evidence(manifest, detector_results, blind_reviews))

    assert "![tracking]" not in markdown
    assert "[remote](" not in markdown
    assert "https://tracker.example" not in markdown


def test_per_paper_aggregation_uses_unrounded_detector_changes(tmp_path):
    manifest, detector_results, blind_reviews = _full_corpus(tmp_path)
    changes = {"detector-a": 0.0049, "detector-b": 0.0049, "detector-c": 0.0149}
    rows = list(csv.DictReader(detector_results.open(encoding="utf-8")))
    for row in rows:
        if row["sample_id"] == "paper-01":
            row["before_rate"] = "50"
            row["after_rate"] = str(50 - changes[row["detector"]])
    _write_csv(detector_results, DETECTOR_HEADERS, rows)

    result = evaluate_evidence(manifest, detector_results, blind_reviews)

    assert result["release_gate"] == "ready_for_review"
    assert result["papers"]["paper-01"]["mean_percentage_point_change"] == 0.01


def test_per_paper_aggregation_uses_prebuilt_index():
    class NoLinearScan(list):
        def __iter__(self):
            raise AssertionError("per-paper aggregation performed a linear scan")

    detectors = {
        "detector-a": {
            "papers": NoLinearScan([{"sample_id": "paper-01", "percentage_point_change": 1.0}]),
            "_paper_change_index": {"paper-01": 1.0},
        }
    }

    result = _paper_summaries(["paper-01"], detectors)

    assert result["paper-01"]["mean_percentage_point_change"] == 1.0


def test_cli_rejects_json_and_markdown_paths_that_resolve_to_same_file(tmp_path):
    manifest = tmp_path / "manifest.csv"
    detector_results = tmp_path / "detectors.csv"
    blind_reviews = tmp_path / "reviews.csv"
    _write_csv(manifest, MANIFEST_HEADERS, [])
    _write_csv(detector_results, DETECTOR_HEADERS, [])
    _write_csv(blind_reviews, REVIEW_HEADERS, [])
    alias_directory = tmp_path / "alias"
    alias_directory.mkdir()
    output_path = tmp_path / "report"

    completed = subprocess.run(
        [
            sys.executable,
            "tools/evaluate_corpus.py",
            "--manifest", str(manifest),
            "--detectors", str(detector_results),
            "--blind-review", str(blind_reviews),
            "--json-output", str(output_path),
            "--markdown-output", str(alias_directory / ".." / "report"),
        ],
        cwd=Path(__file__).parents[1],
        check=False,
        text=True,
        capture_output=True,
    )

    assert completed.returncode != 0
    assert "different files" in completed.stderr
    assert not output_path.exists()


@pytest.mark.parametrize("input_name", ["manifest", "detectors", "blind_review"])
def test_cli_rejects_output_path_that_resolves_to_an_input_file(tmp_path, input_name):
    manifest = tmp_path / "manifest.csv"
    detector_results = tmp_path / "detectors.csv"
    blind_reviews = tmp_path / "reviews.csv"
    _write_csv(manifest, MANIFEST_HEADERS, [])
    _write_csv(detector_results, DETECTOR_HEADERS, [])
    _write_csv(blind_reviews, REVIEW_HEADERS, [])
    inputs = {
        "manifest": manifest,
        "detectors": detector_results,
        "blind_review": blind_reviews,
    }
    protected_path = inputs[input_name]
    original_contents = protected_path.read_text(encoding="utf-8")

    completed = subprocess.run(
        [
            sys.executable,
            "tools/evaluate_corpus.py",
            "--manifest", str(manifest),
            "--detectors", str(detector_results),
            "--blind-review", str(blind_reviews),
            "--json-output", str(tmp_path / "alias" / ".." / protected_path.name),
            "--markdown-output", str(tmp_path / "report.md"),
        ],
        cwd=Path(__file__).parents[1],
        check=False,
        text=True,
        capture_output=True,
    )

    assert completed.returncode != 0
    assert "must not overwrite an input CSV" in completed.stderr
    assert protected_path.read_text(encoding="utf-8") == original_contents


@pytest.mark.parametrize("collision_kind", ["outputs", "output_input"])
def test_cli_rejects_existing_paths_with_same_file_identity(tmp_path, collision_kind):
    manifest = tmp_path / "manifest.csv"
    detector_results = tmp_path / "detectors.csv"
    blind_reviews = tmp_path / "reviews.csv"
    _write_csv(manifest, MANIFEST_HEADERS, [])
    _write_csv(detector_results, DETECTOR_HEADERS, [])
    _write_csv(blind_reviews, REVIEW_HEADERS, [])
    original_manifest = manifest.read_text(encoding="utf-8")
    json_output = tmp_path / "report.json"
    markdown_output = tmp_path / "report.md"
    if collision_kind == "outputs":
        json_output.write_text("existing report", encoding="utf-8")
        os.link(json_output, markdown_output)
    else:
        os.link(manifest, json_output)

    completed = subprocess.run(
        [
            sys.executable,
            "tools/evaluate_corpus.py",
            "--manifest", str(manifest),
            "--detectors", str(detector_results),
            "--blind-review", str(blind_reviews),
            "--json-output", str(json_output),
            "--markdown-output", str(markdown_output),
        ],
        cwd=Path(__file__).parents[1],
        check=False,
        text=True,
        capture_output=True,
    )

    assert completed.returncode != 0
    assert "filesystem-equivalent paths" in completed.stderr
    assert manifest.read_text(encoding="utf-8") == original_manifest


@pytest.mark.parametrize(
    ("collision_kind", "first_name", "second_name"),
    [
        ("outputs", "report.json", "REPORT.JSON"),
        ("outputs", "caf\N{LATIN SMALL LETTER E WITH ACUTE}.json", "cafe\N{COMBINING ACUTE ACCENT}.json"),
        ("output_input", "manifest.csv", "MANIFEST.CSV"),
        ("output_input", "caf\N{LATIN SMALL LETTER E WITH ACUTE}.csv", "cafe\N{COMBINING ACUTE ACCENT}.csv"),
    ],
)
def test_cli_rejects_uncreated_casefold_and_unicode_equivalent_names(
    tmp_path, collision_kind, first_name, second_name
):
    manifest = tmp_path / (first_name if collision_kind == "output_input" else "manifest.csv")
    detector_results = tmp_path / "detectors.csv"
    blind_reviews = tmp_path / "reviews.csv"
    _write_csv(manifest, MANIFEST_HEADERS, [])
    _write_csv(detector_results, DETECTOR_HEADERS, [])
    _write_csv(blind_reviews, REVIEW_HEADERS, [])
    original_manifest = manifest.read_text(encoding="utf-8")
    if collision_kind == "outputs":
        json_output = tmp_path / first_name
        markdown_output = tmp_path / second_name
    else:
        json_output = tmp_path / second_name
        markdown_output = tmp_path / "report.md"

    completed = subprocess.run(
        [
            sys.executable,
            "tools/evaluate_corpus.py",
            "--manifest", str(manifest),
            "--detectors", str(detector_results),
            "--blind-review", str(blind_reviews),
            "--json-output", str(json_output),
            "--markdown-output", str(markdown_output),
        ],
        cwd=Path(__file__).parents[1],
        check=False,
        text=True,
        capture_output=True,
    )

    assert completed.returncode != 0
    assert "filesystem-equivalent paths" in completed.stderr
    assert manifest.read_text(encoding="utf-8") == original_manifest
