#!/usr/bin/env bash
# Rebuild machine-specific environments; preserve data, secrets and old environments.
set -euo pipefail
PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"
export UV_CACHE_DIR="$PROJECT_ROOT/.tools/uv-cache"
export UV_PYTHON_INSTALL_DIR="$PROJECT_ROOT/.tools/python"
if command -v uv >/dev/null 2>&1; then
  UV_BIN="$(command -v uv)"
else
  if [[ ! -x .tools/bin/uv ]]; then
    python3 -m venv .tools
    .tools/bin/python -m pip install uv
  fi
  UV_BIN="$PROJECT_ROOT/.tools/bin/uv"
fi
"$UV_BIN" python install 3.11
PYTHON_BIN="$("$UV_BIN" python find --managed-python 3.11)"
prepare_env() {
  local target="$1"
  if ! "$target/bin/python" -c 'import sys; assert sys.version_info[:2] == (3, 11)' >/dev/null 2>&1; then
    if [[ -e "$target" ]]; then
      mv "$target" "$target.backup-$(date +%Y%m%d%H%M%S)"
    fi
    "$UV_BIN" venv --python "$PYTHON_BIN" "$target"
  fi
}
prepare_env "$PROJECT_ROOT/.venv"
"$UV_BIN" pip install --python .venv/bin/python -r requirements.txt
prepare_env "$PROJECT_ROOT/competitor/scanner/.venv"
"$UV_BIN" pip install --python competitor/scanner/.venv/bin/python -e competitor/scanner
"$PROJECT_ROOT/competitor/scanner/.venv/bin/python" -m playwright install chromium
npm --prefix competitor ci
if [[ ! -f .env ]]; then cp .env.example .env; fi
echo '环境准备完成。运行：bash scripts/start_local.sh'
