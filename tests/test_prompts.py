"""Tests for prompt builders: intent routing, casual reply, product-first debate, and codegen."""

from app.core.prompts import (
    build_casual_reply_prompts,
    build_codegen_prompts,
    build_debate_prompts,
    build_democratic_vote_prompts,
    build_guest_persona_prompts,
    build_intent_router_prompts,
    build_qa_prompts,
    get_language_instruction,
)
from app.schemas import (
    AgentConfig,
    ChatMessage,
    SelectedAgentPlan,
    SessionSettings,
    TeamPlan,
)


def _agent(agent_id: str = "lang_python", name: str = "Python") -> AgentConfig:
    return AgentConfig(
        id=agent_id,
        name=name,
        badge="PY",
        enabled=True,
        avatar_color="#3776AB",
        role_type="language",
        role_category="Backend",
        personality="Chill",
        official_docs=["https://docs.python.org/3/"],
        debate_style="Witty",
    )


def test_language_instructions() -> None:
    assert "Bengali" in get_language_instruction("bn")
    assert "English" in get_language_instruction("en")
    assert "es" in get_language_instruction("es")


def test_intent_casual_and_product_first_debate_prompts() -> None:
    py = _agent()
    sql = _agent("infra_sql", "SQL")
    settings = SessionSettings(chat_language="bn", allow_dynamic_summon=True)

    isys, iusr = build_intent_router_prompts("একটা স্কুল ম্যানেজমেন্ট সিস্টেম", [py, sql])
    assert '"greeting"' in isys
    assert '"plan_and_discuss"' in isys
    assert '"build_now"' in isys
    assert "lang_python" in iusr

    csys, cusr = build_casual_reply_prompts(py, "হ্যালো", [], settings)
    assert "MAX 15 words" in csys
    assert "NEVER include URLs" in csys
    assert "হ্যালো" in cusr

    sys1, usr1 = build_debate_prompts(
        py, "School Management System", 1, [], settings, [py, sql], is_final_planning_turn=True
    )
    assert "15-30 words MAX" in sys1
    assert "color palette" in sys1
    assert "NEVER include URLs" in sys1
    assert "next_speaker_id" in sys1
    assert "asking the user" in sys1
    assert "https://docs.python.org/3/" not in sys1
    assert "School Management System" in usr1


def test_helper_and_codegen_prompts() -> None:
    py = _agent()
    settings = SessionSettings(chat_language="bn")
    msg1 = ChatMessage(
        id="msg-1",
        round=1,
        sender_id="lang_python",
        sender_name="Python",
        badge="PY",
        avatar_color="#3776AB",
        content="FastAPI ফাস্ট হবে!",
        timestamp="2026-12-27T12:00:00Z",
    )

    gsys, gusr = build_guest_persona_prompts("MongoDB", "Realtime chat")
    assert "guest_" in gsys
    assert "MongoDB" in gusr

    vsys, vusr = build_democratic_vote_prompts(py, "Build API", [msg1], [py], settings)
    assert "recommended_stack" in vsys
    assert "lang_python" in vusr

    plan = TeamPlan(
        decision_mode="consensus",
        task_summary="Build API",
        selected_agents=[
            SelectedAgentPlan(agent_id="lang_python", assigned_role="API", files=["main.py"])
        ],
    )
    code_sys, code_usr = build_codegen_prompts(py, "Build API", plan, plan.selected_agents[0], {})
    assert "Official Docs Reference: https://docs.python.org/3/" in code_sys
    assert "<<<FILE:" in code_sys
    assert "standard English" in code_sys
    assert "main.py" in code_usr

    qa = _agent("meta_qa", "QA Reviewer")
    qsys, qusr = build_qa_prompts(qa, "Build API", plan, {"main.py": "print('hi')"}, settings)
    assert "run_guide_md" in qsys
    assert "main.py" in qusr
