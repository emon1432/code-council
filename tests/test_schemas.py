"""Tests for Pydantic v2 schemas in app/schemas.py."""

import pytest
from pydantic import ValidationError

from app.schemas import (
    BenchedAgent,
    ChatMessage,
    CodeGenOutput,
    DemocraticVote,
    GeneratedFile,
    QAReport,
    ReplyQuote,
    SelectedAgentPlan,
    SessionSettings,
    TaskEvent,
    TaskLog,
    TeamPlan,
)


def test_session_settings_defaults_and_validation() -> None:
    settings = SessionSettings()
    assert settings.decision_mode == "democratic"
    assert settings.human_participation == "autonomous"
    assert settings.chat_language == "bn"
    assert settings.ui_language == "bn"
    assert settings.max_debate_rounds == 2

    with pytest.raises(ValidationError):
        SessionSettings(decision_mode="invalid")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        SessionSettings(max_debate_rounds=10)


def test_chat_message_with_reply_quote() -> None:
    quote = ReplyQuote(
        message_id="msg-1",
        sender_id="lang_cpp",
        sender_name="C++",
        snippet="৬০ FPS লজিক আমার চেয়ে ফাস্ট কেউ চালাতে পারবে না!",
    )
    msg = ChatMessage(
        id="msg-2",
        round=2,
        sender_id="lang_rust",
        sender_name="Rust",
        badge="RS",
        avatar_color="#DEA584",
        content="segfault ছাড়াই আমি ৬০ FPS দেব!",
        reply_to=quote,
        timestamp="2026-12-27T11:30:00Z",
    )
    assert msg.reply_to is not None
    assert msg.reply_to.sender_id == "lang_cpp"
    assert msg.is_human is False


def test_task_log_round_trip_json() -> None:
    plan = TeamPlan(
        decision_mode="democratic",
        task_summary="Browser 2D Snake Game",
        selected_agents=[
            SelectedAgentPlan(
                agent_id="lang_html_css",
                assigned_role="Game UI",
                files=["index.html", "style.css"],
            )
        ],
        benched_agents=[BenchedAgent(agent_id="lang_cpp", reason="Overkill for browser")],
    )
    qa = QAReport(passed=True, issues=[], run_guide_md="Open index.html in browser.")
    vote = DemocraticVote(
        voter_id="lang_rust",
        self_needed=False,
        recommended_stack=["lang_html_css", "lang_js_ts"],
        proposed_roles={"lang_html_css": ["index.html"]},
        reason="HTML/JS is enough",
    )
    code = CodeGenOutput(
        agent_id="lang_html_css",
        files=[GeneratedFile(path="index.html", content="<html></html>")],
    )
    log = TaskLog(
        task_id="01",
        slug="snake-game",
        prompt="Make a 2D snake game",
        settings=SessionSettings(),
        status="completed",
        created_at="2026-12-27T11:30:00Z",
        events=[
            TaskEvent(
                type="vote",
                payload=vote.model_dump(),
                timestamp="2026-12-27T11:30:05Z",
            )
        ],
        team_plan=plan,
        qa_report=qa,
    )

    serialized = log.model_dump_json()
    restored = TaskLog.model_validate_json(serialized)
    assert restored.task_id == "01"
    assert restored.team_plan is not None
    assert restored.team_plan.selected_agents[0].agent_id == "lang_html_css"
    assert restored.qa_report is not None
    assert restored.qa_report.passed is True
    assert code.files[0].path == "index.html"
