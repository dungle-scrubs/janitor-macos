"""Use the cache owners' prune commands and measure each volume between actions."""

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


class Failure(Exception):
    """An external tool or filesystem operation could not be completed."""

    code = "operation"


def run(*args: str, timeout: int = 30) -> str:
    try:
        result = subprocess.run(
            args,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            check=True,
        )
    except subprocess.TimeoutExpired as exc:
        raise Failure(
            f"{args[0]} timed out after {timeout}s. Check its state."
        ) from exc
    except subprocess.CalledProcessError as exc:
        raise Failure(f"{args[0]} {args[1]} failed (exit {exc.returncode}).") from exc
    except OSError as exc:
        raise Failure(f"Cannot run {args[0]}: {exc.strerror}") from exc
    return os.fsdecode(result.stdout)


@dataclass
class Item:
    name: str
    path: Path
    action: str
    reason: str
    size_bytes: int | None = None
    used_percent: float | None = None
    free_change_bytes: int | None = None

    def measure(self, target: int | None) -> int:
        usage = shutil.disk_usage(self.path)
        used = 100 * usage.used / (usage.used + usage.free)
        self.used_percent = round(used, 2)
        if target is not None and used <= target:
            self.action = "skipped"
            self.reason = f"already at or below {target}% used"
        return usage.free


def size(path: Path) -> int | None:
    try:
        output = run("/usr/bin/du", "-sk", str(path))
    except Failure:
        return None
    value = output.partition("\t")[0]
    if not value.isdecimal():
        return None
    return int(value) * 1024


def cache_path(name: str) -> Path:
    args = {"uv": ("cache", "dir"), "pnpm": ("store", "path")}
    output = run(name, *args[name]).removesuffix("\n")
    path = Path(output)
    if not path.is_absolute() or "\n" in output or path == Path("/"):
        raise Failure(f"Unexpected {name} cache location.")
    return path


def cache(name: str, apply: bool, target: int | None) -> Item:
    path = cache_path(name)
    if not path.exists():
        return Item(name, path, "skipped", "cache absent")
    if not path.is_dir() or path.is_symlink():
        raise Failure(f"Expected a cache directory at {path}")
    section = "cache" if name == "uv" else "store"
    item = Item(name, path, "preview", f"{name} {section} prune", size(path))
    before = item.measure(target)
    if apply and item.action == "preview":
        if cache_path(name) != path:
            raise Failure(f"{name} cache location changed. Preview again.")
        run(name, section, "prune", timeout=300)
        item.action = "pruned"
        item.free_change_bytes = shutil.disk_usage(path).free - before
    return item
