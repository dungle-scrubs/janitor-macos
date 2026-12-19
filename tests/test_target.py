from pathlib import Path
from types import SimpleNamespace

import pytest

from janitor import core


def test_remeasure_between_prunes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pruned: list[str] = []

    def usage(_: Path) -> SimpleNamespace:
        used = 75 if pruned else 80
        return SimpleNamespace(used=used, free=100 - used)

    def run(name: str, section: str, command: str, *, timeout: int) -> str:
        assert (section, command) == ("cache", "prune")
        pruned.append(name)
        return ""

    monkeypatch.setattr(core.shutil, "disk_usage", usage)
    monkeypatch.setattr(core, "cache_path", lambda name: tmp_path)
    monkeypatch.setattr(core, "size", lambda path: 10)
    monkeypatch.setattr(core, "run", run)
    first = core.cache("uv", True, 75)
    second = core.cache("pnpm", True, 75)
    assert first.free_change_bytes == 5
    assert second.action == "skipped"
    assert pruned == ["uv"]


def test_store_changed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = iter([tmp_path, tmp_path / "other"])
    monkeypatch.setattr(core, "cache_path", lambda name: next(paths))
    monkeypatch.setattr(core, "size", lambda path: 10)
    monkeypatch.setattr(
        core, "run", lambda *args, **kw: pytest.fail("unexpected prune")
    )
    with pytest.raises(core.Failure, match="location changed"):
        core.cache("uv", True, None)


def test_measurement_timeout_does_not_block_preview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def timeout(*args: str) -> str:
        assert args[0] == "/usr/bin/du"
        raise core.Failure("size timed out")

    monkeypatch.setattr(core, "cache_path", lambda name: tmp_path)
    monkeypatch.setattr(core, "run", timeout)
    item = core.cache("uv", False, None)
    assert item.size_bytes is None
    assert item.action == "preview"
