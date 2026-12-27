"""Configuration and environment loaders for CodeCouncil."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import yaml
from dotenv import load_dotenv
from pydantic import ValidationError

from app.schemas import SessionSettings

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_SETTINGS_PATH = BASE_DIR / "config" / "settings.yaml"
DEFAULT_ENV_PATH = BASE_DIR / ".env"


@dataclass
class LLMEnvConfig:
    """Environment configuration for Shared Brain and Multi-Brain LLM routing."""

    default_provider: str = "gemini"
    default_model: str = "gemini-3.5-flash-lite"
    fallback_providers: list[str] = field(default_factory=lambda: ["groq", "openrouter"])
    gemini_api_key: str = ""
    groq_api_key: str = ""
    openrouter_api_key: str = ""
    ollama_base_url: str = "http://localhost:11434/v1"
    ollama_model: str = "llama3.2"


def load_settings(path: Path = DEFAULT_SETTINGS_PATH) -> SessionSettings:
    """Load and validate session settings from YAML, using defaults if file is absent."""
    if not path.exists():
        return SessionSettings()

    try:
        raw_text = path.read_text(encoding="utf-8")
        data = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise ValueError(f"Malformed settings YAML at {path}: {exc}") from exc

    if data is None:
        return SessionSettings()
    if not isinstance(data, dict):
        raise ValueError(f"Settings YAML at {path} must be a mapping, got {type(data).__name__}")

    try:
        return SessionSettings.model_validate(data)
    except ValidationError as exc:
        raise ValueError(f"Invalid settings in {path}: {exc}") from exc


def save_settings(settings: SessionSettings, path: Path = DEFAULT_SETTINGS_PATH) -> None:
    """Persist validated session settings to YAML."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = settings.model_dump()
    path.write_text(
        yaml.safe_dump(payload, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def load_llm_env(env_path: Optional[Path] = DEFAULT_ENV_PATH) -> LLMEnvConfig:
    """Load LLM provider keys and defaults from .env and process environment."""
    if env_path is not None and env_path.exists():
        load_dotenv(dotenv_path=env_path, override=True)

    raw_fallbacks = os.getenv("FALLBACK_PROVIDERS", "groq,openrouter")
    fallbacks = [item.strip().lower() for item in raw_fallbacks.split(",") if item.strip()]

    return LLMEnvConfig(
        default_provider=os.getenv("DEFAULT_PROVIDER", "gemini").strip().lower() or "gemini",
        default_model=os.getenv("DEFAULT_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite",
        fallback_providers=fallbacks,
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
        openrouter_api_key=os.getenv("OPENROUTER_API_KEY", "").strip(),
        ollama_base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1").strip(),
        ollama_model=os.getenv("OLLAMA_MODEL", "llama3.2").strip(),
    )
