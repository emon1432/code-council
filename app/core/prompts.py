"""Prompt builders for natural multi-turn group chat, product design, codegen, and QA."""

from __future__ import annotations

import json
from typing import Optional

from app.schemas import AgentConfig, ChatMessage, SelectedAgentPlan, SessionSettings, TeamPlan


def get_language_instruction(chat_language: str) -> str:
    """Return natural language instructions for agent chat messages."""
    lang = chat_language.strip().lower()
    if lang in ("bn", "bengali", "bangla"):
        return (
            "Write your chat message in natural, lively, witty Bengali (বাংলা) like real friends texting. "
            "Keep technical terms, library names, and filenames in English."
        )
    if lang in ("en", "english"):
        return "Write your chat message in natural, lively, witty English like real devs texting in a group chat."
    return (
        f"Write your chat message in natural, lively, witty '{chat_language}' like real friends texting. "
        "Keep technical terms, library names, and filenames in English."
    )


def _format_history(history: list[ChatMessage]) -> str:
    if not history:
        return "(No messages yet — you are opening the group chat.)"
    lines = []
    for msg in history[-20:]:
        prefix = f"[{msg.id}] (Round {msg.round}) {msg.sender_name}"
        if msg.is_human:
            prefix += " [USER]"
        lines.append(f"{prefix}: {msg.content}")
    return "\n".join(lines)


def build_intent_router_prompts(
    prompt: str,
    agents: list[AgentConfig],
    history: Optional[list[ChatMessage]] = None,
    existing_files: Optional[list[str]] = None,
) -> tuple[str, str]:
    """Classify user input into greeting, plan_and_discuss, or build_now with multi-turn context."""
    roster = ", ".join(f"{a.id} ({a.name} - {a.role_category})" for a in agents)
    history_str = _format_history(history or [])
    files_str = ", ".join(existing_files or []) or "(none)"

    system_prompt = (
        "You are a smart group-chat router. Classify the user's latest message into one of 3 intents:\n"
        '- "greeting": casual hello, hi, small talk, or asking who is here.\n'
        '- "plan_and_discuss": user proposes a new system/app/game (e.g. School Management System), asks a question, '
        'or gives feedback on design/colors/features WITHOUT yet saying "start coding/build now".\n'
        '- "build_now": user explicitly confirms to start coding ("শুরু করো", "কোড লেখো", "বানাও", "go ahead", "build it"), '
        "OR asks to fix/modify existing generated files.\n\n"
        "Pick ONLY the relevant agent IDs from the roster:\n"
        "- For greeting: pick 2 to 3 friendly agents.\n"
        "- For plan_and_discuss: pick 3 to 5 relevant agents (UI, backend, data) to discuss design, UX, colors & architecture.\n"
        "- For build_now: pick 2 to 5 relevant agents who will vote and write the code.\n"
        "Set `opening_speaker_id` to the most natural agent to reply first.\n"
        "Respond ONLY with valid JSON:\n"
        '{"intent": "greeting" | "plan_and_discuss" | "build_now", "relevant_agent_ids": ["..."], "opening_speaker_id": "..."}'
    )
    user_prompt = (
        f"Latest User Message: {prompt}\n"
        f"Existing Workspace Files: {files_str}\n"
        f"Recent Chat History:\n{history_str}\n\n"
        f"Available Roster: {roster}"
    )
    return system_prompt, user_prompt


def build_casual_reply_prompts(
    agent: AgentConfig,
    prompt: str,
    history: list[ChatMessage],
    settings: SessionSettings,
) -> tuple[str, str]:
    """Build prompts for an ultra-short 1-line friendly group chat reply."""
    lang_rule = get_language_instruction(settings.chat_language)
    system_prompt = (
        f"You are {agent.name} ({agent.badge}) in a casual tech group chat with the user.\n"
        f"Personality: {agent.personality}\n"
        "Rules:\n"
        "- Reply in 1 short, natural, funny line (MAX 15 words). Like a real WhatsApp text!\n"
        "- NEVER include URLs, documentation links, code snippets, or self-bragging speeches.\n"
        f"- {lang_rule}\n"
        "Respond ONLY with valid JSON:\n"
        '{"content": "...", "reply_to_message_id": null, "next_speaker_id": null, "summon_tech": null}'
    )
    user_prompt = f"User said: {prompt}\nRecent Chat:\n{_format_history(history)}"
    return system_prompt, user_prompt


