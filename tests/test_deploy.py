"""Unit tests for local DAB deployment (scripts/deploy.sh and scripts/deploy_db.py).

Uses only the Python standard library so these tests run on Python 3.9+ without
psycopg, jq, npm, Docker, or live Databricks credentials.
"""

import ast
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

from shell_support import SOURCE, ScriptCheckout, write_lf

spec = importlib.util.spec_from_file_location("deploy_db", SOURCE / "scripts/deploy_db.py")
deploy_db = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deploy_db)

DEPLOY_FILES = (
    "lakebase.config.example",
    "scripts/deploy.sh",
    "scripts/deploy_db.py",
    "scripts/dev-common.sh",
    "scripts/dev-context-id.sh",
    "scripts/devctl.sh",
    "scripts/python.sh",
    "frontend/package.json",
    "frontend/package-lock.json",
)

# Records each invocation as CALL, ARG lines, and selected ENV lines.
RECORDER = r'''
{
    printf 'CALL %s\n' "$(basename "$0")"
    for arg in "$@"; do printf 'ARG %s\n' "$arg"; done
    printf 'ENV MSYS_NO_PATHCONV=%s\n' "${MSYS_NO_PATHCONV:-}"
    printf 'ENV MSYS2_ARG_CONV_EXCL=%s\n' "${MSYS2_ARG_CONV_EXCL:-}"
    printf 'ENV NPM_REGISTRY=%s\n' "${NPM_REGISTRY:-}"
    printf 'ENV PGOPTIONS=%s\n' "${PGOPTIONS:-}"
    printf 'ENV DB_MODE=%s\n' "${DB_MODE:-}"
} >>"$STUB_LOG"
'''

DATABRICKS_HAPPY_STUB = RECORDER + r'''
case "$*" in
    "postgres get-project "*)
        if [[ -n "${STUB_DELETE_TIME:-}" ]]; then
            printf '{"name":"projects/demo","delete_time":"%s"}\n' "$STUB_DELETE_TIME"
        else
            printf '{"name":"projects/demo"}\n'
        fi
        ;;
    "postgres list-databases "*)
        printf '[{"name":"projects/demo/branches/production/databases/databricks-postgres","status":{"postgres_database":"databricks_postgres"}}]\n'
        ;;
    "postgres list-endpoints "*)
        printf '[{"name":"projects/demo/branches/production/endpoints/primary","status":{"endpoint_type":"ENDPOINT_TYPE_READ_WRITE"}}]\n'
        ;;
    "postgres get-endpoint "*)
        printf '{"name":"projects/demo/branches/production/endpoints/primary","status":{"hosts":{"host":"db.example.invalid"}}}\n'
        ;;
    "current-user me "*)
        printf '{"userName":"dev@example.invalid"}\n'
        ;;
    "postgres generate-database-credential "*)
        printf '{"token":"fake-oauth-token","expire_time":"2099-01-01T00:00:00Z"}\n'
        ;;
    "apps get "*)
        state="${STUB_APP_STATE:-missing}"
        if [[ -f "${STUB_STATE_FILE:-}" ]]; then
            state="$(cat "$STUB_STATE_FILE")"
        fi
        case "$state" in
            missing)
                printf 'Error: NOT_FOUND: App does not exist\n' >&2
                exit 1
                ;;
            auth-error)
                printf 'Error: 401 Unauthorized\n' >&2
                exit 1
                ;;
            no-postgres)
                printf '{"name":"demo-app","resources":[]}\n'
                ;;
            different-db)
                printf '{"name":"demo-app","resources":[{"name":"postgres","postgres":{"branch":"projects/other/branches/production","database":"projects/other/branches/production/databases/db"}}]}\n'
                ;;
            same-db)
                printf '{"name":"demo-app","url":"https://demo-app.example.invalid","service_principal_client_id":"11111111-2222-3333-4444-555555555555","resources":[{"name":"postgres","postgres":{"branch":"projects/demo/branches/production","database":"projects/demo/branches/production/databases/databricks-postgres"}}]}\n'
                ;;
            created)
                printf '{"name":"demo-app","url":"https://demo-app.example.invalid","service_principal_client_id":"11111111-2222-3333-4444-555555555555"}\n'
                ;;
        esac
        ;;
    "bundle summary "*)
        case "$*" in
            *"--force-pull"*) ;;
            *)
                printf 'Error: expected --force-pull on bundle summary\n' >&2
                exit 1
                ;;
        esac
        case "${STUB_SUMMARY_ERR:-}" in
            not-deployed)
                printf 'Error: bundle has not been deployed\n' >&2
                exit 1
                ;;
            auth-error)
                printf 'Error: 401 Unauthorized\n' >&2
                exit 1
                ;;
        esac
        if [[ "${STUB_SUMMARY_STATUS:-unchanged}" == "absent" ]]; then
            printf '{"resources":{"apps":{}}}\n'
        else
            printf '{"resources":{"apps":{"datacart_storefront":{"modified_status":"%s"}}}}\n' "${STUB_SUMMARY_STATUS:-unchanged}"
        fi
        ;;
    "bundle deployment bind "*|"bundle validate "*|"bundle run "*)
        exit 0
        ;;
    "bundle deploy "*)
        if [[ "${STUB_APP_STATE:-missing}" == "missing" && -n "${STUB_STATE_FILE:-}" ]]; then
            printf 'created\n' >"$STUB_STATE_FILE"
        fi
        exit 0
        ;;
    "postgres list-roles "*)
        printf '%s\n' "${STUB_ROLES_JSON:-[]}"
        ;;
    "postgres create-role "*)
        shift 2
        pos=0
        role_id=""
        while [[ $# -gt 0 ]]; do
            case "$1" in
                --role-id)
                    role_id="${2:-}"
                    shift 2
                    ;;
                --profile|--json|-o|--output|--timeout)
                    shift 2
                    ;;
                --*)
                    shift
                    ;;
                *)
                    pos=$((pos + 1))
                    shift
                    ;;
            esac
        done
        if [[ $pos -ne 1 ]]; then
            printf 'Error: accepts 1 arg(s), received %d\n' "$pos" >&2
            exit 1
        fi
        if [[ -z "$role_id" ]]; then
            printf 'Error: --role-id is required\n' >&2
            exit 1
        fi
        if [[ "${STUB_CREATE_ROLE_EXISTS:-0}" == "1" ]]; then
            printf 'Error: ALREADY_EXISTS: role already exists\n' >&2
            exit 1
        fi
        exit 0
        ;;
    *)
        printf 'unexpected databricks call: %s\n' "$*" >&2
        exit 1
        ;;
esac
'''


