"""Private, retention-bound persistence for recoverable agent documents."""

from __future__ import annotations

import errno

try:
    import fcntl
except ImportError:  # pragma: no cover - rejected by the platform capability check
    fcntl = None  # type: ignore[assignment]
import inspect
import json
import math
import os
import re
import stat
import threading
import uuid
import warnings
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

from app.models.document import Document
from app.services.style_controls import DENSITY_GUIDANCE, STYLE_GUIDANCE

_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
_FORBIDDEN_CONTROL_KEYS = frozenset({"style_sample", "raw", "api_key", "authorization", "headers", "credential", "credentials", "secret"})
_MAX_STYLE_PROMPT_LENGTH = 4096
_STYLE_BOUNDARY = "硬性边界：不新增事实、案例、数据、作者、引用、实验结果或结论。"
_STYLE_FINGERPRINT = re.compile(r"^自定义风格样例特征：平均句长约 ([0-9]+(?:\.[0-9]+)?) 字；短句 ([0-9]+) 个；长句 ([0-9]+) 个；要求只学习节奏和正式程度，不复制样例内容。$")
_STYLE_FALLBACK = "自定义风格样例特征：句子特征不足，按默认学术风格处理。"
_UNSUPPORTED_FSYNC_ERRNOS = frozenset(item for item in (errno.EINVAL, getattr(errno, "ENOTSUP", None), getattr(errno, "EOPNOTSUPP", None)) if item is not None)
_DOC_FIELDS = {"doc_id", "filename", "uploaded_at", "language", "segments", "placeholders", "meta"}
_SEGMENT_FIELDS = {"seg_id", "type", "level", "text", "protected", "source_ref", "rewritten", "status", "error", "failure_code", "quality_report", "accepted"}
_LEGACY_SEGMENT_FIELDS = _SEGMENT_FIELDS - {"failure_code"}
_PLACEHOLDER_FIELDS = {"after_seg_id", "kind", "ref", "rows", "cols", "cell_seg_ids", "content_type", "data_base64"}
_QUALITY_FIELDS = {"action", "evidence_level", "meaning_check_status", "overall_score", "changed_ratio", "attempts", "issues", "retry_hint", "risk_before", "risk_after", "risk_delta", "selected_candidate", "candidate_count", "candidate_scores", "integrity_status", "integrity_issues", "integrity_anchors_before", "integrity_anchors_after"}
_GENERATION_NAME = re.compile(r"^generation-[0-9a-f]{32}$")
_CommitGuard = Callable[[], None]
_CommitFence = Callable[[Callable[[], None]], None]


class ArtifactError(Exception):
    """Base class for safe artifact storage failures."""


class UnsafeArtifactPath(ArtifactError):
    """An artifact identifier or filesystem entry violates the path boundary."""


class ArtifactNotFound(ArtifactError, FileNotFoundError):
    """A requested artifact or required artifact file does not exist."""


class CorruptArtifact(ArtifactError):
    """An artifact file cannot be parsed or fails model validation."""


class _DocumentLocks:
    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, tuple[threading.RLock, int]] = {}

    @contextmanager
    def acquire(self, doc_id: str) -> Iterator[None]:
        with self._guard:
            lock, users = self._locks.get(doc_id, (threading.RLock(), 0))
            self._locks[doc_id] = (lock, users + 1)
        lock.acquire()
        try:
            yield
        finally:
            lock.release()
            with self._guard:
                current = self._locks.get(doc_id)
                if current is not None and current[0] is lock:
                    if current[1] <= 1:
                        self._locks.pop(doc_id, None)
                    else:
                        self._locks[doc_id] = (lock, current[1] - 1)


_DOCUMENT_LOCKS = _DocumentLocks()


