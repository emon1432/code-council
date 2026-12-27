"""Tests for Multi-Brain LLMRouter, JSON extraction, turn delay, and 429 fallback."""

import time
import pytest

from app.core.config_loader import LLMEnvConfig
from app.core.llm_router import LLMRouter, LLMRouterError, RateLimitError, extract_json
from app.schemas import AgentConfig, LLMOverride


def _make_agent(provider: str = "default", model: str = "default") -> AgentConfig:
    return AgentConfig(
        id="lang_test",
        name="TestLang",
        badge="TL",
        enabled=True,
        avatar_color="#123456",
        role_type="language",
        role_category="Testing",
        personality="Helpful",
        strengths=["fast"],
        weaknesses=["none"],
        debate_style="concise",
        llm=LLMOverride(provider=provider, model=model),
    )


def test_resolve_shared_and_multi_brain() -> None:
    env = LLMEnvConfig(default_provider="gemini", default_model="gemini-2.5-flash")
    router = LLMRouter(env_config=env, turn_delay_seconds=0.0)

    shared_agent = _make_agent("default", "default")
    assert router.resolve_provider_and_model(shared_agent) == ("gemini", "gemini-2.5-flash")

    override_provider_only = _make_agent("groq", "default")
    assert router.resolve_provider_and_model(override_provider_only) == (
        "groq",
        "llama-3.3-70b-versatile",
    )

    override_both = _make_agent("openrouter", "meta-llama/llama-3.3-70b-instruct:free")
    assert router.resolve_provider_and_model(override_both) == (
        "openrouter",
        "meta-llama/llama-3.3-70b-instruct:free",
    )


@pytest.mark.asyncio
async def test_fallback_on_rate_limit() -> None:
    calls: list[str] = []

    async def failing_gemini(model: str, sys_p: str, usr_p: str, as_json: bool) -> str:
        calls.append(f"gemini:{model}")
        raise RateLimitError("429 Too Many Requests")

    async def working_groq(model: str, sys_p: str, usr_p: str, as_json: bool) -> str:
        calls.append(f"groq:{model}")
        return "Hello from Groq fallback!"

    env = LLMEnvConfig(
        default_provider="gemini",
        default_model="gemini-2.5-flash",
        fallback_providers=["groq", "openrouter"],
    )
    router = LLMRouter(
        env_config=env,
        turn_delay_seconds=0.0,
        provider_overrides={"gemini": failing_gemini, "groq": working_groq},
    )

    result = await router.generate(_make_agent(), "sys", "usr")
    assert result == "Hello from Groq fallback!"
    assert calls == ["gemini:gemini-2.5-flash", "groq:llama-3.3-70b-versatile"]


@pytest.mark.asyncio
async def test_all_providers_fail_raises_router_error() -> None:
    async def always_fail(model: str, sys_p: str, usr_p: str, as_json: bool) -> str:
        raise RuntimeError("connection error")

    env = LLMEnvConfig(
        default_provider="gemini",
        default_model="gemini-2.5-flash",
        fallback_providers=["groq"],
    )
    router = LLMRouter(
        env_config=env,
        turn_delay_seconds=0.0,
        provider_overrides={"gemini": always_fail, "groq": always_fail},
    )

    with pytest.raises(LLMRouterError, match="All LLM providers failed"):
        await router.generate(_make_agent(), "sys", "usr")


@pytest.mark.asyncio
async def test_turn_delay_spacing() -> None:
    async def fast_provider(model: str, sys_p: str, usr_p: str, as_json: bool) -> str:
        return "ok"

    env = LLMEnvConfig(default_provider="gemini", default_model="gemini-2.5-flash")
    router = LLMRouter(
        env_config=env,
        turn_delay_seconds=0.15,
        provider_overrides={"gemini": fast_provider},
    )

    start = time.monotonic()
    await router.generate(_make_agent(), "sys", "1")
    await router.generate(_make_agent(), "sys", "2")
    elapsed = time.monotonic() - start
    assert elapsed >= 0.14


@pytest.mark.asyncio
async def test_extract_json_and_generate_json() -> None:
    assert extract_json('{"ok": true}') == {"ok": True}
    assert extract_json('Here it is:\n```json\n{"count": 3}\n```') == {"count": 3}

    with pytest.raises(ValueError):
        extract_json("not json at all")

    async def json_provider(model: str, sys_p: str, usr_p: str, as_json: bool) -> str:
        assert as_json is True
        return '```json\n{"agent_id": "lang_python", "files": []}\n```'

    env = LLMEnvConfig(default_provider="gemini", default_model="gemini-2.5-flash")
    router = LLMRouter(
        env_config=env,
        turn_delay_seconds=0.0,
        provider_overrides={"gemini": json_provider},
    )
    parsed = await router.generate_json(_make_agent(), "sys", "usr")
    assert parsed["agent_id"] == "lang_python"


@pytest.mark.asyncio
async def test_transient_503_retries_and_succeeds() -> None:
    attempts = 0

    async def flaky_gemini(model: str, sys_p: str, usr_p: str, as_json: bool) -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise RuntimeError("503 UNAVAILABLE: high demand")
        return "Recovered on 3rd try!"

    env = LLMEnvConfig(default_provider="gemini", default_model="gemini-3.5-flash-lite")
    router = LLMRouter(
        env_config=env,
        turn_delay_seconds=0.0,
        provider_overrides={"gemini": flaky_gemini},
        max_retries=3,
        retry_base_delay=0.01,
    )

    result = await router.generate(_make_agent(), "sys", "usr")
    assert result == "Recovered on 3rd try!"
    assert attempts == 3
