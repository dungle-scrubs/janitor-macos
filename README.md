# Janitor

Reclaim disk space from developer caches and review idle Git worktrees.

On macOS, choose which caches to prune and when to stop. Janitor checks
disk usage before each cleanup and skips the rest on that volume once
you reach the target. In this trial, the disk was 70.67% full. Janitor
skipped the first prune and ran the second. The example uses a disposable
uv cache. Omit `--apply` to preview your own cache.

```console
$ janitor --cache uv --target 95 --apply
Cleanup
uv  skipped  already at or below 95% used · 16.8 MB on disk · 70.67% used
...
$ janitor --cache uv --target 65 --apply
Cleanup
uv  pruned  uv cache prune · 16.8 MB on disk · 70.67% used · free space +16.8 MB
...
```

## Install

On macOS, install [uv](https://docs.astral.sh/uv/getting-started/installation/)
and Git. Janitor needs Python 3.12 or later. The installer uses uv's tool
directory and refuses to replace a command already on your PATH.

```sh
git clone https://github.com/dungle-scrubs/janitor-macos.git
cd janitor-macos
sh scripts/install.sh
export PATH="$(uv tool dir --bin):$PATH"
janitor --help
```

## Usage

### See how much space a cache occupies

Preview first. The total includes files the package manager may keep. If
sizing fails, Janitor displays `size unknown` and still checks the disk target.

```sh
janitor --cache uv --target 75
```

### Prune unused packages until you reach a target

Only include tools you use. Each prune can remove cached packages that
you may need to download again. Run the preview and cleanup from the
same directory because project settings can change the store location.

```sh
janitor --cache uv --cache pnpm --target 75
janitor --cache uv --cache pnpm --target 75 --apply
```

### Check which worktrees you can retire

From the primary checkout on `main`, review linked worktrees after a merge.
Janitor compares commits with local `main`. It never fetches a remote.

```sh
janitor --repo .
```

### Move idle worktrees to the Mac Trash

Close editors and save your work first. This command checks again and
moves every eligible worktree for this repository to Trash. Git keeps
the branches. Moving files to Trash does not free their disk space.

```sh
janitor --repo . --idle-hours 72 --apply
```

## Reference

- Without `--apply`, Janitor previews the selected actions. Each run
  computes a new plan. A preview does not reserve a set of files.
- Repeat `--cache` to select [uv cache prune](https://docs.astral.sh/uv/concepts/cache/)
  or [pnpm store prune](https://pnpm.io/cli/store). Janitor prunes each selected cache at most
  once in the order you give, before checking worktrees.
- `--target` accepts 1 to 99 percent used. Without a target, Janitor
  skips the disk threshold check. Each tool finishes its own prune, so
  usage can drop below the target or stay above it. Free space changes
  include other writes on the volume.
- `--repo PATH` requires Git with `--no-lazy-fetch` support and macOS
  with `/usr/bin/trash` for moves. The default idle period is 48 hours,
  measured from Git's index, HEAD, and HEAD log. Janitor keeps locked,
  detached, unmerged, recently used, or dirty worktrees, including those
  with untracked or ignored files. A squash merge can look unmerged.
- Janitor checks open paths for your user with `lsof`. It cannot see
  unsaved buffers or guarantee that a process won't start during a move.
  Use `git worktree lock` to protect a long-lived checkout. Git may list
  a moved worktree as prunable until it removes the stale registration.
  Missing Git activity history keeps a checkout in place. If Janitor cannot
  inspect open files, it stops. Run outside Git hooks without Git path overrides.
- `--json` writes a report with an `items` array or an `error` object with
  `code` and `message`. Reports include local paths. Exit codes are 0 for
  success, 1 for an operation failure, and 2 for invalid arguments.
  A failure can leave earlier actions complete.

## Contributing

Run the tests and static checks from the source directory.

```sh
uv sync --locked
uv run pytest
uv run ruff check
uv run ruff format --check
uv run ty check
```

## License

[MIT](LICENSE)
