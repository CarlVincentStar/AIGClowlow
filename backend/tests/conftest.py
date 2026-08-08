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
def reset_backend_state():
    from app.config import clear_runtime_settings
    from app.services.store import clear_store
    from app.services.usage_history import clear_usage_history

    clear_runtime_settings()
    clear_store()
    clear_usage_history()
    yield
    clear_runtime_settings()
    clear_store()
    clear_usage_history()
