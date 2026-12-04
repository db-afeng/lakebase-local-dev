#!/usr/bin/env bash

set -euo pipefail

# Callers on Windows (Git Bash) may disable MSYS path conversion for other tools.
# Native git.exe cannot resolve this script's /c/... directory without it.
unset MSYS_NO_PATHCONV MSYS2_ARG_CONV_EXCL

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Pass the directory as the working directory rather than an argument, so native
# git never has to interpret an MSYS-style path; its output is a Windows path.
REPO_ROOT="$(cd "$SCRIPT_DIR" && git rev-parse --show-toplevel | tr -d '\r')"

context_id_for() {
    local git_user="$1"
    local git_branch="$2"

    [[ -n "$git_branch" ]] || {
        echo "Detached HEAD or unusable Git branch name" >&2
        return 1
    }

    if [[ "$git_branch" =~ ^cursor/([0-9a-f]{8})$ ]]; then
        printf '%s\n' "${BASH_REMATCH[1]}"
        return
    fi

    [[ -n "$git_user" ]] || {
        echo "git user.name is required to identify this development context" >&2
        return 1
    }

    local digest
    digest="$(printf '%s\0%s' "$git_user" "$git_branch" | sha256_hex)" || return 1
    digest="${digest:0:8}"
    [[ "$digest" =~ ^[0-9a-f]{8}$ ]] || {
        echo "Unable to hash the development context; install sha256sum, shasum, or openssl." >&2
        return 1
    }
    printf '%s\n' "$digest"
}

# True if TOOL can hash here. On Windows, a Microsoft Store "python3" alias is on
# PATH even when Python is not installed; it only prints an install hint.
hash_tool_available() {
    command -v "$1" >/dev/null 2>&1 || return 1
    [[ "$1" != python3 ]] || python3 -c '' >/dev/null 2>&1
}

# Hash stdin with the first available tool. All produce the same digest for the
# same bytes, so context IDs (and Compose/Lakebase names) match across machines.
sha256_hex() {
    local tool="${DATACART_SHA256_TOOL:-}"
    if [[ -z "$tool" ]]; then
        for tool in sha256sum shasum openssl python3; do
            hash_tool_available "$tool" && break
            tool=""
        done
    fi
    case "$tool" in
        sha256sum) sha256sum ;;
        shasum) shasum -a 256 ;;
        openssl) openssl dgst -sha256 -r ;;
        python3) python3 -c 'import hashlib, sys; print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest())' ;;
        *)
            echo "No SHA-256 tool found (sha256sum, shasum, openssl, or python3)." >&2
            return 1
            ;;
    esac | tr -d '\r' | cut -c1-64
}

run_self_test() {
    local ordinary collision_a collision_b tool

    [[ "$(context_id_for "Alex Feng" "cursor/cc84ff57")" == "cc84ff57" ]]

    ordinary="$(context_id_for "Alex Feng" "feat/Lakebase Branch")"
    [[ "$ordinary" =~ ^[0-9a-f]{8}$ ]]

    collision_a="$(context_id_for "Alex Feng" "feat/a_b")"
    collision_b="$(context_id_for "Alex Feng" "feat/a-b")"
    [[ "$collision_a" != "$collision_b" ]]

    # Golden vectors keep IDs stable across hash tools and platforms.
    for tool in sha256sum shasum openssl python3; do
        hash_tool_available "$tool" || continue
        [[ "$(DATACART_SHA256_TOOL="$tool" context_id_for "Alex Feng" "feat/Lakebase Branch")" == "86c455e1" ]] || {
            echo "Context ID mismatch using $tool" >&2
            return 1
        }
        [[ "$(DATACART_SHA256_TOOL="$tool" context_id_for "Ünïcode Üser" "main")" == "8714a53c" ]] || {
            echo "Unicode context ID mismatch using $tool" >&2
            return 1
        }
    done

    if context_id_for "Alex Feng" "" >/dev/null 2>&1; then
        echo "Expected a detached checkout to be rejected" >&2
        return 1
    fi

    echo "Development context ID checks passed."
}

case "${1:-}" in
    "") context_id_for \
        "$(git -C "$REPO_ROOT" config user.name | tr -d '\r' || true)" \
        "$(git -C "$REPO_ROOT" branch --show-current | tr -d '\r')" ;;
    --self-test) run_self_test ;;
    *)
        echo "Usage: $0 [--self-test]" >&2
        exit 2
        ;;
esac
