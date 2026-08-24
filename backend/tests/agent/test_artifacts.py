import json
import multiprocessing
import os
import socket
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.agent.artifacts import AgentArtifactStore, ArtifactError, CorruptArtifact, UnsafeArtifactPath
from app.agent.domain import AgentRunSnapshot
from app.agent.repository import AgentRepository, LeaseLost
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


def _save_artifact_in_process(
    root: str,
    document_payload: dict,
    source: bytes,
    started,
    committed,
    guard_reached=None,
    release_guard=None,
    pause_guard_call=1,
):
    store = AgentArtifactStore(Path(root))
    document = Document.model_validate(document_payload)
    started.set()
    guard_calls = 0

    def commit_guard() -> None:
        nonlocal guard_calls
        guard_calls += 1
        if guard_calls != pause_guard_call:
            return
        guard_reached.set()
        if not release_guard.wait(timeout=5):
            raise RuntimeError("test commit guard release timed out")

    store.save(
        document,
        source_bytes=source,
        commit_guard=commit_guard if guard_reached is not None else None,
    )
    committed.set()


def _load_artifact_in_process(
    root: str,
    manifest_read,
    release_read,
    loaded,
):
    store = AgentArtifactStore(Path(root))
    original_read_json = store._read_json

    def blocking_read_json(directory_fd, name, *, missing_message):
        payload = original_read_json(
            directory_fd, name, missing_message=missing_message
        )
        if name == "current.json":
            manifest_read.set()
            if not release_read.wait(timeout=5):
                raise RuntimeError("test artifact read release timed out")
        return payload

    store._read_json = blocking_read_json
    document, source = store.load("doc-1")
    if document.segments[0].text != "initial-document":
        raise AssertionError("reader observed the wrong document generation")
    if source != b"initial-source":
        raise AssertionError("reader observed the wrong source generation")
    loaded.set()


def _delete_artifact_in_process(
    root: str,
    removed,
    release_delete,
    completed,
):
    store = AgentArtifactStore(Path(root))
    original_delete = store._delete_from_handle

    def blocking_delete(
        doc_id,
        directory,
        directory_fd,
        root_fd,
        active_doc_ids=None,
    ):
        result = original_delete(
            doc_id,
            directory,
            directory_fd,
            root_fd,
            active_doc_ids,
        )
        removed.set()
        if not release_delete.wait(timeout=5):
            raise RuntimeError("test artifact delete release timed out")
        return result

    store._delete_from_handle = blocking_delete
    if not store.delete("doc-1"):
        raise AssertionError("test artifact was not deleted")
    completed.set()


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


def test_cross_process_writer_cannot_overtake_guarded_generation_promotion(
    tmp_path,
):
    root = tmp_path / "artifacts"
    store = AgentArtifactStore(root)
    store.save(_document(), source_bytes=b"initial-source")
    old_document = _document()
    old_document.segments[0].text = "old-owner-document"
    new_document = _document()
    new_document.segments[0].text = "new-owner-document"
    process_context = multiprocessing.get_context("spawn")
    old_started = process_context.Event()
    old_guard_reached = process_context.Event()
    release_old_guard = process_context.Event()
    old_committed = process_context.Event()
    new_started = process_context.Event()
    new_committed = process_context.Event()
    old_process = process_context.Process(
        target=_save_artifact_in_process,
        args=(
            str(root),
            old_document.model_dump(mode="json"),
            b"old-owner-source",
            old_started,
            old_committed,
            old_guard_reached,
            release_old_guard,
            5,
        ),
    )
    new_process = process_context.Process(
        target=_save_artifact_in_process,
        args=(
            str(root),
            new_document.model_dump(mode="json"),
            b"new-owner-source",
            new_started,
            new_committed,
        ),
    )

    old_process.start()
    assert old_started.wait(timeout=3)
    assert old_guard_reached.wait(timeout=3)
    new_process.start()
    assert new_started.wait(timeout=3)
    assert not new_committed.wait(timeout=0.2)
    release_old_guard.set()
    old_process.join(timeout=5)
    new_process.join(timeout=5)

    assert old_process.exitcode == 0
    assert new_process.exitcode == 0
    assert old_committed.is_set()
    assert new_committed.is_set()
    restored, source = store.load("doc-1")
    assert restored == new_document
    assert source == b"new-owner-source"


def test_cross_process_load_keeps_selected_generation_until_read_completes(
    tmp_path,
):
    root = tmp_path / "artifacts"
    store = AgentArtifactStore(root)
    initial = _document()
    initial.segments[0].text = "initial-document"
    store.save(initial, source_bytes=b"initial-source")
    updated = _document()
    updated.segments[0].text = "updated-document"
    process_context = multiprocessing.get_context("spawn")
    manifest_read = process_context.Event()
    release_read = process_context.Event()
    loaded = process_context.Event()
    writer_started = process_context.Event()
    writer_committed = process_context.Event()
    reader = process_context.Process(
        target=_load_artifact_in_process,
        args=(str(root), manifest_read, release_read, loaded),
    )
    writer = process_context.Process(
        target=_save_artifact_in_process,
        args=(
            str(root),
            updated.model_dump(mode="json"),
            b"updated-source",
            writer_started,
            writer_committed,
        ),
    )

    reader.start()
    assert manifest_read.wait(timeout=3)
    writer.start()
    assert writer_started.wait(timeout=3)
    assert not writer_committed.wait(timeout=0.2)
    release_read.set()
    reader.join(timeout=5)
    writer.join(timeout=5)

    assert reader.exitcode == 0
    assert writer.exitcode == 0
    assert loaded.is_set()
    assert writer_committed.is_set()
    restored, source = store.load("doc-1")
    assert restored == updated
    assert source == b"updated-source"


