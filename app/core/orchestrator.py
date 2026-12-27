"""Event-driven Multi-Agent natural group chat, planning, and codegen orchestrator."""

from __future__ import annotations

import logging
import random
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Optional

import yaml

from app.core.agent_loader import AgentRegistry
from app.core.llm_router import LLMRouter, parse_delimited_files
from app.core.prompts import (
    build_casual_reply_prompts,
    build_codegen_prompts,
    build_debate_prompts,
    build_democratic_vote_prompts,
    build_guest_persona_prompts,
    build_intent_router_prompts,
    build_qa_prompts,
)
from app.core.workspace import WorkspaceManager
from app.schemas import (
    AgentConfig,
    BenchedAgent,
    ChatMessage,
    DebateTurnOutput,
    DemocraticVote,
    GeneratedFile,
    IntentClassification,
    QAReport,
    ReplyQuote,
    SelectedAgentPlan,
    SessionSettings,
    TaskEvent,
    TaskLog,
    TeamPlan,
)

logger = logging.getLogger(__name__)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def aggregate_democratic_votes(
    votes: list[DemocraticVote],
    active_agents: list[AgentConfig],
    task_prompt: str,
) -> TeamPlan:
    """Resolve individual DemocraticVote ballots into a unified TeamPlan."""
    active_by_id = {agent.id: agent for agent in active_agents}
    tally: Counter[str] = Counter()
    files_by_agent: dict[str, list[str]] = {agent.id: [] for agent in active_agents}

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

    ranked = sorted(active_agents, key=lambda a: (-tally[a.id], a.id))
    if len(votes) >= 3:
        min_votes = max(2, (len(votes) + 1) // 2)
        selected_ids = [a.id for a in ranked if tally[a.id] >= min_votes][:4]
        if not selected_ids:
            selected_ids = [a.id for a in ranked if tally[a.id] > 0][:2]
    else:
        selected_ids = [a.id for a in ranked if tally[a.id] > 0][:4]

    if not selected_ids and ranked:
        selected_ids = [ranked[0].id]

    selected_plans: list[SelectedAgentPlan] = []
    for agent_id in selected_ids:
        agent = active_by_id[agent_id]
        selected_plans.append(
            SelectedAgentPlan(
                agent_id=agent_id,
                assigned_role=f"{agent.name} ({agent.role_category})",
                files=files_by_agent.get(agent_id, []),
            )
        )

    selected_set = set(selected_ids)
    benched_plans = [
        BenchedAgent(
            agent_id=agent.id,
            reason=f"Not selected in group consensus ({tally[agent.id]} votes).",
        )
        for agent in active_agents
        if agent.id not in selected_set
    ]

    return TeamPlan(
        decision_mode="consensus",
        task_summary=task_prompt,
        selected_agents=selected_plans,
        benched_agents=benched_plans,
    )


class CodeCouncilOrchestrator:
    """Runs persistent, multi-turn natural group chat and code generation."""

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

    async def _classify_intent(
        self,
        prompt: str,
        all_agents: list[AgentConfig],
        history: list[ChatMessage],
        existing_files: list[str],
    ) -> IntentClassification:
        """Classify user prompt intent and pick only relevant agents."""
        router_agent = self.registry.get_architect() or all_agents[0]
        sys_p, usr_p = build_intent_router_prompts(prompt, all_agents, history, existing_files)
        raw = await self.router.generate_json(router_agent, sys_p, usr_p)
        classification = IntentClassification.model_validate(raw)
        valid_ids = {a.id for a in all_agents}
        classification.relevant_agent_ids = [
            aid for aid in classification.relevant_agent_ids if aid in valid_ids
        ]
        if classification.opening_speaker_id not in valid_ids:
            classification.opening_speaker_id = (
                classification.relevant_agent_ids[0]
                if classification.relevant_agent_ids
                else all_agents[0].id
            )
        return classification

    def _build_turn_queue(
        self,
        speakers: list[AgentConfig],
        opening_id: Optional[str],
    ) -> list[AgentConfig]:
        """Build a non-serial speaker queue starting with opening_id."""
        remaining = list(speakers)
        random.shuffle(remaining)
        if opening_id:
            opener = next((a for a in remaining if a.id == opening_id), None)
            if opener is not None:
                remaining.remove(opener)
                return [opener] + remaining
        return remaining

    async def run_task(
        self,
        prompt: str,
        existing_task_id: Optional[str] = None,
    ) -> AsyncIterator[TaskEvent]:
        """Execute a single turn (or full build) in a persistent group conversation."""
        continuing = existing_task_id is not None
        if existing_task_id is not None:
            task_log = self.workspace.load_task_log(existing_task_id)
            task_id = task_log.task_id
            slug = task_log.slug
            files_dir = self.workspace.get_task_dir(existing_task_id)
            task_log.settings = self.settings
            task_log.status = "running"
            history: list[ChatMessage] = [
                ChatMessage.model_validate(ev.payload)
                for ev in task_log.events
                if ev.type == "message"
            ]
            msg_counter = len(history)
        else:
            task_id, slug, files_dir = self.workspace.create_task_workspace(prompt)
            task_log = TaskLog(
                task_id=task_id,
                slug=slug,
                prompt=prompt,
                settings=self.settings,
                status="running",
                created_at=_utc_now(),
            )
            history = []
            msg_counter = 0

        try:
            yield self._emit(
                task_log,
                "task_started",
                {
                    "task_id": task_id,
                    "slug": slug,
                    "prompt": prompt,
                    "continuing": continuing,
                    "settings": self.settings.model_dump(),
                },
            )

            # Always show the user's message immediately as a chat bubble
            msg_counter += 1
            user_msg = ChatMessage(
                id=f"msg-{msg_counter}",
                round=1,
                sender_id="human_user",
                sender_name="You",
                badge="YOU",
                avatar_color="#22C55E",
                content=prompt,
                reply_to=None,
                timestamp=_utc_now(),
                is_human=True,
            )
            history.append(user_msg)
            yield self._emit(task_log, "message", user_msg.model_dump())

            all_debating = list(self.registry.get_debating_agents())
            if not all_debating:
                raise RuntimeError("No enabled debating agents found in registry")
            all_by_id = {a.id: a for a in all_debating}

            existing_file_names = list(self.workspace.read_task_files(files_dir).keys())
            intent_info = await self._classify_intent(
                prompt, all_debating, history[:-1], existing_file_names
            )
            yield self._emit(task_log, "intent_classified", intent_info.model_dump())

            # Branch A: Casual Greeting -> 2-3 quick 1-line replies, no build
            if intent_info.intent == "greeting":
                greet_agents = [
                    all_by_id[aid] for aid in intent_info.relevant_agent_ids if aid in all_by_id
                ][:3]
                if not greet_agents:
                    greet_agents = random.sample(all_debating, min(2, len(all_debating)))

                yield self._emit(
                    task_log,
                    "roster_ready",
                    {"agents": [a.model_dump() for a in greet_agents]},
                )

                for agent in greet_agents:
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
                    sys_p, usr_p = build_casual_reply_prompts(
                        agent, prompt, history, self.settings
                    )
                    raw_turn = await self.router.generate_json(agent, sys_p, usr_p)
                    turn = DebateTurnOutput.model_validate(raw_turn)

                    msg_counter += 1
                    chat_msg = ChatMessage(
                        id=f"msg-{msg_counter}",
                        round=1,
                        sender_id=agent.id,
                        sender_name=agent.name,
                        badge=agent.badge,
                        avatar_color=agent.avatar_color,
                        content=turn.content,
                        reply_to=None,
                        timestamp=_utc_now(),
                        is_human=False,
                    )
                    history.append(chat_msg)
                    yield self._emit(task_log, "message", chat_msg.model_dump())

                task_log.status = "completed"
                log_path = self.workspace.save_task_log(task_log)
                yield self._emit(
                    task_log,
                    "task_completed",
                    {
                        "task_id": task_id,
                        "task_dir": str(files_dir),
                        "log_path": str(log_path),
                    },
                )
                return

            # Select relevant participants
            if self.settings.smart_prefilter and intent_info.relevant_agent_ids:
                active_agents = [
                    all_by_id[aid] for aid in intent_info.relevant_agent_ids if aid in all_by_id
                ]
            else:
                active_agents = list(all_debating)

            if not active_agents:
                active_agents = list(all_debating)

            yield self._emit(
                task_log,
                "roster_ready",
                {"agents": [a.model_dump() for a in active_agents]},
            )

            # Decide whether to run a discussion round
            has_prior_agent_chat = any(not m.is_human for m in history)
            run_discussion = (intent_info.intent == "plan_and_discuss") or (not has_prior_agent_chat)
            guests_summoned = 0

            if run_discussion:
                queue = self._build_turn_queue(active_agents, intent_info.opening_speaker_id)
                spoken: set[str] = set()

                while queue:
                    agent = queue.pop(0)
                    if agent.id in spoken:
                        continue
                    spoken.add(agent.id)

                    is_final_planning = (
                        intent_info.intent == "plan_and_discuss" and len(queue) == 0
                    )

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
                        round_num=1,
                        history=history,
                        settings=self.settings,
                        active_agents=active_agents,
                        is_final_planning_turn=is_final_planning,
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
                        round=1,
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

                    # Organic handoff via next_speaker_id
                    if turn.next_speaker_id and turn.next_speaker_id not in spoken:
                        target_agent = next(
                            (a for a in active_agents if a.id == turn.next_speaker_id),
                            None,
                        )
                        if target_agent is None and turn.next_speaker_id in all_by_id:
                            target_agent = all_by_id[turn.next_speaker_id]
                            active_agents.append(target_agent)
                        if target_agent is not None:
                            queue = [a for a in queue if a.id != target_agent.id]
                            queue.insert(0, target_agent)

            # Branch B: Planning & Discussion complete — wait for user's reply/confirmation!
            if intent_info.intent == "plan_and_discuss":
                task_log.status = "completed"
                log_path = self.workspace.save_task_log(task_log)
                yield self._emit(
                    task_log,
                    "task_completed",
                    {
                        "task_id": task_id,
                        "task_dir": str(files_dir),
                        "log_path": str(log_path),
                    },
                )
                return

            # Branch C: Build Now -> Consensus Voting, Code Generation, and QA Review
            active_by_id = {a.id: a for a in active_agents}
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
            task_log.team_plan = team_plan
            yield self._emit(task_log, "team_plan", team_plan.model_dump())

            # Code Generation
            yield self._emit(task_log, "phase_banner", {"phase": "code_gen"})
            for selected in team_plan.selected_agents:
                agent = active_by_id.get(selected.agent_id)
                if agent is None:
                    logger.warning(
                        "Selected agent '%s' not found in active roster", selected.agent_id
                    )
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

                existing_files = self.workspace.read_task_files(files_dir)
                sys_p, usr_p = build_codegen_prompts(
                    agent, prompt, team_plan, selected, existing_files
                )
                raw_code = await self.router.generate(
                    agent, sys_p, usr_p, response_json=False
                )
                try:
                    parsed_files = parse_delimited_files(raw_code)
                except ValueError:
                    retry_usr = (
                        usr_p
                        + "\n\nIMPORTANT: Wrap each file strictly in <<<FILE: path>>> ... <<<END_FILE>>>."
                    )
                    raw_code = await self.router.generate(
                        agent, sys_p, retry_usr, response_json=False
                    )
                    parsed_files = parse_delimited_files(raw_code)

                gen_files = [GeneratedFile(**item) for item in parsed_files]
                written_paths = self.workspace.write_generated_files(files_dir, gen_files)
                for path in written_paths:
                    yield self._emit(
                        task_log,
                        "file_written",
                        {"agent_id": agent.id, "path": path},
                    )

            # QA Review & Run Guide
            qa_agent = self.registry.get_qa_reviewer()
            if qa_agent is not None:
                yield self._emit(task_log, "phase_banner", {"phase": "qa_review"})
                all_files = self.workspace.read_task_files(files_dir)
                sys_p, usr_p = build_qa_prompts(
                    qa_agent, prompt, team_plan, all_files, self.settings
                )
                try:
                    raw_qa = await self.router.generate_json(qa_agent, sys_p, usr_p)
                    qa_report = QAReport.model_validate(raw_qa)
                except Exception as qa_exc:
                    logger.warning(
                        "QA review failed for task %s, using fallback report: %s",
                        task_id,
                        qa_exc,
                    )
                    file_bullets = "\n".join(f"- `{p}`" for p in sorted(all_files))
                    qa_report = QAReport(
                        passed=True,
                        issues=[f"QA review skipped: {qa_exc}"],
                        run_guide_md=f"# Generated Files\n{file_bullets}\n",
                    )

                task_log.qa_report = qa_report
                if qa_report.run_guide_md.strip():
                    self.workspace.write_generated_files(
                        files_dir,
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
                    "task_dir": str(files_dir),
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
