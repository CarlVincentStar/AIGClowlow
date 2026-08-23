import json
import os
import socket
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.agent.artifacts import AgentArtifactStore, ArtifactError, CorruptArtifact, UnsafeArtifactPath
from app.models.document import Document, Segment
from app.services.style_controls import DENSITY_GUIDANCE, STYLE_GUIDANCE, build_style_prompt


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
    manifest = json.loads((store.document_dir("doc-1") / "current.json").read_text())
    generation = store.document_dir("doc-1") / "generations" / manifest["generation"]
    assert generation.is_dir()
    assert os.stat(store.document_dir("doc-1") / "current.json").st_mode & 0o777 == 0o600
    assert os.stat(generation / "document.json").st_mode & 0o777 == 0o600


def test_snapshot_roundtrip_persists_failure_code_and_loads_legacy_segment(tmp_path):
    store = AgentArtifactStore(tmp_path / "artifacts")
    document = _document()
    document.segments[0].status = "failed"
    document.segments[0].failure_code = "provider_call_rejected"
    store.save(document)

    restored, _ = store.load(document.doc_id)
    assert restored.segments[0].failure_code == "provider_call_rejected"

    generation = _current_generation_dir(store)
    payload = json.loads((generation / "document.json").read_text())
    payload["segments"][0].pop("failure_code")
    (generation / "document.json").write_text(json.dumps(payload))

    legacy, _ = store.load(document.doc_id)
    assert legacy.segments[0].failure_code is None


def _current_generation_dir(store, doc_id="doc-1"):
    directory = store.document_dir(doc_id)
    manifest = json.loads((directory / "current.json").read_text())
    return directory / "generations" / manifest["generation"]


def test_manifest_is_canonical_and_corrupt_manifest_fails_closed(tmp_path):
    store = AgentArtifactStore(tmp_path / "artifacts")
    store.save(_document(), source_bytes=b"old")
    top_level = store.document_dir("doc-1") / "document.json"
    top_level.write_text("not canonical")
    assert store.load("doc-1")[0].doc_id == "doc-1"

    (store.document_dir("doc-1") / "current.json").write_text("not json")
    with pytest.raises(CorruptArtifact):
        store.load("doc-1")


def test_configured_root_symlink_is_rejected_before_resolution(tmp_path):
    target = tmp_path / "real-artifacts"
    target.mkdir()
    configured = tmp_path / "artifacts"
    configured.symlink_to(target, target_is_directory=True)

    with pytest.raises(UnsafeArtifactPath):
        AgentArtifactStore(configured)


def test_ordinary_ancestor_symlink_is_allowed(tmp_path):
    real_parent = tmp_path / "real-parent"
    real_parent.mkdir()
    parent_alias = tmp_path / "parent-alias"
    parent_alias.symlink_to(real_parent, target_is_directory=True)
    store = AgentArtifactStore(parent_alias / "artifacts")

    store.save(_document())

    assert store.load("doc-1")[0].doc_id == "doc-1"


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

    def fail_replace(source, target, **kwargs):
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


def test_manifest_publish_keyboard_interrupt_keeps_last_good_generation(tmp_path, monkeypatch):
    store = AgentArtifactStore(tmp_path / "artifacts")
    store.save(_document(), source_bytes=b"old")
    original_replace = os.replace

    def crash_before_manifest(source, target, **kwargs):
        if target == "current.json":
            raise KeyboardInterrupt()
        return original_replace(source, target, **kwargs)

    monkeypatch.setattr(os, "replace", crash_before_manifest)
    updated = _document()
    updated.segments[0].text = "new"
    with pytest.raises(KeyboardInterrupt):
        store.save(updated, source_bytes=b"new")
    monkeypatch.setattr(os, "replace", original_replace)

    restored, source = store.load("doc-1")
    assert restored.segments[0].text == "正文 😀"
    assert source == b"old"
    assert not list(store.document_dir("doc-1").glob(".generation-*.tmp"))


