"""Closed input and execution contracts for the v1 agent tool surface."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import Annotated, Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.agent.domain import AgentRunSnapshot, ToolError, ToolResult
from app.config import get_settings
from app.models.document import Document, Segment
from app.models.provider import RewriteResult
from app.providers.base import RewriteProvider
from app.services.segment_executor import ProviderCallGate


SegmentId = Annotated[int, Field(strict=True, ge=0)]
CandidateCount = Annotated[int, Field(strict=True, ge=1, le=3)]


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class EmptyInput(ToolInput):
    pass


class SegmentIdsInput(ToolInput):
    segment_ids: list[SegmentId] = Field(min_length=1, max_length=20)

    @field_validator("segment_ids")
    @classmethod
    def _reject_duplicates(cls, value: list[int]) -> list[int]:
        if len(set(value)) != len(value):
            raise ValueError("segment ids must be unique")
        return value


class GenerateCandidatesInput(SegmentIdsInput):
    candidate_count: CandidateCount


class RetrySegmentsInput(SegmentIdsInput):
    candidate_count: CandidateCount | None = None


class ArtifactStore(Protocol):
    def save(self, document: Document, source_bytes: bytes | None = None) -> None:
        raise NotImplementedError


class SegmentExecutor(Protocol):
    async def __call__(
        self,
        *,
        provider: RewriteProvider,
        document: Document,
        segment: Segment,
        language: str,
        strength: str,
        preset: str,
        protected_terms: list[str],
        style_profile: str,
        change_density: str,
        style_sample: str | None,
        style_prompt_override: str | None = None,
        before_provider_call: ProviderCallGate | Callable[[], Awaitable[None]] | None = None,
    ) -> RewriteResult:
        raise NotImplementedError


class RegistryPort(Protocol):
    async def execute(
        self, name: str, arguments: Any, context: "ToolContext"
    ) -> ToolResult:
        raise NotImplementedError

    def names(self) -> set[str]:
        raise NotImplementedError


def _configured_candidate_count(run: AgentRunSnapshot) -> int:
    if run.constraints.language != "zh" or run.constraints.strength == "light":
        return 1
    settings = get_settings()
    return (
        settings.rewrite_candidates_strong
        if run.constraints.strength == "strong"
        else settings.rewrite_candidates_standard
    )


@dataclass(frozen=True)
class ToolContext:
    """Runtime-owned tool dependencies and immutable authority snapshot.

    ``run`` is defensively copied so a planner/tool cannot mutate the repository
    object by alias.  ``document`` is intentionally the caller-owned aggregate:
    rewrite tools mutate it and then persist it through ``artifact_store``.
    """

    run: AgentRunSnapshot
    document: Document
    provider: RewriteProvider
    artifact_store: ArtifactStore
    segment_executor: SegmentExecutor
    rewrite_concurrency: int
    candidate_count: int
    registry: RegistryPort
    before_provider_call: ProviderCallGate | Callable[[], Awaitable[None]] | None = None
    style_prompt_override: str | None = None
    semaphore: asyncio.Semaphore = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        copied_run = self.run.model_copy(deep=True)
        if copied_run.doc_id != self.document.doc_id:
            raise ValueError("run and document ids must match")
        if type(self.rewrite_concurrency) is not int or self.rewrite_concurrency < 1:
            raise ValueError("rewrite_concurrency must be a positive integer")
        if type(self.candidate_count) is not int or not 1 <= self.candidate_count <= 3:
            raise ValueError("candidate_count must be between one and three")
        if self.candidate_count != _configured_candidate_count(copied_run):
            raise ValueError("candidate_count must match frozen server configuration")
        if self.style_prompt_override is not None and (
            type(self.style_prompt_override) is not str
            or not self.style_prompt_override.strip()
        ):
            raise ValueError("style_prompt_override must be nonempty when supplied")
        object.__setattr__(self, "run", copied_run)
        object.__setattr__(self, "semaphore", asyncio.Semaphore(self.rewrite_concurrency))

    def with_segment_executor(self, executor: SegmentExecutor) -> "ToolContext":
        return replace(self, segment_executor=executor)


def tool_error(
    code: str,
    message: str,
    *,
    retryable: bool = False,
    checkpoint_reason: str | None = None,
) -> ToolError:
    return ToolError(
        code=code,
        message=message,
        retryable=retryable,
        checkpoint_reason=checkpoint_reason,
    )


def rejected(code: str, message: str) -> ToolResult:
    return ToolResult(status="rejected", error=tool_error(code, message))


__all__ = [
    "ArtifactStore",
    "EmptyInput",
    "GenerateCandidatesInput",
    "RegistryPort",
    "RetrySegmentsInput",
    "SegmentExecutor",
    "SegmentIdsInput",
    "ToolContext",
    "ToolInput",
    "rejected",
    "tool_error",
]
