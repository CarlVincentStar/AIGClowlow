"""Retry style controls + raw style-sample privacy (P2-2).

A retry that omits style inherits the last run's style_profile/change_density;
an explicit retry overrides them. The raw custom ``style_sample`` is only ever
distilled into a fingerprint — it must never appear in run meta, the result,
recent history, or the export package.
"""

import zipfile
from io import BytesIO

from docx import Document as DocxDocument
from fastapi.testclient import TestClient

from app.main import app
from app.models.provider import RewriteResult

DOCX_MEDIA = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
SECRET_SAMPLE = "ZZ-DISTINCTIVE-STYLE-SAMPLE-DO-NOT-LEAK 这是我的独特风格样例句子。"


def _docx_bytes(paragraphs):
    doc = DocxDocument()
    for text in paragraphs:
        doc.add_paragraph(text)
    stream = BytesIO()
    doc.save(stream)
    stream.seek(0)
    return stream


def _changing_provider(monkeypatch):
    class Provider:
        async def rewrite(self, text, language, strength, options):
            return RewriteResult(rewritten_text=f"已润色：{text}内容更自然。", raw={}, provider="test")

    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: Provider())


def _upload(client):
    return client.post(
        "/api/upload",
        files={"file": ("paper.docx", _docx_bytes(["第一段正文内容。", "第二段正文内容。"]), DOCX_MEDIA)},
    ).json()["doc_id"]


def _meta(client, doc_id):
    return client.get(f"/api/result/{doc_id}").json()["meta"]["rewrite"]


def test_retry_inherits_style_when_omitted(monkeypatch):
    _changing_provider(monkeypatch)
    client = TestClient(app)
    doc_id = _upload(client)

    client.post(
        "/api/rewrite",
        json={
            "doc_id": doc_id,
            "language": "zh",
            "strength": "standard",
            "protected_seg_ids": [],
            "style_profile": "journal_polish",
            "change_density": "assertive",
        },
    )
    meta = _meta(client, doc_id)
    assert meta["style_profile"] == "journal_polish"
    assert meta["change_density"] == "assertive"

    # Retry omits style -> inherits the last run.
    client.post(
        f"/api/segments/{doc_id}/0/retry",
        json={"language": "zh", "strength": "standard"},
    )
    meta = _meta(client, doc_id)
    assert meta["style_profile"] == "journal_polish"
    assert meta["change_density"] == "assertive"


def test_retry_explicit_style_overrides(monkeypatch):
    _changing_provider(monkeypatch)
    client = TestClient(app)
    doc_id = _upload(client)

    client.post(
        "/api/rewrite",
        json={
            "doc_id": doc_id,
            "language": "zh",
            "strength": "standard",
            "protected_seg_ids": [],
            "style_profile": "journal_polish",
            "change_density": "assertive",
        },
    )

    client.post(
        f"/api/segments/{doc_id}/0/retry",
        json={
            "language": "zh",
            "strength": "standard",
            "style_profile": "academic_concise",
            "change_density": "conservative",
        },
    )
    meta = _meta(client, doc_id)
    assert meta["style_profile"] == "academic_concise"
    assert meta["change_density"] == "conservative"


def test_raw_style_sample_never_leaks(monkeypatch):
    _changing_provider(monkeypatch)
    client = TestClient(app)
    doc_id = _upload(client)

    client.post(
        "/api/rewrite",
        json={
            "doc_id": doc_id,
            "language": "zh",
            "strength": "standard",
            "protected_seg_ids": [],
            "style_profile": "custom",
            "change_density": "balanced",
            "style_sample": SECRET_SAMPLE,
        },
    )

    meta = _meta(client, doc_id)
    # Only the boolean flag is recorded; the raw sample is never stored.
    assert meta["style_sample_configured"] is True
    assert "style_sample" not in meta

    assert SECRET_SAMPLE not in client.get(f"/api/result/{doc_id}").text
    assert SECRET_SAMPLE not in client.get("/api/history").text

    # Retry may pass a fresh sample for this call, but it still must not persist.
    client.post(
        f"/api/segments/{doc_id}/0/retry",
        json={"language": "zh", "strength": "standard", "style_sample": SECRET_SAMPLE},
    )
    assert SECRET_SAMPLE not in client.get(f"/api/result/{doc_id}").text

    # Export package (zip with docx/txt/markdown/json) must be clean too.
    pkg = client.post("/api/export-package", json={"doc_id": doc_id, "format": "docx"})
    assert pkg.status_code == 200
    with zipfile.ZipFile(BytesIO(pkg.content)) as archive:
        for name in archive.namelist():
            data = archive.read(name)
            assert SECRET_SAMPLE.encode("utf-8") not in data, f"raw sample leaked into {name}"
