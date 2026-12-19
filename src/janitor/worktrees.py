"""Local-only adaptation of Janitor's merged, clean, idle worktree checks."""

import os
import time
from dataclasses import dataclass
from pathlib import Path

from .core import Failure, Item, run, size


def git(repo: Path, *args: str) -> str:
    return run(
        "git",
        "--no-optional-locks",
        "--no-lazy-fetch",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "core.hooksPath=/dev/null",
        "-C",
        str(repo),
        *args,
    )


@dataclass(frozen=True)
class Tree:
    path: Path
    head: str
    branch: str
    locked: bool


def trees(repo: Path) -> list[Tree]:
    if any(
        key in os.environ
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE")
    ):
        raise Failure(
            "Run outside a Git hook, without Git directory or index overrides."
        )
    records = git(repo, "worktree", "list", "--porcelain", "-z")
    result = []
    for row in records.rstrip("\0").split("\0\0"):
        fields = {}
        for attr in row.split("\0"):
            key, _, value = attr.partition(" ")
            fields[key] = value
        if "bare" in fields or "worktree" not in fields or "HEAD" not in fields:
            raise Failure("Expected a non-bare Git repository.")
        result.append(
            Tree(
                Path(fields["worktree"]),
                fields["HEAD"],
                fields.get("branch", "").removeprefix("refs/heads/"),
                "locked" in fields or "prunable" in fields,
            )
        )
    if result[0].path != repo or result[0].branch != "main":
        raise Failure("Choose the primary checkout with main checked out.")
    return result


def open_paths() -> list[str]:
    output = run("/usr/sbin/lsof", "-nP", "-u", str(os.getuid()), "-Fn")
    paths = [line[1:] for line in output.splitlines() if line.startswith("n/")]
    if not paths:
        raise Failure("Could not check open files.")
    return paths


def keep_reason(repo: Path, tree: Tree, hours: int, opened: list[str]) -> str:
    path = tree.path
    if tree.locked or not tree.branch or tree.branch == "main":
        return "locked, detached or unavailable"
    if (
        not path.is_absolute()
        or not path.is_dir()
        or path.resolve() != path
        or not (path / ".git").is_file()
        or (path / ".git").is_symlink()
        or path in repo.parents
        or path == repo
        or any(not c.isprintable() for c in str(path))
    ):
        return "path unavailable or indirect"
    if git(path, "rev-parse", "--show-toplevel").rstrip("\n") != str(path):
        return "checkout moved"
    admin = Path(git(path, "rev-parse", "--absolute-git-dir").rstrip("\n"))
    if admin.parent != repo / ".git/worktrees" or admin.is_symlink():
        return "separate Git directory"
    if git(repo, "merge-base", "refs/heads/main", tree.head).strip() != tree.head:
        return "unmerged"
    if any(
        (admin / marker).exists()
        for marker in (
            "MERGE_HEAD",
            "CHERRY_PICK_HEAD",
            "REVERT_HEAD",
            "rebase-merge",
            "rebase-apply",
            "sequencer",
            "BISECT_START",
            "index.lock",
            "HEAD.lock",
            "locked",
        )
    ):
        return "Git operation or lock"
    stamps = [admin / "index", admin / "HEAD", admin / "logs/HEAD"]
    try:
        latest = max(f.stat().st_mtime for f in stamps)
    except OSError:
        return "incomplete Git activity history"
    if time.time() - latest < hours * 3600:
        return "recent Git activity"
    if any(p == str(path) or p.startswith(f"{path}/") for p in opened):
        return "in use"
    if git(
        path,
        "status",
        "--porcelain=v1",
        "-z",
        "--ignored",
        "--untracked-files=normal",
        "--ignore-submodules=none",
    ):
        return "local changes or ignored files"
    if any(
        line.startswith(("S ", "s ")) or line[:1].islower()
        for line in git(path, "ls-files", "-v", "-z").split("\0")
    ):
        return "hidden index changes possible"
    if (path / ".gitmodules").exists():
        return "submodules"
    return ""


def worktrees(repo: Path, hours: int, apply: bool, target: int | None) -> list[Item]:
    repo = repo.resolve(strict=True)
    primary, *linked = trees(repo)
    opened = open_paths() if linked else []
    items = []
    for tree in linked:
        path = tree.path
        item = Item(tree.branch or str(path), path, "kept", "")
        items.append(item)
        item.reason = keep_reason(repo, tree, hours, opened)
        if item.reason:
            continue
        item.size_bytes = size(path)
        item.action, item.reason = "preview", "move to Trash"
        item.measure(target)
        if not apply or item.action != "preview":
            continue
        current = trees(repo)
        if (
            current[0] != primary
            or tree not in current
            or keep_reason(repo, tree, hours, open_paths())
        ):
            raise Failure("Worktree state changed. Preview again.")
        run("/usr/bin/trash", str(path))
        item.action, item.reason = "trashed", "branch retained"
    return items
