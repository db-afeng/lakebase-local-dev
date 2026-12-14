#!/usr/bin/env bash
# Deploy DataCart Storefront (Lakebase schema/seed + Databricks App bundle)
# directly from local lakebase.config without editing workspace notebooks.
#
# Usage:
#   bash scripts/deploy.sh [all|db|app|validate] [--target dev|prod] [--skip-build]
#
# Keep Bash 3.2 compatible (macOS default Bash).

set -euo pipefail

# Some Git Bash users export MSYS_NO_PATHCONV globally (a common Docker tip). Native
# git.exe then cannot resolve /c/... arguments, so path conversion stays enabled
# here and is disabled only for Databricks CLI and Docker calls below.
unset MSYS_NO_PATHCONV MSYS2_ARG_CONV_EXCL

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/dev-common.sh
source "$SCRIPT_DIR/dev-common.sh"
cd "$DATACART_ROOT"

usage() {
    cat <<'EOF'
Usage: bash scripts/deploy.sh [all|db|app|validate] [options]

Subcommands:
  all        Run db setup (role, Alembic, seed) then deploy and run the app (default)
  db         Ensure owner role, run Alembic upgrade head, and seed fixtures
  app        Build frontend, bundle-deploy the app, grant SP role, and start/run it
  validate   Strict-validate databricks.yml against the configured profile

Options:
  -t, --target NAME   Bundle target (default: dev)
  --skip-build        Reuse existing frontend/dist without rebuilding
  -h, --help          Show this help

Reads LAKEBASE_PROFILE, LAKEBASE_PROJECT_NAME, LAKEBASE_APP_NAME,
LAKEBASE_PARENT_BRANCH, LAKEBASE_DATABASE, LAKEBASE_PG_ROLE, and
LAKEBASE_PG_OPTIONS from lakebase.config (or environment overrides).
EOF
}

ACTION="all"
ACTION_SET=false
TARGET="${BUNDLE_TARGET:-dev}"
SKIP_BUILD=false

while [[ $# -gt 0 ]]; do
    case "$1" in
        all | db | app | validate)
            [[ "$ACTION_SET" == "false" ]] ||
                die "Only one subcommand may be given (got '$ACTION' and '$1')."
            ACTION="$1"
            ACTION_SET=true
            ;;
        -t | --target)
            [[ $# -ge 2 && -n "${2:-}" && "${2:0:1}" != "-" ]] ||
                die "--target requires a value"
            TARGET="$2"
            shift
            ;;
        --target=*)
            TARGET="${1#*=}"
            [[ -n "$TARGET" && "${TARGET:0:1}" != "-" ]] ||
                die "--target requires a non-empty value not starting with '-'"
            ;;
        --skip-build) SKIP_BUILD=true ;;
        -h | --help) usage; exit 0 ;;
        *) die "Unknown argument: $1 (run with --help for usage)" ;;
    esac
    shift
done

load_config

DB_SCHEMA="${DB_SCHEMA:-ecommerce}"
LAKEBASE_PARENT_BRANCH="${LAKEBASE_PARENT_BRANCH:-production}"
LAKEBASE_DATABASE="${LAKEBASE_DATABASE:-databricks_postgres}"
LAKEBASE_PG_OPTIONS="${LAKEBASE_PG_OPTIONS:--c role=datacart_storefront_owner}"

PYTHON_BIN=""

resolve_python() {
    if [[ -n "$PYTHON_BIN" ]]; then
        return 0
    fi
    PYTHON_BIN="$(DATACART_PYTHON_MIN=3.9 bash "$SCRIPT_DIR/python.sh" -c 'import sys; print(sys.executable.replace("\\", "/"))' 2>/dev/null | tr -d '\r')" || true
    [[ -n "$PYTHON_BIN" ]]
}

run_python() {
    resolve_python || die "Python 3.9+ is required on PATH (or set DATACART_PYTHON)."
    "$PYTHON_BIN" ${1+"$@"}
}

