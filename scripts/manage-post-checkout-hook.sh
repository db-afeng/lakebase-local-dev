#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Hook management needs only the standard library; Docker users may have Python 3.9.
DATACART_PYTHON_MIN="${DATACART_PYTHON_MIN:-3.9}" exec bash "$SCRIPT_DIR/python.sh" "$SCRIPT_DIR/manage_git_hooks.py" "$@"
