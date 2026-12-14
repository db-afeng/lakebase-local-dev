#!/usr/bin/env bash
# Run a development command with the configured runtime.
#
#   docker  Docker Compose: PostgreSQL container, FastAPI, and an Nginx-served build.
#   native  Local processes: in-memory PGlite, FastAPI with reload, and Vite.
#
# The runtime comes from DEV_RUNTIME (environment or `make ... DEV_RUNTIME=...`),
# then lakebase.config. `make <target>` and `bash scripts/devctl.sh <target>` are
# equivalent; the second form needs no make (for example on Windows).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/dev-common.sh
source "$SCRIPT_DIR/dev-common.sh"
cd "$DATACART_ROOT"

usage() {
    cat <<'EOF'
Usage: bash scripts/devctl.sh <command> [args]

Commands (same as the make targets):
  init [flags]        Choose machine type, runtime, and Lakebase settings (writes lakebase.config)
  status              Show the runtime and machine type in effect
  dev-local           Start with a local database
  dev-lakebase        Start against this Git branch's Lakebase branch
  refresh-lakebase    Refresh the Lakebase credential and restart only the backend
  url                 Print this worktree's storefront URL
  compose <args>      docker runtime: run a Compose command scoped to this worktree
  dev-down            Stop this checkout's development services
  dev-destroy         Stop and delete local data (docker volumes / native session logs)
  check               Runtime-independent checks plus the configured runtime's checks
  check-common        Runtime-independent checks only
EOF
}

command_name="${1:-}"
[[ -n "$command_name" ]] || {
    usage >&2
    exit 2
}
shift

load_config

DEV_PLATFORM="${DEV_PLATFORM:-}"
[[ -n "$DEV_PLATFORM" ]] || DEV_PLATFORM="$(detect_platform)"
is_one_of "$DEV_PLATFORM" "$DATACART_PLATFORMS" ||
    die "DEV_PLATFORM must be one of: $DATACART_PLATFORMS (got '$DEV_PLATFORM')."

require_runtime() {
    case "${DEV_RUNTIME:-}" in
        docker | native) ;;
        "")
            die "No development runtime is configured.
Run 'make init' (or 'bash scripts/init.sh') to choose docker or native,
or override it once, for example: DEV_RUNTIME=docker make dev-local"
            ;;
        *) die "DEV_RUNTIME must be docker or native (got '$DEV_RUNTIME'). Run 'make init' to fix it." ;;
    esac
}

# ---------------------------------------------------------------------------
# Docker runtime
# ---------------------------------------------------------------------------

docker_setup() {
    command -v docker >/dev/null 2>&1 ||
        die "Docker is not installed or not on PATH. Install Docker, or run 'make init' and choose the native runtime."
    local context_id
    context_id="$(bash "$SCRIPT_DIR/dev-context-id.sh")" || die "Unable to determine development context ID"
    [[ -n "$context_id" ]] || die "Unable to determine development context ID"
    export COMPOSE_PROJECT_NAME="lakebase-local-dev-$context_id"
    COMPOSE=(docker compose -p "$COMPOSE_PROJECT_NAME")
    if [[ "$DEV_PLATFORM" == "windows" ]]; then
        # Git Bash would rewrite container paths such as /app in Compose arguments.
        # Scope that to Compose: native git.exe in the helper scripts needs it on.
        COMPOSE=(env MSYS_NO_PATHCONV=1 'MSYS2_ARG_CONV_EXCL=*' "${COMPOSE[@]}")
        # Docker Desktop bind mounts do not deliver file events from Windows drives,
        # so the backend's reloader polls instead.
        export WATCHFILES_FORCE_POLLING="${WATCHFILES_FORCE_POLLING:-true}"
    fi
    LAKEBASE_COMPOSE=("${COMPOSE[@]}" -f compose.yaml -f compose.lakebase.yaml --env-file .env.lakebase)
}

