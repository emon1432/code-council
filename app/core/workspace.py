"""Sandboxed workspace writer, Pure JSON log store, and ZIP exporter."""

from __future__ import annotations

import io
import re
import shutil
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from app.schemas import GeneratedFile, TaskLog

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_PROJECTS_DIR = BASE_DIR / "projects"
DEFAULT_LOGS_DIR = BASE_DIR / "logs"


class SecurityError(ValueError):
    """Raised when a file path attempts to escape the task sandbox."""


def slugify(text: str, max_length: int = 40) -> str:
    """Convert arbitrary prompt text into a clean ASCII directory slug."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower()).strip("-")
    if not cleaned:
        return "task"
    return cleaned[:max_length].strip("-") or "task"


class WorkspaceManager:
    """Manages isolated task folders, Pure JSON task logs, and ZIP exports."""

    def __init__(
        self,
        projects_dir: Path = DEFAULT_PROJECTS_DIR,
        logs_dir: Path = DEFAULT_LOGS_DIR,
    ) -> None:
        self.projects_dir = projects_dir
        self.logs_dir = logs_dir
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)

    def _next_task_id(self) -> str:
        max_num = 0
        for directory in (self.projects_dir, self.logs_dir):
            if not directory.exists():
                continue
            for entry in directory.iterdir():
                match = re.match(r"^(\d+)-", entry.name)
                if match:
                    max_num = max(max_num, int(match.group(1)))
        return f"{max_num + 1:02d}"

    def create_task_workspace(self, prompt: str) -> tuple[str, str, Path]:
        """Create a fresh isolated projects/<task_id>-<slug>/ directory."""
        task_id = self._next_task_id()
        slug = slugify(prompt)
        task_dir = self.projects_dir / f"{task_id}-{slug}"
        task_dir.mkdir(parents=True, exist_ok=True)
        return task_id, slug, task_dir

    def get_task_dir(self, task_id: str) -> Path:
        """Locate an existing task workspace directory by task_id."""
        for entry in sorted(self.projects_dir.iterdir()):
            if entry.is_dir() and entry.name.startswith(f"{task_id}-"):
                return entry
        raise FileNotFoundError(f"Workspace directory not found for task_id '{task_id}'")

    def sanitize_relative_path(self, task_dir: Path, rel_path: str) -> Path:
        """Validate that rel_path stays strictly inside task_dir."""
        raw = rel_path.strip()
        if not raw:
            raise SecurityError("File path cannot be empty")
        if raw.startswith(("/", "\\")) or ":" in raw:
            raise SecurityError(f"Absolute or drive-qualified path rejected: '{rel_path}'")

        normalized = raw.replace("\\", "/")
        posix = PurePosixPath(normalized)
        if ".." in posix.parts:
            raise SecurityError(f"Path traversal ('..') rejected: '{rel_path}'")

        resolved_root = task_dir.resolve()
        target = (task_dir / Path(*posix.parts)).resolve()
        if not target.is_relative_to(resolved_root) or target == resolved_root:
            raise SecurityError(f"Path escapes task sandbox: '{rel_path}'")
        return target

    def write_generated_files(self, task_dir: Path, files: list[GeneratedFile]) -> list[str]:
        """Safely write generated files inside task_dir and return POSIX relative paths."""
        written: list[str] = []
        resolved_root = task_dir.resolve()
        for item in files:
            target = self.sanitize_relative_path(task_dir, item.path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(item.content, encoding="utf-8")
            written.append(target.relative_to(resolved_root).as_posix())
        return written

    def read_task_files(self, task_dir: Path) -> dict[str, str]:
        """Read all generated files inside task_dir as {posix_rel_path: content}."""
        if not task_dir.exists():
            return {}
        resolved_root = task_dir.resolve()
        result: dict[str, str] = {}
        for path in sorted(task_dir.rglob("*")):
            if path.is_file():
                rel = path.resolve().relative_to(resolved_root).as_posix()
                result[rel] = path.read_text(encoding="utf-8", errors="replace")
        return result

    def save_task_log(self, task_log: TaskLog) -> Path:
        """Persist TaskLog as Pure JSON in logs/<task_id>-<slug>.json."""
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        log_path = self.logs_dir / f"{task_log.task_id}-{task_log.slug}.json"
        log_path.write_text(task_log.model_dump_json(indent=2), encoding="utf-8")
        return log_path

    def load_task_log(self, task_id: str) -> TaskLog:
        """Load a persisted TaskLog by task_id."""
        for entry in sorted(self.logs_dir.glob(f"{task_id}-*.json")):
            return TaskLog.model_validate_json(entry.read_text(encoding="utf-8"))
        raise FileNotFoundError(f"Task log not found for task_id '{task_id}'")

    def list_task_logs(self) -> list[dict[str, Any]]:
        """List summary metadata for all saved task logs, newest first."""
        summaries: list[dict[str, Any]] = []
        for entry in sorted(self.logs_dir.glob("*.json"), reverse=True):
            log = TaskLog.model_validate_json(entry.read_text(encoding="utf-8"))
            summaries.append(
                {
                    "task_id": log.task_id,
                    "slug": log.slug,
                    "prompt": log.prompt,
                    "status": log.status,
                    "created_at": log.created_at,
                    "decision_mode": log.settings.decision_mode,
                    "chat_language": log.settings.chat_language,
                }
            )
        return summaries

    def export_task_zip(self, task_dir: Path) -> bytes:
        """Package all files in task_dir into an in-memory ZIP archive."""
        if not task_dir.exists():
            raise FileNotFoundError(f"Task directory does not exist: {task_dir}")
        buf = io.BytesIO()
        resolved_root = task_dir.resolve()
        with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(task_dir.rglob("*")):
                if path.is_file():
                    arcname = path.resolve().relative_to(resolved_root).as_posix()
                    zf.write(path, arcname=arcname)
        return buf.getvalue()

    def delete_task(self, task_id: str) -> bool:
        """Safely delete both logs/<task_id>-*.json and projects/<task_id>-*."""
        if not re.fullmatch(r"\d+", task_id):
            raise SecurityError(f"Invalid task_id for deletion: '{task_id}'")

        deleted = False
        logs_root = self.logs_dir.resolve()
        for entry in list(self.logs_dir.glob(f"{task_id}-*.json")):
            resolved = entry.resolve()
            if resolved.is_relative_to(logs_root) and entry.is_file():
                entry.unlink()
                deleted = True

        projects_root = self.projects_dir.resolve()
        for entry in list(self.projects_dir.glob(f"{task_id}-*")):
            resolved = entry.resolve()
            if resolved.is_relative_to(projects_root) and entry.is_dir():
                shutil.rmtree(resolved)
                deleted = True

        return deleted
