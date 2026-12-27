# CodeCouncil — UI/UX & Reels Studio Design Rules

## 1. Design Philosophy
The Web UI (`app/ui/`) must deliver a lively, modern **Messenger / WhatsApp / Discord** group-chat experience that works both for everyday interactive use and for clean screen recording (YouTube Shorts, Instagram Reels, Facebook Reels, TikTok).

- **Clean & Unbranded:** Never add custom watermarks or channel banners to the recording stage.

## 2. Dual View Modes
- **Studio Mode (`16:9` Desktop):**
  - Left sidebar: `+ New Task` button, task history, and quick settings toggles (`decision_mode`, `human_participation`, `chat_language`, `ui_language`, `sound_effects`, `dark/light` theme).
  - Center stage: main group chat with live bubbles and optional human chat input in `interactive` mode.
  - Right collapsible panel: live agent roster (`Speaking`, `Listening`, `Selected`, `Benched`), generated files tree, syntax-highlighted code viewer, and `.zip` download.
- **Reel / Recording Mode (`9:16` Vertical Stage):**
  - One-click toggle that hides sidebars and centers a crisp `9:16` mobile chat frame with auto-hiding playback controls.

## 3. Live Chat Drama & Replay
- **Typing Indicator:** Show animated typing dots (`<Agent> is typing...`) before messages appear.
- **Reply Quote Bubbles:** Support WhatsApp-style quoted replies (`reply_to`) during critique/roast rounds.
- **Dynamic Summon & Phase Banners:** Render distinct system banners for debate rounds, voting/verdict, and `🚪 <Tech> joined the group!` guest summons.
- **Final Squad Reveal Card:** Display selected agents, assigned files, and benched agents at the end of negotiation.
- **Smooth Replay Player (`1x / 1.5x / 2x`):** Replay saved Pure JSON logs from `logs/` with typing animations and optional subtle Web Audio pop sound effects, without waiting on live API rate limits.

## 4. Multi-Language (`i18n`) Rules
- `chat_language` controls the language of agent chat, roasts, and summaries. Source code, filenames, and JSON schema keys must **always** remain in standard English.
- `ui_language` loads interface strings from `app/ui/locales/<lang>.json` (`bn.json`, `en.json`).