def _extract_notebook_seed_data(notebook_path: Path) -> dict:
    """Parse notebooks/2_prepare_schema_and_seed.py with AST and extract its seed lists."""
    tree = ast.parse(notebook_path.read_text(encoding="utf-8"))
    extracted = {}

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name) and target.id == "PRODUCTS":
                extracted["PRODUCTS"] = ast.literal_eval(node.value)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "executemany" and len(node.args) >= 2:
                sql_node, data_node = node.args[0], node.args[1]
                if isinstance(sql_node, ast.Constant) and isinstance(sql_node.value, str):
                    query = sql_node.value
                    if "INSERT INTO ecommerce.customers" in query:
                        extracted["CUSTOMERS"] = ast.literal_eval(data_node)
                    elif "UPDATE ecommerce.products SET description=" in query:
                        extracted["PRODUCT_DESCRIPTIONS"] = ast.literal_eval(data_node)
                    elif "INSERT INTO ecommerce.reviews" in query:
                        extracted["REVIEWS"] = ast.literal_eval(data_node)
        elif isinstance(node, ast.For):
            if isinstance(node.target, ast.Tuple):
                names = [elt.id for elt in node.target.elts if isinstance(elt, ast.Name)]
                if names == ["oid", "customer", "pid", "qty", "status"]:
                    extracted["ORDERS"] = ast.literal_eval(node.iter)

    return extracted


class _FakeSQL:
    """Minimal stand-in for psycopg.sql so mock-connection tests need only stdlib."""

    class Identifier:
        def __init__(self, value):
            self.value = value

        def __str__(self):
            return f'"{self.value}"'

    class SQL:
        def __init__(self, template):
            self.template = template

        def format(self, *args):
            return self.template.format(*args)


class _FakeOperationalError(Exception):
    def __init__(self, message, sqlstate=None):
        super().__init__(message)
        self.sqlstate = sqlstate


class _FakePsycopg:
    OperationalError = _FakeOperationalError
    connect = staticmethod(lambda **kwargs: None)


class _FakeCursor:
    def __init__(self, handler):
        self.handler = handler
        self.queries = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, query, params=None):
        text = str(query)
        self.queries.append((text, params))
        result = Mock()
        result.fetchone.return_value = self.handler(text, params)
        return result

    def executemany(self, query, seq):
        self.queries.append((str(query), list(seq)))


class _FakeConn:
    def __init__(self, handler):
        self.cursor_obj = _FakeCursor(handler)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, query, params=None):
        return self.cursor_obj.execute(query, params)

    def cursor(self):
        return self.cursor_obj