# Image builds read only PIP_INDEX_URL and NPM_REGISTRY; compose.yaml falls back to
# the public registries. Fill them from the developer's own uv, pip, and npm settings
# so a machine that reaches only a private mirror builds without extra exports.
# An exported value always wins.
PUBLIC_PIP_INDEX_URL=https://pypi.org/simple
PUBLIC_NPM_REGISTRY=https://registry.npmjs.org/

use_registry() { # <variable> <url> <source>
    local name="$1" url="$2" source="$3"
    [[ -n "$url" && "${url%/}" != "${PUBLIC_PIP_INDEX_URL%/}" && "${url%/}" != "${PUBLIC_NPM_REGISTRY%/}" ]] ||
        return 0
    # Build args are recorded in the image history, so never pass embedded credentials.
    if [[ "$url" =~ ^[A-Za-z][A-Za-z0-9+.-]*://[^/]*@ ]]; then
        printf 'Warning: not passing the %s registry from %s to Docker because its URL contains credentials;\n' \
            "$name" "$source" >&2
        printf '         export %s with a URL that needs no credentials to use a private mirror.\n' "$name" >&2
        return 0
    fi
    export "$name=$url"
    printf 'Using %s=%s (from %s)\n' "$name" "$url" "$source" >&2
}

pip_config_index_url() {
    local pip_command
    for pip_command in pip3 pip; do
        command -v "$pip_command" >/dev/null 2>&1 || continue
        # install.index-url overrides global.index-url for pip install.
        "$pip_command" config list 2>/dev/null |
            sed -En "s/^(install|global)\.index-url='(.*)'\$/\1 \2/p" |
            sort -r | head -n 1 | cut -d ' ' -f 2-
        return 0
    done
}

# The default index in a uv.toml: an [[index]] table with default = true, then the
# top-level default-index or legacy index-url. Inline-table forms are not read.
uv_toml_index_url() { # <file>
    awk '
        function value(line) {
            if (match(line, /"[^"]*"/) || match(line, /\047[^\047]*\047/))
                return substr(line, RSTART + 1, RLENGTH - 2)
            return ""
        }
        function finish_index() {
            if (in_index && is_default && url != "" && chosen == "") chosen = url
            url = ""; is_default = 0
        }
        BEGIN { top = 1 }
        /^[ \t]*\[/ { finish_index(); top = 0; in_index = ($0 ~ /^[ \t]*\[\[index\]\]/); next }
        top && /^[ \t]*default-index[ \t]*=/ { default_index = value($0) }
        top && /^[ \t]*index-url[ \t]*=/ { legacy = value($0) }
        in_index && /^[ \t]*url[ \t]*=/ { url = value($0) }
        in_index && /^[ \t]*default[ \t]*=[ \t]*true/ { is_default = 1 }
        END {
            finish_index()
            if (chosen == "") chosen = default_index
            if (chosen == "") chosen = legacy
            if (chosen != "") print chosen
        }
    ' "$1" 2>/dev/null
}

# Prints "<url>|<file>" for the first uv config that sets a default index, in uv's
# own order: UV_CONFIG_FILE, the user config, then the system config.
uv_config_index_url() {
    [[ -z "${UV_NO_CONFIG:-}" ]] || return 0
    local file url files=()
    if [[ -n "${UV_CONFIG_FILE:-}" ]]; then
        files=("$UV_CONFIG_FILE")
    else
        [[ -n "${APPDATA:-}" ]] && files+=("$APPDATA/uv/uv.toml")
        files+=("${XDG_CONFIG_HOME:-$HOME/.config}/uv/uv.toml" /etc/uv/uv.toml)
    fi
    for file in "${files[@]}"; do
        [[ -f "$file" ]] || continue
        url="$(uv_toml_index_url "$file")"
        if [[ -n "$url" ]]; then
            printf '%s|%s\n' "$url" "$file"
            return 0
        fi
    done
}

detect_registries() {
    local uv_index
    if [[ -n "${PIP_INDEX_URL:-}" ]]; then
        printf 'Using PIP_INDEX_URL=%s (from environment)\n' "$PIP_INDEX_URL" >&2
    elif [[ -n "${UV_DEFAULT_INDEX:-}" ]]; then
        use_registry PIP_INDEX_URL "$UV_DEFAULT_INDEX" UV_DEFAULT_INDEX
    elif [[ -n "${UV_INDEX_URL:-}" ]]; then
        use_registry PIP_INDEX_URL "$UV_INDEX_URL" UV_INDEX_URL
    else
        uv_index="$(uv_config_index_url)"
        if [[ -n "$uv_index" ]]; then
            use_registry PIP_INDEX_URL "${uv_index%%|*}" "${uv_index#*|}"
        else
            use_registry PIP_INDEX_URL "$(pip_config_index_url)" "pip config"
        fi
    fi
    if [[ -n "${NPM_REGISTRY:-}" ]]; then
        printf 'Using NPM_REGISTRY=%s (from environment)\n' "$NPM_REGISTRY" >&2
    elif command -v npm >/dev/null 2>&1; then
        use_registry NPM_REGISTRY "$( (cd frontend 2>/dev/null || true; npm config get registry) 2>/dev/null || true)" \
            "npm config"
    fi
}

provision_lakebase() {
    local status=0
    bash "$SCRIPT_DIR/lakebase-branch.sh" --wait-for-hook || status=$?
    if [[ $status -eq 2 ]]; then
        bash "$SCRIPT_DIR/lakebase-branch.sh"
    elif [[ $status -ne 0 ]]; then
        exit "$status"
    fi
}

docker_check() {
    command -v jq >/dev/null 2>&1 || die "jq is required for the Docker Compose checks."
    "${COMPOSE[@]}" config --format json | jq -e --arg name "$COMPOSE_PROJECT_NAME" \
        '.name == $name and (.services.postgres.ports == null) and (.services.backend.ports == null) and (.services.frontend.ports == [{host_ip: "127.0.0.1", mode: "ingress", protocol: "tcp", published: "0", target: 80}])' >/dev/null
    PGHOST=lakebase.example PGUSER=developer@example.com PGPASSWORD=test \
        PGOPTIONS='-c role=datacart_storefront_owner' \
        ENDPOINT_NAME=projects/test/branches/test/endpoints/primary \
        "${COMPOSE[@]}" -f compose.yaml -f compose.lakebase.yaml config --format json |
        jq -e '.services.postgres == null and .services.backend.depends_on.postgres.required == false and .services.backend.environment.PGHOST == "lakebase.example" and .services.backend.environment.PGOPTIONS == "-c role=datacart_storefront_owner"' >/dev/null
    # Reload polling is passed through only when requested (Windows sets it).
    env -u WATCHFILES_FORCE_POLLING "${COMPOSE[@]}" config --format json |
        jq -e '.services.backend.environment.WATCHFILES_FORCE_POLLING == null' >/dev/null
    WATCHFILES_FORCE_POLLING=true "${COMPOSE[@]}" config --format json |
        jq -e '.services.backend.environment.WATCHFILES_FORCE_POLLING == "true"' >/dev/null
    # Image builds default to the public registries; exported values replace them.
    env -u PIP_INDEX_URL -u NPM_REGISTRY "${COMPOSE[@]}" config --format json |
        jq -e --arg pip "$PUBLIC_PIP_INDEX_URL" --arg npm "$PUBLIC_NPM_REGISTRY" \
            '.services.backend.build.args.PIP_INDEX_URL == $pip and .services.frontend.build.args.NPM_REGISTRY == $npm' >/dev/null
    PIP_INDEX_URL=https://pypi.example/simple NPM_REGISTRY=https://npm.example/ "${COMPOSE[@]}" config --format json |
        jq -e '.services.backend.build.args.PIP_INDEX_URL == "https://pypi.example/simple" and .services.frontend.build.args.NPM_REGISTRY == "https://npm.example/"' >/dev/null
    echo "Docker Compose configuration checks passed."
}

run_docker() {
    docker_setup
    case "$command_name" in
        dev-local)
            detect_registries
            run_exec "${COMPOSE[@]}" up --build
            ;;
        dev-lakebase)
            detect_registries
            provision_lakebase
            run_exec "${LAKEBASE_COMPOSE[@]}" up --build
            ;;
        refresh-lakebase)
            bash "$SCRIPT_DIR/lakebase-branch.sh" --refresh-only
            run "${LAKEBASE_COMPOSE[@]}" up -d --force-recreate backend
            ;;
        url)
            local address
            address="$("${COMPOSE[@]}" port frontend 80 2>/dev/null)" && [[ -n "$address" ]] ||
                die "Frontend is not running; start it with make dev-local or make dev-lakebase."
            printf 'http://%s\n' "$address"
            ;;
        compose)
            [[ $# -gt 0 ]] || die "Usage: make compose ARGS='logs -f backend'"
            # Commands such as build or up --build need the same registries.
            detect_registries
            run "${COMPOSE[@]}" "$@"
            ;;
        dev-down) run "${COMPOSE[@]}" down ;;
        dev-destroy) run "${COMPOSE[@]}" down --volumes ;;
        check) docker_check ;;
    esac
}

