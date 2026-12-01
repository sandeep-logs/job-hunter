#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN="${PYTHON_BIN:-python3}"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  PYTHON_BIN="python"
fi
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "Python 3.10+ is required." >&2
  exit 1
fi

"$PYTHON_BIN" -c 'import sys; assert sys.version_info >= (3, 10), f"Python 3.10+ required, got {sys.version}"'

if [ ! -x ".venv/bin/python" ]; then
  echo "Creating virtual environment..."
  "$PYTHON_BIN" -m venv .venv
else
  echo "Reusing existing virtual environment."
fi

VENV_PY=".venv/bin/python"
echo "Installing Python dependencies..."
"$VENV_PY" -m pip install --upgrade pip >/dev/null
"$VENV_PY" -m pip install -r requirements.txt

echo "Installing Scrapling browser engines..."
if [ -x ".venv/bin/scrapling" ]; then
  ".venv/bin/scrapling" install || echo "Warning: Scrapling browser install failed; HTTP sources still work."
else
  "$VENV_PY" -c "from scrapling.cli import install; install([], standalone_mode=False)" || true
fi

mkdir -p credentials data logs

echo ""
echo "Setup complete."
echo "  1. Validate sources: source .venv/bin/activate && python -m jobscraper validate"
echo "  2. Run locally:      python -m jobscraper run --dry-run"
echo "  3. Open matches:     python -m jobscraper apply --limit 20"
