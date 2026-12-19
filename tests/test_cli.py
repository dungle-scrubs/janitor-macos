"""Black-box CLI tests for ``python -m janitor`` cache cleanup.

Covers cache opt-in (``--cache uv`` / ``--cache pnpm``, repeatable), usage
errors, the ``--target`` disk gate, and command failures. The CLI runs only
via ``subprocess.run`` with ``sys.executable`` from a temporary cwd, with
``PYTHONPATH`` pointing at this checkout's ``src`` directory.

Safety: every test gets a temporary ``HOME`` plus fake ``uv`` and ``pnpm``
shell executables placed first on ``PATH``. The fakes answer the discovery
commands (``uv cache dir``, ``pnpm store path``) with synthetic nonempty
cache directories inside the temporary home, record each pruning command
as a marker file, and log every call, so no real user tool or data is ever
read, measured or pruned.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"

# Cache-location overrides that could point the CLI at real user data.
_TOOL_ENV_OVERRIDES = (
    "UV_CACHE_DIR",
    "PNPM_HOME",
    "NPM_CONFIG_CACHE",
    "npm_config_cache",
    "XDG_CACHE_HOME",
)

_TIMEOUT_SECONDS = 60


def _q(path: Path) -> str:
    """Shell-quote a path for embedding in fake tool scripts."""
    return shlex.quote(str(path))


def _write_executable(path: Path, body: str) -> None:
    path.write_text(body)
    path.chmod(0o755)


def _fill_cache(directory: Path) -> None:
    """Make a synthetic cache directory nonempty."""
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "blobs").mkdir()
    (directory / "blobs" / "blob-0.bin").write_bytes(b"\0" * 4096)
    (directory / "index.json").write_text('{"version": 1}\n')


def _base_env(bin_dir: Path, home: Path, *, path_only: bool = False) -> dict[str, str]:
    """Child environment: temp HOME, fake tools on PATH, src on PYTHONPATH."""
    env = dict(os.environ)
    env["HOME"] = str(home)
    if path_only:
        env["PATH"] = str(bin_dir)
    else:
        env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
    env["PYTHONPATH"] = str(SRC_DIR)
    for var in _TOOL_ENV_OVERRIDES:
        env.pop(var, None)
    return env


def _run_cli(
    args: list[str], env: dict[str, str], cwd: Path
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "janitor", *args],
        check=False,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=_TIMEOUT_SECONDS,
    )


def _disk_percent(path: Path) -> float:
    """Percent used of the volume that holds ``path``."""
    usage = shutil.disk_usage(str(path))
    return usage.used / usage.total * 100


class CliHarness:
    """Temp HOME, fake uv/pnpm first on PATH, markers for fake-tool calls."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.home = base / "home"
        self.bin_dir = base / "bin"
        self.cwd = base / "cwd"
        self.markers = base / "markers"
        self.calls_log = base / "calls.log"
        self.uv_cache = self.home / "Library" / "Caches" / "uv"
        self.pnpm_store = self.home / ".pnpm-store"
        for directory in (self.home, self.bin_dir, self.cwd, self.markers):
            directory.mkdir(parents=True, exist_ok=True)
        _fill_cache(self.uv_cache)
        _fill_cache(self.pnpm_store)
        self._write_fake_uv()
        self._write_fake_pnpm()
        self.env = _base_env(self.bin_dir, self.home)

    def run(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        return _run_cli(args, self.env, self.cwd)

    def marker(self, name: str) -> Path:
        return self.markers / f"{name}.marker"

    def was_called(self, name: str) -> bool:
        """True when the fake tool performed the command named ``name``."""
        return self.marker(name).exists()

    def install_failing_uv(self) -> None:
        """Replace the fake uv so ``uv cache dir`` fails with status 1."""
        script = f"""#!/bin/sh
echo "uv $*" >> {_q(self.calls_log)}
if [ "$1" = "cache" ] && [ "$2" = "dir" ]; then
    echo "fake uv: cache dir discovery failed" >&2
    exit 1
fi
if [ "$1" = "cache" ] && [ "$2" = "prune" ]; then
    touch {_q(self.marker("uv-prune"))}
    exit 0
fi
exit 0
"""
        _write_executable(self.bin_dir / "uv", script)

    def install_failing_pnpm(self) -> None:
        """Replace the fake pnpm so ``pnpm store path`` fails with status 1."""
        script = f"""#!/bin/sh
echo "pnpm $*" >> {_q(self.calls_log)}
if [ "$1" = "store" ] && [ "$2" = "path" ]; then
    echo "fake pnpm: store path discovery failed" >&2
    exit 1
fi
if [ "$1" = "store" ] && [ "$2" = "prune" ]; then
    touch {_q(self.marker("pnpm-prune"))}
    exit 0
fi
exit 0
"""
        _write_executable(self.bin_dir / "pnpm", script)

    def _write_fake_uv(self) -> None:
        script = f"""#!/bin/sh
echo "uv $*" >> {_q(self.calls_log)}
if [ "$1" = "cache" ] && [ "$2" = "dir" ]; then
    printf '%s\\n' {_q(self.uv_cache)}
    touch {_q(self.marker("uv-dir"))}
    exit 0
fi
if [ "$1" = "cache" ] && [ "$2" = "prune" ]; then
    touch {_q(self.marker("uv-prune"))}
    exit 0
fi
exit 0
"""
        _write_executable(self.bin_dir / "uv", script)

    def _write_fake_pnpm(self) -> None:
        script = f"""#!/bin/sh
echo "pnpm $*" >> {_q(self.calls_log)}
if [ "$1" = "store" ] && [ "$2" = "path" ]; then
    printf '%s\\n' {_q(self.pnpm_store)}
    touch {_q(self.marker("pnpm-path"))}
    exit 0
fi
if [ "$1" = "store" ] && [ "$2" = "prune" ]; then
    touch {_q(self.marker("pnpm-prune"))}
    exit 0
fi
exit 0
"""
        _write_executable(self.bin_dir / "pnpm", script)


@pytest.fixture()
def cli(tmp_path: Path) -> CliHarness:
    return CliHarness(tmp_path.resolve())


def _report(result: subprocess.CompletedProcess[str]) -> str:
    return f"exit={result.returncode} stdout={result.stdout!r} stderr={result.stderr!r}"


def _parse_stdout_json(result: subprocess.CompletedProcess[str]) -> dict[str, object]:
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        pytest.fail(f"stdout is not valid JSON ({exc}): {result.stdout!r}")
    assert isinstance(payload, dict), f"payload is not an object: {result.stdout!r}"
    return payload


def _assert_json_error(
    result: subprocess.CompletedProcess[str], exit_code: int
) -> None:
    """Assert the documented error object on stdout with the given exit code."""
    assert result.returncode == exit_code, _report(result)
    payload = _parse_stdout_json(result)
    error = payload.get("error")
    assert isinstance(error, dict), f"payload has no error object: {payload!r}"
    code = error.get("code")
    message = error.get("message")
    assert isinstance(code, str) and code, f"error.code is missing: {error!r}"
    assert isinstance(message, str) and message, f"error.message is missing: {error!r}"


def _assert_items(
    result: subprocess.CompletedProcess[str], expected: dict[str, str]
) -> None:
    """Assert exit 0 and items whose name-to-action mapping equals expected."""
    assert result.returncode == 0, _report(result)
    payload = _parse_stdout_json(result)
    items = payload.get("items")
    assert isinstance(items, list), f"payload has no items list: {payload!r}"
    assert len(items) == len(expected), f"unexpected items: {items!r}"
    observed: dict[str, str] = {}
    for item in items:
        assert isinstance(item, dict), f"item is not an object: {item!r}"
        name = item.get("name")
        action = item.get("action")
        assert isinstance(name, str) and name, f"item has no name: {item!r}"
        assert isinstance(action, str) and action, f"item has no action: {item!r}"
        observed[name] = action
    assert observed == expected, f"unexpected items: {items!r}"


# --- usage errors: exit 2 ---------------------------------------------------


def test_bare_invocation_without_scope_is_usage_error(cli: CliHarness) -> None:
    result = cli.run([])
    assert result.returncode == 2, _report(result)


def test_json_flag_without_scope_is_usage_error(cli: CliHarness) -> None:
    result = cli.run(["--json"])
    _assert_json_error(result, exit_code=2)


def test_apply_without_scope_is_usage_error(cli: CliHarness) -> None:
    result = cli.run(["--apply", "--json"])
    _assert_json_error(result, exit_code=2)


def test_unknown_flag_is_usage_error(cli: CliHarness) -> None:
    result = cli.run(["--json", "--bogus"])
    _assert_json_error(result, exit_code=2)


def test_unknown_cache_tool_is_usage_error(cli: CliHarness) -> None:
    result = cli.run(["--json", "--cache", "cargo"])
    _assert_json_error(result, exit_code=2)


@pytest.mark.parametrize("value", ["0", "100", "-1", "abc"])
def test_invalid_target_value_is_usage_error(cli: CliHarness, value: str) -> None:
    result = cli.run(["--json", "--cache", "uv", "--target", value])
    _assert_json_error(result, exit_code=2)


# --- cache opt-in: preview and apply ----------------------------------------


def test_uv_cache_preview_reports_preview_and_never_prunes(cli: CliHarness) -> None:
    result = cli.run(["--cache", "uv", "--json"])
    _assert_items(result, {"uv": "preview"})
    assert cli.was_called("uv-dir")
    assert not cli.was_called("uv-prune")


def test_pnpm_cache_preview_reports_preview_and_never_prunes(cli: CliHarness) -> None:
    result = cli.run(["--cache", "pnpm", "--json"])
    _assert_items(result, {"pnpm": "preview"})
    assert cli.was_called("pnpm-path")
    assert not cli.was_called("pnpm-prune")


def test_uv_cache_apply_prunes(cli: CliHarness) -> None:
    result = cli.run(["--cache", "uv", "--apply", "--json"])
    _assert_items(result, {"uv": "pruned"})
    assert cli.was_called("uv-prune")


def test_pnpm_cache_apply_prunes(cli: CliHarness) -> None:
    result = cli.run(["--cache", "pnpm", "--apply", "--json"])
    _assert_items(result, {"pnpm": "pruned"})
    assert cli.was_called("pnpm-prune")


def test_repeated_cache_flags_preview_both_caches(cli: CliHarness) -> None:
    result = cli.run(["--cache", "uv", "--cache", "pnpm", "--json"])
    _assert_items(result, {"uv": "preview", "pnpm": "preview"})
    assert not cli.was_called("uv-prune")
    assert not cli.was_called("pnpm-prune")


def test_repeated_cache_flags_apply_prunes_both_caches(cli: CliHarness) -> None:
    result = cli.run(["--cache", "uv", "--cache", "pnpm", "--apply", "--json"])
    _assert_items(result, {"uv": "pruned", "pnpm": "pruned"})
    assert cli.was_called("uv-prune")
    assert cli.was_called("pnpm-prune")


# --- disk gates --------------------------------------------------------------


def test_preview_with_open_disk_gate_never_prunes(
    cli: CliHarness, tmp_path: Path
) -> None:
    percent = _disk_percent(tmp_path)
    if percent <= 1.0:
        pytest.skip(f"disk usage {percent:.1f}% is not above --target 1")
    result = cli.run(["--cache", "uv", "--target", "1", "--json"])
    _assert_items(result, {"uv": "preview"})
    assert not cli.was_called("uv-prune")


def test_apply_with_open_disk_gate_prunes(cli: CliHarness, tmp_path: Path) -> None:
    percent = _disk_percent(tmp_path)
    if percent <= 1.0:
        pytest.skip(f"disk usage {percent:.1f}% is not above --target 1")
    result = cli.run(["--cache", "uv", "--apply", "--target", "1", "--json"])
    _assert_items(result, {"uv": "pruned"})
    assert cli.was_called("uv-prune")


def test_apply_with_target_met_skips_prune(cli: CliHarness, tmp_path: Path) -> None:
    percent = _disk_percent(tmp_path)
    if percent >= 99.0:
        pytest.skip(f"disk usage {percent:.1f}% is not below --target 99")
    result = cli.run(["--cache", "uv", "--apply", "--target", "99", "--json"])
    _assert_items(result, {"uv": "skipped"})
    assert not cli.was_called("uv-prune")


# --- command failures: exit 1 -------------------------------------------------


@pytest.mark.parametrize("extra_args", [[], ["--apply"]], ids=["preview", "apply"])
def test_uv_discovery_failure_is_command_error(
    cli: CliHarness, extra_args: list[str]
) -> None:
    cli.install_failing_uv()
    result = cli.run(["--cache", "uv", *extra_args, "--json"])
    _assert_json_error(result, exit_code=1)
    assert not cli.was_called("uv-prune")


def test_pnpm_discovery_failure_is_command_error(cli: CliHarness) -> None:
    cli.install_failing_pnpm()
    result = cli.run(["--cache", "pnpm", "--json"])
    _assert_json_error(result, exit_code=1)
    assert not cli.was_called("pnpm-prune")


def test_missing_tool_is_command_error(tmp_path: Path) -> None:
    base = tmp_path.resolve()
    empty_bin = base / "empty-bin"
    home = base / "home"
    empty_bin.mkdir()
    home.mkdir()
    env = _base_env(empty_bin, home, path_only=True)
    result = _run_cli(["--cache", "uv", "--json"], env, base)
    _assert_json_error(result, exit_code=1)
