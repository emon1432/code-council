"""Multi-Brain LLM Router with turn-based rate-limit queue and automatic fallback."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any, Awaitable, Callable, Optional

from app.core.config_loader import LLMEnvConfig
from app.schemas import AgentConfig

logger = logging.getLogger(__name__)

ProviderCallable = Callable[[str, str, str, bool], Awaitable[str]]

DEFAULT_PROVIDER_MODELS: dict[str, str] = {
    "gemini": "gemini-3.5-flash-lite",
    "groq": "llama-3.3-70b-versatile",
    "openrouter": "qwen/qwen-2.5-coder-32b-instruct:free",
    "ollama": "llama3.2",
}


class RateLimitError(Exception):
    """Raised when an upstream LLM provider returns HTTP 429 or quota exhaustion."""


class LLMRouterError(Exception):
    """Raised when all candidate providers fail to generate a response."""


def extract_json(raw_text: str) -> dict[str, Any]:
    """Extract a JSON object from raw LLM output or markdown code fences."""
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        parsed = json.loads(cleaned, strict=False)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                parsed = json.loads(cleaned[start : end + 1], strict=False)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Failed to parse JSON from LLM output: {exc}") from exc
        else:
            raise ValueError("No valid JSON object found in LLM output")

    if not isinstance(parsed, dict):
        raise ValueError(f"Expected JSON object, got {type(parsed).__name__}")
    return parsed


def _strip_code_fence(text: str) -> str:
    stripped = text.strip()
    fence = re.match(r"^```[a-zA-Z0-9_+-]*\s*\n([\s\S]*?)\n```$", stripped)
    if fence:
        return fence.group(1)
    return stripped


def parse_delimited_files(raw_text: str) -> list[dict[str, str]]:
    """Parse <<<FILE: path>>>...<<<END_FILE>>> blocks, falling back to JSON if needed."""
    pattern = re.compile(
        r"<<<FILE:\s*(.+?)\s*>>>\s*\r?\n([\s\S]*?)(?:\r?\n)?<<<END_FILE>>>",
        re.IGNORECASE,
    )
    matches = pattern.findall(raw_text)

    if not matches and "<<<FILE:" in raw_text:
        # Handle a truncated trailing block that omitted <<<END_FILE>>>
        open_match = re.search(
            r"<<<FILE:\s*(.+?)\s*>>>\s*\r?\n([\s\S]+)$", raw_text, re.IGNORECASE
        )
        if open_match:
            matches = [(open_match.group(1), open_match.group(2))]

    if matches:
        files: list[dict[str, str]] = []
        for path_str, body in matches:
            clean_path = path_str.strip().strip("`\"'")
            if clean_path:
                files.append({"path": clean_path, "content": _strip_code_fence(body)})
        if files:
            return files

    parsed = extract_json(raw_text)
    raw_files = parsed.get("files")
    if isinstance(raw_files, list) and raw_files:
        return [
            {"path": str(f["path"]), "content": str(f["content"])}
            for f in raw_files
            if isinstance(f, dict) and "path" in f and "content" in f
        ]
    raise ValueError("No generated files found in LLM output")


def _is_rate_limit_exception(exc: Exception) -> bool:
    """Detect rate limit / 429 errors across different provider SDKs."""
    text = str(exc).lower()
    return "429" in text or "rate limit" in text or "resource_exhausted" in text or "quota" in text


def _is_transient_exception(exc: Exception) -> bool:
    """Detect transient upstream server/overload errors eligible for backoff retry."""
    text = str(exc).lower()
    return any(
        token in text
        for token in (
            "503",
            "unavailable",
            "high demand",
            "overloaded",
            "500",
            "502",
            "504",
            "timeout",
            "temporarily",
        )
    )


class LLMRouter:
    """Routes agent calls to Shared Brain or Per-Agent Multi-Brain with 429 fallback."""

    def __init__(
        self,
        env_config: LLMEnvConfig,
        turn_delay_seconds: float = 4.0,
        provider_overrides: Optional[dict[str, ProviderCallable]] = None,
        max_retries: int = 3,
        retry_base_delay: float = 2.0,
    ) -> None:
        self.env_config = env_config
        self.turn_delay_seconds = max(0.0, turn_delay_seconds)
        self.max_retries = max(1, max_retries)
        self.retry_base_delay = max(0.0, retry_base_delay)
        self._queue_lock = asyncio.Lock()
        self._last_call_ts: float = 0.0
        self._providers: dict[str, ProviderCallable] = {
            "gemini": self._call_gemini,
            "groq": self._call_groq,
            "openrouter": self._call_openrouter,
            "ollama": self._call_ollama,
        }
        if provider_overrides:
            self._providers.update(provider_overrides)

    def resolve_provider_and_model(self, agent: AgentConfig) -> tuple[str, str]:
        """Resolve an agent's effective (provider, model) pair."""
        raw_provider = agent.llm.provider.strip().lower()
        raw_model = agent.llm.model.strip()

        if raw_provider == "default":
            provider = self.env_config.default_provider
            model = self.env_config.default_model if raw_model.lower() == "default" else raw_model
            return provider, model

        provider = raw_provider
        if raw_model.lower() == "default":
            if provider == "ollama":
                model = self.env_config.ollama_model
            else:
                model = DEFAULT_PROVIDER_MODELS.get(provider, self.env_config.default_model)
        else:
            model = raw_model
        return provider, model

    async def _respect_turn_delay(self) -> None:
        """Space consecutive LLM calls to stay within free-tier RPM limits."""
        if self.turn_delay_seconds <= 0 or self._last_call_ts <= 0:
            self._last_call_ts = time.monotonic()
            return

        elapsed = time.monotonic() - self._last_call_ts
        remaining = self.turn_delay_seconds - elapsed
        if remaining > 0:
            await asyncio.sleep(remaining)
        self._last_call_ts = time.monotonic()

    async def generate(
        self,
        agent: AgentConfig,
        system_prompt: str,
        user_prompt: str,
        response_json: bool = False,
    ) -> str:
        """Generate text for an agent using its configured brain and fallbacks."""
        primary_provider, primary_model = self.resolve_provider_and_model(agent)
        candidates: list[tuple[str, str]] = [(primary_provider, primary_model)]

        for fb in self.env_config.fallback_providers:
            if fb != primary_provider:
                fb_model = (
                    self.env_config.ollama_model
                    if fb == "ollama"
                    else DEFAULT_PROVIDER_MODELS.get(fb, self.env_config.default_model)
                )
                candidates.append((fb, fb_model))

        errors: list[str] = []
        async with self._queue_lock:
            await self._respect_turn_delay()

            for idx, (provider, model) in enumerate(candidates):
                handler = self._providers.get(provider)
                if handler is None:
                    errors.append(f"{provider}: unsupported provider")
                    continue

                has_more_candidates = idx < len(candidates) - 1
                for attempt in range(self.max_retries):
                    try:
                        return await handler(model, system_prompt, user_prompt, response_json)
                    except Exception as exc:
                        is_rate_limit = isinstance(exc, RateLimitError) or _is_rate_limit_exception(exc)
                        is_transient = _is_transient_exception(exc)

                        # Retry transient 503/5xx errors, or 429 when no fallback provider exists
                        should_retry = (is_transient or (is_rate_limit and not has_more_candidates)) and (
                            attempt < self.max_retries - 1
                        )
                        if should_retry:
                            delay = self.retry_base_delay * (2**attempt)
                            logger.warning(
                                "LLMRouter transient error on %s (%s), retry %d/%d in %.1fs: %s",
                                provider,
                                model,
                                attempt + 1,
                                self.max_retries,
                                delay,
                                exc,
                            )
                            if delay > 0:
                                await asyncio.sleep(delay)
                            continue

                        if is_rate_limit:
                            msg = f"{provider} ({model}) rate-limited: {exc}"
                            logger.warning("LLMRouter fallback triggered — %s", msg)
                            errors.append(msg)
                        else:
                            msg = f"{provider} ({model}) failed: {exc}"
                            logger.error("LLMRouter provider error — %s", msg)
                            errors.append(msg)
                        break

        raise LLMRouterError(
            f"All LLM providers failed for agent '{agent.id}': {'; '.join(errors)}"
        )

    async def generate_json(
        self,
        agent: AgentConfig,
        system_prompt: str,
        user_prompt: str,
        json_retries: int = 2,
    ) -> dict[str, Any]:
        """Generate and parse a strict JSON object response, retrying on malformed JSON."""
        prompt = user_prompt
        last_err: Optional[ValueError] = None
        for attempt in range(max(1, json_retries)):
            raw = await self.generate(
                agent=agent,
                system_prompt=system_prompt,
                user_prompt=prompt,
                response_json=True,
            )
            try:
                return extract_json(raw)
            except ValueError as exc:
                last_err = exc
                logger.warning(
                    "Invalid JSON from agent '%s' (attempt %d/%d): %s | raw_preview=%s",
                    agent.id,
                    attempt + 1,
                    json_retries,
                    exc,
                    repr(raw[:160]),
                )
                prompt = (
                    user_prompt
                    + "\n\nIMPORTANT: Your previous output was invalid JSON. "
                    "Return ONLY a strictly valid JSON object with all quotes and newlines properly escaped."
                )
        assert last_err is not None
        raise last_err

    async def _call_gemini(
        self, model: str, system_prompt: str, user_prompt: str, response_json: bool
    ) -> str:
        if not self.env_config.gemini_api_key:
            raise ValueError("GEMINI_API_KEY is not configured")

        from google import genai
        from google.genai import types

        def _sync_call() -> str:
            client = genai.Client(api_key=self.env_config.gemini_api_key)
            config_kwargs: dict[str, Any] = {"system_instruction": system_prompt}
            if response_json:
                config_kwargs["response_mime_type"] = "application/json"
            response = client.models.generate_content(
                model=model,
                contents=user_prompt,
                config=types.GenerateContentConfig(**config_kwargs),
            )
            return response.text or ""

        return await asyncio.to_thread(_sync_call)

    async def _call_groq(
        self, model: str, system_prompt: str, user_prompt: str, response_json: bool
    ) -> str:
        if not self.env_config.groq_api_key:
            raise ValueError("GROQ_API_KEY is not configured")

        from groq import AsyncGroq

        client = AsyncGroq(api_key=self.env_config.groq_api_key)
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if response_json:
            kwargs["response_format"] = {"type": "json_object"}

        resp = await client.chat.completions.create(**kwargs)
        return resp.choices[0].message.content or ""

    async def _call_openai_compat(
        self,
        base_url: str,
        api_key: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
        response_json: bool,
    ) -> str:
        from openai import AsyncOpenAI

        client = AsyncOpenAI(api_key=api_key, base_url=base_url)
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if response_json:
            kwargs["response_format"] = {"type": "json_object"}

        resp = await client.chat.completions.create(**kwargs)
        return resp.choices[0].message.content or ""

    async def _call_openrouter(
        self, model: str, system_prompt: str, user_prompt: str, response_json: bool
    ) -> str:
        if not self.env_config.openrouter_api_key:
            raise ValueError("OPENROUTER_API_KEY is not configured")

        return await self._call_openai_compat(
            base_url="https://openrouter.ai/api/v1",
            api_key=self.env_config.openrouter_api_key,
            model=model,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_json=response_json,
        )

    async def _call_ollama(
        self, model: str, system_prompt: str, user_prompt: str, response_json: bool
    ) -> str:
        return await self._call_openai_compat(
            base_url=self.env_config.ollama_base_url,
            api_key="ollama",
            model=model,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_json=response_json,
        )
