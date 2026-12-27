"""Event-driven Multi-Agent debate, dynamic guest summoning, and codegen orchestrator."""

from __future__ import annotations

import logging
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Optional

import yaml

from app.core.agent_loader import AgentRegistry
from app.core.llm_router import LLMRouter
from app.core.prompts import (
    build_architect_prompts,
    build_codegen_prompts,
    build_debate_prompts,
    build_democratic_vote_prompts,
    build_guest_persona_prompts,
    build_qa_prompts,
)
from app.core.workspace import WorkspaceManager
from app.schemas import (
    AgentConfig,
    BenchedAgent,
    ChatMessage,
    CodeGenOutput,
    DebateTurnOutput,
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

logger = logging.getLogger(__name__)

HumanInputProvider = Callable[[int], Awaitable[Optional[str]]]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def aggregate_democratic_votes(
    votes: list[DemocraticVote],
    active_agents: list[AgentConfig],
    task_prompt: str,
) -> TeamPlan:
    """Resolve individual DemocraticVote ballots into a unified TeamPlan without a boss."""
    active_by_id = {agent.id: agent for agent in active_agents}
    tally: Counter[str] = Counter()
    files_by_agent: dict[str, list[str]] = {agent.id: [] for agent in active_agents}
    reasons_by_agent: dict[str, list[str]] = {agent.id: [] for agent in active_agents}

    for vote in votes:
        seen_in_ballot: set[str] = set()
        for agent_id in vote.recommended_stack:
            if agent_id in active_by_id and agent_id not in seen_in_ballot:
                tally[agent_id] += 1
                seen_in_ballot.add(agent_id)
        for agent_id, proposed_files in vote.proposed_roles.items():
            if agent_id in active_by_id:
                for fpath in proposed_files:
                    if fpath not in files_by_agent[agent_id]:
                        files_by_agent[agent_id].append(fpath)
        if vote.voter_id in reasons_by_agent:
            reasons_by_agent[vote.voter_id].append(vote.reason)

    ranked = sorted(
        active_agents,
        key=lambda a: (-tally[a.id], a.id),
    )

    selected_ids: list[str] = [a.id for a in ranked if tally[a.id] > 0][:4]
    if not selected_ids and ranked:
        selected_ids = [ranked[0].id]

    selected_plans: list[SelectedAgentPlan] = []
    for agent_id in selected_ids:
        agent = active_by_id[agent_id]
        assigned_files = files_by_agent.get(agent_id, [])
        selected_plans.append(
            SelectedAgentPlan(
                agent_id=agent_id,
                assigned_role=f"{agent.name} ({agent.role_category})",
                files=assigned_files,
            )
        )

    benched_plans: list[BenchedAgent] = []
    selected_set = set(selected_ids)
    for agent in active_agents:
        if agent.id not in selected_set:
            vote_count = tally[agent.id]
            benched_plans.append(
                BenchedAgent(
                    agent_id=agent.id,
                    reason=f"Not selected in democratic vote ({vote_count} votes).",
                )
            )

    return TeamPlan(
        decision_mode="democratic",
        task_summary=task_prompt,
        selected_agents=selected_plans,
        benched_agents=benched_plans,
    )


class CodeCouncilOrchestrator:
    """Runs the 5-stage CodeCouncil pipeline and yields structured TaskEvents."""

    def __init__(
        self,
        router: LLMRouter,
        registry: AgentRegistry,
        workspace: WorkspaceManager,
        settings: SessionSettings,
        agents_dir: Optional[Path] = None,
    ) -> None:
        self.router = router
        self.registry = registry
        self.workspace = workspace
        self.settings = settings
        self.agents_dir = agents_dir

    def _emit(self, task_log: TaskLog, event_type: str, payload: dict[str, Any]) -> TaskEvent:
        event = TaskEvent(type=event_type, payload=payload, timestamp=_utc_now())
        task_log.events.append(event)
        return event

    def _is_already_active(self, tech_name: str, active_agents: list[AgentConfig]) -> bool:
        target = tech_name.strip().lower()
        for agent in active_agents:
            if target == agent.name.lower() or target == agent.id.lower():
                return True
            if target in agent.name.lower() or agent.name.lower() in target:
                return True
        return False

    async def _summon_guest(
        self,
        tech_name: str,
        summoner: AgentConfig,
        task_prompt: str,
    ) -> tuple[AgentConfig, bool]:
        sys_p, usr_p = build_guest_persona_prompts(tech_name, task_prompt)
        raw = await self.router.generate_json(summoner, sys_p, usr_p)

        slug = re.sub(r"[^a-z0-9]+", "_", tech_name.lower()).strip("_") or "tech"
        raw.setdefault("id", f"guest_{slug}")
        raw.setdefault("name", tech_name.strip())
        raw.setdefault("badge", slug[:4].upper() or "GST")
        raw["enabled"] = True
        color = str(raw.get("avatar_color", "#8B5CF6"))
        if not re.match(r"^#[0-9A-Fa-f]{6}$", color):
            raw["avatar_color"] = "#8B5CF6"
        if raw.get("role_type") not in ("language", "infra"):
            raw["role_type"] = "infra"

        guest = AgentConfig.model_validate(raw)
        saved_to_disk = False
        if self.settings.auto_save_guests and self.agents_dir is not None:
            self.agents_dir.mkdir(parents=True, exist_ok=True)
            guest_path = self.agents_dir / f"{slug}.yaml"
            guest_path.write_text(
                yaml.safe_dump(guest.model_dump(), sort_keys=False, allow_unicode=True),
                encoding="utf-8",
            )
            saved_to_disk = True

        return guest, saved_to_disk

    async def run_task(
        self,
        prompt: str,
        human_input_provider: Optional[HumanInputProvider] = None,
    ) -> AsyncIterator[TaskEvent]:
        """Execute all 5 pipeline stages, yielding TaskEvents for CLI or SSE."""
        task_id, slug, task_dir = self.workspace.create_task_workspace(prompt)
        task_log = TaskLog(
            task_id=task_id,
            slug=slug,
            prompt=prompt,
            settings=self.settings,
            status="running",
            created_at=_utc_now(),
        )

        try:
            yield self._emit(
                task_log,
                "task_started",
                {
                    "task_id": task_id,
                    "slug": slug,
                    "prompt": prompt,
                    "settings": self.settings.model_dump(),
                },
            )

            active_agents = list(self.registry.get_debating_agents())
            if not active_agents:
                raise RuntimeError("No enabled debating agents found in registry")

            yield self._emit(
                task_log,
                "roster_ready",
                {"agents": [a.model_dump() for a in active_agents]},
            )

            history: list[ChatMessage] = []
            msg_counter = 0
            guests_summoned = 0

            # Stage 2: Group Chat Debate
            for round_num in range(1, self.settings.max_debate_rounds + 1):
                yield self._emit(
                    task_log,
                    "phase_banner",
                    {"phase": f"round_{round_num}", "round": round_num},
                )

                round_snapshot = list(active_agents)
                for agent in round_snapshot:
                    yield self._emit(
                        task_log,
                        "typing_start",
                        {
                            "agent_id": agent.id,
                            "agent_name": agent.name,
                            "badge": agent.badge,
                            "avatar_color": agent.avatar_color,
                        },
                    )

                    sys_p, usr_p = build_debate_prompts(
                        agent=agent,
                        task_prompt=prompt,
                        round_num=round_num,
                        history=history,
                        settings=self.settings,
                        active_agent_names=[a.name for a in active_agents],
                    )
                    raw_turn = await self.router.generate_json(agent, sys_p, usr_p)
                    turn = DebateTurnOutput.model_validate(raw_turn)

                    reply_quote: Optional[ReplyQuote] = None
                    if turn.reply_to_message_id:
                        quoted = next(
                            (m for m in history if m.id == turn.reply_to_message_id),
                            None,
                        )
                        if quoted is not None:
                            snippet = quoted.content[:100] + (
                                "..." if len(quoted.content) > 100 else ""
                            )
                            reply_quote = ReplyQuote(
                                message_id=quoted.id,
                                sender_id=quoted.sender_id,
                                sender_name=quoted.sender_name,
                                snippet=snippet,
                            )

                    msg_counter += 1
                    chat_msg = ChatMessage(
                        id=f"msg-{msg_counter}",
                        round=round_num,
                        sender_id=agent.id,
                        sender_name=agent.name,
                        badge=agent.badge,
                        avatar_color=agent.avatar_color,
                        content=turn.content,
                        reply_to=reply_quote,
                        timestamp=_utc_now(),
                        is_human=False,
                    )
                    history.append(chat_msg)
                    yield self._emit(task_log, "message", chat_msg.model_dump())

                    # Dynamic Guest Summoning
                    if (
                        self.settings.allow_dynamic_summon
                        and turn.summon_tech
                        and guests_summoned < 2
                        and not self._is_already_active(turn.summon_tech, active_agents)
                    ):
                        guest, saved_to_disk = await self._summon_guest(
                            turn.summon_tech, agent, prompt
                        )
                        active_agents.append(guest)
                        guests_summoned += 1
                        yield self._emit(
                            task_log,
                            "guest_joined",
                            {
                                "agent": guest.model_dump(),
                                "summoned_by": agent.name,
                                "saved_to_disk": saved_to_disk,
                            },
                        )

                # Optional Human-in-the-Loop
                if (
                    self.settings.human_participation == "interactive"
                    and human_input_provider is not None
                ):
                    yield self._emit(task_log, "human_wait", {"round": round_num})
                    human_text = await human_input_provider(round_num)
                    if human_text and human_text.strip():
                        msg_counter += 1
                        human_msg = ChatMessage(
                            id=f"msg-{msg_counter}",
                            round=round_num,
                            sender_id="human_user",
                            sender_name="You",
                            badge="YOU",
                            avatar_color="#22C55E",
                            content=human_text.strip(),
                            reply_to=None,
                            timestamp=_utc_now(),
                            is_human=True,
                        )
                        history.append(human_msg)
                        yield self._emit(task_log, "message", human_msg.model_dump())

            # Stage 3: Decision (Democratic vs Moderated)
            active_by_id = {a.id: a for a in active_agents}
            if self.settings.decision_mode == "democratic":
                yield self._emit(task_log, "phase_banner", {"phase": "voting"})
                votes: list[DemocraticVote] = []
                for agent in active_agents:
                    sys_p, usr_p = build_democratic_vote_prompts(
                        agent, prompt, history, active_agents, self.settings
                    )
                    raw_vote = await self.router.generate_json(agent, sys_p, usr_p)
                    raw_vote.setdefault("voter_id", agent.id)
                    vote = DemocraticVote.model_validate(raw_vote)
                    votes.append(vote)
                    yield self._emit(task_log, "vote", vote.model_dump())

                team_plan = aggregate_democratic_votes(votes, active_agents, prompt)
            else:
                yield self._emit(task_log, "phase_banner", {"phase": "architect_verdict"})
                architect = self.registry.get_architect()
                if architect is None:
                    raise RuntimeError(
                        "Moderated mode requires an enabled 'architect' agent in agents/"
                    )
                sys_p, usr_p = build_architect_prompts(
                    architect, prompt, history, active_agents, self.settings
                )
                raw_plan = await self.router.generate_json(architect, sys_p, usr_p)
                raw_plan["decision_mode"] = "moderated"
                team_plan = TeamPlan.model_validate(raw_plan)

            task_log.team_plan = team_plan
            yield self._emit(task_log, "team_plan", team_plan.model_dump())

            # Stage 4: Code Generation
            yield self._emit(task_log, "phase_banner", {"phase": "code_gen"})
            for selected in team_plan.selected_agents:
                agent = active_by_id.get(selected.agent_id)
                if agent is None:
                    logger.warning("Selected agent '%s' not found in active roster", selected.agent_id)
                    continue

                yield self._emit(
                    task_log,
                    "typing_start",
                    {
                        "agent_id": agent.id,
                        "agent_name": agent.name,
                        "badge": agent.badge,
                        "avatar_color": agent.avatar_color,
                    },
                )

                existing_files = self.workspace.read_task_files(task_dir)
                sys_p, usr_p = build_codegen_prompts(
                    agent, prompt, team_plan, selected, existing_files
                )
                raw_code = await self.router.generate_json(agent, sys_p, usr_p)
                raw_code.setdefault("agent_id", agent.id)
                code_out = CodeGenOutput.model_validate(raw_code)
                written_paths = self.workspace.write_generated_files(task_dir, code_out.files)
                for path in written_paths:
                    yield self._emit(
                        task_log,
                        "file_written",
                        {"agent_id": agent.id, "path": path},
                    )

            # Stage 5: QA Review & Run Guide
            qa_agent = self.registry.get_qa_reviewer()
            if qa_agent is not None:
                yield self._emit(task_log, "phase_banner", {"phase": "qa_review"})
                all_files = self.workspace.read_task_files(task_dir)
                sys_p, usr_p = build_qa_prompts(
                    qa_agent, prompt, team_plan, all_files, self.settings
                )
                raw_qa = await self.router.generate_json(qa_agent, sys_p, usr_p)
                qa_report = QAReport.model_validate(raw_qa)
                task_log.qa_report = qa_report
                if qa_report.run_guide_md.strip():
                    self.workspace.write_generated_files(
                        task_dir,
                        [GeneratedFile(path="RUN_GUIDE.md", content=qa_report.run_guide_md)],
                    )
                yield self._emit(task_log, "qa_report", qa_report.model_dump())

            task_log.status = "completed"
            log_path = self.workspace.save_task_log(task_log)
            yield self._emit(
                task_log,
                "task_completed",
                {
                    "task_id": task_id,
                    "task_dir": str(task_dir),
                    "log_path": str(log_path),
                },
            )
        except Exception as exc:
            logger.exception("Task %s failed: %s", task_id, exc)
            task_log.status = "failed"
            err_event = self._emit(task_log, "error", {"message": str(exc)})
            self.workspace.save_task_log(task_log)
            yield err_event
            raise
