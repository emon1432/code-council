# CodeCouncil — Testing & Repository Hygiene Rules

## 1. Testing Standards
- All new modules, bug fixes, and features must include deterministic `pytest` tests in `tests/`.
- **Zero Real Network Calls in Unit Tests:** Inject mocked async provider callables into `LLMRouter` (`provider_overrides`) so tests run offline, fast, and deterministically.
- **Zero Skipped Tests:** Every test in the suite must run and pass (`0 failed`, `0 skipped`).
- **Security Tests Mandatory:** `app/core/workspace.py` path-traversal protections must remain covered against `..`, absolute paths, drive letters, and empty paths.

## 2. Code & Repository Hygiene
- Keep functions focused, typed, and documented with concise docstrings.
- Never leave behind debug statements (`print` debug traces, `pdb`, `console.log`).
- Keep `.gitignore` clean: `.env`, `conversations/`, `projects/`, `logs/`, `docs/`, `.venv/`, and `__pycache__/` must never be committed.
- Never include machine-specific absolute paths or external local project references in committed files.
