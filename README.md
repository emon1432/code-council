# CodeCouncil

**An open-source, zero-cost Multi-Agent Programming Languages Group Chat & Software Studio.**

Put programming languages and tech-stack tools (`Python`, `JavaScript/TypeScript`, `PHP`, `Rust`, `C++`, `Go`, `Java/Kotlin`, `HTML/CSS`, `SQL`, `Redis`, `Docker` — plus dynamically summoned guests like `MongoDB` or `Firebase`) into one lively group chat. Chat naturally with them about any software, game, website, or system idea: they discuss UI/UX, color palettes, schemas, and architecture with you, decide the optimal stack without over-engineering, and generate runnable code into an isolated folder.

---

## Highlights

- **Natural Multi-Turn Group Chat:** Just like Messenger or WhatsApp — say `"Hello"` for a quick 1-line greeting, propose a big system (like a *School Management System*) to brainstorm design, colors, tables & architecture with the team, and say `"Go ahead, start coding"` whenever you're ready to build or fix files in the exact same conversation.
- **Organic Non-Serial Flow:** No robotic alphabetical roll-calls. Only relevant technologies speak, quote each other with WhatsApp-style **Reply Quotes**, and hand off directly to whoever they challenge next.
- **Dynamic Guest Summoning:** Missing a technology for your task (e.g., `Firebase`, `MongoDB`, `Flutter`)? Agents summon it mid-chat (`🚪 Firebase joined the group!`), synthesize a persona on the fly, and optionally save it to `agents/` (`auto_save_guests: true`).
- **Messenger / WhatsApp-Vibe & Reels-Ready UI (Zero-Build):**
  - **Studio Mode (`16:9`)** with Messenger-style conversation threads, bottom Settings modal, Group Info panel (Team Members + Project Files & Folders), syntax-highlighted code viewer, and one-click `.zip` export.
  - **Reel Mode (`9:16`):** Clean, distraction-free vertical mobile chat frame with auto-hiding playback controls — ready for screen recording YouTube Shorts, Instagram Reels, or TikTok (no watermarks).
  - **Smooth Replay Player (`1x / 1.5x / 2x`):** Replay any saved conversation (or the built-in **Demo Chat** with zero API keys!) with realistic typing indicators and optional Web Audio pop sound effects.
  - **Official Tech Logos:** Crisp Devicon logos for every language and framework.
- **Multi-Language (`i18n`):** Configure `chat_language` (`bn`, `en`, or any language) for agent conversations while keeping generated code and filenames in standard English, and switch `ui_language` (`en`, `bn`, or add your own `app/ui/locales/<lang>.json`).
- **Plug-and-Play `agents/*.yaml` + Multi-Brain LLM Router:** Add or edit agents purely via YAML. Run all agents on **1 free API key** (Shared Brain) or assign different free providers (`Gemini`, `Groq`, `OpenRouter`, or local `Ollama`) per agent, with turn-based spacing, automatic `503` backoff retries, and `429` provider fallback.
- **Unified Pure JSON Storage:** Every conversation lives cleanly in `conversations/<id>-<slug>/` (`log.json` + sandboxed `files/`) — no external database or Node build step required.

---

## Quick Start

### 1. Clone & Install
```bash
git clone https://github.com/<your-username>/code-council.git
cd code-council

python -m venv .venv
# Windows (PowerShell):
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -r requirements.txt
```

### 2. Configure a Free API Key
Copy `.env.example` to `.env` and add at least one free API key:
```bash
cp .env.example .env
```

```env
DEFAULT_PROVIDER=gemini
DEFAULT_MODEL=gemini-3.5-flash-lite
FALLBACK_PROVIDERS=groq,openrouter

GEMINI_API_KEY=your_google_ai_studio_key
GROQ_API_KEY=your_optional_groq_key
OPENROUTER_API_KEY=your_optional_openrouter_key
```

