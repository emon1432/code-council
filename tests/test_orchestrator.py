"""End-to-end deterministic tests for natural multi-turn group chat orchestrator."""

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
        debate_style="Direct",
    )


def _base_registry() -> AgentRegistry:
    return AgentRegistry(
        [
            _make_agent("lang_js_ts", "JavaScript", "JS", "language", "#F7DF1E"),
            _make_agent("lang_python", "Python", "PY", "language", "#3776AB"),
            _make_agent("lang_rust", "Rust", "RS", "language", "#DEA584"),
            _make_agent("infra_sql", "SQL", "SQL", "infra", "#336791"),
            _make_agent("meta_qa", "QA & Code Reviewer", "QA", "qa", "#10B981"),
        ]
    )


@pytest.mark.asyncio
async def test_greeting_intent_emits_user_bubble_and_skips_code(tmp_path: Path) -> None:
    async def mock_gemini(model: str, sys_p: str, usr_p: str, as_json: bool) -> str:
        if "smart group-chat router" in sys_p:
            return json.dumps(
                {
                    "intent": "greeting",
                    "relevant_agent_ids": ["lang_python", "lang_js_ts"],
                    "opening_speaker_id": "lang_python",
                }
            )
        return json.dumps(
            {
                "content": "হ্যালো ভাই! বলো কী বানাবে আজকে?",
                "reply_to_message_id": None,
                "next_speaker_id": None,
                "summon_tech": None,
            }
        )

    router = LLMRouter(
        env_config=LLMEnvConfig(default_provider="gemini", default_model="gemini-3.5-flash-lite"),
        turn_delay_seconds=0.0,
        provider_overrides={"gemini": mock_gemini},
    )
    wm = WorkspaceManager(conversations_dir=tmp_path / "conversations")
    orch = CodeCouncilOrchestrator(router, _base_registry(), wm, SessionSettings(turn_delay_seconds=0.0))

    events = [ev async for ev in orch.run_task("হ্যালো")]
    types = [e.type for e in events]
    msgs = [e.payload for e in events if e.type == "message"]

    assert msgs[0]["is_human"] is True
    assert msgs[0]["content"] == "হ্যালো"
    assert len(msgs) == 3  # 1 human + 2 agent replies
    assert "vote" not in types
    assert "team_plan" not in types
    assert "file_written" not in types
    assert types[-1] == "task_completed"


@pytest.mark.asyncio
async def test_plan_and_discuss_then_build_now_in_same_conversation(tmp_path: Path) -> None:
    async def mock_gemini(model: str, sys_p: str, usr_p: str, as_json: bool) -> str:
        if "smart group-chat router" in sys_p:
            if "শুরু করো" in usr_p:
                return json.dumps(
                    {
                        "intent": "build_now",
                        "relevant_agent_ids": ["lang_python", "infra_sql"],
                        "opening_speaker_id": "lang_python",
                    }
                )
            return json.dumps(
                {
                    "intent": "plan_and_discuss",
                    "relevant_agent_ids": ["lang_python", "infra_sql", "lang_rust"],
                    "opening_speaker_id": "lang_python",
                }
            )
        if "Write clean, complete, production-ready code" in sys_p:
            if "lang_python" in sys_p:
                return "<<<FILE: app.py>>>\nprint('School App')\n<<<END_FILE>>>"
            return "<<<FILE: schema.sql>>>\nCREATE TABLE students(id INT);\n<<<END_FILE>>>"
        if "You are QA & Code Reviewer" in sys_p:
            return json.dumps({"passed": True, "issues": [], "run_guide_md": "Run app.py"})
        if "vote objectively" in sys_p:
            return json.dumps(
                {
                    "voter_id": "lang_python",
                    "self_needed": True,
                    "recommended_stack": ["lang_python", "infra_sql"],
                    "proposed_roles": {"lang_python": ["app.py"], "infra_sql": ["schema.sql"]},
                    "reason": "Clean school backend + SQLite schema",
                }
            )
        if "You are Python" in sys_p:
            return json.dumps(
                {
                    "content": "স্কুলের জন্য নীল-সাদা ড্যাশবোর্ড আর Admin/Teacher/Student রোল রাখব, SQL টেবিল বলো?",
                    "reply_to_message_id": None,
                    "next_speaker_id": "lang_rust",
                    "summon_tech": None,
                }
            )
        if "You are Rust" in sys_p:
            return json.dumps(
                {
                    "content": "স্কুল অ্যাপে আমি ওভারকিল, Python + SQL-ই সেরা হবে!",
                    "reply_to_message_id": "msg-2",
                    "next_speaker_id": None,
                    "summon_tech": None,
                }
            )
        return json.dumps(
            {
                "content": "Students, Attendance আর Fees টেবিল রাখব—ডিজাইন কি ঠিক আছে?",
                "reply_to_message_id": None,
                "next_speaker_id": None,
                "summon_tech": None,
            }
        )

    router = LLMRouter(
        env_config=LLMEnvConfig(default_provider="gemini", default_model="gemini-3.5-flash-lite"),
        turn_delay_seconds=0.0,
        provider_overrides={"gemini": mock_gemini},
    )
    wm = WorkspaceManager(conversations_dir=tmp_path / "conversations")
    orch = CodeCouncilOrchestrator(router, _base_registry(), wm, SessionSettings(turn_delay_seconds=0.0))

    # Turn 1: User proposes School Management System -> agents discuss design/UX/schema, NO premature code!
    ev1 = [ev async for ev in orch.run_task("একটা স্কুল ম্যানেজমেন্ট সিস্টেম বানাতে হবে")]
    t1 = [e.type for e in ev1]
    msgs1 = [e.payload for e in ev1 if e.type == "message"]
    assert "file_written" not in t1
    assert "vote" not in t1
    assert msgs1[1]["sender_id"] == "lang_python"
    assert msgs1[2]["sender_id"] == "lang_rust"  # organic handoff via next_speaker_id

    # Turn 2: User confirms in the SAME conversation ("01") -> consensus & codegen!
    ev2 = [ev async for ev in orch.run_task("হ্যাঁ ঠিক আছে, শুরু করো", existing_task_id="01")]
    t2 = [e.type for e in ev2]
    assert "vote" in t2
    assert "team_plan" in t2
    assert "file_written" in t2
    assert "qa_report" in t2
    assert len(wm.list_task_logs()) == 1
    files = wm.read_task_files(wm.get_task_dir("01"))
    assert "app.py" in files
    assert "schema.sql" in files