def test_cross_process_writer_waits_for_deleted_directory_lifecycle_to_finish(
    tmp_path,
):
    root = tmp_path / "artifacts"
    store = AgentArtifactStore(root)
    store.save(_document(), source_bytes=b"initial-source")
    replacement = _document()
    replacement.segments[0].text = "replacement-document"
    process_context = multiprocessing.get_context("spawn")
    removed = process_context.Event()
    release_delete = process_context.Event()
    delete_completed = process_context.Event()
    writer_started = process_context.Event()
    writer_committed = process_context.Event()
    deleter = process_context.Process(
        target=_delete_artifact_in_process,
        args=(str(root), removed, release_delete, delete_completed),
    )
    writer = process_context.Process(
        target=_save_artifact_in_process,
        args=(
            str(root),
            replacement.model_dump(mode="json"),
            b"replacement-source",
            writer_started,
            writer_committed,
        ),
    )

    deleter.start()
    assert removed.wait(timeout=3)
    writer.start()
    assert writer_started.wait(timeout=3)
    assert not writer_committed.wait(timeout=0.2)
    release_delete.set()
    deleter.join(timeout=5)
    writer.join(timeout=5)

    assert deleter.exitcode == 0
    assert writer.exitcode == 0
    assert delete_completed.is_set()
    assert writer_committed.is_set()
    restored, source = store.load("doc-1")
    assert restored == replacement
    assert source == b"replacement-source"


def test_taken_over_lease_prevents_old_manifest_callback_and_preserves_new_artifact(
    tmp_path,
):
    now_box = [datetime(2026, 8, 24, 12, tzinfo=timezone.utc)]
    repo = AgentRepository(tmp_path / "agent.sqlite3", clock=lambda: now_box[0])
    repo.initialize()
    repo.create_run(
        AgentRunSnapshot(
            run_id="run-1",
            doc_id="doc-1",
            goal="persist an exact artifact",
            constraints={
                "language": "zh",
                "strength": "standard",
                "authorized_editable_ids": [0],
            },
            budget={"max_provider_calls": 1},
            planner="deterministic",
            created_at=now_box[0],
            updated_at=now_box[0],
        )
    )
    assert repo.acquire_lease("run-1", "old-owner", now_box[0], 30)
    root = tmp_path / "artifacts"
    store = AgentArtifactStore(root)
    store.save(_document(), source_bytes=b"initial-source")
    old_document = _document()
    old_document.segments[0].text = "old-owner-document"
    new_document = _document()
    new_document.segments[0].text = "new-owner-document"
    old_guard_reached = threading.Event()
    release_old_guard = threading.Event()
    new_started = threading.Event()
    old_errors: list[BaseException] = []
    new_errors: list[BaseException] = []
    old_manifest_callbacks = 0
    guard_calls = 0

    def old_guard() -> None:
        nonlocal guard_calls
        guard_calls += 1
        if guard_calls == 4:
            old_guard_reached.set()
            assert release_old_guard.wait(timeout=5)

    def old_fence(operation) -> None:
        def counted_promotion() -> None:
            nonlocal old_manifest_callbacks
            old_manifest_callbacks += 1
            operation()

        repo.commit_with_live_lease(
            "run-1", "old-owner", now_box[0], 30, counted_promotion
        )

    def save_old() -> None:
        try:
            AgentArtifactStore(root).save(
                old_document,
                source_bytes=b"old-owner-source",
                commit_guard=old_guard,
                commit_fence=old_fence,
            )
        except BaseException as exc:
            old_errors.append(exc)

    old_worker = threading.Thread(target=save_old)
    old_worker.start()
    assert old_guard_reached.wait(timeout=5)
    now_box[0] += timedelta(seconds=31)
    assert repo.acquire_lease("run-1", "new-owner", now_box[0], 30)

    def save_new() -> None:
        new_started.set()
        try:
            AgentArtifactStore(root).save(
                new_document,
                source_bytes=b"new-owner-source",
                commit_fence=lambda operation: repo.commit_with_live_lease(
                    "run-1", "new-owner", now_box[0], 30, operation
                ),
            )
        except BaseException as exc:
            new_errors.append(exc)

    new_worker = threading.Thread(target=save_new)
    new_worker.start()
    assert new_started.wait(timeout=5)
    release_old_guard.set()
    old_worker.join(timeout=5)
    new_worker.join(timeout=5)

    assert not old_worker.is_alive()
    assert not new_worker.is_alive()
    assert len(old_errors) == 1
    assert isinstance(old_errors[0], LeaseLost)
    assert old_manifest_callbacks == 0
    assert new_errors == []
    restored, source = store.load("doc-1")
    assert restored == new_document
    assert source == b"new-owner-source"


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
    original_delete = store._delete_from_handle

    def gated_delete(
        doc_id,
        directory,
        directory_fd,
        root_fd,
        active_doc_ids=None,
    ):
        entered.set()
        assert release.wait(timeout=5)
        return original_delete(
            doc_id,
            directory,
            directory_fd,
            root_fd,
            active_doc_ids,
        )

    store._delete_from_handle = gated_delete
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
