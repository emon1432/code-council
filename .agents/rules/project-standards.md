# CodeCouncil — Project Standards & Architecture Rules

## 1. Project Overview
`CodeCouncil` is an open-source, plug-and-play Multi-Agent programming languages group chat and software studio. Programming languages and tech-stack tools act as distinct AI personas, debate a user's task, negotiate the optimal stack (or summon missing technologies dynamically), divide roles, and generate real code into an isolated workspace.

## 2. Locked Technology Stack
- **Backend:** Python 3.10+, FastAPI, Uvicorn, Pydantic v2, PyYAML
- **LLM Routing:** Shared Brain & Per-Agent Multi-Brain (`google-genai`, `groq`, `openai` SDK for OpenRouter/Ollama) with turn-based spacing and automatic `429` fallback (`app/core/llm_router.py`)
- **Live Streaming:** Server-Sent Events (`SSE`) + REST `POST` for interactive human messages
- **Storage:** Pure JSON task logs (`logs/`) and isolated task workspaces (`projects/`) — no SQLite or external database required
- **Frontend:** Zero-build `HTML5` + `Tailwind CSS (CDN)` + `Alpine.js (CDN)` + `Lucide Icons (CDN)` + `Highlight.js (CDN)`

## 3. Core Architectural Rules
- **Plug-and-Play Roster (`agents/*.yaml`):** Every persona is defined as a YAML file in `agents/`. Files starting with `_` (such as `agents/_template.yaml`) are ignored by `app/core/agent_loader.py`.
- **Configurable Session Settings (`config/settings.yaml`):**
  - `decision_mode`: `"democratic"` (boss-free agent voting) or `"moderated"` (`Lead System Architect` verdict)
  - `human_participation`: `"autonomous"` (observer mode) or `"interactive"` (human-in-the-loop chat)
  - `chat_language`: `"bn"`, `"en"`, or any language code/name
  - `ui_language`: `"bn"` or `"en"`
  - `allow_dynamic_summon`: `true` | `false` (allows agents to summon missing technologies mid-debate)
  - `auto_save_guests`: `true` | `false` (persists summoned guest personas to `agents/`)
- **Single Event-Driven Core (`app/core/orchestrator.py`):** Both `cli.py` and the FastAPI SSE endpoint must consume the same `AsyncIterator[TaskEvent]` from `CodeCouncilOrchestrator.run_task()`. Never duplicate orchestration logic.
- **Zero Silent Failures:** Never swallow exceptions with empty `except` blocks. Always log contextual errors and propagate or emit structured error events cleanly.

## 4. Security & Sandbox Guardrails
- **Strict Path-Traversal Guard (`app/core/workspace.py`):** Generated files must only be written inside `projects/<task-id>/`. Reject absolute paths, drive letters, and `..` segments with `SecurityError`.
- **No Blind Auto-Execution:** Never automatically execute AI-generated code on the host machine. Write files safely and provide a `RUN_GUIDE.md`.
- **Secret Hygiene:** Never hardcode API keys. Keep secrets strictly in `.env` (git-ignored) and document only placeholders in `.env.example`.
