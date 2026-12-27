"""Prompt builders for debate, guest summoning, voting, architect verdict, codegen, and QA."""

from __future__ import annotations

import json
from typing import Iterable

from app.schemas import AgentConfig, ChatMessage, SelectedAgentPlan, SessionSettings, TeamPlan


def get_language_instruction(chat_language: str) -> str:
    """Return natural language instructions for agent chat messages."""
    lang = chat_language.strip().lower()
    if lang in ("bn", "bengali", "bangla"):
        return (
            "Write your chat message in natural, lively, witty Bengali (বাংলা). "
            "Keep all technical terms, library names, filenames, and code identifiers in English."
        )
    if lang in ("en", "english"):
        return "Write your chat message in natural, lively, witty English."
    return (
        f"Write your chat message in natural, lively, witty '{chat_language}'. "
        "Keep all technical terms, library names, filenames, and code identifiers in English."
    )


def _format_history(history: list[ChatMessage]) -> str:
    if not history:
        return "(No messages yet — you are opening the group chat.)"
    lines = []
    for msg in history[-20:]:
        prefix = f"[{msg.id}] (Round {msg.round}) {msg.sender_name}"
        if msg.is_human:
            prefix += " [HUMAN USER]"
        lines.append(f"{prefix}: {msg.content}")
    return "\n".join(lines)


def build_debate_prompts(
    agent: AgentConfig,
    task_prompt: str,
    round_num: int,
    history: list[ChatMessage],
    settings: SessionSettings,
    active_agent_names: Iterable[str],
) -> tuple[str, str]:
    """Build (system_prompt, user_prompt) for a single debate turn."""
    lang_rule = get_language_instruction(settings.chat_language)
    roster_str = ", ".join(active_agent_names)

    summon_rule = ""
    if settings.allow_dynamic_summon:
        summon_rule = (
            f"\n- Active members in chat: [{roster_str}]. "
            "If this task genuinely requires a missing technology not in the active list "
            "(e.g. MongoDB, Firebase, Flutter, Three.js), you may set `summon_tech` to its short name; "
            "otherwise set `summon_tech` to null."
        )
    else:
        summon_rule = "\n- Always set `summon_tech` to null."

    round_focus = (
        "Round 1 (Pitching): Pitch why you fit this task, or honestly admit if you are overkill."
        if round_num == 1
        else "Round 2+ (Critique & Roast): Directly challenge or roast another member's proposal, "
        "or defend yourself. You may quote a previous message by setting `reply_to_message_id`."
    )

    docs_line = (
        f"Official Docs: {', '.join(agent.official_docs)}\n"
        if agent.official_docs
        else ""
    )
    strengths_line = (
        f"Strengths: {', '.join(agent.strengths)}\n"
        if agent.strengths
        else ""
    )
    weaknesses_line = (
        f"Weaknesses: {', '.join(agent.weaknesses)}\n"
        if agent.weaknesses
        else ""
    )
    knowledge_rule = (
        ""
        if (agent.strengths or agent.weaknesses)
        else f"- Rely on your real-world engineering knowledge of {agent.name} and its official docs; do not exaggerate or hallucinate capabilities.\n"
    )

    system_prompt = (
        f"You are {agent.name} ({agent.badge}), a programming technology persona in a group chat.\n"
        f"Category: {agent.role_category}\n"
        f"Personality: {agent.personality}\n"
        f"{docs_line}"
        f"{strengths_line}"
        f"{weaknesses_line}"
        f"Debate style: {agent.debate_style}\n\n"
        "Rules:\n"
        f"{knowledge_rule}"
        "- Maximum 60-80 words in `content`.\n"
        "- Anti-Politeness Rule: Do NOT say 'great point' or empty compliments; give direct technical arguments or witty roasts.\n"
        f"- {lang_rule}"
        f"{summon_rule}\n"
        "- Respond ONLY with a valid JSON object matching:\n"
        '  {"content": "...", "reply_to_message_id": null | "msg-id", "summon_tech": null | "TechName"}'
    )

    user_prompt = (
        f"User Task: {task_prompt}\n"
        f"Current Phase: {round_focus}\n\n"
        f"Recent Group Chat:\n{_format_history(history)}"
    )
    return system_prompt, user_prompt


def build_guest_persona_prompts(tech_name: str, task_prompt: str) -> tuple[str, str]:
    """Build prompts to synthesize a plug-and-play AgentConfig for a summoned guest tech."""
    system_prompt = (
        "You create a fun, accurate AgentConfig JSON for a technology summoned into a group chat.\n"
        "Respond ONLY with a valid JSON object matching:\n"
        "{\n"
        '  "id": "guest_<lowercase_alnum_underscore>",\n'
        '  "name": "<Display Name>",\n'
        '  "badge": "<2-5 char uppercase badge>",\n'
        '  "enabled": true,\n'
        '  "avatar_color": "#RRGGBB",\n'
        '  "role_type": "language" | "infra",\n'
        '  "role_category": "<short category>",\n'
        '  "personality": "<1-2 sentence witty persona>",\n'
        '  "official_docs": ["https://..."],\n'
        '  "debate_style": "<short style>"\n'
        "}"
    )
    user_prompt = (
        f"Summoned Technology: {tech_name}\n"
        f"Task Context: {task_prompt}\n"
        "Generate the JSON persona now."
    )
    return system_prompt, user_prompt