def test_manifest_publish_then_crash_keeps_complete_new_generation(tmp_path, monkeypatch):
    store = AgentArtifactStore(tmp_path / "artifacts")
    store.save(_document(), source_bytes=b"old")
    original_replace = os.replace

    def crash_after_manifest(source, target, **kwargs):
        result = original_replace(source, target, **kwargs)
        if target == "current.json":
            raise KeyboardInterrupt()
        return result

    monkeypatch.setattr(os, "replace", crash_after_manifest)
    updated = _document()
    updated.segments[0].text = "new"
    with pytest.raises(KeyboardInterrupt):
        store.save(updated, source_bytes=b"new")
    monkeypatch.setattr(os, "replace", original_replace)

    restored, source = store.load("doc-1")
    assert restored.segments[0].text == "new"
    assert source == b"new"


@pytest.mark.parametrize("fail_at", [1, 2, 3])
def test_compatibility_publication_failure_restores_previous_bundle(tmp_path, monkeypatch, fail_at):
    store = AgentArtifactStore(tmp_path / "artifacts")
    store.save(_document(), source_bytes=b"old")
    directory = store.document_dir("doc-1")
    old_top_level = {name: (directory / name).read_bytes() for name in ("document.json", "metadata.json", "source.docx")}
    original_replace = os.replace
    manifest_seen = False
    mirror_calls = 0

    def fail_mirror(source, target, **kwargs):
        nonlocal manifest_seen, mirror_calls
        if target == "current.json":
            manifest_seen = True
        elif manifest_seen and target in {"document.json", "metadata.json", "source.docx"}:
            mirror_calls += 1
            if mirror_calls == fail_at:
                raise OSError("injected compatibility publication failure")
        return original_replace(source, target, **kwargs)

    monkeypatch.setattr(os, "replace", fail_mirror)
    updated = _document()
    updated.segments[0].text = "new"
    with pytest.raises(OSError):
        store.save(updated, source_bytes=b"new")

    restored, source = store.load("doc-1")
    assert restored.segments[0].text == "正文 😀"
    assert source == b"old"
    assert {name: (directory / name).read_bytes() for name in old_top_level} == old_top_level
    manifest = json.loads((directory / "current.json").read_text())
    assert (directory / "generations" / manifest["generation"]).is_dir()
    assert not list(directory.glob(".artifact-*.tmp"))


@pytest.mark.parametrize("fail_at", [1, 2, 3])
def test_first_compatibility_publication_failure_leaves_no_bundle(tmp_path, monkeypatch, fail_at):
    store = AgentArtifactStore(tmp_path / "artifacts")
    original_replace = os.replace
    manifest_seen = False
    mirror_calls = 0

    def fail_mirror(source, target, **kwargs):
        nonlocal manifest_seen, mirror_calls
        if target == "current.json":
            manifest_seen = True
        elif manifest_seen and target in {"document.json", "metadata.json", "source.docx"}:
            mirror_calls += 1
            if mirror_calls == fail_at:
                raise OSError("injected compatibility publication failure")
        return original_replace(source, target, **kwargs)

    monkeypatch.setattr(os, "replace", fail_mirror)
    with pytest.raises(OSError):
        store.save(_document(), source_bytes=b"new")

    directory = store.document_dir("doc-1")
    with pytest.raises(ArtifactError):
        store.load("doc-1")
    assert not (directory / "current.json").exists()
    assert not (directory / "document.json").exists()
    assert not (directory / "metadata.json").exists()
    assert not (directory / "source.docx").exists()
    assert not list(directory.glob(".artifact-*.tmp"))
    assert not list((directory / "generations").glob("generation-*"))


def test_mirror_and_manifest_restore_double_fault_keeps_selected_generation(tmp_path, monkeypatch):
    store = AgentArtifactStore(tmp_path / "artifacts")
    store.save(_document(), source_bytes=b"old")

    def fail_mirrors(*args, **kwargs):
        raise OSError("mirror failure")

    def fail_restore(*args, **kwargs):
        raise RuntimeError("manifest restore failure")

    monkeypatch.setattr(store, "_write_compatibility_mirrors", fail_mirrors)
    monkeypatch.setattr(store, "_restore_manifest", fail_restore)
    updated = _document()
    updated.segments[0].text = "new"
    with pytest.raises(RuntimeError, match="manifest restore failure"):
        store.save(updated, source_bytes=b"new")

    directory = store.document_dir("doc-1")
    manifest = json.loads((directory / "current.json").read_text())
    assert (directory / "generations" / manifest["generation"]).is_dir()
    restored, source = store.load("doc-1")
    assert restored.segments[0].text == "new"
    assert source == b"new"


