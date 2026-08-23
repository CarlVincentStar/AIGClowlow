"""Private, retention-bound persistence for recoverable agent documents."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.models.document import Document


_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
_FORBIDDEN_CONTROL_KEYS = frozenset(
    {"style_sample", "raw", "api_key", "authorization", "headers", "credential", "credentials", "secret"}
)
_MAX_STYLE_PROMPT_LENGTH = 4096


class ArtifactError(Exception):
    """Base class for safe artifact storage failures."""


class UnsafeArtifactPath(ArtifactError):
    """An artifact identifier or filesystem entry violates the path boundary."""


class ArtifactNotFound(ArtifactError, FileNotFoundError):
    """A requested artifact or required artifact file does not exist."""


class CorruptArtifact(ArtifactError):
    """An artifact file cannot be parsed or fails model validation."""


def _aware_utc(value: datetime, *, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.astimezone(timezone.utc)


def _regular_non_symlink(path: Path, *, missing_error: Exception | None = None) -> None:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        if missing_error is not None:
            raise missing_error
        raise
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise UnsafeArtifactPath(f"artifact file is not a regular file: {path.name}")


class AgentArtifactStore:
    def __init__(self, root: Path):
        self.root = Path(root).expanduser().resolve()

    @staticmethod
    def _validate_id(value: str, *, kind: str) -> str:
        if not isinstance(value, str) or _SAFE_ID.fullmatch(value) is None:
            raise UnsafeArtifactPath(f"invalid {kind} artifact id")
        return value

    def _ensure_root(self) -> None:
        if self.root.is_symlink():
            raise UnsafeArtifactPath("artifact root cannot be a symlink")
        try:
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError as exc:
            raise UnsafeArtifactPath("artifact root is not a directory") from exc
        if self.root.is_symlink() or not self.root.is_dir():
            raise UnsafeArtifactPath("artifact root is not a directory")
        os.chmod(self.root, 0o700)

    def document_dir(self, doc_id: str) -> Path:
        self._validate_id(doc_id, kind="document")
        self._ensure_root()
        target = self.root / doc_id
        if target.is_symlink():
            raise UnsafeArtifactPath("artifact directory cannot be a symlink")
        if target.parent.resolve() != self.root:
            raise UnsafeArtifactPath("artifact path escapes configured root")
        if target.exists() and not target.is_dir():
            raise UnsafeArtifactPath("artifact document path is not a directory")
        return target

    @staticmethod
    def _fsync_directory(directory: Path) -> None:
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    @classmethod
    def _atomic_write(cls, path: Path, payload: bytes) -> None:
        if path.is_symlink():
            raise UnsafeArtifactPath(f"artifact file cannot be a symlink: {path.name}")
        fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        temp_path = Path(temp_name)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as stream:
                fd = -1
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_path, path)
            cls._fsync_directory(path.parent)
        except Exception:
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
            try:
                temp_path.unlink()
            except FileNotFoundError:
                pass
            raise

    @staticmethod
    def _json_bytes(value: Any) -> bytes:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")

    def _ensure_document_dir(self, doc_id: str) -> Path:
        directory = self.document_dir(doc_id)
        try:
            directory.mkdir(mode=0o700, exist_ok=True)
        except OSError as exc:
            raise UnsafeArtifactPath("artifact document path is not a directory") from exc
        if directory.is_symlink() or not directory.is_dir():
            raise UnsafeArtifactPath("artifact directory cannot be a symlink")
        os.chmod(directory, 0o700)
        return directory

    @staticmethod
    def _reject_symlink(path: Path, message: str) -> None:
        if path.is_symlink():
            raise UnsafeArtifactPath(message)

    def save(self, document: Document, source_bytes: bytes | None = None) -> None:
        document = Document.model_validate(document)
        self._validate_id(document.doc_id, kind="document")
        if source_bytes is not None and not isinstance(source_bytes, bytes):
            raise TypeError("source_bytes must be bytes or None")
        directory = self._ensure_document_dir(document.doc_id)
        self._reject_symlink(directory / "document.json", "document snapshot cannot be a symlink")
        self._reject_symlink(directory / "metadata.json", "artifact metadata cannot be a symlink")
        document_payload = self._json_bytes(document.model_dump(mode="json"))
        source_path = directory / "source.docx"
        self._reject_symlink(source_path, "source artifact cannot be a symlink")
        runs_path = directory / "runs"
        self._reject_symlink(runs_path, "runs directory cannot be a symlink")
        self._atomic_write(directory / "document.json", document_payload)
        if source_bytes is not None:
            self._atomic_write(source_path, source_bytes)
        metadata = {
            "doc_id": document.doc_id,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self._atomic_write(directory / "metadata.json", self._json_bytes(metadata))

    @staticmethod
    def _read_bytes(path: Path, *, missing_message: str) -> bytes:
        _regular_non_symlink(path, missing_error=ArtifactNotFound(missing_message))
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(path, flags)
        except FileNotFoundError as exc:
            raise ArtifactNotFound(missing_message) from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise UnsafeArtifactPath(f"artifact file is not regular: {path.name}")
            with os.fdopen(fd, "rb") as stream:
                fd = -1
                return stream.read()
        finally:
            if fd >= 0:
                os.close(fd)

    def _read_json(self, path: Path, *, missing_message: str) -> dict[str, Any]:
        try:
            raw = self._read_bytes(path, missing_message=missing_message)
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
            raise CorruptArtifact(f"invalid artifact JSON: {path.name}") from exc
        if not isinstance(value, dict):
            raise CorruptArtifact(f"invalid artifact JSON: {path.name}")
        return value

    def load(self, doc_id: str) -> tuple[Document, bytes | None]:
        directory = self.document_dir(doc_id)
        if not directory.exists():
            raise ArtifactNotFound("document artifact does not exist")
        if directory.is_symlink() or not directory.is_dir():
            raise UnsafeArtifactPath("artifact directory is unsafe")
        payload = self._read_json(directory / "document.json", missing_message="document snapshot is missing")
        try:
            document = Document.model_validate(payload)
        except Exception as exc:
            raise CorruptArtifact("document snapshot failed validation") from exc
        if document.doc_id != doc_id:
            raise CorruptArtifact("document snapshot id does not match path")
        metadata = self._read_json(directory / "metadata.json", missing_message="artifact metadata is missing")
        if set(metadata) != {"doc_id", "updated_at"} or metadata.get("doc_id") != doc_id or not isinstance(metadata.get("updated_at"), str):
            raise CorruptArtifact("artifact metadata is inconsistent")
        try:
            _aware_utc(datetime.fromisoformat(metadata["updated_at"]), name="metadata updated_at")
        except (TypeError, ValueError) as exc:
            raise CorruptArtifact("artifact metadata timestamp is invalid") from exc
        source_path = directory / "source.docx"
        if source_path.is_symlink():
            raise UnsafeArtifactPath("source artifact cannot be a symlink")
        source = None if not source_path.exists() else self._read_bytes(source_path, missing_message="source artifact is missing")
        return document, source

    def delete(self, doc_id: str) -> bool:
        directory = self.document_dir(doc_id)
        if not directory.exists():
            return False
        if directory.is_symlink() or not directory.is_dir():
            raise UnsafeArtifactPath("artifact directory is unsafe")
        shutil.rmtree(directory)
        self._fsync_directory(self.root)
        return True

    def _metadata_updated_at(self, directory: Path, doc_id: str) -> datetime | None:
        try:
            metadata = self._read_json(directory / "metadata.json", missing_message="artifact metadata is missing")
            if set(metadata) != {"doc_id", "updated_at"} or metadata.get("doc_id") != doc_id or not isinstance(metadata.get("updated_at"), str):
                return None
            return _aware_utc(datetime.fromisoformat(metadata["updated_at"]), name="metadata updated_at")
        except (ArtifactError, TypeError, ValueError):
            return None

    def delete_expired(self, cutoff: datetime, active_doc_ids: set[str]) -> list[str]:
        cutoff = _aware_utc(cutoff, name="cutoff")
        for doc_id in active_doc_ids:
            self._validate_id(doc_id, kind="document")
        self._ensure_root()
        candidates: list[str] = []
        for entry in sorted(self.root.iterdir(), key=lambda item: item.name):
            if entry.is_symlink() or not entry.is_dir() or _SAFE_ID.fullmatch(entry.name) is None:
                continue
            if entry.name in active_doc_ids:
                continue
            updated_at = self._metadata_updated_at(entry, entry.name)
            if updated_at is not None and updated_at <= cutoff:
                candidates.append(entry.name)
        deleted: list[str] = []
        for doc_id in candidates:
            if self.delete(doc_id):
                deleted.append(doc_id)
        return deleted

    @staticmethod
    def _validate_controls(controls: dict[str, str]) -> dict[str, str]:
        if not isinstance(controls, dict) or set(controls) != {"style_prompt"}:
            bad_keys = controls.keys() if isinstance(controls, dict) else ()
            if any(isinstance(key, str) and key.lower() in _FORBIDDEN_CONTROL_KEYS for key in bad_keys):
                raise ArtifactError("forbidden run control")
            raise ArtifactError("run controls must contain only style_prompt")
        value = controls["style_prompt"]
        if type(value) is not str or len(value) > _MAX_STYLE_PROMPT_LENGTH:
            raise ArtifactError("style_prompt is invalid")
        return {"style_prompt": value}

    def _runs_dir(self, doc_id: str) -> Path:
        directory = self._ensure_document_dir(doc_id)
        runs = directory / "runs"
        if runs.is_symlink():
            raise UnsafeArtifactPath("runs directory cannot be a symlink")
        if runs.exists() and not runs.is_dir():
            raise UnsafeArtifactPath("runs path is not a directory")
        runs.mkdir(mode=0o700, exist_ok=True)
        os.chmod(runs, 0o700)
        return runs

    def save_run_controls(self, doc_id: str, run_id: str, controls: dict[str, str]) -> None:
        self._validate_id(doc_id, kind="document")
        self._validate_id(run_id, kind="run")
        validated = self._validate_controls(controls)
        runs = self._runs_dir(doc_id)
        path = runs / f"{run_id}.json"
        if path.is_symlink():
            raise UnsafeArtifactPath("run controls file cannot be a symlink")
        self._atomic_write(path, self._json_bytes(validated))

    def load_run_controls(self, doc_id: str, run_id: str) -> dict[str, str]:
        self._validate_id(doc_id, kind="document")
        self._validate_id(run_id, kind="run")
        directory = self.document_dir(doc_id)
        runs = directory / "runs"
        if runs.is_symlink():
            raise UnsafeArtifactPath("runs directory cannot be a symlink")
        if not runs.exists() or not runs.is_dir():
            raise ArtifactNotFound("run controls do not exist")
        path = runs / f"{run_id}.json"
        payload = self._read_json(path, missing_message="run controls do not exist")
        return self._validate_controls(payload)
