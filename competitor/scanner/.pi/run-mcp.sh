#!/usr/bin/env bash
set -euo pipefail
SCANNER_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if ! "$SCANNER_ROOT/.venv/bin/python" -c 'import mcp' >/dev/null 2>&1; then
  echo '扫描器环境不可用，请在面筋项目运行 bash scripts/setup_local.sh' >&2
  exit 1
fi
export PYTHONPATH="$SCANNER_ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
exec "$SCANNER_ROOT/.venv/bin/python" -m competitor_scan_tool.mcp_server "$@"