def test_double_fault_releases_generation_directory_fd(tmp_path, monkeypatch):
    store = AgentArtifactStore(tmp_path / "artifacts")
    store.save(_document(), source_bytes=b"old")
    opened_generations: list[int] = []
    closed: set[int] = set()
    original_open = AgentArtifactStore._open_child_directory
    original_close = os.close

    def track_open(parent_fd, name, *, create):
        fd = original_open(parent_fd, name, create=create)
        if name == "generations":
            opened_generations.append(fd)
        return fd

    def track_close(fd):
        closed.add(fd)
        original_close(fd)

    monkeypatch.setattr(AgentArtifactStore, "_open_child_directory", staticmethod(track_open))
    monkeypatch.setattr(os, "close", track_close)
    monkeypatch.setattr(store, "_write_compatibility_mirrors", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("mirror failure")))
    monkeypatch.setattr(store, "_restore_manifest", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("restore failure")))

    for _ in range(3):
        with pytest.raises((RuntimeError, ArtifactError)):
            store.save(_document(), source_bytes=b"new")

    assert opened_generations
    assert all(fd in closed for fd in opened_generations)


def test_staging_failure_cleans_every_owned_temp(tmp_path, monkeypatch):
    store = AgentArtifactStore(tmp_path / "artifacts")
    store.save(_document(), source_bytes=b"old")
    original_stage = store._stage_file
    calls = 0

    def fail_second_stage(directory_fd, payload):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("stage failed")
        return original_stage(directory_fd, payload)

    monkeypatch.setattr(store, "_stage_file", fail_second_stage)
    with pytest.raises(OSError):
        store.save(_document(), source_bytes=b"new")
    directory = store.document_dir("doc-1")
    assert not list(directory.glob(".artifact-*.tmp"))
    assert not list(directory.glob(".generation-*.tmp"))


@pytest.mark.parametrize("fail_at", [1, 2, 3])
def test_every_generation_replace_failure_rolls_back_existing_bundle(tmp_path, monkeypatch, fail_at):
    store = AgentArtifactStore(tmp_path / "artifacts")
    store.save(_document(), source_bytes=b"old")
    original_replace = os.replace
    calls = 0

    def fail_at_stage(source, target, **kwargs):
        nonlocal calls
        calls += 1
        if calls == fail_at:
            raise OSError("injected generation failure")
        return original_replace(source, target, **kwargs)

    monkeypatch.setattr(os, "replace", fail_at_stage)
    updated = _document()
    updated.segments[0].text = "new"
    with pytest.raises(OSError):
        store.save(updated, source_bytes=b"new")
    monkeypatch.setattr(os, "replace", original_replace)

    restored, source = store.load("doc-1")
    assert restored.segments[0].text == "正文 😀"
    assert source == b"old"
    assert not list(store.document_dir("doc-1").glob(".*.tmp"))


@pytest.mark.parametrize("fail_at", [1, 2, 3])
def test_every_first_generation_replace_failure_removes_partial_bundle(tmp_path, monkeypatch, fail_at):
    store = AgentArtifactStore(tmp_path / "artifacts")
    original_replace = os.replace
    calls = 0

    def fail_at_stage(source, target, **kwargs):
        nonlocal calls
        calls += 1
        if calls == fail_at:
            raise OSError("injected generation failure")
        return original_replace(source, target, **kwargs)

    monkeypatch.setattr(os, "replace", fail_at_stage)
    with pytest.raises(OSError):
        store.save(_document(), source_bytes=b"new")
    monkeypatch.setattr(os, "replace", original_replace)

    directory = store.document_dir("doc-1")
    assert not (directory / "document.json").exists()
    assert not (directory / "source.docx").exists()
    assert not (directory / "metadata.json").exists()
    assert not list(directory.glob(".*.tmp"))


