import os
import subprocess
from pathlib import Path

import pytest

from janitor import worktrees as wt
from janitor.core import Failure


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setattr(wt, "open_paths", list)
    repo = tmp_path.resolve() / "main"
    linked = repo.parent / "linked checkout"
    subprocess.run(["git", "init", "-qb", "main", repo], check=True)
    wt.git(repo, "config", "user.name", "Janitor tests")
    wt.git(repo, "config", "user.email", "test@example.org")
    (repo / ".gitignore").write_text("cache/\n")
    wt.git(repo, "add", ".gitignore")
    wt.git(repo, "commit", "-qm", "base")
    wt.git(repo, "worktree", "add", "-qb", "feature", str(linked))
    age(linked)
    return repo, linked


def age(path: Path) -> None:
    admin = Path(wt.git(path, "rev-parse", "--absolute-git-dir").strip())
    for name in ("HEAD", "logs/HEAD", "index"):
        os.utime(admin / name, (1000000000, 1000000000))


def test_preview_and_apply(
    checkout: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, path = checkout
    calls = []

    def fake(*args: str) -> str:
        calls.append(args)
        return ""

    original = wt.run
    monkeypatch.setattr(
        wt, "run", lambda *args: original(*args) if args[0] == "git" else fake(*args)
    )
    assert wt.worktrees(repo, 48, False, None)[0].action == "preview"
    assert not calls
    assert wt.worktrees(repo, 48, True, None)[0].action == "trashed"
    assert calls == [("/usr/bin/trash", str(path))]
    assert wt.git(repo, "branch", "--list", "feature").strip()


@pytest.mark.parametrize(
    "case",
    [
        "ignored",
        "untracked",
        "changed",
        "locked",
        "busy",
        "recent",
        "unmerged",
        "detached",
        "hidden",
    ],
)
def test_retained(
    checkout: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    repo, path = checkout
    match case:
        case "ignored":
            (path / "cache").mkdir()
            (path / "cache/data").write_text("local")
        case "untracked":
            (path / "draft").touch()
        case "changed":
            (path / ".gitignore").write_text("draft")
        case "locked":
            wt.git(repo, "worktree", "lock", str(path))
        case "busy":
            monkeypatch.setattr(wt, "open_paths", lambda: [str(path / "editor")])
        case "recent":
            (
                Path(wt.git(path, "rev-parse", "--absolute-git-dir").strip()) / "HEAD"
            ).touch()
        case "unmerged":
            wt.git(path, "commit", "-qm", "unmerged", "--allow-empty")
        case "detached":
            wt.git(path, "switch", "--detach")
        case "hidden":
            wt.git(path, "update-index", "--assume-unchanged", ".gitignore")
    if case != "recent":
        age(path)
    assert wt.worktrees(repo, 48, False, None)[0].action == "kept"


def test_late_edit_blocks_apply(
    checkout: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, path = checkout

    def edit(p: Path) -> int:
        assert p == path
        (p / "draft").touch()
        return 0

    monkeypatch.setattr(wt, "size", edit)
    original = wt.run

    def guarded(*args: str) -> str:
        assert args[0] == "git"
        return original(*args)

    monkeypatch.setattr(wt, "run", guarded)
    with pytest.raises(Failure, match="changed"):
        wt.worktrees(repo, 48, True, None)
    assert (path / "draft").exists()


def test_missing_history_keeps_checkout(checkout: tuple[Path, Path]) -> None:
    repo, path = checkout
    admin = Path(wt.git(path, "rev-parse", "--absolute-git-dir").strip())
    (admin / "logs/HEAD").rename(admin / "saved-log")
    item = wt.worktrees(repo, 48, False, None)[0]
    assert item.action == "kept"
    assert "history" in item.reason
