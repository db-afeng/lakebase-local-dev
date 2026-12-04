#!/usr/bin/env bash
# Run a working Python, skipping Windows Store execution aliases and old versions.
#
# DATACART_PYTHON selects an interpreter explicitly. DATACART_PYTHON_MIN sets the
# minimum version (default 3.12, required by native development); hook management
# and runtime-independent checks accept 3.9 so Docker users need no newer Python.
set -euo pipefail

minimum="${DATACART_PYTHON_MIN:-3.12}"
[[ "$minimum" =~ ^3\.[0-9]+$ ]] || {
    echo "DATACART_PYTHON_MIN must look like 3.12" >&2
    exit 2
}
minor="${minimum#3.}"
probe="import sys; sys.exit(sys.version_info < (3, $minor))"

if [[ -n "${DATACART_PYTHON:-}" ]]; then
    if ! "$DATACART_PYTHON" -c "$probe" >/dev/null 2>&1; then
        echo "DATACART_PYTHON=$DATACART_PYTHON is not Python $minimum or newer." >&2
        exit 1
    fi
    exec "$DATACART_PYTHON" "$@"
fi

for python_command in python3 python python3.14 python3.13 python3.12; do
    if command -v "$python_command" >/dev/null 2>&1 &&
        "$python_command" -c "$probe" >/dev/null 2>&1; then
        exec "$python_command" "$@"
    fi
done
if command -v py >/dev/null 2>&1 && py -3 -c "$probe" >/dev/null 2>&1; then
    exec py -3 "$@"
fi
echo "Python $minimum+ is required. Install it with PATH enabled (reopen Git Bash on Windows), or set DATACART_PYTHON." >&2
exit 1