# ---------------------------------------------------------------------------
# Native runtime
# ---------------------------------------------------------------------------

run_native() {
    local action
    case "$command_name" in
        dev-local) action=local ;;
        dev-lakebase) action=lakebase ;;
        refresh-lakebase) action=refresh ;;
        url) action=url ;;
        dev-down) action=down ;;
        dev-destroy) action=destroy ;;
        check) action=check ;;
        compose) die "make compose is for the docker runtime; native service logs are under .dev/<context-id>/." ;;
    esac
    exec bash "$SCRIPT_DIR/python.sh" "$SCRIPT_DIR/dev.py" "$action"
}

# ---------------------------------------------------------------------------
# Runtime-independent commands
# ---------------------------------------------------------------------------

check_common() {
    local test_file
    # These checks need only the Python standard library, so Docker users may use 3.9.
    for test_file in test_git_hooks.py test_init.py test_devctl.py test_runtime_info.py test_lockfiles.py; do
        DATACART_PYTHON_MIN=3.9 bash "$SCRIPT_DIR/python.sh" -m unittest discover -s tests -p "$test_file"
    done
    bash "$SCRIPT_DIR/dev-context-id.sh" --self-test
    bash "$SCRIPT_DIR/lakebase-branch.sh" --self-test
}

show_status() {
    local runtime platform runtime_source platform_source detected
    IFS='|' read -r runtime runtime_source <<<"$(value_with_source DEV_RUNTIME)"
    IFS='|' read -r platform platform_source <<<"$(value_with_source DEV_PLATFORM)"
    detected="$(detect_platform)"
    if [[ -n "$runtime" ]]; then
        printf 'Runtime:  %s (from %s)\n' "$runtime" "$runtime_source"
    else
        printf "Runtime:  not configured; run 'make init'\n"
    fi
    if [[ -n "$platform" ]]; then
        printf 'Machine:  %s (from %s)\n' "$platform" "$platform_source"
        [[ "$platform" == "$detected" ]] ||
            printf 'Warning:  this machine looks like %s; rerun make init if that is wrong.\n' "$detected"
    else
        printf 'Machine:  %s (detected)\n' "$detected"
    fi
}

case "$command_name" in
    -h | --help | help) usage ;;
    init) exec bash "$SCRIPT_DIR/init.sh" "$@" ;;
    status) show_status ;;
    check-common) check_common ;;
    check)
        require_runtime
        check_common
        if [[ "$DEV_RUNTIME" == "docker" ]]; then run_docker; else run_native; fi
        ;;
    dev-local | dev-lakebase | refresh-lakebase | url | compose | dev-down | dev-destroy)
        require_runtime
        if [[ "$DEV_RUNTIME" == "docker" ]]; then run_docker "$@"; else run_native; fi
        ;;
    *)
        usage >&2
        exit 2
        ;;
esac
