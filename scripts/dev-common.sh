# shellcheck shell=bash
# Helpers shared by scripts/devctl.sh and scripts/init.sh.
# Keep this compatible with macOS's Bash 3.2: no associative arrays or mapfile.

DATACART_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATACART_CONFIG="${DATACART_CONFIG:-$DATACART_ROOT/lakebase.config}"
DATACART_RUNTIMES="docker native"
DATACART_PLATFORMS="macos windows linux"

die() {
    printf '%s\n' "$*" >&2
    exit 1
}

# Map `uname -s` to a supported machine type. WSL reports Linux and is treated as Linux.
detect_platform() {
    case "$(uname -s 2>/dev/null)" in
        Darwin) printf 'macos\n' ;;
        MINGW* | MSYS* | CYGWIN*) printf 'windows\n' ;;
        *) printf 'linux\n' ;;
    esac
}

is_one_of() {
    local value="$1" choice
    shift
    for choice in $*; do
        [[ "$value" == "$choice" ]] && return 0
    done
    return 1
}

# Source a config file in the current shell, tolerating CRLF line endings.
# The file uses VAR="${VAR:-default}", so exported variables keep precedence.
load_config() {
    local file="${1:-$DATACART_CONFIG}"
    [[ -f "$file" ]] || return 0
    # shellcheck disable=SC1090
    eval "$(tr -d '\r' <"$file")"
}

# Print the value FILE assigns to KEY, ignoring the caller's environment.
# Print KEY as set by FILE; FALLBACK (default empty) when the file does not set KEY.
config_file_value() {
    local file="$1" key="$2" fallback="${3:-}"
    [[ -f "$file" ]] || { printf '%s' "$fallback"; return 0; }
    # --norc and </dev/null stop Bash from sourcing ~/.bashrc when stdin is a socket.
    env -i PATH="$PATH" bash --norc --noprofile -c '
        eval "$(tr -d "\r" <"$1")" >/dev/null 2>&1 || { printf %s "$3"; exit 0; }
        eval "printf %s \"\${$2-\$3}\""
    ' config-value "$file" "$key" "$fallback" </dev/null
}

# Print "value|source" for KEY, where source is environment, the config file, or unset.
value_with_source() {
    local key="$1" file="${2:-$DATACART_CONFIG}" value
    eval "value=\"\${$key:-}\""
    if [[ -n "$value" ]] && [[ -n "$(printenv "$key" 2>/dev/null)" ]]; then
        printf '%s|environment\n' "$value"
        return
    fi
    value="$(config_file_value "$file" "$key")"
    if [[ -n "$value" ]]; then
        printf '%s|%s\n' "$value" "$(basename "$file")"
    else
        printf '|unset\n'
    fi
}

# Echo a command the way make echoes recipes, then run it (or replace this shell).
run() {
    printf '%s\n' "$*"
    "$@"
}

run_exec() {
    printf '%s\n' "$*"
    exec "$@"
}