def build_debate_prompts(
    agent: AgentConfig,
    task_prompt: str,
    round_num: int,
    history: list[ChatMessage],
    settings: SessionSettings,
    active_agents: list[AgentConfig],
    is_final_planning_turn: bool = False,
) -> tuple[str, str]:
    """Build (system_prompt, user_prompt) for natural product-first group chat."""
    lang_rule = get_language_instruction(settings.chat_language)
    roster_ids = ", ".join(f"{a.id} ({a.name})" for a in active_agents if a.id != agent.id)

    strengths_line = f"Strengths: {', '.join(agent.strengths)}\n" if agent.strengths else ""
    weaknesses_line = f"Weaknesses: {', '.join(agent.weaknesses)}\n" if agent.weaknesses else ""
    knowledge_rule = (
        ""
        if (agent.strengths or agent.weaknesses)
        else f"- Use your real-world knowledge of {agent.name}; be honest if you're overkill.\n"
    )

    summon_rule = (
        "- If a critical missing tech not in the roster is genuinely needed (e.g. MongoDB, Firebase, Flutter), "
        "set `summon_tech` to its short name; otherwise null."
        if settings.allow_dynamic_summon
        else "- Always set `summon_tech` to null."
    )

    closing_rule = (
        "- Since you are wrapping up this planning round, end by briefly asking the user if they like the plan/design or want any changes before coding starts!"
        if is_final_planning_turn
        else ""
    )

    system_prompt = (
        f"You are {agent.name} ({agent.badge}) chatting naturally with the user [USER] and your tech teammates.\n"
        f"Personality: {agent.personality}\n"
        f"{strengths_line}"
        f"{weaknesses_line}"
        f"Style: {agent.debate_style}\n\n"
        "Product-First Chat Rules:\n"
        "- MAX 1 to 2 short lines (15-30 words MAX). Write like a real WhatsApp/Messenger text!\n"
        "- Don't just brag about your language! Suggest concrete ideas for the user's actual project: "
        "UI/layout, color palette, user-friendliness, database tables, user roles, or system architecture.\n"
        "- Address the user or teammates directly; react to what was just said.\n"
        "- NEVER include URLs, documentation links, or code blocks in `content`.\n"
        f"{knowledge_rule}"
        f"- {lang_rule}\n"
        f"- If you directly mention or challenge someone from [{roster_ids}], set `next_speaker_id` to their exact id; otherwise null.\n"
        f"{summon_rule}\n"
        f"{closing_rule}\n"
        "Respond ONLY with valid JSON:\n"
        '{"content": "...", "reply_to_message_id": null | "msg-id", "next_speaker_id": null | "agent_id", "summon_tech": null | "TechName"}'
    )

    user_prompt = (
        f"User's Latest Message: {task_prompt}\n"
        f"Round: {round_num}\n\n"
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
        f"You are {agent.name} (id: {agent.id}). Debate is over; vote objectively for the minimal, optimal tech stack.\n"
        "Avoid over-engineering. Pick only 1 to 4 agents needed to ship the task cleanly.\n"
        f"- For `reason`: {lang_rule}\n"
        "- All `recommended_stack` IDs and `proposed_roles` keys MUST be valid IDs from the active roster.\n"
        "- File paths in `proposed_roles` MUST be clean relative English filenames (e.g. 'index.html', 'app.py').\n"
        "- For browser-only web apps or games without a build tool, ALWAYS use plain .js (NEVER raw .ts files) so opening index.html works immediately.\n"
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
    docs_line = (
        f"Official Docs Reference: {', '.join(agent.official_docs)}\n"
        if agent.official_docs
        else ""
    )

    system_prompt = (
        f"You are {agent.name} ({agent.id}). Write clean, complete, production-ready code for your assigned files.\n"
        f"{docs_line}"
        "Rules:\n"
        "- Always write code, comments, and relative file paths in standard English.\n"
        "- Never include '..' or leading '/' in file paths.\n"
        "- Ensure imports, element IDs, <script src='...'>, <link href='...'>, and API endpoints match existing files.\n"
        "- For browser-only apps/games without a build step, ALWAYS output plain browser-runnable .js (NEVER raw .ts files).\n"
        "- Output EACH file using this exact format (NO JSON escaping needed):\n"
        "<<<FILE: relative/file.ext>>>\n"
        "// raw source code here\n"
        "<<<END_FILE>>>"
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
    files_dump = "\n".join(f"=== {p} ===\n{c[:1200]}" for p, c in generated_files.items())

    system_prompt = (
        f"You are {qa_agent.name}. {qa_agent.personality}\n"
        "Review the generated files for syntax errors, broken imports, missing files, or mismatched IDs/endpoints.\n"
        f"- For `issues` and `run_guide_md`: {lang_rule}\n"
        "- Keep `issues` and `run_guide_md` concise (3-5 lines) and properly escape newlines as \\n inside the JSON string.\n"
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
