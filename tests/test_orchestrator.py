"""End-to-end deterministic tests for CodeCouncilOrchestrator."""

import json
from pathlib import Path
import pytest

from app.core.agent_loader import AgentRegistry, load_agents
from app.core.config_loader import LLMEnvConfig
from app.core.llm_router import LLMRouter
from app.core.orchestrator import CodeCouncilOrchestrator, aggregate_democratic_votes
from app.core.workspace import WorkspaceManager
from app.schemas import AgentConfig, DemocraticVote, SessionSettings


def _make_agent(
    agent_id: str,
    name: str,
    badge: str,
    role_type: str = "language",
    color: str = "#3776AB",
) -> AgentConfig:
    return AgentConfig(
        id=agent_id,
        name=name,
        badge=badge,
        enabled=True,
        avatar_color=color,
        role_type=role_type,  # type: ignore[arg-type]
        role_category="Tech",
        personality="Focused",
        strengths=["Clean code"],
        weaknesses=["None"],
        debate_style="Direct",
    )


def _base_registry() -> AgentRegistry:
    return AgentRegistry(
        [
            _make_agent("lang_js_ts", "JavaScript", "JS", "language", "#F7DF1E"),
            _make_agent("infra_sql", "SQL", "SQL", "infra", "#336791"),
            _make_agent("meta_architect", "Lead System Architect", "ARCH", "architect", "#6366F1"),
            _make_agent("meta_qa", "QA & Code Reviewer", "QA", "qa", "#10B981"),
        ]
    )


@pytest.mark.asyncio
async def test_democratic_with_dynamic_guest_summoning_and_reply_quote(tmp_path: Path) -> None:
    call_log: list[str] = []

    async def mock_gemini(model: str, sys_p: str, usr_p: str, as_json: bool) -> str:
        call_log.append(sys_p[:40])

        # Guest persona generation
        if "Summoned Technology: MongoDB" in usr_p:
            return json.dumps(
                {
                    "id": "guest_mongodb",
                    "name": "MongoDB",
                    "badge": "MDB",
                    "enabled": True,
                    "avatar_color": "#47A248",
                    "role_type": "infra",
                    "role_category": "NoSQL Document DB",
                    "personality": "Flexible JSON lover",
                    "strengths": ["Flexible schemas"],
                    "weaknesses": ["No strict joins"],
                    "debate_style": "Modern, pragmatic",
                }
            )

        # QA Review
        if "You are QA & Code Reviewer" in sys_p:
            return json.dumps(
                {
                    "passed": True,
                    "issues": [],
                    "run_guide_md": "# Run\nOpen app.js with Node.",
                }
            )

        # Code generation
        if "Write clean, complete, production-ready code" in sys_p:
            if "lang_js_ts" in sys_p:
                return json.dumps(
                    {
                        "agent_id": "lang_js_ts",
                        "files": [{"path": "app.js", "content": "console.log('chat');"}],
                    }
                )
            return json.dumps(
                {
                    "agent_id": "guest_mongodb",
                    "files": [{"path": "db.json", "content": '{"collection": "messages"}'}],
                }
            )

        # Democratic voting
        if "now vote objectively" in sys_p:
            voter = "lang_js_ts"
            if "id: infra_sql" in sys_p:
                voter = "infra_sql"
            elif "id: guest_mongodb" in sys_p:
                voter = "guest_mongodb"
            return json.dumps(
                {
                    "voter_id": voter,
                    "self_needed": voter != "infra_sql",
                    "recommended_stack": ["lang_js_ts", "guest_mongodb"],
                    "proposed_roles": {
                        "lang_js_ts": ["app.js"],
                        "guest_mongodb": ["db.json"],
                    },
                    "reason": "JS + MongoDB fits flexible chat documents.",
                }
            )

        # Debate turns
        if "Round 1 (Pitching)" in usr_p:
            if "You are SQL" in sys_p:
                return json.dumps(
                    {
                        "content": "JSON চ্যাটের জন্য MongoDB ডাকা দরকার!",
                        "reply_to_message_id": None,
                        "summon_tech": "MongoDB",
                    }
                )
            return json.dumps(
                {
                    "content": "আমি Node.js দিয়ে রিয়েল-টাইম সার্ভার বানাব!",
                    "reply_to_message_id": None,
                    "summon_tech": None,
                }
            )

        # Round 2 with ReplyQuote
        if "You are MongoDB" in sys_p:
            return json.dumps(
                {
                    "content": "ডাকার জন্য ধন্যবাদ, আমি স্কিমা ছাড়াই রেডি!",
                    "reply_to_message_id": "msg-2",
                    "summon_tech": None,
                }
            )
        return json.dumps(
            {
                "content": "চলবে, MongoDB-র সাথেই কাজ করব!",
                "reply_to_message_id": "msg-1",
                "summon_tech": None,
            }
        )

    settings = SessionSettings(
        decision_mode="democratic",
        human_participation="autonomous",
        allow_dynamic_summon=True,
        auto_save_guests=False,
        turn_delay_seconds=0.0,
    )
    router = LLMRouter(
        env_config=LLMEnvConfig(default_provider="gemini", default_model="gemini-2.5-flash"),
        turn_delay_seconds=0.0,
        provider_overrides={"gemini": mock_gemini},
    )
    wm = WorkspaceManager(projects_dir=tmp_path / "projects", logs_dir=tmp_path / "logs")
    orch = CodeCouncilOrchestrator(router, _base_registry(), wm, settings)

    events = [ev async for ev in orch.run_task("Build a realtime chat app")]
    event_types = [e.type for e in events]

    assert "guest_joined" in event_types
    assert "vote" in event_types
    assert "team_plan" in event_types
    assert "file_written" in event_types
    assert "qa_report" in event_types
    assert event_types[-1] == "task_completed"

    guest_event = next(e for e in events if e.type == "guest_joined")
    assert guest_event.payload["agent"]["name"] == "MongoDB"
    assert guest_event.payload["saved_to_disk"] is False

    mongo_r2 = next(
        e for e in events
        if e.type == "message" and e.payload["sender_id"] == "guest_mongodb"
    )
    assert mongo_r2.payload["reply_to"] is not None
    assert mongo_r2.payload["reply_to"]["sender_id"] == "infra_sql"

    saved_log = wm.load_task_log("01")
    assert saved_log.status == "completed"
    assert saved_log.team_plan is not None
    assert {s.agent_id for s in saved_log.team_plan.selected_agents} == {
        "lang_js_ts",
        "guest_mongodb",
    }

    task_dir = wm.get_task_dir("01")
    files = wm.read_task_files(task_dir)
    assert "app.js" in files
    assert "db.json" in files
    assert "RUN_GUIDE.md" in files


