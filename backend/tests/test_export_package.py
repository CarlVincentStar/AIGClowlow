import json
import zipfile
from io import BytesIO
from urllib.parse import quote

import pytest

from app.models.document import Document, QualityReport, Segment
from app.services.export_package import build_export_package
from app.services.http_headers import attachment_content_disposition


def test_export_package_contains_expected_files():
    document = Document(
        doc_id="doc",
        filename="paper.docx",
        segments=[Segment(seg_id=0, type="paragraph", text="原文", rewritten="改写", status="done", accepted=True)],
    )

    payload = build_export_package(document)

    with zipfile.ZipFile(BytesIO(payload)) as archive:
        names = set(archive.namelist())
        assert "quality_report.md" in names
        assert "decisions.json" in names
        assert any(name.endswith(".docx") for name in names)
        assert any(name.endswith(".txt") for name in names)
        assert "api_key" not in archive.read("decisions.json").decode("utf-8").lower()


def test_export_package_decisions_preserve_mixed_evidence_and_nullable_metrics():
    document = Document(
        doc_id="doc-evidence-package",
        filename="evidence.txt",
        segments=[
            Segment(
                seg_id=0,
                type="paragraph",
                text="演示原文",
                rewritten="演示改写",
                status="done",
                quality_report=QualityReport(
                    evidence_level="demo",
                    meaning_check_status="not_checked",
                    overall_score=None,
                    risk_before=None,
                    risk_after=None,
                    risk_delta=None,
                ),
            ),
            Segment(
                seg_id=1,
                type="paragraph",
                text="Provider 原文",
                rewritten="Provider 改写",
                status="done",
                quality_report=QualityReport(
                    evidence_level="provider_review",
                    meaning_check_status="needs_review",
                    overall_score=None,
                    risk_before=None,
                    risk_after=None,
                    risk_delta=None,
                ),
            ),
        ],
    )

    with zipfile.ZipFile(BytesIO(build_export_package(document))) as archive:
        decisions = json.loads(archive.read("decisions.json"))
        markdown = archive.read("quality_report.md").decode("utf-8")

    assert decisions["summary"]["evidence_counts"] == {"demo": 1, "provider_review": 1}
    assert decisions["summary"]["meaning_review_count"] == 1
    assert decisions["segments"][0]["evidence_level"] == "demo"
    assert decisions["segments"][0]["meaning_check_status"] == "not_checked"
    for field in ("overall_score", "risk_before", "risk_after", "risk_delta"):
        assert decisions["segments"][0][field] is None
    assert decisions["segments"][1]["evidence_level"] == "provider_review"
    assert decisions["segments"][1]["meaning_check_status"] == "needs_review"
    assert decisions["segments"][1]["overall_score"] is None
    assert "演示数据" in markdown
    assert "Provider 复核" in markdown


@pytest.mark.parametrize(
    ("filename", "expected_stem"),
    [
        ("../../outside.docx", "outside"),
        (r"..\..\中文论文.docx", "中文论文"),
        ("../../\x00.docx", "document"),
    ],
)
def test_export_package_sanitizes_docx_and_txt_member_names(filename, expected_stem):
    document = Document(doc_id="safe-zip", filename=filename)

    with zipfile.ZipFile(BytesIO(build_export_package(document))) as archive:
        members = [
            name for name in archive.namelist() if name.endswith((".docx", ".txt"))
        ]

    assert sorted(members) == sorted(
        [f"{expected_stem}_润色.docx", f"{expected_stem}_润色.txt"]
    )
    for name in members:
        assert not name.startswith(("/", "\\"))
        assert ".." not in name
        assert "/" not in name
        assert "\\" not in name
        assert all(ord(char) >= 32 and ord(char) != 127 for char in name)


@pytest.mark.parametrize("filename", ['x.bad"; injected=yes', "文件.文档"])
def test_attachment_header_omits_unsafe_suffix_from_ascii_fallback(filename):
    disposition = attachment_content_disposition(filename)

    assert disposition == (
        "attachment; filename=\"download\"; "
        f"filename*=UTF-8''{quote(filename, safe='')}"
    )
    assert disposition.count(";") == 2
    assert "\r" not in disposition
    assert "\n" not in disposition
