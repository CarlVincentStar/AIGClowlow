import sys
from pathlib import Path

import pytest


BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_ROOT.parent
sys.path.insert(0, str(BACKEND_ROOT))
# Repo root on the path so ``backend.tools.*`` (e.g. the docx comparison tool)
# resolves when the suite is run from the backend/ directory.
sys.path.insert(0, str(REPO_ROOT))


@pytest.fixture(autouse=True)
def reset_backend_state(tmp_path):
    from app.config import clear_runtime_settings, get_settings, update_runtime_settings
    from app.services.store import (
        clear_active_agent_lookup,
        clear_document_delete_hooks,
        clear_store,
    )
    from app.services.usage_history import clear_usage_history
    from app.agent.dependencies import clear_agent_dependencies

    clear_runtime_settings()
    clear_agent_dependencies()
    clear_active_agent_lookup()
    update_runtime_settings(
        agent_db_path=tmp_path / "agent.sqlite3",
        agent_data_dir=tmp_path / "agent-artifacts",
    )
    # Keep runtime path overrides while allowing each test's environment values
    # (notably RETENTION_HOURS) to be read when the setting is first consumed.
    get_settings.cache_clear()
    clear_document_delete_hooks()
    clear_store()
    clear_usage_history()
    yield
    clear_runtime_settings()
    clear_agent_dependencies()
    clear_active_agent_lookup()
    clear_document_delete_hooks()
    clear_store()
    clear_usage_history()
