#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
if command -v janitor >/dev/null 2>&1; then
    echo 'A janitor command is already on PATH. Check its location before installing.' >&2
    exit 1
fi
uv tool install .