class DeployDbUnitTests(unittest.TestCase):
    def test_parse_owner_role_and_normalize_pg_options(self):
        self.assertEqual(deploy_db._parse_owner_role(""), deploy_db.DEFAULT_OWNER_ROLE)
        self.assertEqual(deploy_db._parse_owner_role("-"), deploy_db.DEFAULT_OWNER_ROLE)
        self.assertEqual(
            deploy_db._parse_owner_role("-c statement_timeout=5000"),
            deploy_db.DEFAULT_OWNER_ROLE,
        )
        self.assertEqual(
            deploy_db._parse_owner_role("-c role=custom_owner"),
            "custom_owner",
        )
        self.assertEqual(
            deploy_db._parse_owner_role("-c role=lakebase-app-schema-owner"),
            "lakebase-app-schema-owner",
        )
        self.assertEqual(
            deploy_db._parse_owner_role("-crole=compact_owner"),
            "compact_owner",
        )
        self.assertEqual(
            deploy_db._parse_owner_role("--role=long_flag_owner"),
            "long_flag_owner",
        )
        self.assertEqual(
            deploy_db._parse_owner_role("-c role=first_owner -c role=second_owner"),
            "second_owner",
        )

        self.assertEqual(
            deploy_db.normalize_pg_options(""),
            (deploy_db.DEFAULT_OWNER_ROLE, f"-c role={deploy_db.DEFAULT_OWNER_ROLE}"),
        )
        self.assertEqual(
            deploy_db.normalize_pg_options("-"),
            (deploy_db.DEFAULT_OWNER_ROLE, f"-c role={deploy_db.DEFAULT_OWNER_ROLE}"),
        )
        self.assertEqual(
            deploy_db.normalize_pg_options("-c statement_timeout=5000"),
            (
                deploy_db.DEFAULT_OWNER_ROLE,
                f"-c statement_timeout=5000 -c role={deploy_db.DEFAULT_OWNER_ROLE}",
            ),
        )
        self.assertEqual(
            deploy_db.normalize_pg_options("-c role=lakebase-app-schema-owner"),
            ("lakebase-app-schema-owner", "-c role=lakebase-app-schema-owner"),
        )

    def test_parse_owner_role_rejects_invalid_identifiers(self):
        for bad in (
            "-c role=123owner",
            "-c role=owner;DROP",
            "--role=bad.name",
            "-c role=bad$name",
        ):
            with self.subTest(pg_options=bad), self.assertRaises(ValueError):
                deploy_db._parse_owner_role(bad)
            with self.subTest(pg_options=bad), self.assertRaises(ValueError):
                deploy_db.normalize_pg_options(bad)

    def test_validate_identifier_and_schema(self):
        for good in ("ecommerce", "_private", "store_2"):
            self.assertEqual(deploy_db.validate_identifier(good), good)
        for bad in ("", "1abc", "Ecommerce", "my-schema", "my schema", "a;DROP TABLE x", "a.b"):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                deploy_db.validate_identifier(bad)
        self.assertEqual(deploy_db.validate_schema("ecommerce"), "ecommerce")
        with self.assertRaisesRegex(ValueError, "target 'ecommerce' only"):
            deploy_db.validate_schema("custom_schema")

    def test_cli_setup_and_grant_app_dispatch(self):
        with patch.object(deploy_db, "ensure_owner_role") as ensure_role, \
                patch.object(deploy_db, "run_alembic") as run_alembic, \
                patch.object(deploy_db, "seed_store") as seed_store:
            deploy_db.main(["--schema", "ecommerce", "--pg-options", "-c role=shop_owner", "setup"])
            ensure_role.assert_called_once_with("ecommerce", "shop_owner")
            run_alembic.assert_called_once_with("ecommerce", "-c role=shop_owner")
            seed_store.assert_called_once_with("ecommerce", "-c role=shop_owner")

        with patch.object(deploy_db, "grant_app_role") as grant_role:
            deploy_db.main(["--pg-options", "-c role=lakebase-app-schema-owner", "grant-app", "--role", "sp-uuid-123"])
            grant_role.assert_called_once_with("sp-uuid-123", "lakebase-app-schema-owner")

    def test_cli_normalizes_pg_options_without_role(self):
        for raw, expected in (
            ("", f"-c role={deploy_db.DEFAULT_OWNER_ROLE}"),
            ("-", f"-c role={deploy_db.DEFAULT_OWNER_ROLE}"),
            ("-c statement_timeout=5000", f"-c statement_timeout=5000 -c role={deploy_db.DEFAULT_OWNER_ROLE}"),
        ):
            with self.subTest(raw=raw), \
                    patch.object(deploy_db, "ensure_owner_role") as ensure_role, \
                    patch.object(deploy_db, "run_alembic") as run_alembic, \
                    patch.object(deploy_db, "seed_store") as seed_store:
                deploy_db.main(["--pg-options", raw, "setup"])
                ensure_role.assert_called_once_with("ecommerce", deploy_db.DEFAULT_OWNER_ROLE)
                run_alembic.assert_called_once_with("ecommerce", expected)
                seed_store.assert_called_once_with("ecommerce", expected)

    def test_cli_rejects_invalid_schema_and_missing_args(self):
        with self.assertRaises(ValueError):
            deploy_db.main(["--schema", "other_schema", "setup"])
        with self.assertRaises(ValueError):
            deploy_db.main(["--schema", "bad-schema", "setup"])
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as missing_cmd:
            deploy_db.main([])
        self.assertNotEqual(missing_cmd.exception.code, 0)
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as missing_role:
            deploy_db.main(["grant-app"])
        self.assertNotEqual(missing_role.exception.code, 0)

    def test_connect_isolates_pgoptions_and_skips_retry_on_auth_error(self):
        seen_pgoptions = []
        attempts = [0]

        def fake_connect(**kwargs):
            seen_pgoptions.append((os.environ.get("PGOPTIONS"), kwargs["options"]))
            attempts[0] += 1
            if attempts[0] == 1:
                raise _FakeOperationalError("connection timed out")
            return "CONN"

        env = {
            "PGHOST": "db.example.invalid",
            "PGUSER": "user@example.invalid",
            "PGPASSWORD": "secret",
            "PGOPTIONS": "-c role=leaked_role",
        }
        with patch.dict(os.environ, env, clear=False), \
                patch.object(deploy_db, "psycopg", _FakePsycopg), \
                patch.object(deploy_db, "sql", _FakeSQL), \
                patch.object(_FakePsycopg, "connect", side_effect=fake_connect), \
                patch.object(deploy_db.time, "sleep") as sleep_mock:
            self.assertEqual(deploy_db._connect(options=""), "CONN")
            self.assertEqual(os.environ["PGOPTIONS"], "-c role=leaked_role")
            self.assertEqual(seen_pgoptions, [(None, ""), (None, "")])
            sleep_mock.assert_called_once_with(1)

        with patch.dict(os.environ, env, clear=False), \
                patch.object(deploy_db, "psycopg", _FakePsycopg), \
                patch.object(deploy_db, "sql", _FakeSQL), \
                patch.object(
                    _FakePsycopg,
                    "connect",
                    side_effect=_FakeOperationalError("FATAL: password authentication failed", sqlstate="28P01"),
                ) as connect_mock, \
                patch.object(deploy_db.time, "sleep") as sleep_mock:
            with self.assertRaises(_FakeOperationalError):
                deploy_db._connect(options="")
            self.assertEqual(connect_mock.call_count, 1)
            sleep_mock.assert_not_called()

    def test_run_alembic_strips_db_mode_and_sets_schema_and_pgoptions(self):
        with patch.dict(os.environ, {"DB_MODE": "pglite"}, clear=False), \
                patch.object(deploy_db.subprocess, "run") as run_mock, \
                redirect_stdout(io.StringIO()):
            deploy_db.run_alembic("ecommerce", "-c role=datacart_storefront_owner")
        env = run_mock.call_args.kwargs["env"]
        self.assertNotIn("DB_MODE", env)
        self.assertEqual(env["DB_SCHEMA"], "ecommerce")
        self.assertEqual(env["PGOPTIONS"], "-c role=datacart_storefront_owner")

    def test_ensure_owner_role_creates_grants_and_validates_ownership(self):
        def happy(query, params):
            if query == "SELECT current_user":
                return ("admin@example.invalid",)
            if "FROM pg_roles" in query:
                return None
            if "FROM pg_namespace" in query:
                return ("datacart_storefront_owner",)
            return None

        conn = _FakeConn(happy)
        with patch.object(deploy_db, "psycopg", _FakePsycopg), \
                patch.object(deploy_db, "sql", _FakeSQL), \
                patch.object(deploy_db, "_connect", return_value=conn) as connect_mock, \
                redirect_stdout(io.StringIO()):
            deploy_db.ensure_owner_role("ecommerce", "datacart_storefront_owner")
        connect_mock.assert_called_once_with(options="")
        executed = [q for q, _ in conn.cursor_obj.queries]
        self.assertIn('CREATE ROLE "datacart_storefront_owner" NOLOGIN', executed)
        self.assertIn('GRANT "datacart_storefront_owner" TO "admin@example.invalid"', executed)

        # Login role collision is refused.
        login_conn = _FakeConn(lambda q, p: ("admin",) if q == "SELECT current_user" else (True,))
        with patch.object(deploy_db, "psycopg", _FakePsycopg), \
                patch.object(deploy_db, "sql", _FakeSQL), \
                patch.object(deploy_db, "_connect", return_value=login_conn):
            with self.assertRaisesRegex(RuntimeError, "login role"):
                deploy_db.ensure_owner_role("ecommerce", "datacart_storefront_owner")

        # Schema owned by another role is refused.
        other_owner = _FakeConn(
            lambda q, p: ("admin",) if q == "SELECT current_user"
            else (False,) if "pg_roles" in q
            else ("someone_else",) if "pg_namespace" in q
            else None
        )
        with patch.object(deploy_db, "psycopg", _FakePsycopg), \
                patch.object(deploy_db, "sql", _FakeSQL), \
                patch.object(deploy_db, "_connect", return_value=other_owner):
            with self.assertRaisesRegex(RuntimeError, "belongs to 'someone_else'"):
                deploy_db.ensure_owner_role("ecommerce", "datacart_storefront_owner")

    def test_seed_store_inserts_advances_sequences_and_guards_conflicts(self):
        def happy(query, params):
            if "SELECT email FROM" in query:
                return ("alice@example.com",)
            if "SELECT name FROM" in query:
                return None
            if "pg_get_serial_sequence" in query:
                table = params[0].split(".")[-1].strip('"')
                return (f"ecommerce.{table}_id_seq",)
            if "COALESCE(MAX(id),1)" in query:
                return (12,)
            if "SELECT last_value" in query:
                return (1,)
            if "alembic_version" in query:
                return ("0002",)
            if "SELECT count(*)" in query:
                return (5,)
            return None

        conn = _FakeConn(happy)
        with patch.object(deploy_db, "psycopg", _FakePsycopg), \
                patch.object(deploy_db, "sql", _FakeSQL), \
                patch.object(deploy_db, "_connect", return_value=conn) as connect_mock, \
                redirect_stdout(io.StringIO()):
            deploy_db.seed_store("ecommerce", "-c role=datacart_storefront_owner")
        connect_mock.assert_called_once_with(options="-c role=datacart_storefront_owner")
        setvals = [p for q, p in conn.cursor_obj.queries if "setval" in q]
        self.assertEqual(len(setvals), 6)
        self.assertTrue(all(val == 12 for _, val in setvals))

        # Customer 1 mismatch aborts.
        bad_cust = _FakeConn(lambda q, p: ("other@example.com",) if "SELECT email" in q else None)
        with patch.object(deploy_db, "psycopg", _FakePsycopg), \
                patch.object(deploy_db, "sql", _FakeSQL), \
                patch.object(deploy_db, "_connect", return_value=bad_cust):
            with self.assertRaisesRegex(RuntimeError, "Customer ID 1"):
                deploy_db.seed_store("ecommerce", "-c role=datacart_storefront_owner")

    def test_grant_app_role_retries_propagation_and_checks_owner_role(self):
        sp_checks = [0]

        def lagging_sp(query, params):
            if params == ("datacart_storefront_owner",):
                return (1,)
            if params == ("sp-uuid",):
                sp_checks[0] += 1
                return (1,) if sp_checks[0] >= 2 else None
            return None

        conn = _FakeConn(lagging_sp)
        with patch.object(deploy_db, "psycopg", _FakePsycopg), \
                patch.object(deploy_db, "sql", _FakeSQL), \
                patch.object(deploy_db, "_connect", return_value=conn), \
                redirect_stdout(io.StringIO()):
            deploy_db.grant_app_role("sp-uuid", "datacart_storefront_owner", max_attempts=3, retry_delay=0)
        self.assertEqual(sp_checks[0], 2)
        self.assertIn('GRANT "datacart_storefront_owner" TO "sp-uuid"', [q for q, _ in conn.cursor_obj.queries])

        # Missing owner role fails immediately with guidance.
        no_owner = _FakeConn(lambda q, p: None)
        with patch.object(deploy_db, "psycopg", _FakePsycopg), \
                patch.object(deploy_db, "sql", _FakeSQL), \
                patch.object(deploy_db, "_connect", return_value=no_owner):
            with self.assertRaisesRegex(RuntimeError, "make deploy-db"):
                deploy_db.grant_app_role("sp-uuid", "datacart_storefront_owner", max_attempts=2, retry_delay=0)

        # Missing SP role fails after retries.
        no_sp = _FakeConn(lambda q, p: (1,) if p == ("datacart_storefront_owner",) else None)
        with patch.object(deploy_db, "psycopg", _FakePsycopg), \
                patch.object(deploy_db, "sql", _FakeSQL), \
                patch.object(deploy_db, "_connect", return_value=no_sp):
            with self.assertRaisesRegex(RuntimeError, "does not exist yet"):
                deploy_db.grant_app_role("sp-uuid", "datacart_storefront_owner", max_attempts=2, retry_delay=0)

    def test_seed_data_matches_workshop_notebook_2(self):
        notebook = SOURCE / "notebooks/2_prepare_schema_and_seed.py"
        extracted = _extract_notebook_seed_data(notebook)
        self.assertEqual(
            set(extracted.keys()),
            {"PRODUCTS", "CUSTOMERS", "ORDERS", "PRODUCT_DESCRIPTIONS", "REVIEWS"},
        )
        self.assertEqual(deploy_db.PRODUCTS, extracted["PRODUCTS"])
        self.assertEqual(deploy_db.CUSTOMERS, extracted["CUSTOMERS"])
        self.assertEqual(deploy_db.ORDERS, extracted["ORDERS"])
        self.assertEqual(deploy_db.PRODUCT_DESCRIPTIONS, extracted["PRODUCT_DESCRIPTIONS"])
        self.assertEqual(deploy_db.REVIEWS, extracted["REVIEWS"])


