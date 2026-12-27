"""Integration tests for FastAPI endpoints, SSE streaming, Demo Log, and UI locales."""

import io
import json
import shutil
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config_loader import LLMEnvConfig
from app.core.llm_router import LLMRouter
from app.core.workspace import WorkspaceManager
from app.main import create_app


def _setup_test_app(tmp_path: Path) -> TestClient:
    agents_dir = tmp_path / "agents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    real_agents = Path(__file__).resolve().parent.parent / "agents"
    for yaml_file in real_agents.glob("*.yaml"):
        shutil.copy(yaml_file, agents_dir / yaml_file.name)

    settings_path = tmp_path / "settings.yaml"
    settings_path.write_text(
        'chat_language: "bn"\nui_language: "en"\nturn_delay_seconds: 0\n',
        encoding="utf-8",
    )

    async def mock_gemini(model: str, sys_p: str, usr_p: str, as_json: bool) -> str:
        if "smart group-chat router" in sys_p:
            return json.dumps(
                {
                    "intent": "build_now",
                    "relevant_agent_ids": ["lang_html_css"],
                    "opening_speaker_id": "lang_html_css",
                }
            )
        if "You are QA & Code Reviewer" in sys_p:
            return json.dumps({"passed": True, "issues": [], "run_guide_md": "# Run\nOpen index.html"})
        if "Write clean, complete, production-ready code" in sys_p:
            return json.dumps(
                {
                    "agent_id": "lang_html_css",
                    "files": [{"path": "index.html", "content": "<h1>Hello</h1>"}],
                }
            )
        if "vote objectively" in sys_p:
            return json.dumps(
                {
                    "voter_id": "lang_html_css",
                    "self_needed": True,
                    "recommended_stack": ["lang_html_css"],
                    "proposed_roles": {"lang_html_css": ["index.html"]},
                    "reason": "HTML is enough.",
                }
            )
        return json.dumps(
            {"content": "আমি HTML/CSS দিয়েই সুন্দর UI বানিয়ে দেব!", "reply_to_message_id": None, "summon_tech": None}
        )

    def router_factory(_settings) -> LLMRouter:
        return LLMRouter(
            env_config=LLMEnvConfig(default_provider="gemini", default_model="gemini-2.5-flash"),
            turn_delay_seconds=0.0,
            provider_overrides={"gemini": mock_gemini},
        )

    wm = WorkspaceManager(conversations_dir=tmp_path / "conversations")
    app = create_app(
        workspace=wm,
        agents_dir=agents_dir,
        settings_path=settings_path,
        router_factory=router_factory,
    )
    return TestClient(app)


def test_ui_locales_and_health(tmp_path: Path) -> None:
    client = _setup_test_app(tmp_path)

    r_home = client.get("/")
    assert r_home.status_code == 200
    assert "CodeCouncil" in r_home.text
    assert "devicon.min.css" in r_home.text
    assert "/static/js/app.js" in r_home.text
    assert "/static/css/studio.css" in r_home.text
    assert client.get("/static/js/app.js").status_code == 200
    assert client.get("/static/css/studio.css").status_code == 200

    r_bn = client.get("/static/locales/bn.json")
    assert r_bn.status_code == 200
    assert "app_title" in r_bn.json()

    r_en = client.get("/static/locales/en.json")
    assert r_en.status_code == 200
    assert r_en.json()["app_title"] == "CodeCouncil"

    assert client.get("/api/health").json() == {"status": "ok"}


def test_settings_agents_and_demo_log(tmp_path: Path) -> None:
    client = _setup_test_app(tmp_path)

    s = client.get("/api/settings").json()
    assert s["ui_language"] == "en"
    s["chat_language"] = "en"
    updated = client.put("/api/settings", json=s).json()
    assert updated["chat_language"] == "en"

    agents = client.get("/api/agents").json()
    assert len(agents) == 13
    assert all(len(a["official_docs"]) >= 1 for a in agents)
    assert all("icon" in a for a in agents)

    demo_bn = client.get("/api/demo-log?lang=bn").json()
    assert demo_bn["task_id"] == "demo"
    assert any(e["type"] == "guest_joined" for e in demo_bn["events"])

    demo_en = client.get("/api/demo-log?lang=en").json()
    assert demo_en["settings"]["chat_language"] == "en"


def test_live_sse_task_flow_files_and_zip(tmp_path: Path) -> None:
    client = _setup_test_app(tmp_path)

    res = client.post("/api/tasks", json={"prompt": "Build a simple hello page"})
    assert res.status_code == 200
    session_id = res.json()["session_id"]

    with client.stream("GET", f"/api/tasks/stream/{session_id}") as stream_res:
        assert stream_res.status_code == 200
        body = "".join(stream_res.iter_text())

    assert "event: task_started" in body
    assert "event: message" in body
    assert "event: team_plan" in body
    assert "event: file_written" in body
    assert "event: task_completed" in body

    tasks = client.get("/api/tasks").json()
    assert len(tasks) == 1
    assert tasks[0]["task_id"] == "01"

    log = client.get("/api/tasks/01/log").json()
    assert log["status"] == "completed"

    files = client.get("/api/tasks/01/files").json()
    assert files["index.html"] == "<h1>Hello</h1>"
    assert "RUN_GUIDE.md" in files

    zip_res = client.get("/api/tasks/01/zip")
    assert zip_res.status_code == 200
    with zipfile.ZipFile(io.BytesIO(zip_res.content), "r") as zf:
        assert "index.html" in zf.namelist()

    del_res = client.delete("/api/tasks/01")
    assert del_res.status_code == 200
    assert del_res.json() == {"status": "deleted", "task_id": "01"}
    assert client.get("/api/tasks").json() == []
    assert client.delete("/api/tasks/99").status_code == 404


def test_continue_existing_conversation_via_api(tmp_path: Path) -> None:
    client = _setup_test_app(tmp_path)

    res1 = client.post("/api/tasks", json={"prompt": "Build a hello page"})
    sid1 = res1.json()["session_id"]
    with client.stream("GET", f"/api/tasks/stream/{sid1}") as s1:
        "".join(s1.iter_text())

    res2 = client.post(
        "/api/tasks",
        json={"prompt": "Add a subtitle to index.html", "task_id": "01"},
    )
    sid2 = res2.json()["session_id"]
    with client.stream("GET", f"/api/tasks/stream/{sid2}") as s2:
        body2 = "".join(s2.iter_text())

    assert '"continuing": true' in body2
    tasks = client.get("/api/tasks").json()
    assert len(tasks) == 1
    assert tasks[0]["task_id"] == "01"