# Parse JSON from stdin with Python (no jq dependency).
# Positional arguments after CODE are passed as sys.argv[1:].
json_query() {
    local code="$1"
    shift
    run_python -c "import json, sys
raw = sys.stdin.read().strip()
data = json.loads(raw) if raw else None
$code" ${1+"$@"} | tr -d '\r'
}

# Disable MSYS path conversion on Databricks CLI calls so resource paths
# (projects/..., /Workspace/...) and JSON payloads are never mangled on Windows.
databricks_cli() {
    MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*' databricks ${1+"$@"}
}

databricks_json() {
    databricks_cli ${1+"$@"} | tr -d '\r'
}

run_databricks() {
    printf 'databricks %s\n' "$*"
    databricks_cli ${1+"$@"}
}

docker_host_path() {
    local path="$1"
    if command -v cygpath >/dev/null 2>&1; then
        cygpath -m "$path"
    else
        printf '%s\n' "$path"
    fi
}

validate_runtime() {
    case "${DEV_RUNTIME:-}" in
        "" | docker | native) ;;
        *) die "DEV_RUNTIME must be docker or native (got '$DEV_RUNTIME'). Run 'make init' to fix it." ;;
    esac
}

validate_schema() {
    [[ "$DB_SCHEMA" =~ ^[a-z_][a-z0-9_]*$ ]] ||
        die "DB_SCHEMA must be a lowercase SQL identifier (got '$DB_SCHEMA')."
    [[ "$DB_SCHEMA" == "ecommerce" ]] ||
        die "Unsupported DB_SCHEMA '$DB_SCHEMA': Alembic migrations currently target 'ecommerce' only."
}

normalize_pg_options() {
    local normalized
    normalized="$(run_python -c '
import re, sys
raw = sys.argv[1].strip()
default_role = "datacart_storefront_owner"
if not raw or raw == "-":
    print(f"-c role={default_role}")
    sys.exit(0)
matches = re.findall(r"(?:^|\s)(?:-c\s*|--)(?:role)=([^\s]+)", raw)
if not matches:
    print(f"{raw} -c role={default_role}")
    sys.exit(0)
role = matches[-1]
if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", role):
    sys.stderr.write(f"Invalid owner role in LAKEBASE_PG_OPTIONS: {role!r}\n")
    sys.exit(1)
print(raw)
' "$LAKEBASE_PG_OPTIONS" | tr -d '\r')" || die "Invalid LAKEBASE_PG_OPTIONS: '$LAKEBASE_PG_OPTIONS'"
    LAKEBASE_PG_OPTIONS="$normalized"
}

require_tools() {
    command -v databricks >/dev/null 2>&1 || die "databricks CLI is required on PATH."
    resolve_python ||
        die "Python 3.9+ is required on PATH (or set DATACART_PYTHON)."
    validate_runtime
    validate_schema
    normalize_pg_options
    [[ -n "${LAKEBASE_PROFILE:-}" ]] ||
        die "LAKEBASE_PROFILE is not set. Run 'make init' or set it in lakebase.config."
    [[ -n "${LAKEBASE_PROJECT_NAME:-}" ]] ||
        die "LAKEBASE_PROJECT_NAME is not set. Run 'make init' or set it in lakebase.config."
}

validate_app_name() {
    [[ -n "${LAKEBASE_APP_NAME:-}" ]] ||
        die "LAKEBASE_APP_NAME is not set. Set it in lakebase.config (or run: make init ARGS='--yes --app-name <name>')."
    [[ "$LAKEBASE_APP_NAME" =~ ^[a-z][a-z0-9-]{0,28}[a-z0-9]$ ]] ||
        die "LAKEBASE_APP_NAME must be 2-30 lowercase letters, digits, or hyphens (got '$LAKEBASE_APP_NAME')."
}

