"""FastAPI REST + SSE endpoints and session runtime manager for CodeCouncil."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

import yaml
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from app.core.agent_loader import load_agents
from app.core.config_loader import load_llm_env, load_settings, save_settings
from app.core.llm_router import LLMRouter
from app.core.orchestrator import CodeCouncilOrchestrator
from app.core.workspace import SecurityError, WorkspaceManager
from app.schemas import (
    BenchedAgent,
    QAReport,
    SelectedAgentPlan,
    SessionSettings,
    TaskEvent,
    TaskLog,
    TeamPlan,
)

logger = logging.getLogger(__name__)


class CreateTaskRequest(BaseModel):
    prompt: str = Field(min_length=1)
    settings: Optional[SessionSettings] = None


class HumanMessageRequest(BaseModel):
    content: str = Field(default="")


class ToggleAgentRequest(BaseModel):
    enabled: bool


@dataclass
class SessionRuntime:
    session_id: str
    prompt: str
    settings: SessionSettings
    events: list[TaskEvent] = field(default_factory=list)
    queues: list[asyncio.Queue[Optional[TaskEvent]]] = field(default_factory=list)
    done: bool = False
    human_input_queue: asyncio.Queue[str] = field(default_factory=asyncio.Queue)
    task_id: Optional[str] = None


class TaskManager:
    """Manages active background orchestrator sessions and SSE fan-out."""

    def __init__(
        self,
        workspace: WorkspaceManager,
        agents_dir: Path,
        settings_path: Path,
        router_factory: Optional[Callable[[SessionSettings], LLMRouter]] = None,
    ) -> None:
        self.workspace = workspace
        self.agents_dir = agents_dir
        self.settings_path = settings_path
        self.router_factory = router_factory
        self.sessions: dict[str, SessionRuntime] = {}

    def _build_router(self, settings: SessionSettings) -> LLMRouter:
        if self.router_factory is not None:
            return self.router_factory(settings)
        env_cfg = load_llm_env()
        return LLMRouter(env_config=env_cfg, turn_delay_seconds=settings.turn_delay_seconds)

    def start_session(
        self, prompt: str, settings_override: Optional[SessionSettings] = None
    ) -> SessionRuntime:
        settings = settings_override or load_settings(self.settings_path)
        session_id = uuid.uuid4().hex[:12]
        runtime = SessionRuntime(session_id=session_id, prompt=prompt, settings=settings)
        self.sessions[session_id] = runtime
        asyncio.create_task(self._run_background(runtime))
        return runtime

    async def _run_background(self, runtime: SessionRuntime) -> None:
        registry = load_agents(self.agents_dir)
        router = self._build_router(runtime.settings)
        orchestrator = CodeCouncilOrchestrator(
            router=router,
            registry=registry,
            workspace=self.workspace,
            settings=runtime.settings,
            agents_dir=self.agents_dir,
        )

        async def _human_provider(_round_num: int) -> Optional[str]:
            return await runtime.human_input_queue.get()

        human_cb = (
            _human_provider
            if runtime.settings.human_participation == "interactive"
            else None
        )

        try:
            async for event in orchestrator.run_task(
                runtime.prompt, human_input_provider=human_cb
            ):
                if event.type == "task_started":
                    runtime.task_id = str(event.payload.get("task_id", ""))
                runtime.events.append(event)
                for q in list(runtime.queues):
                    await q.put(event)
        except Exception as exc:
            logger.exception("Background session %s failed: %s", runtime.session_id, exc)
            if not runtime.events or runtime.events[-1].type != "error":
                err_ev = TaskEvent(
                    type="error",
                    payload={"message": str(exc)},
                    timestamp="",
                )
                runtime.events.append(err_ev)
                for q in list(runtime.queues):
                    await q.put(err_ev)
        finally:
            runtime.done = True
            for q in list(runtime.queues):
                await q.put(None)

    async def submit_human_message(self, session_id: str, content: str) -> None:
        runtime = self.sessions.get(session_id)
        if runtime is None:
            raise KeyError(f"Session '{session_id}' not found")
        await runtime.human_input_queue.put(content)


def build_demo_task_log(lang: str = "bn") -> TaskLog:
    """Return a rich, realistic demo TaskLog for instant UI/Reels preview without API keys."""
    is_bn = lang.strip().lower() in ("bn", "bengali", "bangla")

    if is_bn:
        prompt = "একটি রিয়েল-টাইম 2D Snake গেম বানাও, যেখানে গ্লোবাল লিডারবোর্ড থাকবে।"
        msgs = [
            (
                "msg-1",
                1,
                "lang_cpp",
                "C++",
                "C++",
                "#00599C",
                "গেম শুনেই চলে এসেছি! ৬০ FPS আর লো-ল্যাটেন্সি লুপ আমার চেয়ে ফাস্ট কেউ চালাতে পারবে না।",
                None,
            ),
            (
                "msg-2",
                1,
                "lang_js_ts",
                "JavaScript / TypeScript",
                "JS/TS",
                "#F7DF1E",
                "ভাই, ব্রাউজারে চালানোর জন্য C++ মানে অযথা WebAssembly-র ঝামেলা! HTML5 Canvas + JS দিয়ে ১০০ লাইনে মাখনের মতো চলবে।",
                None,
            ),
            (
                "msg-3",
                1,
                "infra_sql",
                "SQL (PostgreSQL / SQLite)",
                "SQL",
                "#336791",
                "গ্লোবাল লিডারবোর্ড রিয়েল-টাইম সিঙ্ক করতে হলে আমাদের একটা Serverless BaaS লাগবে—আমি Firebase-কে গ্রুপে ডাকছি!",
                None,
            ),
            (
                "msg-4",
                2,
                "lang_rust",
                "Rust",
                "RS",
                "#DEA584",
                "C++-এর segfault দেখার ইচ্ছা নেই, তবে সত্যি বলতে সাধারণ Snake গেমে আমিও ওভারকিল। ব্রাউজারে JS-ই সেরা।",
                {
                    "message_id": "msg-1",
                    "sender_id": "lang_cpp",
                    "sender_name": "C++",
                    "snippet": "গেম শুনেই চলে এসেছি! ৬০ FPS আর লো-ল্যাটেন্সি লুপ আমার চেয়ে ফাস্ট...",
                },
            ),
            (
                "msg-5",
                2,
                "guest_firebase",
                "Firebase",
                "FB",
                "#FFCA28",
                "ডাকার জন্য ধন্যবাদ! কোনো ব্যাকএন্ড সার্ভার ছাড়াই আমার Realtime DB দিয়ে মুহূর্তেই গ্লোবাল হাই-স্কোর সেভ হবে।",
                {
                    "message_id": "msg-3",
                    "sender_id": "infra_sql",
                    "sender_name": "SQL (PostgreSQL / SQLite)",
                    "snippet": "গ্লোবাল লিডারবোর্ড রিয়েল-টাইম সিঙ্ক করতে হলে আমাদের একটা...",
                },
            ),
            (
                "msg-6",
                2,
                "lang_html_css",
                "HTML & CSS (Tailwind)",
                "UI",
                "#E34F26",
                "গেমের বোর্ড, নিয়ন গ্লো আর স্কোরবোর্ড কার্ড তো আমাকে ছাড়া জমবেই না!",
                None,
            ),
        ]
        summary = "ব্রাউজার-ভিত্তিক 2D Snake গেম ও Firebase রিয়েল-টাইম লিডারবোর্ড"
        roles = [
            ("lang_html_css", "গেম ক্যানভাস ও লিডারবোর্ড UI", ["index.html", "style.css"]),
            ("lang_js_ts", "Snake গেম লুপ, কন্ট্রোল ও সাউন্ড", ["game.js"]),
            ("guest_firebase", "রিয়েল-টাইম গ্লোবাল লিডারবোর্ড কনফিগ", ["firebase-config.js"]),
        ]
        benched = [
            ("lang_cpp", "ব্রাউজার গেমের জন্য ওভার-ইঞ্জিনিয়ারিং।"),
            ("lang_rust", "সিম্পল 2D গেমে WebAssembly অপ্রয়োজনীয়।"),
            ("infra_sql", "সার্ভারলেস লিডারবোর্ডের জন্য Firebase যথেষ্ট।"),
        ]
        run_guide = "# কিভাবে চালাবেন\n১. `firebase-config.js`-এ আপনার প্রজেক্ট কী বসান।\n২. `index.html` ব্রাউজারে ওপেন করুন!"
    else:
        prompt = "Build a realtime 2D Snake game with a global leaderboard."
        msgs = [
            (
                "msg-1",
                1,
                "lang_cpp",
                "C++",
                "C++",
                "#00599C",
                "Heard 'game' and showed up! Nobody beats my raw 60 FPS loop and zero-overhead memory control.",
                None,
            ),
            (
                "msg-2",
                1,
                "lang_js_ts",
                "JavaScript / TypeScript",
                "JS/TS",
                "#F7DF1E",
                "C++ in the browser? Nobody wants a WebAssembly toolchain for Snake! HTML5 Canvas + JS ships in 100 clean lines.",
                None,
            ),
            (
                "msg-3",
                1,
                "infra_sql",
                "SQL (PostgreSQL / SQLite)",
                "SQL",
                "#336791",
                "A global realtime leaderboard needs serverless sync without managing servers—I'm summoning Firebase into the chat!",
                None,
            ),
            (
                "msg-4",
                2,
                "lang_rust",
                "Rust",
                "RS",
                "#DEA584",
                "Zero desire to watch C++ segfault, but honestly I'm overkill for Snake too. Browser JS wins this round.",
                {
                    "message_id": "msg-1",
                    "sender_id": "lang_cpp",
                    "sender_name": "C++",
                    "snippet": "Heard 'game' and showed up! Nobody beats my raw 60 FPS loop...",
                },
            ),
            (
                "msg-5",
                2,
                "guest_firebase",
                "Firebase",
                "FB",
                "#FFCA28",
                "Thanks for the invite! My Realtime DB handles the global high-score leaderboard with zero backend boilerplate.",
                {
                    "message_id": "msg-3",
                    "sender_id": "infra_sql",
                    "sender_name": "SQL (PostgreSQL / SQLite)",
                    "snippet": "A global realtime leaderboard needs serverless sync...",
                },
            ),
            (
                "msg-6",
                2,
                "lang_html_css",
                "HTML & CSS (Tailwind)",
                "UI",
                "#E34F26",
                "You can't ship a game without my neon grid layout, responsive controls, and crisp scoreboard UI!",
                None,
            ),
        ]
        summary = "Browser 2D Snake game with Firebase realtime leaderboard"
        roles = [
            ("lang_html_css", "Game container & neon leaderboard UI", ["index.html", "style.css"]),
            ("lang_js_ts", "Snake canvas loop, controls & audio FX", ["game.js"]),
            ("guest_firebase", "Realtime global leaderboard sync", ["firebase-config.js"]),
        ]
        benched = [
            ("lang_cpp", "Overkill for a lightweight browser game."),
            ("lang_rust", "WebAssembly build step is unnecessary here."),
            ("infra_sql", "Firebase handles serverless leaderboard sync cleanly."),
        ]
        run_guide = "# How to Run\n1. Add your Firebase config in `firebase-config.js`.\n2. Open `index.html` in any browser!"

    events: list[TaskEvent] = [
        TaskEvent(type="phase_banner", payload={"phase": "round_1", "round": 1}, timestamp="2026-12-27T12:00:01Z")
    ]

    for mid, rnd, sid, sname, badge, color, content, rq in msgs[:3]:
        events.append(
            TaskEvent(
                type="message",
                payload={
                    "id": mid,
                    "round": rnd,
                    "sender_id": sid,
                    "sender_name": sname,
                    "badge": badge,
                    "avatar_color": color,
                    "content": content,
                    "reply_to": rq,
                    "timestamp": "2026-12-27T12:00:05Z",
                    "is_human": False,
                },
                timestamp="2026-12-27T12:00:05Z",
            )
        )

    events.append(
        TaskEvent(
            type="guest_joined",
            payload={
                "agent": {
                    "id": "guest_firebase",
                    "name": "Firebase",
                    "badge": "FB",
                    "icon": "devicon-firebase-plain colored",
                    "enabled": True,
                    "avatar_color": "#FFCA28",
                    "role_type": "infra",
                    "role_category": "Serverless Realtime BaaS",
                    "personality": "Fast serverless sync specialist",
                    "official_docs": ["https://firebase.google.com/docs"],
                    "debate_style": "Quick, cloud-first",
                },
                "summoned_by": "SQL (PostgreSQL / SQLite)",
                "saved_to_disk": False,
            },
            timestamp="2026-12-27T12:00:08Z",
        )
    )

    events.append(
        TaskEvent(type="phase_banner", payload={"phase": "round_2", "round": 2}, timestamp="2026-12-27T12:00:10Z")
    )

    for mid, rnd, sid, sname, badge, color, content, rq in msgs[3:]:
        events.append(
            TaskEvent(
                type="message",
                payload={
                    "id": mid,
                    "round": rnd,
                    "sender_id": sid,
                    "sender_name": sname,
                    "badge": badge,
                    "avatar_color": color,
                    "content": content,
                    "reply_to": rq,
                    "timestamp": "2026-12-27T12:00:15Z",
                    "is_human": False,
                },
                timestamp="2026-12-27T12:00:15Z",
            )
        )

    events.append(
        TaskEvent(type="phase_banner", payload={"phase": "voting"}, timestamp="2026-12-27T12:00:18Z")
    )

    plan = TeamPlan(
        decision_mode="democratic",
        task_summary=summary,
        selected_agents=[
            SelectedAgentPlan(agent_id=aid, assigned_role=role, files=files)
            for aid, role, files in roles
        ],
        benched_agents=[BenchedAgent(agent_id=aid, reason=rsn) for aid, rsn in benched],
    )
    events.append(
        TaskEvent(type="team_plan", payload=plan.model_dump(), timestamp="2026-12-27T12:00:22Z")
    )

    qa = QAReport(passed=True, issues=[], run_guide_md=run_guide)
    events.append(
        TaskEvent(type="qa_report", payload=qa.model_dump(), timestamp="2026-12-27T12:00:25Z")
    )

    return TaskLog(
        task_id="demo",
        slug="snake-game-demo",
        prompt=prompt,
        settings=SessionSettings(
            decision_mode="democratic",
            human_participation="autonomous",
            chat_language="bn" if is_bn else "en",
            ui_language="bn" if is_bn else "en",
        ),
        status="completed",
        created_at="2026-12-27T12:00:00Z",
        events=events,
        team_plan=plan,
        qa_report=qa,
    )


def create_api_router(
    manager: TaskManager,
    workspace: WorkspaceManager,
    agents_dir: Path,
    settings_path: Path,
) -> APIRouter:
    """Create FastAPI router under /api."""
    router = APIRouter(prefix="/api")

    @router.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @router.get("/settings", response_model=SessionSettings)
    async def get_settings() -> SessionSettings:
        return load_settings(settings_path)

    @router.put("/settings", response_model=SessionSettings)
    async def update_settings(new_settings: SessionSettings) -> SessionSettings:
        save_settings(new_settings, settings_path)
        return new_settings

    @router.get("/agents")
    async def list_agents() -> list[dict[str, Any]]:
        registry = load_agents(agents_dir, include_disabled=True)
        return [agent.model_dump() for agent in registry.agents]

    @router.patch("/agents/{agent_id}")
    async def toggle_agent(agent_id: str, body: ToggleAgentRequest) -> dict[str, Any]:
        for path in sorted(agents_dir.glob("*.y*ml")):
            if path.name.startswith("_"):
                continue
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("id") == agent_id:
                data["enabled"] = body.enabled
                path.write_text(
                    yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
                    encoding="utf-8",
                )
                return data
        raise HTTPException(status_code=404, detail=f"Agent '{agent_id}' not found")

    @router.get("/tasks")
    async def list_tasks() -> list[dict[str, Any]]:
        return workspace.list_task_logs()

    @router.post("/tasks")
    async def create_task(body: CreateTaskRequest) -> dict[str, str]:
        runtime = manager.start_session(body.prompt, body.settings)
        return {"session_id": runtime.session_id}

    @router.get("/tasks/stream/{session_id}")
    async def stream_task(session_id: str) -> StreamingResponse:
        runtime = manager.sessions.get(session_id)
        if runtime is None:
            raise HTTPException(status_code=404, detail="Session not found")

        async def event_generator() -> Any:
            queue: asyncio.Queue[Optional[TaskEvent]] = asyncio.Queue()
            for past_event in list(runtime.events):
                payload_json = json.dumps(past_event.model_dump(), ensure_ascii=False)
                yield f"event: {past_event.type}\ndata: {payload_json}\n\n"

            if runtime.done:
                return

            runtime.queues.append(queue)
            try:
                while True:
                    item = await queue.get()
                    if item is None:
                        break
                    payload_json = json.dumps(item.model_dump(), ensure_ascii=False)
                    yield f"event: {item.type}\ndata: {payload_json}\n\n"
            finally:
                if queue in runtime.queues:
                    runtime.queues.remove(queue)

        return StreamingResponse(event_generator(), media_type="text/event-stream")

    @router.post("/tasks/{session_id}/human-message")
    async def post_human_message(
        session_id: str, body: HumanMessageRequest
    ) -> dict[str, str]:
        try:
            await manager.submit_human_message(session_id, body.content)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"status": "delivered"}

    @router.get("/tasks/{task_id}/log", response_model=TaskLog)
    async def get_task_log(task_id: str) -> TaskLog:
        try:
            return workspace.load_task_log(task_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/tasks/{task_id}/files")
    async def get_task_files(task_id: str) -> dict[str, str]:
        try:
            task_dir = workspace.get_task_dir(task_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return workspace.read_task_files(task_dir)

    @router.get("/tasks/{task_id}/zip")
    async def download_task_zip(task_id: str) -> Response:
        try:
            task_dir = workspace.get_task_dir(task_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        zip_bytes = workspace.export_task_zip(task_dir)
        filename = f"{task_dir.name}.zip"
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @router.get("/demo-log", response_model=TaskLog)
    async def get_demo_log(lang: str = Query(default="bn")) -> TaskLog:
        return build_demo_task_log(lang=lang)

    @router.delete("/tasks/{task_id}")
    async def delete_task(task_id: str) -> dict[str, str]:
        try:
            deleted = workspace.delete_task(task_id)
        except SecurityError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Task '{task_id}' not found")
        return {"status": "deleted", "task_id": task_id}

    return router
