#!/usr/bin/env bash
set -euo pipefail
PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"
if ! .venv/bin/python -c 'import uvicorn, sqlmodel' >/dev/null 2>&1; then
  echo '本机 Python 环境缺失或已失效，请先运行：bash scripts/setup_local.sh' >&2
  exit 1
fi
exec .venv/bin/python scripts/run_server.py "$@"