discover_lakebase() {
    local project_id="${LAKEBASE_PROJECT_NAME#projects/}"
    [[ "$project_id" =~ ^[a-z][a-z0-9-]{1,61}[a-z0-9]$ ]] ||
        die "LAKEBASE_PROJECT_NAME must be 3-63 lowercase letters, digits, or hyphens (got '$LAKEBASE_PROJECT_NAME')."
    [[ "$LAKEBASE_PARENT_BRANCH" =~ ^[a-z][a-z0-9-]*$ ]] ||
        die "LAKEBASE_PARENT_BRANCH must be a branch ID, not a full path (got '$LAKEBASE_PARENT_BRANCH')."

    local project="projects/$project_id"
    local branch="$project/branches/$LAKEBASE_PARENT_BRANCH"
    local project_json delete_time databases_json endpoints_json endpoint_json current_user_json

    project_json="$(databricks_json postgres get-project "$project" --profile "$LAKEBASE_PROFILE" -o json)" ||
        die "Could not find Lakebase project $project with profile $LAKEBASE_PROFILE."
    delete_time="$(printf '%s' "$project_json" | json_query 'print((data or {}).get("delete_time") or "")')"
    [[ -z "$delete_time" ]] || die "$project is soft-deleted ($delete_time); aborting."

    databases_json="$(databricks_json postgres list-databases "$branch" --profile "$LAKEBASE_PROFILE" -o json)" ||
        die "Could not list databases on $branch."
    RESOLVED_DATABASE_PATH="$(printf '%s' "$databases_json" | json_query '
items = data if isinstance(data, list) else (data or {}).get("databases", [])
matches = [
    d.get("name", "")
    for d in items
    if isinstance(d, dict) and (d.get("status") or {}).get("postgres_database") == sys.argv[1] and d.get("name")
]
if len(matches) == 1:
    print(matches[0])
' "$LAKEBASE_DATABASE")"
    [[ -n "$RESOLVED_DATABASE_PATH" ]] ||
        die "Database '$LAKEBASE_DATABASE' not found uniquely on $branch."
    RESOLVED_DATABASE_ID="${RESOLVED_DATABASE_PATH##*/}"

    endpoints_json="$(databricks_json postgres list-endpoints "$branch" --profile "$LAKEBASE_PROFILE" -o json)" ||
        die "Could not list endpoints on $branch."
    RESOLVED_ENDPOINT_NAME="$(printf '%s' "$endpoints_json" | json_query '
items = data if isinstance(data, list) else (data or {}).get("endpoints", [])
matches = [
    e.get("name", "")
    for e in items
    if isinstance(e, dict)
    and ((e.get("spec") or {}).get("endpoint_type") or (e.get("status") or {}).get("endpoint_type"))
    == "ENDPOINT_TYPE_READ_WRITE"
    and e.get("name")
]
if len(matches) == 1:
    print(matches[0])
')"
    [[ -n "$RESOLVED_ENDPOINT_NAME" ]] ||
        die "Expected one read-write endpoint on $branch."

    endpoint_json="$(databricks_json postgres get-endpoint "$RESOLVED_ENDPOINT_NAME" --profile "$LAKEBASE_PROFILE" -o json)" ||
        die "Could not inspect endpoint $RESOLVED_ENDPOINT_NAME."
    RESOLVED_HOST="$(printf '%s' "$endpoint_json" | json_query 'print((((data or {}).get("status") or {}).get("hosts") or {}).get("host") or "")')"
    [[ -n "$RESOLVED_HOST" ]] || die "Endpoint $RESOLVED_ENDPOINT_NAME has no hostname yet."
    RESOLVED_BRANCH_PATH="$branch"

    if [[ -n "${LAKEBASE_PG_ROLE:-}" ]]; then
        RESOLVED_PG_USER="$LAKEBASE_PG_ROLE"
    else
        current_user_json="$(databricks_json current-user me --profile "$LAKEBASE_PROFILE" -o json)" ||
            die "Could not determine Databricks username for profile $LAKEBASE_PROFILE."
        RESOLVED_PG_USER="$(printf '%s' "$current_user_json" | json_query 'print((data or {}).get("userName") or (data or {}).get("user_name") or "")')"
        [[ -n "$RESOLVED_PG_USER" ]] || die "Could not determine Databricks username for profile $LAKEBASE_PROFILE."
    fi
}

