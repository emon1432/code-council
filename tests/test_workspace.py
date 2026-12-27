"""Tests for unified conversations/ WorkspaceManager, Pure JSON logs, and ZIP exports."""

import io
import zipfile
from pathlib import Path
import pytest

from app.core.workspace import SecurityError, WorkspaceManager, slugify
from app.schemas import GeneratedFile, SessionSettings, TaskLog


def test_slugify_and_sequential_workspace_creation(tmp_path: Path) -> None:
    assert slugify("Build a 2D Snake Game!") == "build-a-2d-snake-game"
    assert slugify("!!!") == "task"

    wm = WorkspaceManager(conversations_dir=tmp_path / "conversations")
    id1, slug1, files_dir1 = wm.create_task_workspace("Snake Game")
    id2, slug2, files_dir2 = wm.create_task_workspace("Expense Tracker")

    assert id1 == "01"
    assert slug1 == "snake-game"
    assert files_dir1.exists()
    assert files_dir1.name == "files"
    assert files_dir1.parent.name == "01-snake-game"

    assert id2 == "02"
    assert slug2 == "expense-tracker"
    assert files_dir2.exists()
    assert wm.get_task_dir("01") == files_dir1


@pytest.mark.parametrize(
    "bad_path",
    [
        "",
        "   ",
        "../evil.txt",
        "src/../../evil.txt",
        "/etc/passwd",
        "\\Windows\\System32\\evil.txt",
        "C:\\evil.txt",
        "D:/evil.txt",
    ],
)
def test_path_traversal_and_absolute_paths_blocked(tmp_path: Path, bad_path: str) -> None:
    wm = WorkspaceManager(conversations_dir=tmp_path / "conversations")
    _, _, files_dir = wm.create_task_workspace("Security Test")

    with pytest.raises(SecurityError):
        wm.sanitize_relative_path(files_dir, bad_path)


def test_write_read_json_log_zip_and_delete(tmp_path: Path) -> None:
    wm = WorkspaceManager(conversations_dir=tmp_path / "conversations")
    task_id, slug, files_dir = wm.create_task_workspace("Demo App")

    written = wm.write_generated_files(
        files_dir,
        [
            GeneratedFile(path="index.html", content="<h1>Hi</h1>"),
            GeneratedFile(path="src/app.js", content="console.log('ok');"),
        ],
    )
    assert written == ["index.html", "src/app.js"]

    files = wm.read_task_files(files_dir)
    assert files["index.html"] == "<h1>Hi</h1>"
    assert files["src/app.js"] == "console.log('ok');"

    log = TaskLog(
        task_id=task_id,
        slug=slug,
        prompt="Demo App",
        settings=SessionSettings(),
        status="completed",
        created_at="2026-12-27T12:00:00Z",
    )
    log_path = wm.save_task_log(log)
    assert log_path == tmp_path / "conversations" / "01-demo-app" / "log.json"

    loaded = wm.load_task_log(task_id)
    assert loaded.task_id == task_id
    assert loaded.status == "completed"

    listed = wm.list_task_logs()
    assert len(listed) == 1
    assert listed[0]["task_id"] == task_id

    zip_bytes = wm.export_task_zip(files_dir)
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        names = sorted(zf.namelist())
        assert names == ["index.html", "src/app.js"]
        assert zf.read("index.html").decode("utf-8") == "<h1>Hi</h1>"

    assert wm.delete_task(task_id) is True
    assert wm.delete_task(task_id) is False
    assert wm.list_task_logs() == []
    assert not files_dir.parent.exists()

    with pytest.raises(SecurityError):
        wm.delete_task("../01")