def _aware_utc(value: datetime, *, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.astimezone(timezone.utc)


def _same_inode(left: os.stat_result, right: os.stat_result) -> bool:
    return left.st_dev == right.st_dev and left.st_ino == right.st_ino


def _strict_document_payload(payload: Any) -> None:
    if not isinstance(payload, dict) or set(payload) != _DOC_FIELDS:
        raise CorruptArtifact("document snapshot contains unknown fields")
    if not isinstance(payload["segments"], list) or not isinstance(payload["placeholders"], list):
        raise CorruptArtifact("document collections have invalid shape")
    for segment in payload["segments"]:
        segment_fields = frozenset(segment) if isinstance(segment, dict) else frozenset()
        if not isinstance(segment, dict) or segment_fields not in {
            frozenset(_SEGMENT_FIELDS),
            frozenset(_LEGACY_SEGMENT_FIELDS),
        }:
            raise CorruptArtifact("segment contains unknown fields")
        if not isinstance(segment["quality_report"], (dict, type(None))):
            raise CorruptArtifact("quality report has invalid shape")
        quality = segment.get("quality_report")
        if quality is not None and set(quality) != _QUALITY_FIELDS:
            raise CorruptArtifact("quality report contains unknown fields")
        if quality is not None:
            for key in ("issues", "integrity_issues", "candidate_scores"):
                if not isinstance(quality[key], list):
                    raise CorruptArtifact("quality report list has invalid shape")
            for key in ("integrity_anchors_before", "integrity_anchors_after"):
                if not isinstance(quality[key], dict):
                    raise CorruptArtifact("quality report map has invalid shape")
    for placeholder in payload["placeholders"]:
        if not isinstance(placeholder, dict) or set(placeholder) != _PLACEHOLDER_FIELDS:
            raise CorruptArtifact("placeholder contains unknown fields")


def _artifact_document_payload(document: Document, *, mode: str) -> dict[str, Any]:
    """Serialize private agent metadata omitted from every public model dump."""

    payload = document.model_dump(mode=mode)
    serialized_segments = payload.get("segments")
    if not isinstance(serialized_segments, list) or len(serialized_segments) != len(
        document.segments
    ):
        raise ArtifactError("document snapshot is invalid")
    for serialized, segment in zip(serialized_segments, document.segments, strict=True):
        if not isinstance(serialized, dict):
            raise ArtifactError("document snapshot is invalid")
        serialized["failure_code"] = segment.failure_code
    return payload


class AgentArtifactStore:
    @staticmethod
    def _check_platform_capabilities() -> None:
        required = (os.open, os.stat, os.mkdir, os.rename, os.unlink)
        try:
            supported_dir_fd = os.supports_dir_fd
            replace_params = inspect.signature(os.replace).parameters
            supported = all(item in supported_dir_fd for item in required)
        except (AttributeError, TypeError, ValueError):
            supported = False
            replace_params = {}
        if (os.name != "posix" or fcntl is None or not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NOFOLLOW") or not supported or "src_dir_fd" not in replace_params):
            raise ArtifactError("agent artifacts require POSIX dir_fd/O_NOFOLLOW/O_DIRECTORY support")

    def __init__(self, root: Path):
        self._check_platform_capabilities()
        configured = Path(root).expanduser().absolute()
        try:
            info = os.lstat(configured)
        except FileNotFoundError:
            pass
        else:
            if stat.S_ISLNK(info.st_mode):
                raise UnsafeArtifactPath("artifact root cannot be a symlink")
        self._configured_root = configured
        self.root = configured.resolve()

    @staticmethod
    def _validate_id(value: str, *, kind: str) -> str:
        if not isinstance(value, str) or _SAFE_ID.fullmatch(value) is None:
            raise UnsafeArtifactPath(f"invalid {kind} artifact id")
        return value

    @staticmethod
    def _open_directory(path: str | os.PathLike[str], *, dir_fd: int | None = None) -> int:
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(path, flags, dir_fd=dir_fd)
        except OSError as exc:
            raise UnsafeArtifactPath("artifact directory is unsafe") from exc
        try:
            actual = os.fstat(fd)
            expected = os.stat(path, dir_fd=dir_fd, follow_symlinks=False)
            if not stat.S_ISDIR(actual.st_mode) or not _same_inode(actual, expected):
                raise UnsafeArtifactPath("artifact directory changed during access")
            return fd
        except BaseException:
            os.close(fd)
            raise

    @staticmethod
    def _fsync_fd(fd: int) -> None:
        try:
            os.fsync(fd)
        except OSError as exc:
            if exc.errno in _UNSUPPORTED_FSYNC_ERRNOS:
                return
            raise

    @classmethod
    def _fsync_directory(cls, directory: Path) -> None:
        fd = cls._open_directory(directory)
        try:
            cls._fsync_fd(fd)
        finally:
            os.close(fd)

    def _ensure_root(self) -> None:
        try:
            info = os.lstat(self._configured_root)
        except FileNotFoundError:
            parent = self._configured_root.parent
            parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            parent_fd = self._open_directory(parent.resolve())
            try:
                try:
                    os.mkdir(self._configured_root.name, mode=0o700, dir_fd=parent_fd)
                except FileExistsError:
                    pass
                self._fsync_fd(parent_fd)
            finally:
                os.close(parent_fd)
            info = os.lstat(self._configured_root)
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            raise UnsafeArtifactPath("artifact root is not a directory")
        self.root = self._configured_root.resolve()

    @contextmanager
    def _root_handle(self) -> Iterator[int]:
        self._ensure_root()
        fd = self._open_directory(self._configured_root)
        try:
            os.fchmod(fd, 0o700)
            yield fd
        finally:
            os.close(fd)

    @staticmethod
    def _open_child_directory(parent_fd: int, name: str, *, create: bool) -> int | None:
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        created = False
        if create:
            try:
                os.mkdir(name, mode=0o700, dir_fd=parent_fd)
                created = True
            except FileExistsError:
                pass
        try:
            fd = os.open(name, flags, dir_fd=parent_fd)
        except FileNotFoundError:
            if create:
                raise UnsafeArtifactPath("artifact directory disappeared")
            return None
        except (OSError, ValueError) as exc:
            raise UnsafeArtifactPath("artifact directory is unsafe") from exc
        try:
            actual = os.fstat(fd)
            expected = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            if not stat.S_ISDIR(actual.st_mode) or not _same_inode(actual, expected):
                raise UnsafeArtifactPath("artifact directory changed during access")
            os.fchmod(fd, 0o700)
            if created:
                AgentArtifactStore._fsync_fd(parent_fd)
            return fd
        except BaseException:
            os.close(fd)
            raise

    @staticmethod
    def _verify_directory(directory: Path, directory_fd: int) -> None:
        try:
            current = os.lstat(directory)
        except FileNotFoundError as exc:
            raise UnsafeArtifactPath("artifact directory disappeared") from exc
        if stat.S_ISLNK(current.st_mode) or not _same_inode(current, os.fstat(directory_fd)):
            raise UnsafeArtifactPath("artifact directory changed during access")

    @contextmanager
    def _document_handle(
        self,
        doc_id: str,
        *,
        create: bool,
        lifecycle_exclusive: bool,
    ) -> Iterator[tuple[Path, int | None, int]]:
        self._validate_id(doc_id, kind="document")
        with self._root_handle() as root_fd:
            assert fcntl is not None
            try:
                fcntl.flock(
                    root_fd,
                    fcntl.LOCK_EX if lifecycle_exclusive else fcntl.LOCK_SH,
                )
                self._verify_directory(self.root, root_fd)
            except OSError as exc:
                raise UnsafeArtifactPath("artifact root lock failed") from exc
            child_fd = self._open_child_directory(root_fd, doc_id, create=create)
            try:
                yield self.root / doc_id, child_fd, root_fd
            finally:
                if child_fd is not None:
                    os.close(child_fd)

    @contextmanager
    def _flocked_document_handle(
        self,
        doc_id: str,
        *,
        create: bool,
        exclusive: bool,
        lifecycle_exclusive: bool = False,
    ) -> Iterator[tuple[Path, int | None, int]]:
        with self._document_handle(
            doc_id,
            create=create,
            lifecycle_exclusive=lifecycle_exclusive,
        ) as handle:
            directory, directory_fd, _ = handle
            if directory_fd is not None:
                assert fcntl is not None
                try:
                    fcntl.flock(
                        directory_fd,
                        fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH,
                    )
                    # The directory may have been deleted or replaced while this
                    # process waited for the cross-process lock.
                    self._verify_directory(directory, directory_fd)
                except OSError as exc:
                    raise UnsafeArtifactPath("artifact directory lock failed") from exc
            # Closing directory_fd in _document_handle releases the flock after
            # the protected operation has completely left the critical section.
            yield handle

    @contextmanager
    def _locked_document_handle(
        self,
        doc_id: str,
        *,
        create: bool,
        exclusive: bool = True,
    ) -> Iterator[tuple[Path, int | None, int]]:
        with _DOCUMENT_LOCKS.acquire(doc_id):
            with self._flocked_document_handle(
                doc_id,
                create=create,
                exclusive=exclusive,
            ) as handle:
                yield handle

    def document_dir(self, doc_id: str) -> Path:
        with self._locked_document_handle(
            doc_id, create=False, exclusive=False
        ) as (path, _, _):
            return path

    @staticmethod
    def _entry_stat(fd: int, name: str) -> os.stat_result | None:
        try:
            return os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            return None

    @classmethod
    def _reject_symlink(cls, fd: int, name: str, message: str) -> os.stat_result | None:
        info = cls._entry_stat(fd, name)
        if info is not None and stat.S_ISLNK(info.st_mode):
            raise UnsafeArtifactPath(message)
        return info

    @staticmethod
    def _unlink_at(fd: int, name: str) -> None:
        try:
            os.unlink(name, dir_fd=fd)
        except FileNotFoundError:
            pass

    @classmethod
    def _remove_tree_at(cls, parent_fd: int, name: str) -> None:
        """Remove one verified child tree without following pathname aliases."""
        try:
            initial = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        except FileNotFoundError:
            return
        if stat.S_ISDIR(initial.st_mode) and not stat.S_ISLNK(initial.st_mode):
            child_fd = cls._open_child_directory(parent_fd, name, create=False)
            if child_fd is None:
                return
            try:
                for child in os.listdir(child_fd):
                    cls._remove_tree_at(child_fd, child)
                current = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
                if not _same_inode(initial, current) or not _same_inode(os.fstat(child_fd), current):
                    raise UnsafeArtifactPath("artifact directory changed during removal")
                os.rmdir(name, dir_fd=parent_fd)
            finally:
                os.close(child_fd)
            return
        file_fd = -1
        if stat.S_ISREG(initial.st_mode):
            try:
                file_fd = os.open(
                    name,
                    os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0),
                    dir_fd=parent_fd,
                )
            except OSError:
                pass
        try:
            current = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            if not _same_inode(initial, current):
                raise UnsafeArtifactPath("artifact entry changed during removal")
            if file_fd >= 0 and not _same_inode(os.fstat(file_fd), current):
                raise UnsafeArtifactPath("artifact entry changed during removal")
            os.unlink(name, dir_fd=parent_fd)
        finally:
            if file_fd >= 0:
                os.close(file_fd)

    @classmethod
    def _stage_file(cls, directory_fd: int, payload: bytes) -> str:
        temp_name = ""
        fd = -1
        for _ in range(8):
            temp_name = f".artifact-{uuid.uuid4().hex}.tmp"
            try:
                fd = os.open(temp_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600, dir_fd=directory_fd)
                break
            except FileExistsError:
                continue
        if fd < 0:
            raise ArtifactError("could not allocate artifact temporary file")
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as stream:
                fd = -1
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            return temp_name
        except BaseException:
            if fd >= 0:
                os.close(fd)
            try:
                os.unlink(temp_name, dir_fd=directory_fd)
            except FileNotFoundError:
                pass
            raise

    @classmethod
    def _replace_generation(
        cls,
        directory: Path,
        directory_fd: int,
        staged: dict[str, str],
        remove: set[str] | None = None,
        *,
        commit_guard: _CommitGuard | None = None,
        commit_fence: _CommitFence | None = None,
    ) -> None:
        backups: dict[str, str | None] = {}
        replaced: list[str] = []
        remove = remove or set()
        def publish_bundle() -> None:
            try:
                cls._verify_directory(directory, directory_fd)
                for name in tuple(staged) + tuple(remove):
                    info = cls._reject_symlink(directory_fd, name, f"artifact file cannot be a symlink: {name}")
                    backup = None
                    if info is not None:
                        if not stat.S_ISREG(info.st_mode):
                            raise UnsafeArtifactPath(f"artifact file is not regular: {name}")
                        backup = f".artifact-backup-{uuid.uuid4().hex}.tmp"
                        os.rename(name, backup, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
                    backups[name] = backup
                for name, temp_name in staged.items():
                    os.replace(temp_name, name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
                    replaced.append(name)
                for name in remove:
                    cls._unlink_at(directory_fd, name)
                cls._fsync_fd(directory_fd)
            except BaseException:
                for name in reversed(replaced):
                    cls._unlink_at(directory_fd, name)
                for name, backup in backups.items():
                    if backup is not None:
                        try:
                            os.rename(backup, name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
                        except FileNotFoundError:
                            pass
                cls._fsync_fd(directory_fd)
                raise

        try:
            cls._commit_mutation(
                publish_bundle,
                commit_guard=commit_guard,
                commit_fence=commit_fence,
            )
        finally:
            for temp_name in staged.values():
                cls._unlink_at(directory_fd, temp_name)
            for backup in backups.values():
                if backup is not None:
                    cls._unlink_at(directory_fd, backup)
            cls._fsync_fd(directory_fd)

    @classmethod
    def _publish_single(cls, directory: Path, directory_fd: int, name: str, temp_name: str) -> None:
        """Publish one private file without a backup-rename window."""
        try:
            cls._verify_directory(directory, directory_fd)
            info = cls._reject_symlink(directory_fd, name, f"artifact file cannot be a symlink: {name}")
            if info is not None and not stat.S_ISREG(info.st_mode):
                raise UnsafeArtifactPath(f"artifact file is not regular: {name}")
            os.replace(temp_name, name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
            cls._fsync_fd(directory_fd)
        finally:
            cls._unlink_at(directory_fd, temp_name)
            cls._fsync_fd(directory_fd)

    @staticmethod
    def _json_bytes(value: Any) -> bytes:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")

    @contextmanager
    def _current_generation(self, document_fd: int, doc_id: str) -> Iterator[tuple[str, int]]:
        manifest = self._read_json(document_fd, "current.json", missing_message="artifact generation manifest is missing")
        if set(manifest) != {"doc_id", "generation"} or manifest.get("doc_id") != doc_id or not isinstance(manifest.get("generation"), str) or _GENERATION_NAME.fullmatch(manifest["generation"]) is None:
            raise CorruptArtifact("artifact generation manifest is invalid")
        generations_fd = self._open_child_directory(document_fd, "generations", create=False)
        if generations_fd is None:
            raise CorruptArtifact("artifact generations directory is missing")
        try:
            generation_fd = self._open_child_directory(generations_fd, manifest["generation"], create=False)
            if generation_fd is None:
                raise CorruptArtifact("selected artifact generation is missing")
            try:
                yield manifest["generation"], generation_fd
            finally:
                os.close(generation_fd)
        finally:
            os.close(generations_fd)

    @staticmethod
    def _cleanup_staged(directory_fd: int, staged: dict[str, str]) -> None:
        for temp_name in tuple(staged.values()):
            try:
                os.unlink(temp_name, dir_fd=directory_fd)
            except FileNotFoundError:
                pass

    @staticmethod
    def _commit_mutation(
        operation: Callable[[], None],
        *,
        commit_guard: _CommitGuard | None,
        commit_fence: _CommitFence | None,
    ) -> None:
        if commit_fence is not None:
            commit_fence(operation)
            return
        if commit_guard is not None:
            commit_guard()
        operation()

    @staticmethod
    def _cleanup_generation_tree(document_fd: int, current: str | None) -> None:
        generations_fd = AgentArtifactStore._open_child_directory(document_fd, "generations", create=False)
        if generations_fd is None:
            return
        try:
            for name in os.listdir(generations_fd):
                if name == current or not (_GENERATION_NAME.fullmatch(name) or name.startswith(".generation-")):
                    continue
                AgentArtifactStore._remove_tree_at(generations_fd, name)
        finally:
            os.close(generations_fd)

    def _write_compatibility_mirrors(
        self,
        document_fd: int,
        document: Document,
        source: bytes | None,
        *,
        commit_guard: _CommitGuard | None = None,
        commit_fence: _CommitFence | None = None,
    ) -> None:
        staged: dict[str, str] = {}
        try:
            with self._current_generation(document_fd, document.doc_id) as (_, generation_fd):
                staged["document.json"] = self._stage_file(document_fd, self._read_bytes(generation_fd, "document.json", missing_message="canonical document is missing"))
                staged["metadata.json"] = self._stage_file(document_fd, self._read_bytes(generation_fd, "metadata.json", missing_message="canonical metadata is missing"))
            if source is not None:
                staged["source.docx"] = self._stage_file(document_fd, source)
            self._replace_generation(
                self.root / document.doc_id,
                document_fd,
                staged,
                remove=set() if source is not None else {"source.docx"},
                commit_guard=commit_guard,
                commit_fence=commit_fence,
            )
        except BaseException:
            self._cleanup_staged(document_fd, staged)
            raise

    def _restore_manifest(
        self,
        document_fd: int,
        previous_manifest: bytes | None,
        *,
        expected_generation: str,
        commit_guard: _CommitGuard | None = None,
        commit_fence: _CommitFence | None = None,
    ) -> None:
        staged: dict[str, str] = {}
        if previous_manifest is not None:
            staged["current.json"] = self._stage_file(
                document_fd, previous_manifest
            )

        def restore_manifest() -> None:
            selected = self._read_json(
                document_fd,
                "current.json",
                missing_message="current manifest is missing",
            )
            if selected.get("generation") != expected_generation:
                raise ArtifactError("artifact generation changed before rollback")
            if previous_manifest is None:
                self._unlink_at(document_fd, "current.json")
            else:
                os.replace(
                    staged["current.json"],
                    "current.json",
                    src_dir_fd=document_fd,
                    dst_dir_fd=document_fd,
                )
            self._fsync_fd(document_fd)

        try:
            self._commit_mutation(
                restore_manifest,
                commit_guard=commit_guard,
                commit_fence=commit_fence,
            )
        finally:
            self._cleanup_staged(document_fd, staged)
        if previous_manifest is None:
            try:
                self._read_bytes(document_fd, "current.json", missing_message="current manifest remains present")
            except ArtifactNotFound:
                return
            raise ArtifactError("manifest removal could not be verified")
        actual = self._read_bytes(document_fd, "current.json", missing_message="restored manifest is missing")
        if actual != previous_manifest:
            raise ArtifactError("manifest restoration could not be verified")
        manifest = self._read_json(document_fd, "current.json", missing_message="restored manifest is missing")
        if set(manifest) != {"doc_id", "generation"} or not isinstance(manifest.get("doc_id"), str) or _SAFE_ID.fullmatch(manifest["doc_id"]) is None or not isinstance(manifest.get("generation"), str) or _GENERATION_NAME.fullmatch(manifest["generation"]) is None:
            raise ArtifactError("restored manifest is invalid")
        generations_fd = self._open_child_directory(document_fd, "generations", create=False)
        if generations_fd is None:
            raise ArtifactError("restored manifest generation directory is missing")
        try:
            generation_fd = self._open_child_directory(generations_fd, manifest["generation"], create=False)
            if generation_fd is None:
                raise ArtifactError("restored manifest generation is missing")
            os.close(generation_fd)
        finally:
            os.close(generations_fd)

    def _save_generation(
        self,
        document_fd: int,
        directory: Path,
        document: Document,
        source: bytes | None,
        *,
        commit_guard: _CommitGuard | None = None,
        commit_fence: _CommitFence | None = None,
    ) -> None:
        generations_fd = self._open_child_directory(document_fd, "generations", create=True)
        assert generations_fd is not None
        temp_name = f".generation-{uuid.uuid4().hex}.tmp"
        generation_name = f"generation-{uuid.uuid4().hex}"
        temp_fd: int | None = None
        staged: dict[str, str] = {}
        published = False
        manifest_published = False
        manifest_staged: dict[str, str] = {}
        previous_manifest: bytes | None = None
        try:
            try:
                previous_manifest = self._read_bytes(document_fd, "current.json", missing_message="current manifest is missing")
            except ArtifactNotFound:
                previous_manifest = None
            os.mkdir(temp_name, mode=0o700, dir_fd=generations_fd)
            temp_fd = self._open_child_directory(generations_fd, temp_name, create=False)
            assert temp_fd is not None
            staged["document.json"] = self._stage_file(
                temp_fd,
                self._json_bytes(_artifact_document_payload(document, mode="json")),
            )
            if source is not None:
                staged["source.docx"] = self._stage_file(temp_fd, source)
            metadata = {"doc_id": document.doc_id, "updated_at": datetime.now(timezone.utc).isoformat()}
            staged["metadata.json"] = self._stage_file(temp_fd, self._json_bytes(metadata))
            self._fsync_fd(temp_fd)
            for name, temp_file in staged.items():
                if commit_guard is not None:
                    commit_guard()
                os.replace(temp_file, name, src_dir_fd=temp_fd, dst_dir_fd=temp_fd)
            self._fsync_fd(temp_fd)
            os.close(temp_fd)
            temp_fd = None
            if commit_guard is not None:
                commit_guard()
            os.rename(temp_name, generation_name, src_dir_fd=generations_fd, dst_dir_fd=generations_fd)
            published = True
            self._fsync_fd(generations_fd)
            manifest_staged["current.json"] = self._stage_file(document_fd, self._json_bytes({"doc_id": document.doc_id, "generation": generation_name}))

            def publish_manifest() -> None:
                os.replace(
                    manifest_staged["current.json"],
                    "current.json",
                    src_dir_fd=document_fd,
                    dst_dir_fd=document_fd,
                )
                self._fsync_fd(document_fd)

            self._commit_mutation(
                publish_manifest,
                commit_guard=commit_guard,
                commit_fence=commit_fence,
            )
            manifest_published = True
        except BaseException:
            self._cleanup_staged(temp_fd if temp_fd is not None else document_fd, staged if temp_fd is not None else {})
            self._cleanup_staged(document_fd, manifest_staged)
            if temp_fd is not None:
                os.close(temp_fd)
            if published and not manifest_published:
                try:
                    observed = self._read_json(document_fd, "current.json", missing_message="artifact generation manifest is missing")
                    manifest_published = observed.get("generation") == generation_name
                except BaseException:
                    pass
            if published and not manifest_published:
                try:
                    generations_parent = self._open_child_directory(document_fd, "generations", create=False)
                    if generations_parent is not None:
                        try:
                            self._remove_tree_at(generations_parent, generation_name)
                        finally:
                            os.close(generations_parent)
                except BaseException:
                    pass
            elif not published:
                try:
                    generations_parent = self._open_child_directory(document_fd, "generations", create=False)
                    if generations_parent is not None:
                        try:
                            self._remove_tree_at(generations_parent, temp_name)
                        finally:
                            os.close(generations_parent)
                except BaseException:
                    pass
            os.close(generations_fd)
            raise
        try:
            self._write_compatibility_mirrors(
                document_fd,
                document,
                source,
                commit_guard=commit_guard,
                commit_fence=commit_fence,
            )
        except BaseException:
            try:
                self._restore_manifest(
                    document_fd,
                    previous_manifest,
                    expected_generation=generation_name,
                    commit_guard=commit_guard,
                    commit_fence=commit_fence,
                )
            except BaseException as restore_error:
                try:
                    current = self._read_json(document_fd, "current.json", missing_message="current manifest is missing")
                    if current.get("generation") != generation_name:
                        raise ArtifactError("manifest recovery selected an unexpected generation")
                    generations_parent = self._open_child_directory(document_fd, "generations", create=False)
                    if generations_parent is None:
                        raise ArtifactError("manifest recovery generation directory is missing")
                    try:
                        selected = self._open_child_directory(generations_parent, generation_name, create=False)
                        if selected is None:
                            raise ArtifactError("manifest recovery generation is missing")
                        os.close(selected)
                    finally:
                        os.close(generations_parent)
                except BaseException as verify_error:
                    raise ArtifactError("manifest recovery could not be verified") from restore_error
                raise
            else:
                try:
                    generations_parent = self._open_child_directory(document_fd, "generations", create=False)
                    if generations_parent is not None:
                        try:
                            self._remove_tree_at(generations_parent, generation_name)
                        finally:
                            os.close(generations_parent)
                except BaseException:
                    pass
                self._fsync_fd(document_fd)
            raise
        finally:
            os.close(generations_fd)
        try:
            def cleanup_obsolete_generations() -> None:
                current = self._read_json(
                    document_fd,
                    "current.json",
                    missing_message="current manifest is missing",
                )
                selected_generation = current.get("generation")
                if (
                    not isinstance(selected_generation, str)
                    or _GENERATION_NAME.fullmatch(selected_generation) is None
                ):
                    raise ArtifactError("current manifest is invalid")
                self._cleanup_generation_tree(
                    document_fd, selected_generation
                )
                self._fsync_fd(document_fd)

            try:
                self._commit_mutation(
                    cleanup_obsolete_generations,
                    commit_guard=commit_guard,
                    commit_fence=commit_fence,
                )
            except BaseException:
                pass
        finally:
            self._fsync_fd(document_fd)

    def save(
        self,
        document: Document,
        source_bytes: bytes | None = None,
        *,
        commit_guard: _CommitGuard | None = None,
        commit_fence: _CommitFence | None = None,
    ) -> None:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", UserWarning)
                document_data = _artifact_document_payload(document, mode="python")
            document = Document.model_validate(document_data)
        except Exception as exc:
            raise ArtifactError("document snapshot is invalid") from exc
        self._validate_id(document.doc_id, kind="document")
        if source_bytes is not None and not isinstance(source_bytes, bytes):
            raise TypeError("source_bytes must be bytes or None")
        if commit_guard is not None and not callable(commit_guard):
            raise TypeError("commit_guard must be callable or None")
        if commit_fence is not None and not callable(commit_fence):
            raise TypeError("commit_fence must be callable or None")
        with self._locked_document_handle(document.doc_id, create=True) as (directory, directory_fd, root_fd):
            assert directory_fd is not None
            self._fsync_fd(root_fd)
            for name, message in (("document.json", "document snapshot cannot be a symlink"), ("metadata.json", "artifact metadata cannot be a symlink"), ("source.docx", "source artifact cannot be a symlink"), ("runs", "runs directory cannot be a symlink")):
                self._reject_symlink(directory_fd, name, message)
            source = source_bytes
            if source is None:
                try:
                    with self._current_generation(directory_fd, document.doc_id) as (_, generation_fd):
                        source_info = self._entry_stat(generation_fd, "source.docx")
                        if source_info is not None:
                            source = self._read_bytes(generation_fd, "source.docx", missing_message="source artifact is missing")
                except ArtifactNotFound:
                    source = None
            self._save_generation(
                directory_fd,
                directory,
                document,
                source,
                commit_guard=commit_guard,
                commit_fence=commit_fence,
            )

    @staticmethod
    def _read_bytes(directory_fd: int, name: str, *, missing_message: str) -> bytes:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(name, flags, dir_fd=directory_fd)
        except FileNotFoundError as exc:
            raise ArtifactNotFound(missing_message) from exc
        except OSError as exc:
            raise UnsafeArtifactPath(f"artifact file is unsafe: {name}") from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise UnsafeArtifactPath(f"artifact file is not regular: {name}")
            with os.fdopen(fd, "rb") as stream:
                fd = -1
                return stream.read()
        finally:
            if fd >= 0:
                os.close(fd)

    @classmethod
    def _read_json(cls, directory_fd: int, name: str, *, missing_message: str) -> dict[str, Any]:
        try:
            value = json.loads(cls._read_bytes(directory_fd, name, missing_message=missing_message).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
            raise CorruptArtifact(f"invalid artifact JSON: {name}") from exc
        if not isinstance(value, dict):
            raise CorruptArtifact(f"invalid artifact JSON: {name}")
        return value

    def load(self, doc_id: str) -> tuple[Document, bytes | None]:
        with self._locked_document_handle(
            doc_id, create=False, exclusive=False
        ) as (_, directory_fd, _):
            if directory_fd is None:
                raise ArtifactNotFound("document artifact does not exist")
            with self._current_generation(directory_fd, doc_id) as (_, generation_fd):
                payload = self._read_json(generation_fd, "document.json", missing_message="document snapshot is missing")
                _strict_document_payload(payload)
                try:
                    document = Document.model_validate(payload)
                except Exception as exc:
                    raise CorruptArtifact("document snapshot failed validation") from exc
                if document.doc_id != doc_id:
                    raise CorruptArtifact("document snapshot id does not match path")
                metadata = self._read_json(generation_fd, "metadata.json", missing_message="artifact metadata is missing")
                if set(metadata) != {"doc_id", "updated_at"} or metadata.get("doc_id") != doc_id or not isinstance(metadata.get("updated_at"), str):
                    raise CorruptArtifact("artifact metadata is inconsistent")
                try:
                    _aware_utc(datetime.fromisoformat(metadata["updated_at"]), name="metadata updated_at")
                except (TypeError, ValueError) as exc:
                    raise CorruptArtifact("artifact metadata timestamp is invalid") from exc
                source_info = self._entry_stat(generation_fd, "source.docx")
                source = None if source_info is None else self._read_bytes(generation_fd, "source.docx", missing_message="source artifact is missing")
                return document, source

    def _delete_from_handle(
        self,
        doc_id: str,
        directory: Path,
        directory_fd: int,
        root_fd: int,
        active_doc_ids: set[str] | None = None,
    ) -> bool:
        if active_doc_ids is not None and doc_id in active_doc_ids:
            return False
        identity = os.fstat(directory_fd)
        current = os.lstat(directory)
        if not _same_inode(identity, current) or stat.S_ISLNK(current.st_mode):
            raise UnsafeArtifactPath("artifact directory changed during deletion")
        self._remove_tree_at(root_fd, doc_id)
        self._fsync_fd(root_fd)
        return True

    def _delete_locked(self, doc_id: str, active_doc_ids: set[str] | None = None) -> bool:
        if active_doc_ids is not None and doc_id in active_doc_ids:
            return False
        with self._flocked_document_handle(
            doc_id,
            create=False,
            exclusive=True,
            lifecycle_exclusive=True,
        ) as (directory, directory_fd, root_fd):
            if directory_fd is None:
                return False
            return self._delete_from_handle(
                doc_id,
                directory,
                directory_fd,
                root_fd,
                active_doc_ids,
            )

    def delete(self, doc_id: str) -> bool:
        self._validate_id(doc_id, kind="document")
        with _DOCUMENT_LOCKS.acquire(doc_id):
            return self._delete_locked(doc_id)

    @staticmethod
    def _cleanup_temps(directory_fd: int) -> None:
        for name in os.listdir(directory_fd):
            if name.startswith(".") and name.endswith(".tmp"):
                try:
                    os.unlink(name, dir_fd=directory_fd)
                except FileNotFoundError:
                    pass

    def _metadata_updated_at(self, directory_fd: int, doc_id: str) -> datetime | None:
        try:
            with self._current_generation(directory_fd, doc_id) as (_, generation_fd):
                metadata = self._read_json(generation_fd, "metadata.json", missing_message="artifact metadata is missing")
            if set(metadata) != {"doc_id", "updated_at"} or metadata.get("doc_id") != doc_id or not isinstance(metadata.get("updated_at"), str):
                return None
            return _aware_utc(datetime.fromisoformat(metadata["updated_at"]), name="metadata updated_at")
        except (ArtifactError, TypeError, ValueError):
            return None

    def delete_expired(self, cutoff: datetime, active_doc_ids: set[str]) -> list[str]:
        cutoff = _aware_utc(cutoff, name="cutoff")
        for doc_id in active_doc_ids:
            self._validate_id(doc_id, kind="document")
        deleted: list[str] = []
        with self._root_handle() as root_fd:
            names = []
            for name in os.listdir(root_fd):
                try:
                    info = os.stat(name, dir_fd=root_fd, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                if stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode):
                    names.append(name)
            names.sort()
        for doc_id in names:
            if _SAFE_ID.fullmatch(doc_id) is None:
                continue
            with _DOCUMENT_LOCKS.acquire(doc_id):
                try:
                    with self._flocked_document_handle(
                        doc_id,
                        create=False,
                        exclusive=True,
                        lifecycle_exclusive=True,
                    ) as (directory, directory_fd, root_fd):
                        if directory_fd is None or doc_id in active_doc_ids:
                            continue
                        self._cleanup_temps(directory_fd)
                        updated_at = self._metadata_updated_at(directory_fd, doc_id)
                        expired = updated_at is None or updated_at <= cutoff
                        try:
                            manifest = self._read_json(directory_fd, "current.json", missing_message="artifact generation manifest is missing")
                            current = manifest.get("generation") if isinstance(manifest.get("generation"), str) else None
                            self._cleanup_generation_tree(directory_fd, current)
                        except BaseException:
                            pass
                        if expired and self._delete_from_handle(
                            doc_id,
                            directory,
                            directory_fd,
                            root_fd,
                            active_doc_ids,
                        ):
                            deleted.append(doc_id)
                except UnsafeArtifactPath:
                    continue
        return deleted

    @staticmethod
    def _validate_controls(controls: dict[str, str]) -> dict[str, str]:
        if not isinstance(controls, dict) or set(controls) != {"style_prompt"}:
            keys = controls.keys() if isinstance(controls, dict) else ()
            if any(isinstance(key, str) and key.lower() in _FORBIDDEN_CONTROL_KEYS for key in keys):
                raise ArtifactError("forbidden run control")
            raise ArtifactError("run controls must contain only style_prompt")
        value = controls["style_prompt"]
        if type(value) is not str or not value or len(value) > _MAX_STYLE_PROMPT_LENGTH:
            raise ArtifactError("style_prompt is invalid")
        lines = value.splitlines()
        if len(lines) not in (3, 4) or lines[0] not in STYLE_GUIDANCE.values() or lines[1] not in DENSITY_GUIDANCE.values() or lines[-1] != _STYLE_BOUNDARY:
            raise ArtifactError("style_prompt is not a distilled style control")
        if len(lines) == 4:
            if lines[0] != STYLE_GUIDANCE["custom"]:
                raise ArtifactError("style_prompt fingerprint is invalid")
            if lines[2] == _STYLE_FALLBACK:
                return {"style_prompt": value}
            match = _STYLE_FINGERPRINT.fullmatch(lines[2])
            if match is None or not math.isfinite(float(match.group(1))) or int(match.group(2)) < 0 or int(match.group(3)) < 0:
                raise ArtifactError("style_prompt fingerprint is invalid")
        return {"style_prompt": value}

    @contextmanager
    def _runs_handle(
        self,
        doc_id: str,
        *,
        create: bool,
        exclusive: bool,
    ) -> Iterator[tuple[Path, int | None, int]]:
        with self._flocked_document_handle(
            doc_id, create=create, exclusive=exclusive
        ) as (directory, directory_fd, root_fd):
            if directory_fd is None:
                yield directory / "runs", None, root_fd
                return
            runs_fd = self._open_child_directory(directory_fd, "runs", create=create)
            if runs_fd is not None and create:
                self._fsync_fd(directory_fd)
            try:
                yield directory / "runs", runs_fd, directory_fd
            finally:
                if runs_fd is not None:
                    os.close(runs_fd)

    def save_run_controls(self, doc_id: str, run_id: str, controls: dict[str, str]) -> None:
        self._validate_id(doc_id, kind="document")
        self._validate_id(run_id, kind="run")
        validated = self._validate_controls(controls)
        with _DOCUMENT_LOCKS.acquire(doc_id):
            with self._runs_handle(
                doc_id, create=True, exclusive=True
            ) as (runs, runs_fd, _):
                assert runs_fd is not None
                self._reject_symlink(runs_fd, f"{run_id}.json", "run controls file cannot be a symlink")
                name = f"{run_id}.json"
                staged_name = self._stage_file(runs_fd, self._json_bytes(validated))
                self._publish_single(runs, runs_fd, name, staged_name)

    def load_run_controls(self, doc_id: str, run_id: str) -> dict[str, str]:
        self._validate_id(doc_id, kind="document")
        self._validate_id(run_id, kind="run")
        with _DOCUMENT_LOCKS.acquire(doc_id):
            with self._runs_handle(
                doc_id, create=False, exclusive=False
            ) as (_, runs_fd, _):
                if runs_fd is None:
                    raise ArtifactNotFound("run controls do not exist")
                payload = self._read_json(runs_fd, f"{run_id}.json", missing_message="run controls do not exist")
                return self._validate_controls(payload)
