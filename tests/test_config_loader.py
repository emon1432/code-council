"""Tests for config/settings.yaml and .env loaders."""

from pathlib import Path
import pytest

from app.core.config_loader import (
    DEFAULT_ENV_PATH,
    DEFAULT_SETTINGS_PATH,
    load_llm_env,
    load_settings,
    save_settings,
)
from app.schemas import SessionSettings


def test_load_real_settings_yaml() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    assert DEFAULT_SETTINGS_PATH.exists()
    assert DEFAULT_ENV_PATH.parent == repo_root

    settings = load_settings()
    assert isinstance(settings, SessionSettings)
    assert settings.decision_mode in ("democratic", "moderated")
    assert settings.human_participation in ("autonomous", "interactive")
    assert settings.chat_language in ("bn", "en")
    assert settings.ui_language in ("bn", "en")
    assert settings.max_debate_rounds >= 1


def test_save_and_reload_settings(tmp_path: Path) -> None:
    target = tmp_path / "settings.yaml"
    custom = SessionSettings(
        decision_mode="moderated",
        human_participation="interactive",
        chat_language="en",
        ui_language="en",
        sound_effects=False,
        max_debate_rounds=3,
        smart_prefilter=False,
        turn_delay_seconds=1.5,
    )
    save_settings(custom, path=target)
    reloaded = load_settings(path=target)
    assert reloaded == custom


def test_load_settings_missing_file_returns_defaults(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.yaml"
    settings = load_settings(path=missing)
    assert settings == SessionSettings()


def test_load_settings_malformed_yaml_raises(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("decision_mode: [unclosed", encoding="utf-8")
    with pytest.raises(ValueError, match="Malformed settings YAML"):
        load_settings(path=bad)


def test_load_llm_env_with_monkeypatch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DEFAULT_PROVIDER", "groq")
    monkeypatch.setenv("DEFAULT_MODEL", "llama-3.3-70b-versatile")
    monkeypatch.setenv("FALLBACK_PROVIDERS", "gemini, openrouter")
    monkeypatch.setenv("GEMINI_API_KEY", "gem-test")
    monkeypatch.setenv("GROQ_API_KEY", "groq-test")

    env_cfg = load_llm_env(env_path=tmp_path / ".env.missing")
    assert env_cfg.default_provider == "groq"
    assert env_cfg.default_model == "llama-3.3-70b-versatile"
    assert env_cfg.fallback_providers == ["gemini", "openrouter"]
    assert env_cfg.gemini_api_key == "gem-test"
    assert env_cfg.groq_api_key == "groq-test"


def test_load_llm_env_from_dotenv_file_and_reload(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for var in ("DEFAULT_PROVIDER", "GEMINI_API_KEY", "GROQ_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    env_file = tmp_path / ".env"
    env_file.write_text("DEFAULT_PROVIDER=groq\nGROQ_API_KEY=first-key\n", encoding="utf-8")
    cfg1 = load_llm_env(env_path=env_file)
    assert cfg1.default_provider == "groq"
    assert cfg1.groq_api_key == "first-key"

    env_file.write_text("DEFAULT_PROVIDER=gemini\nGEMINI_API_KEY=updated-key\n", encoding="utf-8")
    cfg2 = load_llm_env(env_path=env_file)
    assert cfg2.default_provider == "gemini"
    assert cfg2.gemini_api_key == "updated-key"
