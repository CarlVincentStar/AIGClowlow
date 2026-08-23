from __future__ import annotations

from dataclasses import dataclass
from copy import deepcopy
from collections.abc import Mapping
from typing import Any, Protocol

from ..domain import (
    AgentEvent,
    AgentRunSnapshot,
    FrozenJsonList,
    FrozenJsonObject,
    PlannerDecision,
)


def _freeze_fact(value: Any) -> Any:
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise ValueError("planner facts require string keys")
        return FrozenJsonObject({key: _freeze_fact(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return FrozenJsonList([_freeze_fact(item) for item in value])
    return deepcopy(value)


@dataclass(frozen=True)
class PlannerContext:
    run: AgentRunSnapshot
    facts: dict[str, dict[str, Any]]
    recent_events: list[AgentEvent]
    validation_error: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "run", deepcopy(self.run))
        object.__setattr__(self, "facts", _freeze_fact(self.facts))
        object.__setattr__(self, "recent_events", FrozenJsonList(deepcopy(self.recent_events)))


class Planner(Protocol):
    name: str

    async def propose(self, context: PlannerContext) -> PlannerDecision:
        raise NotImplementedError
