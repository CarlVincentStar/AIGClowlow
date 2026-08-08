from io import BytesIO

from docx import Document as DocxDocument
from fastapi.testclient import TestClient

from app.main import app


def _large_chinese_docx() -> BytesIO:
    paragraph = (
        "本文围绕学术文本表达优化任务展开讨论，重点关注术语一致性、数字保真、"
        "参考文献保护以及段落级改写失败隔离。实验设计强调可复现性与透明性，"
        "所有改写结果均需要由作者自行审阅，并遵守所在机构的学术规范。"
    )
    doc = DocxDocument()
    doc.add_heading("中文长文档验收样本", level=1)
    for index in range(110):
        doc.add_paragraph(f"{index + 1}. {paragraph}")
    doc.add_paragraph("[1] 张三, 李四. 学术写作辅助系统综述. 计算机应用研究, 2025.")
    stream = BytesIO()
    doc.save(stream)
    stream.seek(0)
    return stream


def test_large_chinese_docx_rewrite_and_export(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)

    # The sample must be a genuine "万字级" (10k+ character) Chinese document.
    source_text = "\n".join(
        paragraph.text for paragraph in DocxDocument(_large_chinese_docx()).paragraphs
    )
    assert len(source_text) >= 10_000

    upload = client.post(
        "/api/upload",
        files={
            "file": (
                "large-paper.docx",
                _large_chinese_docx(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )

    assert upload.status_code == 200
    uploaded = upload.json()
    assert uploaded["language_guess"] == "zh"
    assert uploaded["segment_count"] >= 90

    rewrite = client.post(
        "/api/rewrite",
        json={
            "doc_id": uploaded["doc_id"],
            "language": "zh",
            "strength": "standard",
            "protected_seg_ids": [],
        },
    )
    assert rewrite.status_code == 200

    task = client.get(f"/api/tasks/{rewrite.json()['task_id']}")
    assert task.status_code == 200
    assert task.json()["status"] in {"completed", "completed_with_errors"}
    assert task.json()["processed"] == task.json()["total"]

    result = client.get(f"/api/result/{uploaded['doc_id']}")
    assert result.status_code == 200
    segments = result.json()["segments"]
    assert any(seg["status"] == "skipped" for seg in segments)
    assert any(
        seg["rewritten"]
        and seg["rewritten"] != seg["text"]
        and "[Mock rewritten]" not in seg["rewritten"]
        for seg in segments
    )

    export = client.post("/api/export", json={"doc_id": uploaded["doc_id"], "format": "docx"})
    assert export.status_code == 200
    exported = DocxDocument(BytesIO(export.content))
    exported_text = "\n".join(paragraph.text for paragraph in exported.paragraphs)
    assert "中文长文档验收样本" in exported_text
    assert "[1] 张三, 李四." in exported_text