def test_load_rejects_corrupt_or_symlinked_required_files(tmp_path):
    store = AgentArtifactStore(tmp_path / "artifacts")
    store.save(_document())
    document_path = _current_generation_dir(store) / "document.json"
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
    valid_prompt = build_style_prompt("academic_natural", "balanced", None)
    with pytest.raises(UnsafeArtifactPath):
        store.save_run_controls("doc-1", "../run", {"style_prompt": valid_prompt})
    store.save_run_controls("doc-1", "run-1", {"style_prompt": valid_prompt})
    run_path = store.document_dir("doc-1") / "runs" / "run-1.json"
    outside = tmp_path / "outside.json"
    outside.write_text("{}")
    run_path.unlink()
    run_path.symlink_to(outside)
    with pytest.raises(UnsafeArtifactPath):
        store.save_run_controls("doc-1", "run-1", {"style_prompt": valid_prompt})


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

    with pytest.raises(ArtifactError):
        store.save_run_controls("doc-1", "run-2", {"style_prompt": "ok"})


def test_delete_is_idempotent_and_deletes_directory(tmp_path):
    store = AgentArtifactStore(tmp_path / "artifacts")
    store.save(_document())

    assert store.delete("doc-1") is True
    assert store.delete("doc-1") is False


def test_delete_unlinks_fifo_socket_symlink_and_unreadable_regular(tmp_path):
    store = AgentArtifactStore(tmp_path / "artifacts")
    store.save(_document())
    directory = store.document_dir("doc-1")
    nested = directory / "unsafe"
    nested.mkdir(mode=0o700)
    os.mkfifo(nested / "fifo")
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    socket_source = Path("/tmp") / f"artifact-socket-{os.getpid()}"
    try:
        socket_source.unlink()
    except FileNotFoundError:
        pass
    sock.bind(str(socket_source))
    os.rename(socket_source, nested / "socket")
    outside = tmp_path / "outside.txt"
    outside.write_text("keep")
    (nested / "link").symlink_to(outside)
    unreadable = nested / "unreadable"
    unreadable.write_text("private")
    unreadable.chmod(0)
    sock.close()

    assert store.delete("doc-1") is True
    assert not directory.exists()
    assert outside.read_text() == "keep"


def test_delete_expired_deletes_inactive_corrupt_metadata_and_stale_temps(tmp_path):
    store = AgentArtifactStore(tmp_path / "artifacts")
    cutoff = datetime(2026, 1, 2, tzinfo=timezone.utc)
    for doc_id in ("doc-b", "doc-a", "doc-active", "doc-bad", "doc-missing"):
        store.save(_document(doc_id))
        metadata = _current_generation_dir(store, doc_id) / "metadata.json"
        if doc_id == "doc-bad":
            metadata.write_text("not json")
        elif doc_id == "doc-missing":
            metadata.unlink()
        else:
            metadata.write_text(json.dumps({"doc_id": doc_id, "updated_at": (cutoff - timedelta(days=1)).isoformat()}))
        (_current_generation_dir(store, doc_id) / ".document.json.stale.tmp").write_text("stale")

    assert store.delete_expired(cutoff, {"doc-active"}) == ["doc-a", "doc-b", "doc-bad", "doc-missing"]
    assert store.document_dir("doc-active").exists()


def test_save_rejects_mutated_invalid_document_and_unknown_nested_json(tmp_path):
    store = AgentArtifactStore(tmp_path / "artifacts")
    document = _document()
    object.__setattr__(document.segments[0], "seg_id", "invalid")
    with pytest.raises(ArtifactError):
        store.save(document)

    store.save(_document())
    generation = _current_generation_dir(store)
    payload = json.loads((generation / "document.json").read_text())
    payload.pop("segments")
    (generation / "document.json").write_text(json.dumps(payload))
    with pytest.raises(ArtifactError):
        store.load("doc-1")

    payload["segments"] = None
    (generation / "document.json").write_text(json.dumps(payload))
    with pytest.raises(CorruptArtifact):
        store.load("doc-1")

    payload["segments"] = []
    payload["unknown"] = True
    (generation / "document.json").write_text(json.dumps(payload))
    with pytest.raises(CorruptArtifact):
        store.load("doc-1")

    payload.pop("unknown")
    payload["segments"] = [{"unknown_nested": True}]
    (generation / "document.json").write_text(json.dumps(payload))
    with pytest.raises(ArtifactError):
        store.load("doc-1")