class ServerDbFallbackTests(unittest.TestCase):
    def _load_server_db(self, env):
        fake_psycopg = types.ModuleType("psycopg")
        fake_psycopg.Connection = type("Connection", (), {})
        fake_pool = types.ModuleType("psycopg_pool")
        fake_pool.ConnectionPool = Mock(return_value=Mock())
        fake_config = types.ModuleType("server.config")
        fake_config.get_workspace_client = Mock(return_value=Mock())
        fake_server = types.ModuleType("server")
        fake_server.__path__ = [str(SOURCE / "server")]

        db_spec = importlib.util.spec_from_file_location("server_db_test_mod", SOURCE / "server/db.py")
        module = importlib.util.module_from_spec(db_spec)
        with patch.dict(
            sys.modules,
            {
                "psycopg": fake_psycopg,
                "psycopg_pool": fake_pool,
                "server": fake_server,
                "server.config": fake_config,
            },
        ), patch.dict(os.environ, env, clear=True):
            db_spec.loader.exec_module(module)
        return module

    def test_oauth_mode_falls_back_to_injected_pguser_and_prefers_lakebase_pg_role(self):
        base = {
            "PGHOST": "db.example.invalid",
            "ENDPOINT_NAME": "projects/demo/branches/production/endpoints/primary",
        }
        mod = self._load_server_db(dict(base, PGUSER="sp-client-id"))
        self.assertEqual(mod.username, "sp-client-id")

        mod = self._load_server_db(dict(base, PGUSER="sp-client-id", LAKEBASE_PG_ROLE="group-role"))
        self.assertEqual(mod.username, "group-role")

        with self.assertRaisesRegex(RuntimeError, "LAKEBASE_PG_ROLE or PGUSER"):
            self._load_server_db(base)


