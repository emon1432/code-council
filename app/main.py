"""FastAPI application factory and static UI server for CodeCouncil."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import TaskManager, create_api_router
from app.core.agent_loader import DEFAULT_AGENTS_DIR
from app.core.config_loader import DEFAULT_SETTINGS_PATH
from app.core.llm_router import LLMRouter
from app.core.workspace import WorkspaceManager
from app.schemas import SessionSettings

UI_DIR = Path(__file__).resolve().parent / "ui"


def create_app(
    workspace: Optional[WorkspaceManager] = None,
    agents_dir: Optional[Path] = None,
    settings_path: Optional[Path] = None,
    router_factory: Optional[Callable[[SessionSettings], LLMRouter]] = None,
) -> FastAPI:
    """Create and configure the FastAPI application."""
    ws = workspace or WorkspaceManager()
    a_dir = agents_dir or DEFAULT_AGENTS_DIR
    s_path = settings_path or DEFAULT_SETTINGS_PATH

    app = FastAPI(title="CodeCouncil", version="1.3")
    manager = TaskManager(
        workspace=ws,
        agents_dir=a_dir,
        settings_path=s_path,
        router_factory=router_factory,
    )

    app.include_router(create_api_router(manager, ws, a_dir, s_path))

    if UI_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(UI_DIR)), name="static")

    @app.get("/")
    async def serve_index() -> FileResponse:
        return FileResponse(UI_DIR / "index.html")

    return app


app = create_app()