run_deploy_db() {
    local credential_json token
    credential_json="$(databricks_json postgres generate-database-credential "$RESOLVED_ENDPOINT_NAME" \
        --profile "$LAKEBASE_PROFILE" -o json)" ||
        die "Failed to mint Lakebase database credential."
    token="$(printf '%s' "$credential_json" | json_query 'print((data or {}).get("token") or "")')"
    [[ -n "$token" ]] || die "Failed to mint Lakebase database credential."

    if [[ -n "${DATACART_DEPLOY_PYTHON:-}" ]]; then
        env -u PGOPTIONS -u DB_MODE \
            PGHOST="$RESOLVED_HOST" \
            PGPORT="5432" \
            PGUSER="$RESOLVED_PG_USER" \
            PGPASSWORD="$token" \
            PGDATABASE="$LAKEBASE_DATABASE" \
            PGSSLMODE="require" \
            DB_SCHEMA="$DB_SCHEMA" \
            LAKEBASE_PG_OPTIONS="$LAKEBASE_PG_OPTIONS" \
            "$DATACART_DEPLOY_PYTHON" "$SCRIPT_DIR/deploy_db.py" ${1+"$@"}
        return
    fi

    if [[ "${DEV_RUNTIME:-docker}" == "docker" ]]; then
        command -v docker >/dev/null 2>&1 || die "Docker is required to run deploy_db.py when DEV_RUNTIME=docker."
        local context_id=""
        if ! context_id="$(bash "$SCRIPT_DIR/dev-context-id.sh" 2>/dev/null)" || [[ -z "$context_id" ]]; then
            context_id="deploy"
        fi
        env -u PGOPTIONS -u DB_MODE \
            MSYS_NO_PATHCONV=1 \
            MSYS2_ARG_CONV_EXCL='*' \
            COMPOSE_PROJECT_NAME="lakebase-local-dev-$context_id" \
            PGHOST="$RESOLVED_HOST" \
            PGPORT="5432" \
            PGUSER="$RESOLVED_PG_USER" \
            PGPASSWORD="$token" \
            PGDATABASE="$LAKEBASE_DATABASE" \
            PGSSLMODE="require" \
            DB_SCHEMA="$DB_SCHEMA" \
            LAKEBASE_PG_OPTIONS="$LAKEBASE_PG_OPTIONS" \
            docker compose -p "lakebase-local-dev-$context_id" run --rm --no-deps --build \
                -e PGHOST -e PGPORT -e PGUSER -e PGPASSWORD -e PGDATABASE -e PGSSLMODE \
                -e DB_SCHEMA -e LAKEBASE_PG_OPTIONS \
                backend python scripts/deploy_db.py ${1+"$@"}
    else
        local venv_py="$DATACART_ROOT/.venv/bin/python"
        [[ -x "$venv_py" ]] || venv_py="$DATACART_ROOT/.venv/Scripts/python.exe"
        [[ -x "$venv_py" ]] || die "Native .venv not found; run 'make dev-local' once or set DATACART_DEPLOY_PYTHON."
        env -u PGOPTIONS -u DB_MODE \
            PGHOST="$RESOLVED_HOST" \
            PGPORT="5432" \
            PGUSER="$RESOLVED_PG_USER" \
            PGPASSWORD="$token" \
            PGDATABASE="$LAKEBASE_DATABASE" \
            PGSSLMODE="require" \
            DB_SCHEMA="$DB_SCHEMA" \
            LAKEBASE_PG_OPTIONS="$LAKEBASE_PG_OPTIONS" \
            "$venv_py" "$SCRIPT_DIR/deploy_db.py" ${1+"$@"}
    fi
}

