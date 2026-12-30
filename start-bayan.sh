#!/bin/sh
# Start Bayān Studio on macOS or Linux. The first start installs what it needs.
cd "$(dirname "$0")" || exit 1
command -v uv >/dev/null || { echo "Please install uv first: https://docs.astral.sh/uv/"; exit 1; }
exec uv run --no-dev python -m bayan