@pytest.mark.asyncio
async def test_moderated_with_interactive_human_and_auto_save_guest(tmp_path: Path) -> None:
    async def mock_gemini(model: str, sys_p: str, usr_p: str, as_json: bool) -> str:
        if "Summoned Technology: Firebase" in usr_p:
            return json.dumps(
                {
                    "id": "guest_firebase",
                    "name": "Firebase",
                    "badge": "FB",
                    "enabled": True,
                    "avatar_color": "#FFCA28",
                    "role_type": "infra",
                    "role_category": "BaaS",
                    "personality": "Instant backend",
                    "strengths": ["Auth"],
                    "weaknesses": ["Vendor lock-in"],
                    "debate_style": "Quick",
                }
            )
        if "You are Lead System Architect" in sys_p:
            assert "No database, keep it browser-only!" in usr_p
            return json.dumps(
                {
                    "decision_mode": "moderated",
                    "task_summary": "Browser-only app per user instruction",
                    "selected_agents": [
                        {
                            "agent_id": "lang_js_ts",
                            "assigned_role": "Browser logic",
                            "files": ["index.js"],
                        }
                    ],
                    "benched_agents": [
                        {"agent_id": "infra_sql", "reason": "User requested browser-only."}
                    ],
                }
            )
        if "Write clean, complete, production-ready code" in sys_p:
            return json.dumps(
                {
                    "agent_id": "lang_js_ts",
                    "files": [{"path": "index.js", "content": "alert('hi');"}],
                }
            )
        if "You are QA & Code Reviewer" in sys_p:
            return json.dumps({"passed": True, "issues": [], "run_guide_md": "Run index.js"})
        if "Round 1 (Pitching)" in usr_p and "You are JavaScript" in sys_p:
            return json.dumps(
                {
                    "content": "Let's summon Firebase just in case!",
                    "reply_to_message_id": None,
                    "summon_tech": "Firebase",
                }
            )
        return json.dumps(
            {"content": "Ready to build.", "reply_to_message_id": None, "summon_tech": None}
        )

    async def human_cb(round_num: int) -> str:
        return "No database, keep it browser-only!"

    agents_dir = tmp_path / "agents"
    settings = SessionSettings(
        decision_mode="moderated",
        human_participation="interactive",
        max_debate_rounds=1,
        allow_dynamic_summon=True,
        auto_save_guests=True,
        turn_delay_seconds=0.0,
    )
    router = LLMRouter(
        env_config=LLMEnvConfig(default_provider="gemini", default_model="gemini-2.5-flash"),
        turn_delay_seconds=0.0,
        provider_overrides={"gemini": mock_gemini},
    )
    wm = WorkspaceManager(projects_dir=tmp_path / "projects", logs_dir=tmp_path / "logs")
    orch = CodeCouncilOrchestrator(
        router, _base_registry(), wm, settings, agents_dir=agents_dir
    )

    events = [ev async for ev in orch.run_task("Simple browser widget", human_input_provider=human_cb)]
    human_msgs = [e for e in events if e.type == "message" and e.payload["is_human"] is True]
    assert len(human_msgs) == 1
    assert human_msgs[0].payload["content"] == "No database, keep it browser-only!"

    # Verify auto_save_guests wrote a valid YAML loadable by agent_loader
    saved_guest_yaml = agents_dir / "firebase.yaml"
    assert saved_guest_yaml.exists()
    reloaded = load_agents(agents_dir)
    assert reloaded.get_by_id("guest_firebase") is not None


def test_aggregate_democratic_votes_tally_and_bench() -> None:
    agents = [
        _make_agent("lang_python", "Python", "PY"),
        _make_agent("lang_js_ts", "JS", "JS"),
        _make_agent("lang_rust", "Rust", "RS"),
    ]
    votes = [
        DemocraticVote(
            voter_id="lang_python",
            self_needed=True,
            recommended_stack=["lang_python", "lang_js_ts"],
            proposed_roles={"lang_python": ["api.py"], "lang_js_ts": ["app.js"]},
            reason="Fast stack",
        ),
        DemocraticVote(
            voter_id="lang_rust",
            self_needed=False,
            recommended_stack=["lang_python"],
            proposed_roles={"lang_python": ["main.py"]},
            reason="Rust is overkill",
        ),
    ]
    plan = aggregate_democratic_votes(votes, agents, "Simple API")
    assert [s.agent_id for s in plan.selected_agents] == ["lang_python", "lang_js_ts"]
    assert plan.selected_agents[0].files == ["api.py", "main.py"]
    assert [b.agent_id for b in plan.benched_agents] == ["lang_rust"]
