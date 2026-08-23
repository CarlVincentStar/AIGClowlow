from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from ..domain import AgentEvent, AgentRunSnapshot, PlannerDecision


@dataclass(frozen=True)
class PlannerContext:
    run: AgentRunSnapshot
    facts: dict[str, dict[str, Any]]
    recent_events: list[AgentEvent]
    validation_error: str | None = None


class Planner(Protocol):
    name: str

    async def propose(self, context: PlannerContext) -> PlannerDecision:
        raise NotImplementedError