> **Free API Keys (No Credit Card Required):**
> - **Gemini:** [Google AI Studio](https://aistudio.google.com/)
> - **Groq (Recommended fast fallback):** [Groq Console](https://console.groq.com/)
> - **OpenRouter:** [OpenRouter](https://openrouter.ai/)

### 3. Launch the Studio
```bash
python run.py
```
Open **`http://127.0.0.1:8000`** in your browser!

> **Want to preview the UI without an API key?** Click the **`🎬`** button in the top-left sidebar to play the built-in Demo Chat and try **`Reel Mode (9:16)`** and **`Replay (1x/1.5x/2x)`** immediately.

---

## CLI Usage

You can also run a group chat directly from your terminal using the exact same orchestrator:
```bash
python cli.py "Build a 2D Snake game" --lang en --delay 2
```

---

## Plug-and-Play Agents (`agents/*.yaml`)

Anyone can add, customize, or disable technologies without touching Python code:
1. Copy `agents/_template.yaml` to `agents/<your_tech>.yaml` (files starting with `_` are ignored).
2. Set `enabled: true` and customize its `name`, `badge`, `icon` (Devicon class), `avatar_color`, `personality`, and `official_docs`.
3. Optionally override its LLM brain in the `llm` block:

```yaml
id: lang_zig
name: "Zig"
badge: "ZIG"
icon: "devicon-zig-original colored"
enabled: true
avatar_color: "#F7A41D"
role_type: "language"
role_category: "Systems & Comptime"
personality: "Minimalist systems perfectionist who hates hidden control flow."
official_docs:
  - "https://ziglang.org/documentation/master/"
debate_style: "Direct, sharp, zero-bloat"
llm:
  provider: "groq"                  # "default" | "gemini" | "groq" | "openrouter" | "ollama"
  model: "llama-3.3-70b-versatile"  # "default" or provider-specific model
```

---

## Configuration (`config/settings.yaml`)

All settings can be edited in `config/settings.yaml` or live from the bottom **`⚙️ Settings`** modal in the Web UI:

| Setting | Default | Description |
| :--- | :--- | :--- |
| `chat_language` | `"bn"` | Language agents chat in (`"bn"`, `"en"`, or any language) |
| `ui_language` | `"en"` | Web UI locale (`"en"`, `"bn"`, loaded from `app/ui/locales/`) |
| `allow_dynamic_summon` | `true` | Allow agents to summon missing technologies mid-chat |
| `auto_save_guests` | `false` | Permanently save summoned guest personas to `agents/` |
| `sound_effects` | `true` | Subtle Web Audio pop sound on incoming chat messages |
| `max_debate_rounds` | `2` | Maximum discussion rounds (`1–4`) |
| `smart_prefilter` | `true` | Invite only relevant technologies to save API calls |
| `turn_delay_seconds` | `4` | Rate-limit safe delay between consecutive LLM calls |

---

## Project Structure

```text
code-council/
├── agents/                 # Plug-and-play tech personas (*.yaml + _template.yaml)
├── app/
│   ├── main.py             # FastAPI app factory & static UI mount
│   ├── schemas.py          # Strict Pydantic v2 data contracts
│   ├── api/
│   │   └── routes.py       # REST + SSE streaming endpoints & Demo Log
│   ├── core/
│   │   ├── agent_loader.py # Dynamic YAML roster loader
│   │   ├── config_loader.py# settings.yaml & .env loader
│   │   ├── llm_router.py   # Multi-Brain router, 429/503 retries & delimited file parser
│   │   ├── prompts.py      # Intent router, product-first group chat, codegen & QA prompts
│   │   ├── orchestrator.py # Event-driven AsyncGenerator consumed by CLI & SSE
│   │   └── workspace.py    # Sandboxed conversations/<id>-<slug>/ writer & ZIP export
│   └── ui/
│       ├── index.html      # Studio (16:9) + Reel Mode (9:16) + Settings Modal
│       ├── css/studio.css  # Messenger/WhatsApp bubbles, dark/light themes, spring animations
│       ├── js/app.js       # Alpine.js store, SSE client, Smooth Replay Player, Sound FX
│       └── locales/        # i18n dictionaries (en.json, bn.json)
├── config/
│   └── settings.yaml       # Default studio settings
├── tests/                  # Deterministic offline pytest suite
├── cli.py                  # Terminal runner
├── run.py                  # One-command web server launcher
├── .env.example            # API key template
└── requirements.txt
```

---

## Security & Testing

- **Strict Sandbox:** `app/core/workspace.py` rejects `..` traversal, absolute paths, and drive letters with `SecurityError` — agents can only write inside `conversations/<id>-<slug>/files/`.
- **No Blind Auto-Execution:** Generated code is saved cleanly for you to inspect, preview, or download as `.zip` rather than executed automatically on your host machine.
- **Offline Test Suite:** Run the full `pytest` suite anytime (no API keys required):

```bash
pytest -v
```

---

## Contributing & License

Contributions are welcome! Add new language/framework YAML personas in `agents/`, contribute new UI translations in `app/ui/locales/`, or open an issue/PR.

Licensed under the **MIT License**.
