"""CLI runner for testing CodeCouncil group chats in the terminal."""

from __future__ import annotations

import argparse
import asyncio
import sys
from typing import Optional

from app.core.agent_loader import DEFAULT_AGENTS_DIR, load_agents
from app.core.config_loader import load_llm_env, load_settings
from app.core.llm_router import LLMRouter
from app.core.orchestrator import CodeCouncilOrchestrator
from app.core.workspace import WorkspaceManager


async def _terminal_human_input(round_num: int) -> Optional[str]:
    prompt_text = f"\n[Interactive - Round {round_num}] Jump into the chat (or press Enter to skip): "
    return await asyncio.to_thread(input, prompt_text)


async def _run_cli(args: argparse.Namespace) -> int:
    settings = load_settings()
    if args.mode:
        settings.decision_mode = args.mode
    if args.interactive:
        settings.human_participation = "interactive"
    if args.lang:
        settings.chat_language = args.lang
    if args.delay is not None:
        settings.turn_delay_seconds = args.delay

    env_cfg = load_llm_env()
    registry = load_agents(DEFAULT_AGENTS_DIR)
    router = LLMRouter(env_config=env_cfg, turn_delay_seconds=settings.turn_delay_seconds)
    workspace = WorkspaceManager()
    orchestrator = CodeCouncilOrchestrator(
        router=router,
        registry=registry,
        workspace=workspace,
        settings=settings,
        agents_dir=DEFAULT_AGENTS_DIR,
    )

    human_cb = _terminal_human_input if settings.human_participation == "interactive" else None

    async for event in orchestrator.run_task(args.prompt, human_input_provider=human_cb):
        etype = event.type
        data = event.payload
        if etype == "task_started":
            print(f"\n=== CodeCouncil Task #{data['task_id']} ({data['slug']}) ===")
        elif etype == "phase_banner":
            print(f"\n--- {data['phase'].upper()} ---")
        elif etype == "message":
            if data.get("reply_to"):
                rq = data["reply_to"]
                print(f"  [Reply to {rq['sender_name']}: \"{rq['snippet']}\"]")
            print(f"[{data['badge']}] {data['sender_name']}: {data['content']}")
        elif etype == "guest_joined":
            guest = data["agent"]
            print(f"\n  🚪 {guest['name']} ({guest['badge']}) joined the group! (summoned by {data['summoned_by']})")
        elif etype == "team_plan":
            selected = [f"{s['agent_id']} -> {s['files']}" for s in data["selected_agents"]]
            print(f"\n=== FINAL SQUAD ({data['decision_mode']}) ===")
            for item in selected:
                print(f"  * {item}")
        elif etype == "file_written":
            print(f"  [File] {data['path']} (by {data['agent_id']})")
        elif etype == "qa_report":
            status = "PASSED" if data["passed"] else f"ISSUES: {data['issues']}"
            print(f"\n=== QA REPORT: {status} ===")
        elif etype == "task_completed":
            print(f"\nDone! Files saved in: {data['task_dir']}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a CodeCouncil group chat task from CLI.")
    parser.add_argument("prompt", help="Software/game/app task prompt")
    parser.add_argument("--mode", choices=["democratic", "moderated"], help="Decision mode")
    parser.add_argument("--lang", help="Chat language (e.g. bn, en)")
    parser.add_argument("--interactive", action="store_true", help="Enable human-in-the-loop")
    parser.add_argument("--delay", type=float, help="Turn delay seconds between LLM calls")
    args = parser.parse_args()
    return asyncio.run(_run_cli(args))


if __name__ == "__main__":
    sys.exit(main())
