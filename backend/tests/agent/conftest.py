import pytest

from app.agent.domain import AgentRunSnapshot


@pytest.fixture
def run_snapshot() -> AgentRunSnapshot:
    return AgentRunSnapshot(
        run_id="run-1",
        doc_id="doc-1",
        goal="Rewrite the document.",
        constraints={
            "language": "en",
            "strength": "standard",
            "authorized_editable_ids": [1],
            "protected_seg_ids": [2],
        },
        budget={
            "max_provider_calls": 3,
        },
        planner="deterministic",
        status="planning",
    )
