import json
import os
from datetime import datetime, timedelta, timezone

import pytest

from app.agent.artifacts import AgentArtifactStore, ArtifactError, UnsafeArtifactPath
from app.models.document import Document, Segment
from app.services.style_controls import build_style_prompt


def test_artifact_store_imports():
    assert AgentArtifactStore


def _document(doc_id="doc-1"):
    return Document(
        doc_id=doc_id,
        filename="paper.docx",
        segments=[Segment(seg_id=0, type="paragraph", text="正文 😀")],
    )


def test_snapshot_round_trip_is_private_and_preserves_source(tmp_path):
    store = AgentArtifactStore(tmp_path / "artifacts")
    document = _document()
    store.save(document, source_bytes=b"PK-source")

    restored, source = store.load(document.doc_id)

    assert restored == document
    assert source == b"PK-source"
    assert os.stat(store.root).st_mode & 0o777 == 0o700
    assert os.stat(store.document_dir("doc-1")).st_mode & 0o777 == 0o700
    assert os.stat(store.document_dir("doc-1") / "document.json").st_mode & 0o777 == 0o600
    metadata = json.loads((store.document_dir("doc-1") / "metadata.json").read_text())
    assert set(metadata) == {"doc_id", "updated_at"}


def test_snapshot_update_without_source_keeps_existing_source(tmp_path):
    store = AgentArtifactStore(tmp_path / "artifacts")
    store.save(_document(), source_bytes=b"original")
    updated = _document()
    updated.segments[0].text = "updated"

    store.save(updated)

    restored, source = store.load("doc-1")
    assert restored.segments[0].text == "updated"
    assert source == b"original"


def test_atomic_write_failure_cleans_temp_and_keeps_previous_snapshot(tmp_path, monkeypatch):
    store = AgentArtifactStore(tmp_path / "artifacts")
    store.save(_document())
    original_replace = os.replace

    def fail_replace(source, target):
        raise OSError("injected replace failure")

    monkeypatch.setattr(os, "replace", fail_replace)
    updated = _document()
    updated.segments[0].text = "new value"
    with pytest.raises(OSError):
        store.save(updated)
    monkeypatch.setattr(os, "replace", original_replace)

    restored, _ = store.load("doc-1")
    assert restored.segments[0].text == "正文 😀"
    assert not list(store.document_dir("doc-1").glob("*.tmp"))


def test_load_rejects_corrupt_or_symlinked_required_files(tmp_path):
    store = AgentArtifactStore(tmp_path / "artifacts")
    store.save(_document())
    document_path = store.document_dir("doc-1") / "document.json"
    document_path.write_text("not-json")
    with pytest.raises(ArtifactError):
        store.load("doc-1")

    outside = tmp_path / "outside.json"
    outside.write_text("{}")
    document_path.unlink()
    document_path.symlink_to(outside)
    with pytest.raises(UnsafeArtifactPath):
        store.load("doc-1")


def test_run_controls_reject_unsafe_ids_and_symlinks(tmp_path):
    store = AgentArtifactStore(tmp_path / "artifacts")
    with pytest.raises(UnsafeArtifactPath):
        store.save_run_controls("doc-1", "../run", {"style_prompt": "ok"})
    store.save_run_controls("doc-1", "run-1", {"style_prompt": "ok"})
    run_path = store.document_dir("doc-1") / "runs" / "run-1.json"
    outside = tmp_path / "outside.json"
    outside.write_text("{}")
    run_path.unlink()
    run_path.symlink_to(outside)
    with pytest.raises(UnsafeArtifactPath):
        store.save_run_controls("doc-1", "run-1", {"style_prompt": "no"})


@pytest.mark.parametrize("doc_id", ["../outside", "/tmp/x", r"a\\b", ".", "", "x" * 129, "é"])
def test_store_rejects_unsafe_document_ids(tmp_path, doc_id):
    store = AgentArtifactStore(tmp_path / "artifacts")
    with pytest.raises(UnsafeArtifactPath):
        store.document_dir(doc_id)


def test_store_rejects_document_directory_symlink(tmp_path):
    store = AgentArtifactStore(tmp_path / "artifacts")
    store.root.mkdir(mode=0o700)
    outside = tmp_path / "outside"
    outside.mkdir()
    (store.root / "doc-1").symlink_to(outside, target_is_directory=True)

    with pytest.raises(UnsafeArtifactPath):
        store.document_dir("doc-1")


def test_controls_store_only_distilled_prompt_and_rejects_forbidden_keys(tmp_path):
    store = AgentArtifactStore(tmp_path / "artifacts")
    raw_sample = "这是不得写入磁盘的原始风格样例。"
    distilled = build_style_prompt("custom", "balanced", raw_sample)
    store.save_run_controls("doc-1", "run-1", {"style_prompt": distilled})

    persisted = (store.document_dir("doc-1") / "runs" / "run-1.json").read_text()
    assert raw_sample not in persisted
    assert "自定义风格样例特征" in persisted
    assert store.load_run_controls("doc-1", "run-1") == {"style_prompt": distilled}

    for key in ("style_sample", "RAW", "Api_Key", "AUTHORIZATION", "other"):
        with pytest.raises(ArtifactError):
            store.save_run_controls("doc-1", "run-2", {key: "secret"})


def test_delete_is_idempotent_and_deletes_directory(tmp_path):
    store = AgentArtifactStore(tmp_path / "artifacts")
    store.save(_document())

    assert store.delete("doc-1") is True
    assert store.delete("doc-1") is False


def test_delete_expired_is_sorted_and_preserves_active_and_bad_metadata(tmp_path):
    store = AgentArtifactStore(tmp_path / "artifacts")
    cutoff = datetime(2026, 1, 2, tzinfo=timezone.utc)
    for doc_id in ("doc-b", "doc-a", "doc-active", "doc-bad"):
        store.save(_document(doc_id))
        metadata = store.document_dir(doc_id) / "metadata.json"
        if doc_id == "doc-bad":
            metadata.write_text("not json")
        else:
            metadata.write_text(json.dumps({"doc_id": doc_id, "updated_at": (cutoff - timedelta(days=1)).isoformat()}))

    assert store.delete_expired(cutoff, {"doc-active"}) == ["doc-a", "doc-b"]
    assert store.document_dir("doc-active").exists()
    assert store.document_dir("doc-bad").exists()


def test_delete_expired_requires_aware_cutoff(tmp_path):
    with pytest.raises(ValueError):
        AgentArtifactStore(tmp_path / "artifacts").delete_expired(datetime.now(), set())