def test_delete_expired_requires_aware_cutoff(tmp_path):
    with pytest.raises(ValueError):
        AgentArtifactStore(tmp_path / "artifacts").delete_expired(datetime.now(), set())


def test_save_and_delete_are_serialized_per_document(tmp_path):
    store = AgentArtifactStore(tmp_path / "artifacts")
    store.save(_document(), source_bytes=b"old")
    entered = threading.Event()
    release = threading.Event()
    original_stage = store._stage_file

    def gated_stage(directory_fd, payload):
        entered.set()
        assert release.wait(timeout=5)
        return original_stage(directory_fd, payload)

    store._stage_file = gated_stage
    save_thread = threading.Thread(target=lambda: store.save(_document(), source_bytes=b"new"))
    save_thread.start()
    assert entered.wait(timeout=5)
    delete_done = threading.Event()
    delete_thread = threading.Thread(target=lambda: (store.delete("doc-1"), delete_done.set()))
    delete_thread.start()
    assert not delete_done.wait(timeout=0.1)
    release.set()
    save_thread.join(timeout=5)
    delete_thread.join(timeout=5)
    assert not save_thread.is_alive()
    assert not delete_thread.is_alive()
    assert not store.document_dir("doc-1").exists()


def test_delete_expired_rechecks_active_ids_before_delete(tmp_path):
    store = AgentArtifactStore(tmp_path / "artifacts")
    store.save(_document())
    cutoff = datetime.now(timezone.utc) + timedelta(seconds=1)
    active: set[str] = set()
    entered = threading.Event()
    release = threading.Event()
    original_delete = store._delete_locked

    def gated_delete(doc_id, active_doc_ids=None):
        entered.set()
        assert release.wait(timeout=5)
        return original_delete(doc_id, active_doc_ids)

    store._delete_locked = gated_delete
    result: list[str] = []
    worker = threading.Thread(target=lambda: result.extend(store.delete_expired(cutoff, active)))
    worker.start()
    assert entered.wait(timeout=5)
    active.add("doc-1")
    release.set()
    worker.join(timeout=5)
    assert not worker.is_alive()
    assert result == []
    assert store.document_dir("doc-1").exists()


@pytest.mark.parametrize("style_profile", list(STYLE_GUIDANCE))
@pytest.mark.parametrize("change_density", list(DENSITY_GUIDANCE))
def test_all_canonical_style_prompts_round_trip(tmp_path, style_profile, change_density):
    store = AgentArtifactStore(tmp_path / f"artifacts-{style_profile}-{change_density}")
    prompt = build_style_prompt(style_profile, change_density, None)
    store.save_run_controls("doc-1", "run-1", {"style_prompt": prompt})
    assert store.load_run_controls("doc-1", "run-1") == {"style_prompt": prompt}


@pytest.mark.parametrize("sample", ["！？", "!!!???"])
def test_custom_style_prompt_fallback_round_trips(tmp_path, sample):
    store = AgentArtifactStore(tmp_path / "artifacts")
    prompt = build_style_prompt("custom", "balanced", sample)
    assert "句子特征不足" in prompt
    store.save_run_controls("doc-1", "run-1", {"style_prompt": prompt})
    assert store.load_run_controls("doc-1", "run-1")["style_prompt"] == prompt


def test_unsupported_platform_capability_is_stable(tmp_path, monkeypatch):
    monkeypatch.setattr(AgentArtifactStore, "_check_platform_capabilities", staticmethod(lambda: (_ for _ in ()).throw(ArtifactError("requires POSIX dir_fd support"))))
    with pytest.raises(ArtifactError, match="POSIX dir_fd"):
        AgentArtifactStore(tmp_path / "artifacts")