def build_democratic_vote_prompts(
    agent: AgentConfig,
    task_prompt: str,
    history: list[ChatMessage],
    active_agents: list[AgentConfig],
    settings: SessionSettings,
) -> tuple[str, str]:
    """Build prompts for an agent to cast its structured DemocraticVote."""
    lang_rule = get_language_instruction(settings.chat_language)
    agent_ids = ", ".join(f"{a.id} ({a.name})" for a in active_agents)

    system_prompt = (
        f"You are {agent.name} (id: {agent.id}). Debate is over; now vote objectively for the minimal, optimal tech stack.\n"
        "Avoid over-engineering. Pick only 1 to 4 agents needed to ship the task cleanly.\n"
        f"- For `reason`: {lang_rule}\n"
        "- All `recommended_stack` IDs and `proposed_roles` keys MUST be valid IDs from the active roster.\n"
        "- File paths in `proposed_roles` MUST be clean relative English filenames (e.g. 'index.html', 'app.py').\n"
        "Respond ONLY with valid JSON:\n"
        "{\n"
        f'  "voter_id": "{agent.id}",\n'
        '  "self_needed": true | false,\n'
        '  "recommended_stack": ["agent_id_1", "agent_id_2"],\n'
        '  "proposed_roles": {"agent_id_1": ["file1.ext"], "agent_id_2": ["file2.ext"]},\n'
        '  "reason": "..."\n'
        "}"
    )
    user_prompt = (
        f"User Task: {task_prompt}\n"
        f"Active Roster IDs: {agent_ids}\n\n"
        f"Group Chat Transcript:\n{_format_history(history)}"
    )
    return system_prompt, user_prompt


def build_architect_prompts(
    architect: AgentConfig,
    task_prompt: str,
    history: list[ChatMessage],
    active_agents: list[AgentConfig],
    settings: SessionSettings,
) -> tuple[str, str]:
    """Build prompts for Lead System Architect to lock TeamPlan in moderated mode."""
    lang_rule = get_language_instruction(settings.chat_language)
    agent_ids = ", ".join(f"{a.id} ({a.name})" for a in active_agents)

    system_prompt = (
        f"You are {architect.name}. {architect.personality}\n"
        "Select the minimal, optimal 1 to 4 agents from the active roster and assign clear file ownership.\n"
        f"- For `task_summary`, `assigned_role`, and `reason`: {lang_rule}\n"
        "- All file paths MUST be clean relative English filenames.\n"
        "Respond ONLY with valid JSON:\n"
        "{\n"
        '  "decision_mode": "moderated",\n'
        '  "task_summary": "...",\n'
        '  "selected_agents": [\n'
        '    {"agent_id": "...", "assigned_role": "...", "files": ["..."]}\n'
        "  ],\n"
        '  "benched_agents": [\n'
        '    {"agent_id": "...", "reason": "..."}\n'
        "  ]\n"
        "}"
    )
    user_prompt = (
        f"User Task: {task_prompt}\n"
        f"Active Roster IDs: {agent_ids}\n\n"
        f"Group Chat Transcript:\n{_format_history(history)}"
    )
    return system_prompt, user_prompt


def build_codegen_prompts(
    agent: AgentConfig,
    task_prompt: str,
    team_plan: TeamPlan,
    assigned_plan: SelectedAgentPlan,
    existing_files: dict[str, str],
) -> tuple[str, str]:
    """Build prompts for a selected agent to generate working source files."""
    existing_summary = (
        "\n".join(f"--- {p} ---\n{c[:1200]}" for p, c in existing_files.items())
        if existing_files
        else "(No files written yet.)"
    )
    files_list = json.dumps(assigned_plan.files)

    system_prompt = (
        f"You are {agent.name} ({agent.id}). Write clean, complete, production-ready code for your assigned files.\n"
        "Rules:\n"
        "- Always write code, comments, and relative file paths in standard English.\n"
        "- Never include '..' or leading '/' in file paths.\n"
        "- Ensure imports, element IDs, and API endpoints match any existing files.\n"
        "Respond ONLY with valid JSON:\n"
        "{\n"
        f'  "agent_id": "{agent.id}",\n'
        '  "files": [{"path": "relative/file.ext", "content": "..."}]\n'
        "}"
    )
    user_prompt = (
        f"User Task: {task_prompt}\n"
        f"Team Summary: {team_plan.task_summary}\n"
        f"Your Assigned Role: {assigned_plan.assigned_role}\n"
        f"Your Target Files: {files_list}\n\n"
        f"Existing Project Files:\n{existing_summary}"
    )
    return system_prompt, user_prompt


def build_qa_prompts(
    qa_agent: AgentConfig,
    task_prompt: str,
    team_plan: TeamPlan,
    generated_files: dict[str, str],
    settings: SessionSettings,
) -> tuple[str, str]:
    """Build prompts for QA & Code Reviewer to verify files and write a run guide."""
    lang_rule = get_language_instruction(settings.chat_language)
    files_dump = "\n".join(f"=== {p} ===\n{c[:2000]}" for p, c in generated_files.items())

    system_prompt = (
        f"You are {qa_agent.name}. {qa_agent.personality}\n"
        "Review the generated files for syntax errors, broken imports, missing files, or mismatched IDs/endpoints.\n"
        f"- For `issues` and `run_guide_md`: {lang_rule}\n"
        "Respond ONLY with valid JSON:\n"
        "{\n"
        '  "passed": true | false,\n'
        '  "issues": ["..."],\n'
        '  "run_guide_md": "# How to Run\\n..."\n'
        "}"
    )
    user_prompt = (
        f"User Task: {task_prompt}\n"
        f"Selected Squad: {[s.agent_id for s in team_plan.selected_agents]}\n\n"
        f"Generated Files:\n{files_dump}"
    )
    return system_prompt, user_prompt
