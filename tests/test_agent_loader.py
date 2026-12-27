"""Tests for dynamic plug-and-play YAML agent loader."""

from pathlib import Path
import pytest

from app.core.agent_loader import load_agents


def test_load_real_agents_roster() -> None:
    registry = load_agents()
    enabled = registry.all_enabled()
    assert len(enabled) == 13
    assert registry.get_by_id("lang_example") is None  # _template.yaml skipped

    debating = registry.get_debating_agents()
    assert len(debating) == 11

    architect = registry.get_architect()
    assert architect is not None
    assert architect.id == "meta_architect"
    assert architect.badge == "ARCH"

    qa = registry.get_qa_reviewer()
    assert qa is not None
    assert qa.id == "meta_qa"
    assert qa.badge == "QA"

    for agent in enabled:
        assert agent.avatar_color.startswith("#")
        assert len(agent.badge) >= 2
        assert len(agent.official_docs) >= 1


def test_disabled_agent_filtering(tmp_path: Path) -> None:
    (tmp_path / "a.yaml").write_text(
        """
id: lang_a
name: "Lang A"
badge: "LA"
enabled: false
avatar_color: "#112233"
role_type: "language"
role_category: "Test"
personality: "Test"
strengths: ["fast"]
weaknesses: ["none"]
debate_style: "direct"
llm:
  provider: "default"
  model: "default"
""".strip(),
        encoding="utf-8",
    )
    reg_enabled_only = load_agents(tmp_path, include_disabled=False)
    assert len(reg_enabled_only.all_enabled()) == 0
    assert reg_enabled_only.get_by_id("lang_a") is None

    reg_all = load_agents(tmp_path, include_disabled=True)
    assert reg_all.get_by_id("lang_a") is not None


def test_duplicate_agent_id_raises(tmp_path: Path) -> None:
    yaml_body = """
id: lang_dup
name: "Dup"
badge: "DP"
enabled: true
avatar_color: "#112233"
role_type: "language"
role_category: "Test"
personality: "Test"
strengths: ["fast"]
weaknesses: ["none"]
debate_style: "direct"
""".strip()
    (tmp_path / "one.yaml").write_text(yaml_body, encoding="utf-8")
    (tmp_path / "two.yaml").write_text(yaml_body, encoding="utf-8")

    with pytest.raises(ValueError, match="Duplicate agent id 'lang_dup'"):
        load_agents(tmp_path)


def test_malformed_agent_yaml_raises(tmp_path: Path) -> None:
    (tmp_path / "broken.yaml").write_text("id: [unclosed", encoding="utf-8")
    with pytest.raises(ValueError, match="Malformed YAML in agent file broken.yaml"):
        load_agents(tmp_path)
