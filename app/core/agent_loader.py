"""Dynamic plug-and-play YAML agent loader."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import yaml
from pydantic import ValidationError

from app.schemas import AgentConfig

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_AGENTS_DIR = BASE_DIR / "agents"


class AgentRegistry:
    """In-memory registry of loaded agents with role-based query helpers."""

    def __init__(self, agents: list[AgentConfig]) -> None:
        self.agents = agents
        self._by_id: dict[str, AgentConfig] = {agent.id: agent for agent in agents}

    def all_enabled(self) -> list[AgentConfig]:
        """Return all enabled agents."""
        return [agent for agent in self.agents if agent.enabled]

    def get_debating_agents(self) -> list[AgentConfig]:
        """Return enabled programming language and infrastructure agents."""
        return [
            agent
            for agent in self.agents
            if agent.enabled and agent.role_type in ("language", "infra")
        ]

    def get_architect(self) -> Optional[AgentConfig]:
        """Return the enabled Lead System Architect agent, if any."""
        for agent in self.agents:
            if agent.enabled and agent.role_type == "architect":
                return agent
        return None

    def get_qa_reviewer(self) -> Optional[AgentConfig]:
        """Return the enabled QA & Code Reviewer agent, if any."""
        for agent in self.agents:
            if agent.enabled and agent.role_type == "qa":
                return agent
        return None

    def get_by_id(self, agent_id: str) -> Optional[AgentConfig]:
        """Look up an agent by its unique ID."""
        return self._by_id.get(agent_id)


def load_agents(
    agents_dir: Path = DEFAULT_AGENTS_DIR,
    include_disabled: bool = False,
) -> AgentRegistry:
    """Load and validate all plug-and-play YAML agent files from agents_dir."""
    if not agents_dir.exists() or not agents_dir.is_dir():
        raise FileNotFoundError(f"Agents directory not found: {agents_dir}")

    yaml_files = sorted(
        p
        for p in agents_dir.iterdir()
        if p.is_file()
        and p.suffix.lower() in (".yaml", ".yml")
        and not p.name.startswith("_")
    )

    loaded: list[AgentConfig] = []
    seen_ids: dict[str, Path] = {}

    for path in yaml_files:
        try:
            raw_text = path.read_text(encoding="utf-8")
            data = yaml.safe_load(raw_text)
        except yaml.YAMLError as exc:
            raise ValueError(f"Malformed YAML in agent file {path.name}: {exc}") from exc

        if not isinstance(data, dict):
            raise ValueError(f"Agent file {path.name} must contain a YAML mapping")

        try:
            agent = AgentConfig.model_validate(data)
        except ValidationError as exc:
            raise ValueError(f"Invalid agent schema in {path.name}: {exc}") from exc

        if agent.id in seen_ids:
            raise ValueError(
                f"Duplicate agent id '{agent.id}' in {path.name} (already defined in {seen_ids[agent.id].name})"
            )
        seen_ids[agent.id] = path

        if include_disabled or agent.enabled:
            loaded.append(agent)

    return AgentRegistry(loaded)
