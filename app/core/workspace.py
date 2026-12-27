"""Unified sandboxed conversation workspace, Pure JSON log store, and ZIP exporter."""

from __future__ import annotations

import io
import re
import shutil
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from app.schemas import GeneratedFile, TaskLog

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_CONVERSATIONS_DIR = BASE_DIR / "conversations"


class SecurityError(ValueError):
    """Raised when a file path or task_id attempts to escape the sandbox."""


def slugify(text: str, max_length: int = 40) -> str:
    """Convert arbitrary prompt text into a clean ASCII directory slug."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower()).strip("-")
    if not cleaned:
        return "task"
    return cleaned[:max_length].strip("-") or "task"


class WorkspaceManager:
    """Manages unified conversations/<id>-<slug>/ folders (log.json + files/)."""

    def __init__(self, conversations_dir: Path = DEFAULT_CONVERSATIONS_DIR) -> None:
        self.conversations_dir = conversations_dir
        self.conversations_dir.mkdir(parents=True, exist_ok=True)

    def _next_task_id(self) -> str:
        max_num = 0
        if self.conversations_dir.exists():
            for entry in self.conversations_dir.iterdir():
                match = re.match(r"^(\d+)-", entry.name)
                if match:
                    max_num = max(max_num, int(match.group(1)))
        return f"{max_num + 1:02d}"

    def create_task_workspace(self, prompt: str) -> tuple[str, str, Path]:
        """Create conversations/<task_id>-<slug>/files/ and return (task_id, slug, files_dir)."""
        task_id = self._next_task_id()
        slug = slugify(prompt)
        conv_dir = self.conversations_dir / f"{task_id}-{slug}"
        files_dir = conv_dir / "files"
        files_dir.mkdir(parents=True, exist_ok=True)
        return task_id, slug, files_dir

    def get_conversation_dir(self, task_id: str) -> Path:
        """Locate an existing conversation directory by task_id."""
        for entry in sorted(self.conversations_dir.iterdir()):
            if entry.is_dir() and entry.name.startswith(f"{task_id}-"):
                return entry
        raise FileNotFoundError(f"Conversation directory not found for task_id '{task_id}'")

    def get_task_dir(self, task_id: str) -> Path:
        """Locate the generated files directory inside a conversation."""
        return self.get_conversation_dir(task_id) / "files"

    def sanitize_relative_path(self, files_dir: Path, rel_path: str) -> Path:
        """Validate that rel_path stays strictly inside files_dir."""
        raw = rel_path.strip()
        if not raw:
            raise SecurityError("File path cannot be empty")
        if raw.startswith(("/", "\\")) or ":" in raw:
            raise SecurityError(f"Absolute or drive-qualified path rejected: '{rel_path}'")

        normalized = raw.replace("\\", "/")
        posix = PurePosixPath(normalized)
        if ".." in posix.parts:
            raise SecurityError(f"Path traversal ('..') rejected: '{rel_path}'")

        resolved_root = files_dir.resolve()
        target = (files_dir / Path(*posix.parts)).resolve()
        if not target.is_relative_to(resolved_root) or target == resolved_root:
            raise SecurityError(f"Path escapes task sandbox: '{rel_path}'")
        return target

    def write_generated_files(self, files_dir: Path, files: list[GeneratedFile]) -> list[str]:
        """Safely write generated files inside files_dir and return POSIX relative paths."""
        written: list[str] = []
        resolved_root = files_dir.resolve()
        for item in files:
            target = self.sanitize_relative_path(files_dir, item.path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(item.content, encoding="utf-8")
            written.append(target.relative_to(resolved_root).as_posix())
        return written

    def read_task_files(self, files_dir: Path) -> dict[str, str]:
        """Read all generated files inside files_dir as {posix_rel_path: content}."""
        if not files_dir.exists():
            return {}
        resolved_root = files_dir.resolve()
        result: dict[str, str] = {}
        for path in sorted(files_dir.rglob("*")):
            if path.is_file():
                rel = path.resolve().relative_to(resolved_root).as_posix()
                result[rel] = path.read_text(encoding="utf-8", errors="replace")
        return result

    def save_task_log(self, task_log: TaskLog) -> Path:
        """Persist TaskLog as Pure JSON in conversations/<task_id>-<slug>/log.json."""
        conv_dir = self.conversations_dir / f"{task_log.task_id}-{task_log.slug}"
        conv_dir.mkdir(parents=True, exist_ok=True)
        log_path = conv_dir / "log.json"
        log_path.write_text(task_log.model_dump_json(indent=2), encoding="utf-8")
        return log_path

    def load_task_log(self, task_id: str) -> TaskLog:
        """Load a persisted TaskLog from conversations/<task_id>-*/log.json."""
        conv_dir = self.get_conversation_dir(task_id)
        log_path = conv_dir / "log.json"
        if not log_path.exists():
            raise FileNotFoundError(f"Task log not found for task_id '{task_id}'")
        return TaskLog.model_validate_json(log_path.read_text(encoding="utf-8"))

    def list_task_logs(self) -> list[dict[str, Any]]:
        """List summary metadata for all saved conversations, newest first."""
        summaries: list[dict[str, Any]] = []
        if not self.conversations_dir.exists():
            return summaries
        for entry in sorted(self.conversations_dir.iterdir(), reverse=True):
            if not entry.is_dir():
                continue
            log_path = entry / "log.json"
            if not log_path.is_file():
                continue
            log = TaskLog.model_validate_json(log_path.read_text(encoding="utf-8"))
            summaries.append(
                {
                    "task_id": log.task_id,
                    "slug": log.slug,
                    "prompt": log.prompt,
                    "status": log.status,
                    "created_at": log.created_at,
                    "chat_language": log.settings.chat_language,
                }
            )
        return summaries

    def export_task_zip(self, files_dir: Path) -> bytes:
        """Package all files in files_dir into an in-memory ZIP archive."""
        if not files_dir.exists():
            raise FileNotFoundError(f"Files directory does not exist: {files_dir}")
        buf = io.BytesIO()
        resolved_root = files_dir.resolve()
        with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(files_dir.rglob("*")):
                if path.is_file():
                    arcname = path.resolve().relative_to(resolved_root).as_posix()
                    zf.write(path, arcname=arcname)
        return buf.getvalue()

    def delete_task(self, task_id: str) -> bool:
        """Safely delete the entire conversations/<task_id>-* folder."""
        if not re.fullmatch(r"\d+", task_id):
            raise SecurityError(f"Invalid task_id for deletion: '{task_id}'")

        deleted = False
        root = self.conversations_dir.resolve()
        for entry in list(self.conversations_dir.glob(f"{task_id}-*")):
            resolved = entry.resolve()
            if resolved.is_relative_to(root) and entry.is_dir():
                shutil.rmtree(resolved)
                deleted = True
        return deleted