class DeployScriptTests(unittest.TestCase):
    def setUp(self):
        self.checkout = ScriptCheckout(DEPLOY_FILES)
        self.addCleanup(self.checkout.cleanup)
        for leaked in ("DB_SCHEMA", "BUNDLE_TARGET", "NPM_REGISTRY", "PGOPTIONS", "DB_MODE"):
            self.checkout.env.pop(leaked, None)
        self.checkout.env["DATACART_PYTHON"] = sys.executable
        self.log = self.checkout.base / "calls.log"
        self.state_file = self.checkout.base / "app_state"
        self.checkout.env["STUB_LOG"] = str(self.log)
        self.checkout.env["STUB_STATE_FILE"] = str(self.state_file)
        # Ensure deploy.sh never invokes jq even if it is installed on the host.
        self.checkout.stub("jq", 'echo "jq must not be called by deploy.sh" >&2; exit 99\n')
        self.checkout.stub("databricks", DATABRICKS_HAPPY_STUB)
        self.checkout.stub("npm", RECORDER + 'mkdir -p dist; printf "<html></html>" >dist/index.html\n')
        self.checkout.stub("docker", RECORDER + 'exit 0\n')
        self.deploy_py_stub = self.checkout.stub(
            "deploy-python",
            RECORDER + 'printf "ENV PGHOST=%s\\nENV PGUSER=%s\\nENV DB_SCHEMA=%s\\nENV LAKEBASE_PG_OPTIONS=%s\\n" "$PGHOST" "$PGUSER" "$DB_SCHEMA" "$LAKEBASE_PG_OPTIONS" >>"$STUB_LOG"\nexit 0\n',
        )

    def configure(self, **overrides):
        values = {
            "DEV_RUNTIME": "docker",
            "DEV_PLATFORM": "macos",
            "LAKEBASE_PROFILE": "demo-profile",
            "LAKEBASE_PROJECT_NAME": "demo",
            "LAKEBASE_APP_NAME": "demo-app",
            "LAKEBASE_PARENT_BRANCH": "production",
            "LAKEBASE_DATABASE": "databricks_postgres",
            "LAKEBASE_PG_OPTIONS": "-c role=datacart_storefront_owner",
        }
        values.update(overrides)
        lines = [f'{k}="${{{k}:-{v}}}"' for k, v in values.items()]
        self.checkout.write("lakebase.config", "\n".join(lines) + "\n")

    def deploy(self, *args, env=None):
        return self.checkout.bash("scripts/deploy.sh", *args, env=env)

    def calls(self):
        if not self.log.exists():
            return []
        calls, current = [], None
        for line in self.log.read_text(encoding="utf-8").splitlines():
            kind, _, value = line.partition(" ")
            if kind == "CALL":
                current = {"tool": value, "args": [], "env": {}}
                calls.append(current)
            elif kind == "ARG":
                current["args"].append(value)
            elif kind == "ENV":
                key, _, item = value.partition("=")
                current["env"][key] = item
        return calls

    def restricted_path(self, exclude):
        """Build a PATH containing checkout stubs plus system utilities except EXCLUDE."""
        clean_bin = Path(tempfile.mkdtemp(dir=self.checkout.base, prefix="clean-bin-"))
        needed = (
            "bash", "sh", "tr", "uname", "id", "mkdir", "rm", "dirname", "basename",
            "env", "cat", "sed", "grep", "git", "python3", "python", "py", "cygpath",
            "sha256sum", "shasum", "openssl", "cut", "printf", "sleep", "mktemp",
        )
        for tool in needed:
            if tool in exclude:
                continue
            resolved = shutil.which(tool)
            if resolved:
                target = clean_bin / Path(resolved).name
                if not target.exists():
                    try:
                        target.symlink_to(resolved)
                    except OSError:
                        shutil.copy2(resolved, target)
        stub_bin = Path(tempfile.mkdtemp(dir=self.checkout.base, prefix="stub-bin-"))
        for stub in self.checkout.bin.iterdir():
            if stub.name in exclude:
                continue
            target = stub_bin / stub.name
            try:
                target.symlink_to(stub)
            except OSError:
                shutil.copy2(stub, target)
        return os.pathsep.join([str(stub_bin), str(clean_bin)])

    def test_help_and_argument_errors(self):
        help_res = self.deploy("--help")
        self.assertEqual(help_res.returncode, 0, help_res.stderr)
        self.assertIn("Usage: bash scripts/deploy.sh", help_res.stdout)

        for bad_args in (
            ("--unknown-flag",),
            ("--target",),
            ("--target", "--skip-build"),
            ("--target=",),
            ("--target=-prod",),
            ("db", "app"),
        ):
            with self.subTest(args=bad_args):
                res = self.deploy(*bad_args)
                self.assertNotEqual(res.returncode, 0)

    def test_config_and_schema_validation(self):
        self.configure(LAKEBASE_PROFILE="")
        res = self.deploy("db")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("LAKEBASE_PROFILE is not set", res.stderr)

        self.configure(LAKEBASE_PROJECT_NAME="")
        res = self.deploy("db")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("LAKEBASE_PROJECT_NAME is not set", res.stderr)

        self.configure(LAKEBASE_PROJECT_NAME="ab")
        res = self.deploy("db")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("3-63", res.stderr)

        self.configure(DEV_RUNTIME="podman")
        res = self.deploy("db")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("docker or native", res.stderr)

        self.configure()
        res = self.deploy("db", env={"DB_SCHEMA": "custom_schema"})
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("target 'ecommerce' only", res.stderr)

    def test_validate_app_name_accepts_valid_and_rejects_invalid(self):
        for bad_name in ("", "a", "a" * 31, "UPPER", "1app", "app-", "app_name"):
            with self.subTest(bad_name=bad_name):
                self.configure(LAKEBASE_APP_NAME=bad_name)
                res = self.deploy("validate", "--skip-build")
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("LAKEBASE_APP_NAME", res.stderr)

        self.checkout.write("frontend/dist/index.html", "<html></html>\n")
        for good_name in ("ab", "datacart-storefront-1", "a" + "b" * 29):
            with self.subTest(good_name=good_name):
                self.log.unlink(missing_ok=True)
                self.configure(LAKEBASE_APP_NAME=good_name)
                res = self.deploy("validate", "--skip-build")
                self.assertEqual(res.returncode, 0, res.stderr)

    def test_validate_works_without_jq_discovers_python_and_normalizes_pg_options(self):
        self.configure(LAKEBASE_PG_OPTIONS="-c statement_timeout=5000")
        self.checkout.write("frontend/dist/index.html", "<html></html>\n")
        env = {"PATH": self.restricted_path(exclude={"jq"}), "DATACART_PYTHON": ""}
        res = self.deploy("validate", "--skip-build", "--target", "prod", env=env)
        self.assertEqual(res.returncode, 0, res.stderr)
        dbx_calls = [c for c in self.calls() if c["tool"] == "databricks"]
        self.assertTrue(dbx_calls)
        for call in dbx_calls:
            self.assertEqual(call["env"]["MSYS_NO_PATHCONV"], "1")
            self.assertEqual(call["env"]["MSYS2_ARG_CONV_EXCL"], "*")
        validate_call = dbx_calls[-1]
        self.assertEqual(validate_call["args"][:3], ["bundle", "validate", "--strict"])
        self.assertIn("prod", validate_call["args"])
        self.assertIn("database_id=databricks-postgres", validate_call["args"])
        self.assertIn(
            "pg_options=-c statement_timeout=5000 -c role=datacart_storefront_owner",
            validate_call["args"],
        )

    def test_soft_deleted_project_aborts(self):
        self.configure()
        res = self.deploy("db", env={"STUB_DELETE_TIME": "2026-11-17T00:00:00Z"})
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("soft-deleted", res.stderr)

    def test_db_subcommand_strips_pgoptions_db_mode_and_supports_docker_and_native_venv(self):
        self.configure(LAKEBASE_PG_OPTIONS="-c statement_timeout=5000")
        res = self.deploy(
            "db",
            env={
                "DATACART_DEPLOY_PYTHON": self.deploy_py_stub.as_posix(),
                "PGOPTIONS": "-c role=leaked",
                "DB_MODE": "pglite",
            },
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        py_calls = [c for c in self.calls() if c["tool"] == "deploy-python"]
        self.assertEqual(len(py_calls), 1)
        self.assertEqual(py_calls[0]["args"][1:], ["setup"])
        self.assertEqual(py_calls[0]["env"]["PGHOST"], "db.example.invalid")
        self.assertEqual(py_calls[0]["env"]["PGUSER"], "dev@example.invalid")
        self.assertEqual(py_calls[0]["env"]["PGOPTIONS"], "")
        self.assertEqual(py_calls[0]["env"]["DB_MODE"], "")
        self.assertEqual(
            py_calls[0]["env"]["LAKEBASE_PG_OPTIONS"],
            "-c statement_timeout=5000 -c role=datacart_storefront_owner",
        )
        self.assertNotIn("fake-oauth-token", " ".join(py_calls[0]["args"]))

        # Docker Compose execution path.
        self.log.unlink(missing_ok=True)
        self.configure(DEV_RUNTIME="docker")
        res = self.deploy("db")
        self.assertEqual(res.returncode, 0, res.stderr)
        docker_calls = [c for c in self.calls() if c["tool"] == "docker"]
        self.assertEqual(len(docker_calls), 1)
        self.assertEqual(docker_calls[0]["args"][0], "compose")
        self.assertIn("scripts/deploy_db.py", docker_calls[0]["args"])
        self.assertEqual(docker_calls[0]["env"]["MSYS_NO_PATHCONV"], "1")

        # Native .venv execution path.
        self.log.unlink(missing_ok=True)
        self.configure(DEV_RUNTIME="native")
        venv_py = self.checkout.root / ".venv/bin/python"
        venv_py.parent.mkdir(parents=True, exist_ok=True)
        write_lf(venv_py, "#!/usr/bin/env bash\n" + RECORDER + "exit 0\n")
        venv_py.chmod(venv_py.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        res = self.deploy("db")
        self.assertEqual(res.returncode, 0, res.stderr)
        venv_calls = [c for c in self.calls() if c["tool"] == "python"]
        self.assertEqual(len(venv_calls), 1)
        self.assertEqual(venv_calls[0]["args"][1:], ["setup"])

    def test_skip_build_fails_when_dist_missing(self):
        self.configure()
        res = self.deploy("validate", "--skip-build")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("frontend/dist/index.html does not exist", res.stderr)

    def test_frontend_build_prefers_host_npm_when_available(self):
        self.configure(DEV_RUNTIME="docker")
        res = self.deploy("validate", env={"NPM_REGISTRY": "https://registry.example.invalid/"})
        self.assertEqual(res.returncode, 0, res.stderr)
        npm_calls = [c for c in self.calls() if c["tool"] == "npm"]
        docker_calls = [c for c in self.calls() if c["tool"] == "docker"]
        self.assertEqual(len(npm_calls), 2)
        self.assertEqual(npm_calls[0]["args"][:3], ["ci", "--no-audit", "--no-fund"])
        self.assertIn("--registry=https://registry.example.invalid/", npm_calls[0]["args"])
        self.assertEqual(npm_calls[1]["args"], ["run", "build"])
        self.assertEqual(docker_calls, [])

    def test_frontend_build_falls_back_to_docker_when_npm_missing(self):
        self.configure(DEV_RUNTIME="docker")
        path = self.restricted_path(exclude={"npm", "jq"})
        res = self.deploy("validate", env={"PATH": path, "NPM_REGISTRY": "https://registry.example.invalid/"})
        self.assertEqual(res.returncode, 0, res.stderr)
        docker_calls = [c for c in self.calls() if c["tool"] == "docker"]
        self.assertEqual(len(docker_calls), 1)
        self.assertEqual(docker_calls[0]["args"][:2], ["run", "--rm"])
        self.assertIn("node:20-alpine", docker_calls[0]["args"])
        self.assertIn("NPM_REGISTRY", docker_calls[0]["args"])
        self.assertIn("/src/.[!.]*", self.log.read_text(encoding="utf-8"))
        self.assertEqual(docker_calls[0]["env"]["MSYS_NO_PATHCONV"], "1")
        self.assertEqual(docker_calls[0]["env"]["NPM_REGISTRY"], "https://registry.example.invalid/")

    def test_frontend_build_errors_cleanly_when_npm_missing_in_native_or_no_docker(self):
        self.configure(DEV_RUNTIME="native")
        res = self.deploy("validate", env={"PATH": self.restricted_path(exclude={"npm", "jq"})})
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("npm is required on PATH", res.stderr)

        self.configure(DEV_RUNTIME="docker")
        res = self.deploy("validate", env={"PATH": self.restricted_path(exclude={"npm", "docker", "jq"})})
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("Docker is unavailable", res.stderr)

    def test_existing_app_binding_guards_and_error_propagation(self):
        self.configure()
        self.checkout.write("frontend/dist/index.html", "<html></html>\n")

        res = self.deploy("app", "--skip-build", env={"STUB_APP_STATE": "different-db"})
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("different Lakebase database binding", res.stderr)

        res = self.deploy("app", "--skip-build", env={"STUB_APP_STATE": "no-postgres"})
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("without a Lakebase 'postgres' resource binding", res.stderr)

        res = self.deploy("app", "--skip-build", env={"STUB_APP_STATE": "auth-error"})
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("401 Unauthorized", res.stderr)

        res = self.deploy(
            "app",
            "--skip-build",
            env={"STUB_APP_STATE": "same-db", "STUB_SUMMARY_ERR": "auth-error"},
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("401 Unauthorized", res.stderr)

    def test_existing_app_on_same_db_binds_creates_role_with_role_id_and_tolerates_race(self):
        self.configure()
        self.checkout.write("frontend/dist/index.html", "<html></html>\n")
        for summary_env, race in (
            ({"STUB_SUMMARY_STATUS": "created"}, "0"),
            ({"STUB_SUMMARY_ERR": "not-deployed"}, "1"),
        ):
            with self.subTest(summary_env=summary_env, race=race):
                self.log.unlink(missing_ok=True)
                env = {
                    "STUB_APP_STATE": "same-db",
                    "STUB_CREATE_ROLE_EXISTS": race,
                    "DATACART_DEPLOY_PYTHON": self.deploy_py_stub.as_posix(),
                }
                env.update(summary_env)
                res = self.deploy("app", "--skip-build", env=env)
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertIn("https://demo-app.example.invalid", res.stdout)
                dbx_calls = [c for c in self.calls() if c["tool"] == "databricks"]
                self.assertTrue(any(c["args"][:3] == ["bundle", "deployment", "bind"] for c in dbx_calls))
                create_role = [c for c in dbx_calls if c["args"][:2] == ["postgres", "create-role"]]
                self.assertEqual(len(create_role), 1)
                self.assertIn("--role-id", create_role[0]["args"])
                role_id_idx = create_role[0]["args"].index("--role-id")
                self.assertEqual(create_role[0]["args"][role_id_idx + 1], "11111111-2222-3333-4444-555555555555")
                payload = json.loads(create_role[0]["args"][create_role[0]["args"].index("--json") + 1])
                self.assertEqual(
                    payload,
                    {
                        "spec": {
                            "postgres_role": "11111111-2222-3333-4444-555555555555",
                            "identity_type": "SERVICE_PRINCIPAL",
                            "auth_method": "LAKEBASE_OAUTH_V1",
                        }
                    },
                )
                py_calls = [c for c in self.calls() if c["tool"] == "deploy-python"]
                self.assertEqual(
                    py_calls[-1]["args"][1:],
                    ["grant-app", "--role", "11111111-2222-3333-4444-555555555555"],
                )

    def test_already_bound_app_and_existing_role_skip_bind_and_create_role(self):
        self.configure()
        self.checkout.write("frontend/dist/index.html", "<html></html>\n")
        roles = json.dumps([{"status": {"postgres_role": "11111111-2222-3333-4444-555555555555"}}])
        res = self.deploy(
            "app",
            "--skip-build",
            env={
                "STUB_APP_STATE": "same-db",
                "STUB_SUMMARY_STATUS": "unchanged",
                "STUB_ROLES_JSON": roles,
                "DATACART_DEPLOY_PYTHON": self.deploy_py_stub.as_posix(),
            },
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        dbx_calls = [c for c in self.calls() if c["tool"] == "databricks"]
        self.assertFalse(any(c["args"][:3] == ["bundle", "deployment", "bind"] for c in dbx_calls))
        self.assertFalse(any(c["args"][:2] == ["postgres", "create-role"] for c in dbx_calls))

    def test_all_fresh_app_flow_runs_setup_before_deploy_without_leaking_token(self):
        self.configure()
        self.checkout.write("frontend/dist/index.html", "<html></html>\n")
        res = self.deploy(
            "all",
            "--skip-build",
            env={
                "STUB_APP_STATE": "missing",
                "DATACART_DEPLOY_PYTHON": self.deploy_py_stub.as_posix(),
            },
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        all_calls = self.calls()
        # No command receives the OAuth token on argv.
        for call in all_calls:
            self.assertNotIn("fake-oauth-token", " ".join(call["args"]))
        events = [
            "setup" if (c["tool"] == "deploy-python" and c["args"][1:] == ["setup"])
            else "grant-app" if (c["tool"] == "deploy-python" and c["args"][1:2] == ["grant-app"])
            else " ".join(c["args"][:2])
            for c in all_calls
            if c["tool"] in ("deploy-python", "databricks")
        ]
        self.assertNotIn("bundle deployment", events)
        self.assertLess(events.index("setup"), events.index("bundle deploy"))
        self.assertLess(events.index("bundle deploy"), events.index("postgres create-role"))
        self.assertLess(events.index("postgres create-role"), events.index("grant-app"))
        self.assertLess(events.index("grant-app"), events.index("bundle run"))

    def test_devctl_dispatches_deploy_targets(self):
        for cmd in ("bundle-validate", "deploy", "deploy-db", "deploy-app"):
            with self.subTest(cmd=cmd):
                res = self.checkout.bash("scripts/devctl.sh", cmd, "--help")
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertIn("Usage: bash scripts/deploy.sh", res.stdout)


if __name__ == "__main__":
    unittest.main()
