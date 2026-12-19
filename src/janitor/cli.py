"""Human and JSON interfaces for the same cleanup run."""

import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.filesize import decimal

from .core import Failure, cache
from .worktrees import trees, worktrees

app = typer.Typer(add_completion=False, pretty_exceptions_enable=False)


@app.command()
def clean(
    repo: Annotated[
        Path | None,
        typer.Option(help="Primary checkout on main. Review its linked worktrees."),
    ] = None,
    caches: Annotated[
        list[str] | None,
        typer.Option("--cache", help="Select uv or pnpm. Repeat to include both."),
    ] = None,
    target: Annotated[
        int | None,
        typer.Option(min=1, max=99, help="Skip actions at or below this percent used."),
    ] = None,
    idle_hours: Annotated[
        int, typer.Option(min=1, help="Minimum hours since Git activity.")
    ] = 48,
    apply: Annotated[
        bool,
        typer.Option(
            "--apply", help="Prune selected caches and trash eligible worktrees."
        ),
    ] = False,
    as_json: Annotated[
        bool, typer.Option("--json", help="Write a JSON result.")
    ] = False,
) -> None:
    """Preview cleanup on macOS. Nothing is selected by default.

    Exit codes: 0 success, 1 operation failed, 2 invalid usage.
    """
    if not repo and not caches:
        raise typer.BadParameter("Choose --repo PATH, --cache TOOL, or both.")
    if any(tool not in {"uv", "pnpm"} for tool in caches or []):
        raise typer.BadParameter("--cache accepts uv or pnpm.")
    if sys.platform != "darwin":
        raise Failure("Janitor requires macOS.")
    if apply and repo and caches:
        trees(repo.resolve(strict=True))
    items = [cache(name, apply, target) for name in dict.fromkeys(caches or [])]
    if repo:
        items.extend(worktrees(repo, idle_hours, apply, target))
    if as_json:
        print(
            json.dumps(
                {
                    "applied": apply,
                    "target": target,
                    "items": [asdict(i) for i in items],
                },
                default=str,
            )
        )
        return
    console = Console(highlight=False, markup=False)
    console.print("Cleanup" if apply else "Preview only")
    for item in items:
        detail = [item.reason]
        if item.size_bytes is not None:
            detail.append(f"{decimal(item.size_bytes)} on disk")
        elif item.used_percent is not None:
            detail.append("size unknown")
        if item.used_percent is not None:
            detail.append(f"{item.used_percent:g}% used")
        if item.free_change_bytes is not None:
            delta = item.free_change_bytes
            detail.append(
                f"free space {'+' if delta >= 0 else '-'}{decimal(abs(delta))}"
            )
        console.print(f"{item.name}  {item.action}  " + " · ".join(detail))
        console.print(f"  {item.path}")
    if not items:
        console.print("No linked worktrees.")
    if not apply:
        console.print("Sizes include files that may stay. Use --apply to run cleanup.")


def main() -> None:
    try:
        app(standalone_mode=False, prog_name="janitor")
        return
    except typer.TyperException as exc:
        code, kind, message = 2, "usage", str(exc)
    except (Failure, OSError) as exc:
        code, kind, message = 1, Failure.code, str(exc)
        if "--apply" in sys.argv[1:]:
            message += " Earlier actions may have completed. Preview again."
    if "--json" in sys.argv[1:]:
        print(json.dumps({"error": {"code": kind, "message": message}}))
    else:
        print(message, file=sys.stderr)
    raise SystemExit(code)
