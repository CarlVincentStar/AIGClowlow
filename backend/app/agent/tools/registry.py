"""Explicit static registry for the v1 agent tools."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from typing import Any, Protocol

from pydantic import BaseModel, ValidationError

from app.agent.domain import ToolResult

from .contracts import ToolContext, ToolInput, rejected, tool_error
from .document import InspectDocumentTool, ProposeScopeTool, RunDiagnosticsTool
from .rewrite import EvaluateQualityTool, GenerateCandidatesTool, RetrySegmentsTool


class AgentTool(Protocol):
    name: str
    input_model: type[ToolInput]

    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        raise NotImplementedError


class ToolRegistry:
    def __init__(self, tools: Iterable[AgentTool]):
        registered: dict[str, AgentTool] = {}
        for tool in tuple(tools):
            if tool.name in registered:
                raise ValueError(f"duplicate tool name: {tool.name}")
            registered[tool.name] = tool
        self._tools = registered

    def names(self) -> set[str]:
        return set(self._tools)

    def get(self, name: str) -> AgentTool:
        return self._tools[name]

    async def execute(
        self, name: str, arguments: Any, context: ToolContext
    ) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None:
            return rejected("unknown_tool", "tool is not registered")
        if not isinstance(arguments, dict):
            return rejected("invalid_arguments", "tool arguments are invalid")
        try:
            validated = tool.input_model.model_validate(arguments)
        except (ValidationError, TypeError, ValueError):
            return rejected("invalid_arguments", "tool arguments are invalid")
        try:
            return await tool.execute(validated, context)
        except asyncio.CancelledError:
            raise
        except Exception:
            return ToolResult(
                status="failed",
                error=tool_error("tool_internal_error", "tool execution failed"),
            )


def build_tool_registry() -> ToolRegistry:
    return ToolRegistry(
        (
            InspectDocumentTool(),
            RunDiagnosticsTool(),
            ProposeScopeTool(),
            GenerateCandidatesTool(),
            EvaluateQualityTool(),
            RetrySegmentsTool(),
        )
    )


__all__ = ["AgentTool", "ToolRegistry", "build_tool_registry"]
