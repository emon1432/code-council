"""Tests for prompt builders and multi-language instructions."""

from app.core.prompts import (
    build_architect_prompts,
    build_codegen_prompts,
    build_debate_prompts,
    build_democratic_vote_prompts,
    build_guest_persona_prompts,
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
        strengths=["FastAPI"],
        weaknesses=["Slow math"],
        debate_style="Witty",
    )


def test_language_instructions() -> None:
    assert "Bengali" in get_language_instruction("bn")
    assert "English" in get_language_instruction("en")
    assert "es" in get_language_instruction("es")


def test_debate_and_helper_prompts() -> None:
    py = _agent()
    settings = SessionSettings(chat_language="bn", allow_dynamic_summon=True)

    sys1, usr1 = build_debate_prompts(py, "Build API", 1, [], settings, ["Python", "SQL"])
    assert "Round 1 (Pitching)" in usr1
    assert "summon_tech" in sys1
    assert "Bengali" in sys1

    msg1 = ChatMessage(
        id="msg-1",
        round=1,
        sender_id="lang_python",
        sender_name="Python",
        badge="PY",
        avatar_color="#3776AB",
        content="FastAPI is great!",
        timestamp="2026-12-27T12:00:00Z",
    )
    sys2, usr2 = build_debate_prompts(py, "Build API", 2, [msg1], settings, ["Python", "SQL"])
    assert "Round 2+" in usr2
    assert "[msg-1]" in usr2
    assert "reply_to_message_id" in sys2

    gsys, gusr = build_guest_persona_prompts("MongoDB", "Realtime chat")
    assert "guest_" in gsys
    assert "MongoDB" in gusr

    vsys, vusr = build_democratic_vote_prompts(py, "Build API", [msg1], [py], settings)
    assert "recommended_stack" in vsys
    assert "lang_python" in vusr

    arch = _agent("meta_architect", "Lead System Architect")
    asys, _ = build_architect_prompts(arch, "Build API", [msg1], [py], settings)
    assert '"decision_mode": "moderated"' in asys

    plan = TeamPlan(
        decision_mode="democratic",
        task_summary="Build API",
        selected_agents=[
            SelectedAgentPlan(agent_id="lang_python", assigned_role="API", files=["main.py"])
        ],
    )
    csys, cusr = build_codegen_prompts(py, "Build API", plan, plan.selected_agents[0], {})
    assert "standard English" in csys
    assert "main.py" in cusr

    qa = _agent("meta_qa", "QA Reviewer")
    qsys, qusr = build_qa_prompts(qa, "Build API", plan, {"main.py": "print('hi')"}, settings)
    assert "run_guide_md" in qsys
    assert "main.py" in qusr