build_frontend() {
    if [[ "$SKIP_BUILD" == "true" ]]; then
        [[ -f "$DATACART_ROOT/frontend/dist/index.html" ]] ||
            die "--skip-build specified, but frontend/dist/index.html does not exist."
        echo "Skipping frontend build (--skip-build); reusing frontend/dist."
        return
    fi

    if command -v npm >/dev/null 2>&1; then
        echo "Building React frontend..."
        local npm_args=("--no-audit" "--no-fund")
        if [[ -n "${NPM_REGISTRY:-}" ]]; then
            npm_args+=("--registry=$NPM_REGISTRY")
        fi
        if [[ ! -d "$DATACART_ROOT/frontend/node_modules" || \
              ! -f "$DATACART_ROOT/frontend/node_modules/.package-lock.json" || \
              "$DATACART_ROOT/frontend/package-lock.json" -nt "$DATACART_ROOT/frontend/node_modules/.package-lock.json" ]]; then
            (cd "$DATACART_ROOT/frontend" && npm ci "${npm_args[@]}")
        fi
        (cd "$DATACART_ROOT/frontend" && npm run build)
        return
    fi

    if [[ "${DEV_RUNTIME:-docker}" == "docker" ]] && command -v docker >/dev/null 2>&1; then
        echo "Building React frontend in Docker (node:20-alpine)..."
        mkdir -p "$DATACART_ROOT/frontend/dist"
        local frontend_dir
        frontend_dir="$(docker_host_path "$DATACART_ROOT/frontend")"
        local docker_args=(run --rm -v "$frontend_dir:/src")
        if [[ "$(detect_platform)" == "linux" ]]; then
            docker_args+=(-u "$(id -u):$(id -g)" -e HOME=/tmp -e npm_config_cache=/tmp/.npm)
        fi
        if [[ -n "${NPM_REGISTRY:-}" ]]; then
            docker_args+=(-e NPM_REGISTRY)
        fi
        # Build inside /tmp/build so Linux container node_modules never pollute the host checkout.
        MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*' docker "${docker_args[@]}" \
            node:20-alpine sh -ec '
                mkdir -p /tmp/build /src/dist
                for item in /src/* /src/.[!.]* /src/..?*; do
                    [ -e "$item" ] || continue
                    case "$(basename "$item")" in
                        .|..|node_modules|dist) continue ;;
                    esac
                    cp -R "$item" /tmp/build/
                done
                cd /tmp/build
                set -- --no-audit --no-fund
                if [ -n "${NPM_REGISTRY:-}" ]; then
                    set -- "$@" "--registry=$NPM_REGISTRY"
                fi
                npm ci "$@"
                npm run build
                find /src/dist -mindepth 1 -maxdepth 1 -exec rm -rf {} +
                cp -R /tmp/build/dist/. /src/dist/
            '
        return
    fi

    if [[ "${DEV_RUNTIME:-docker}" == "docker" ]]; then
        die "npm is not on PATH and Docker is unavailable to build frontend/dist. Install Node.js 20+ (with npm) or Docker."
    fi
    die "npm is required on PATH to build frontend/dist (or set DEV_RUNTIME=docker to build in node:20-alpine)."
}

bundle_args() {
    BUNDLE_ARGS=(
        --profile "$LAKEBASE_PROFILE"
        -t "$TARGET"
        --var "project_id=${LAKEBASE_PROJECT_NAME#projects/}"
        --var "branch_id=$LAKEBASE_PARENT_BRANCH"
        --var "database_id=$RESOLVED_DATABASE_ID"
        --var "endpoint_name=$RESOLVED_ENDPOINT_NAME"
        --var "app_name=$LAKEBASE_APP_NAME"
        --var "db_schema=$DB_SCHEMA"
        --var "pg_options=$LAKEBASE_PG_OPTIONS"
    )
}

ensure_app_bound_if_existing() {
    local app_json app_err binding_state err_file
    err_file="$(mktemp)"
    if ! app_json="$(databricks_json apps get "$LAKEBASE_APP_NAME" --profile "$LAKEBASE_PROFILE" -o json 2>"$err_file")"; then
        app_err="$(tr -d '\r' <"$err_file")"
        rm -f "$err_file"
        case "$app_err" in
            *NOT_FOUND* | *RESOURCE_DOES_NOT_EXIST* | *"does not exist"* | *"not found"* | *"Not Found"* | *404*)
                return 0
                ;;
            *)
                die "Failed to inspect app '$LAKEBASE_APP_NAME': ${app_err:-unknown error}"
                ;;
        esac
    fi
    rm -f "$err_file"

    # Safety check: refuse to adopt an existing app bound to a different database.
    binding_state="$(printf '%s' "$app_json" | json_query '
resources = (data or {}).get("resources") or []
pg = [r for r in resources if isinstance(r, dict) and r.get("name") == "postgres" and isinstance(r.get("postgres"), dict)]
if not pg:
    print("none")
elif any(r["postgres"].get("branch") == sys.argv[1] and r["postgres"].get("database") == sys.argv[2] for r in pg):
    print("match")
else:
    print("other")
' "$RESOLVED_BRANCH_PATH" "$RESOLVED_DATABASE_PATH")"
    case "$binding_state" in
        match) ;;
        none)
            die "App '$LAKEBASE_APP_NAME' already exists without a Lakebase 'postgres' resource binding. Choose a different LAKEBASE_APP_NAME."
            ;;
        *)
            die "App '$LAKEBASE_APP_NAME' already exists with a different Lakebase database binding. Choose a different LAKEBASE_APP_NAME."
            ;;
    esac

    # Bind existing workspace app to the bundle if not already tracked in remote state.
    local summary_json summary_err summary_status
    err_file="$(mktemp)"
    if summary_json="$(databricks_json bundle summary --force-pull "${BUNDLE_ARGS[@]}" -o json 2>"$err_file")"; then
        rm -f "$err_file"
        summary_status="$(printf '%s' "$summary_json" | json_query '
apps = ((data or {}).get("resources") or {}).get("apps") or {}
app = apps.get("datacart_storefront")
if not isinstance(app, dict):
    print("missing")
else:
    print(app.get("modified_status") or "tracked")
')"
    else
        summary_err="$(tr -d '\r' <"$err_file")"
        rm -f "$err_file"
        case "$summary_err" in
            *"not been deployed"* | *"no deployment"* | *"not deployed"* | *NOT_FOUND* | *RESOURCE_DOES_NOT_EXIST* | *"does not exist"* | *"no state"* | *"state not found"* | *"terraform.tfstate"*)
                summary_status="missing"
                ;;
            *)
                die "Failed to inspect bundle state for target '$TARGET': ${summary_err:-unknown error}"
                ;;
        esac
    fi
    if [[ "$summary_status" == "missing" || "$summary_status" == "created" ]]; then
        echo "Binding existing app '$LAKEBASE_APP_NAME' to bundle target '$TARGET'..."
        databricks_cli bundle deployment bind datacart_storefront "$LAKEBASE_APP_NAME" \
            --auto-approve "${BUNDLE_ARGS[@]}"
    fi
}

ensure_sp_role_and_grant() {
    local app_json err_file app_err client_id="" roles_json role_exists role_payload create_err tries=0
    # Wait up to 5 minutes for the app service principal to be provisioned (matches notebook 3).
    while [[ $tries -lt 150 ]]; do
        err_file="$(mktemp)"
        if app_json="$(databricks_json apps get "$LAKEBASE_APP_NAME" --profile "$LAKEBASE_PROFILE" -o json 2>"$err_file")"; then
            rm -f "$err_file"
            client_id="$(printf '%s' "$app_json" | json_query 'print((data or {}).get("service_principal_client_id") or "")')"
            [[ -n "$client_id" ]] && break
        else
            app_err="$(tr -d '\r' <"$err_file")"
            rm -f "$err_file"
            case "$app_err" in
                *NOT_FOUND* | *RESOURCE_DOES_NOT_EXIST* | *"does not exist"* | *"not found"* | *404*) ;;
                *) die "Failed to inspect app '$LAKEBASE_APP_NAME' while waiting for service principal: ${app_err:-unknown error}" ;;
            esac
        fi
        tries=$((tries + 1))
        sleep 2
    done
    [[ -n "$client_id" ]] || die "Service principal for app '$LAKEBASE_APP_NAME' was not provisioned within 5 minutes."

    roles_json="$(databricks_json postgres list-roles "$RESOLVED_BRANCH_PATH" --profile "$LAKEBASE_PROFILE" -o json)" ||
        die "Could not list roles on $RESOLVED_BRANCH_PATH."
    role_exists="$(printf '%s' "$roles_json" | json_query '
items = data if isinstance(data, list) else (data or {}).get("roles", [])
hits = [
    r for r in items
    if isinstance(r, dict)
    and ((r.get("status") or {}).get("postgres_role") == sys.argv[1]
         or (r.get("spec") or {}).get("postgres_role") == sys.argv[1])
]
print(len(hits))
' "$client_id")"
    if [[ "$role_exists" == "0" ]]; then
        echo "Creating Lakebase OAuth role for app service principal $client_id..."
        role_payload="$(run_python -c 'import json, sys; print(json.dumps({"spec": {"postgres_role": sys.argv[1], "identity_type": "SERVICE_PRINCIPAL", "auth_method": "LAKEBASE_OAUTH_V1"}}))' "$client_id" | tr -d '\r')"
        if ! create_err="$(databricks_cli postgres create-role "$RESOLVED_BRANCH_PATH" \
            --role-id "$client_id" \
            --profile "$LAKEBASE_PROFILE" \
            --json "$role_payload" 2>&1)"; then
            case "$create_err" in
                *ALREADY_EXISTS* | *"already exists"* | *"AlreadyExists"*)
                    echo "Lakebase OAuth role for $client_id already exists; continuing."
                    ;;
                *)
                    die "Failed to create Lakebase OAuth role for $client_id: $create_err"
                    ;;
            esac
        fi
    fi

    run_deploy_db grant-app --role "$client_id"
}

deploy_app_steps() {
    build_frontend
    bundle_args
    ensure_app_bound_if_existing
    run_databricks bundle deploy --auto-approve "${BUNDLE_ARGS[@]}"
    ensure_sp_role_and_grant
    run_databricks bundle run datacart_storefront "${BUNDLE_ARGS[@]}"
    local app_json url=""
    if app_json="$(databricks_json apps get "$LAKEBASE_APP_NAME" --profile "$LAKEBASE_PROFILE" -o json 2>/dev/null)"; then
        url="$(printf '%s' "$app_json" | json_query 'print((data or {}).get("url") or "")')"
    fi
    echo ""
    echo "DataCart Storefront deployed: ${url:-$LAKEBASE_APP_NAME}"
}

do_validate() {
    require_tools
    validate_app_name
    discover_lakebase
    build_frontend
    bundle_args
    run_databricks bundle validate --strict "${BUNDLE_ARGS[@]}"
}

do_db() {
    require_tools
    discover_lakebase
    echo "Preparing Lakebase database $RESOLVED_DATABASE_PATH ($RESOLVED_HOST)..."
    run_deploy_db setup
}

do_app() {
    require_tools
    validate_app_name
    discover_lakebase
    deploy_app_steps
}

case "$ACTION" in
    validate) do_validate ;;
    db) do_db ;;
    app) do_app ;;
    all)
        require_tools
        validate_app_name
        discover_lakebase
        echo "Preparing Lakebase database $RESOLVED_DATABASE_PATH ($RESOLVED_HOST)..."
        run_deploy_db setup
        deploy_app_steps
        ;;
esac