@pytest.mark.asyncio
async def test_dynamic_guest_summoning_and_auto_save(tmp_path: Path) -> None:
    async def mock_gemini(model: str, sys_p: str, usr_p: str, as_json: bool) -> str:
        if "smart group-chat router" in sys_p:
            return json.dumps(
                {
                    "intent": "build_now",
                    "relevant_agent_ids": ["lang_js_ts", "infra_sql"],
                    "opening_speaker_id": "infra_sql",
                }
            )
        if "Summoned Technology: MongoDB" in usr_p:
            return json.dumps(
                {
                    "id": "guest_mongodb",
                    "name": "MongoDB",
                    "badge": "MDB",
                    "enabled": True,
                    "avatar_color": "#47A248",
                    "role_type": "infra",
                    "role_category": "NoSQL",
                    "personality": "JSON document fan",
                    "official_docs": ["https://www.mongodb.com/docs/"],
                    "debate_style": "Modern",
                }
            )
        if "Write clean, complete, production-ready code" in sys_p:
            if "guest_mongodb" in sys_p:
                return "<<<FILE: db.json>>>\n{}\n<<<END_FILE>>>"
            return "<<<FILE: app.js>>>\nconsole.log('ok');\n<<<END_FILE>>>"
        if "You are QA & Code Reviewer" in sys_p:
            return json.dumps({"passed": True, "issues": [], "run_guide_md": "Run app.js"})
        if "vote objectively" in sys_p:
            return json.dumps(
                {
                    "voter_id": "lang_js_ts",
                    "self_needed": True,
                    "recommended_stack": ["lang_js_ts", "guest_mongodb"],
                    "proposed_roles": {"lang_js_ts": ["app.js"], "guest_mongodb": ["db.json"]},
                    "reason": "JS + MongoDB",
                }
            )
        if "You are SQL" in sys_p:
            return json.dumps(
                {
                    "content": "JSON চ্যাটের জন্য MongoDB-কে ডাকছি!",
                    "reply_to_message_id": None,
                    "next_speaker_id": None,
                    "summon_tech": "MongoDB",
                }
            )
        return json.dumps(
            {
                "content": "দারুণ, একসাথে বানাই!",
                "reply_to_message_id": None,
                "next_speaker_id": None,
                "summon_tech": None,
            }
        )

    agents_dir = tmp_path / "agents"
    router = LLMRouter(
        env_config=LLMEnvConfig(default_provider="gemini", default_model="gemini-3.5-flash-lite"),
        turn_delay_seconds=0.0,
        provider_overrides={"gemini": mock_gemini},
    )
    wm = WorkspaceManager(conversations_dir=tmp_path / "conversations")
    settings = SessionSettings(allow_dynamic_summon=True, auto_save_guests=True, turn_delay_seconds=0.0)
    orch = CodeCouncilOrchestrator(router, _base_registry(), wm, settings, agents_dir=agents_dir)

    events = [ev async for ev in orch.run_task("Build a realtime chat app now")]
    assert any(e.type == "guest_joined" for e in events)
    assert (agents_dir / "mongodb.yaml").exists()
    assert load_agents(agents_dir).get_by_id("guest_mongodb") is not None


def test_aggregate_democratic_votes_blocks_lone_self_vote() -> None:
    agents = [
        _make_agent("lang_html_css", "HTML", "UI"),
        _make_agent("lang_js_ts", "JS", "JS"),
        _make_agent("lang_python", "Python", "PY"),
        _make_agent("lang_cpp", "C++", "C++"),
    ]
    votes = [
        DemocraticVote(
            voter_id="lang_js_ts",
            self_needed=True,
            recommended_stack=["lang_js_ts", "lang_html_css"],
            proposed_roles={"lang_js_ts": ["game.js"], "lang_html_css": ["index.html"]},
            reason="Browser stack",
        ),
        DemocraticVote(
            voter_id="lang_html_css",
            self_needed=True,
            recommended_stack=["lang_html_css", "lang_js_ts"],
            proposed_roles={"lang_html_css": ["index.html"], "lang_js_ts": ["game.js"]},
            reason="Browser stack",
        ),
        DemocraticVote(
            voter_id="lang_cpp",
            self_needed=False,
            recommended_stack=["lang_js_ts", "lang_html_css"],
            proposed_roles={"lang_js_ts": ["game.js"], "lang_html_css": ["index.html"]},
            reason="Zero overhead",
        ),
        DemocraticVote(
            voter_id="lang_python",
            self_needed=True,
            recommended_stack=["lang_python"],
            proposed_roles={"lang_python": ["game.py"]},
            reason="Lone self vote",
        ),
    ]
    plan = aggregate_democratic_votes(votes, agents, "2D Snake")
    assert [s.agent_id for s in plan.selected_agents] == ["lang_html_css", "lang_js_ts"]
    assert {b.agent_id for b in plan.benched_agents} == {"lang_python", "lang_cpp"}
