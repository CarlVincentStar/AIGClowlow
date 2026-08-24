import asyncio
import contextlib
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.routers.api import router as api_router
from app.routers.agent import router as agent_router
from app.services.cleanup import cleanup_expired_items


async def _retention_cleanup_loop(interval_seconds: float) -> None:
    """Periodically reclaim expired documents/tasks so an idle server does not
    keep sensitive paper text and source DOCX bytes in memory until the next
    upload. Sleeps first so cleanup never runs synchronously at startup, and
    swallows per-iteration errors so the loop keeps running."""
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            cleanup_expired_items()
        except Exception:  # noqa: BLE001 - cleanup must never kill the loop.
            pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    from app.agent.dependencies import bind_agent_runtime_hooks, recover_stale_agent_runs

    get_settings()
    bind_agent_runtime_hooks()
    recover_stale_agent_runs()
    interval = max(1, get_settings().cleanup_interval_seconds)
    task = asyncio.create_task(_retention_cleanup_loop(interval))
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


app = FastAPI(
    title="Paper Language Optimization Backend",
    description="Backend API for academic language polishing and expression optimization.",
    version="1.8.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)
app.include_router(agent_router)


@app.get("/health")
async def health():
    return {"status": "ok"}
