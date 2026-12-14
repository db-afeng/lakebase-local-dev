#!/usr/bin/env python3
"""Idempotent Lakebase database setup, migration, seed, and app role grants.

Mirrors the database steps of notebooks/2_prepare_schema_and_seed.py and
notebooks/3_create_datacart_app.py so `make deploy` / `make deploy-db` can run
locally from lakebase.config without opening a workspace notebook.

Connection details (PGHOST, PGPORT, PGUSER, PGPASSWORD, PGDATABASE, PGSSLMODE)
are read from the environment so credentials are never passed on argv.
"""

from __future__ import annotations

import argparse
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

try:
    import psycopg
    from psycopg import sql
except ImportError:  # Allow stdlib-only unit tests to import helpers and constants.
    psycopg = None
    sql = None

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SCHEMA = "ecommerce"
DEFAULT_OWNER_ROLE = "datacart_storefront_owner"
SCHEMA_RE = re.compile(r"^[a-z_][a-z0-9_]*$")
ROLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")
ROLE_OPTION_RE = re.compile(r"(?:^|\s)(?:-c\s*|--)(?:role)=([^\s]+)")
NON_RETRYABLE_SQLSTATES = {"28000", "28P01", "3D000"}
NON_RETRYABLE_PATTERNS = (
    "authentication failed",
    "password authentication failed",
    "no pg_hba.conf entry",
    "does not exist",
)

PRODUCTS = [
    (1, "Wireless Headphones", "79.99", "Electronics"),
    (2, "Portable Speaker", "49.99", "Electronics"),
    (3, "USB-C Charger", "24.99", "Electronics"),
    (4, "Cotton T-Shirt", "19.99", "Clothing"),
    (5, "Lightweight Hoodie", "44.99", "Clothing"),
    (6, "Running Shoes", "89.99", "Clothing"),
    (7, "Coffee Maker", "59.99", "Home"),
    (8, "Desk Lamp", "34.99", "Home"),
    (9, "Insulated Water Bottle", "22.99", "Outdoors"),
    (10, "Yoga Mat", "29.99", "Sports"),
    (11, "Hiking Backpack", "69.99", "Outdoors"),
    (12, "Notebook Set", "12.99", "Stationery"),
]

CUSTOMERS = [
    (1, "Alice Smith", "alice@example.com"),
    (2, "Bob Chen", "bob@example.com"),
    (3, "Charlie Davis", "charlie@example.com"),
    (4, "Diana Patel", "diana@example.com"),
    (5, "Ethan Wilson", "ethan@example.com"),
]

ORDERS = [
    (1, 1, 1, 1, "delivered"),
    (2, 1, 4, 2, "shipped"),
    (3, 2, 7, 1, "confirmed"),
    (4, 3, 9, 3, "delivered"),
    (5, 4, 2, 1, "pending"),
    (6, 5, 10, 2, "delivered"),
]

PRODUCT_DESCRIPTIONS = [
    ("Over-ear wireless headphones with 30-hour battery life.", 1),
    ("Pocket-sized Bluetooth speaker with room-filling sound.", 2),
    ("Compact 30 W USB-C wall charger for phones and laptops.", 3),
    ("Soft 100% cotton crew-neck tee in everyday colours.", 4),
    ("Lightweight zip hoodie with a brushed fleece lining.", 5),
    ("Cushioned road running shoes with a breathable mesh upper.", 6),
    ("Ten-cup drip coffee maker with a programmable timer.", 7),
    ("Adjustable LED desk lamp with three brightness levels.", 8),
    ("Double-walled 750 ml bottle that keeps drinks cold for a day.", 9),
    ("Non-slip 6 mm yoga mat for home practice.", 10),
    ("35-litre hiking backpack with a rain cover.", 11),
    ("Set of three ruled notebooks with recycled paper.", 12),
]

REVIEWS = [
    (1, 1, 1, 5, "Great sound", "Crisp highs and the battery lasts all week.", "2026-01-20 09:00:00+00"),
    (2, 1, 2, 4, "Comfortable", "Light enough for long flights, a little tight on the head.", "2026-01-21 10:00:00+00"),
    (3, 2, 4, 5, "Loud for its size", "Fills a small room easily.", "2026-01-22 11:00:00+00"),
    (4, 3, 3, 3, "Does the job", "Charges fine, but the cable is short.", "2026-01-23 12:00:00+00"),
    (5, 4, 2, 4, "Soft and warm", "Good weight, and the fabric holds up after washing.", "2026-01-24 09:30:00+00"),
    (6, 4, 5, 5, "Best basic tee", "Fits true to size and does not pill.", "2026-01-25 14:00:00+00"),
    (7, 5, 1, 4, "Good hoodie", "Warm without being bulky.", "2026-01-26 15:00:00+00"),
    (8, 6, 3, 3, "Runs small", "Comfortable, but order half a size up.", "2026-01-27 08:00:00+00"),
    (9, 7, 4, 5, "Makes great coffee", "Strong brew and the timer is handy.", "2026-01-28 07:30:00+00"),
    (10, 8, 2, 4, "Bright and steady", "Even light with no flicker.", "2026-01-29 19:00:00+00"),
    (11, 9, 5, 5, "Keeps water cold", "Still cold after a full day in the sun.", "2026-01-30 17:00:00+00"),
    (12, 10, 1, 4, "Grippy", "Stays put during floor work.", "2026-02-01 10:00:00+00"),
    (13, 11, 3, 5, "Roomy pack", "Plenty of space for a two-day hike.", "2026-02-02 11:30:00+00"),
    (14, 12, 4, 4, "Nice paper", "Smooth pages and a sturdy cover.", "2026-02-03 13:00:00+00"),
    (15, 2, 1, 3, "OK for the price", "Fine for the desk, not for outdoor use.", "2026-02-04 16:00:00+00"),
]


def _require_psycopg() -> None:
    if psycopg is None or sql is None:
        raise RuntimeError(
            "psycopg is required for database operations; run via the backend container or native .venv."
        )


def _require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Required environment variable is not set: {name}")
    return value


def validate_identifier(value: str, label: str = "identifier") -> str:
    if not SCHEMA_RE.fullmatch(value):
        raise ValueError(f"Invalid {label}: {value!r}")
    return value


def validate_schema(value: str) -> str:
    validate_identifier(value, "schema identifier")
    if value != DEFAULT_SCHEMA:
        raise ValueError(
            f"Unsupported DB_SCHEMA {value!r}: Alembic migrations currently target '{DEFAULT_SCHEMA}' only."
        )
    return value


def validate_role_identifier(value: str) -> str:
    if not ROLE_RE.fullmatch(value):
        raise ValueError(f"Invalid owner role: {value!r}")
    return value


def _is_non_retryable_error(exc: Exception) -> bool:
    sqlstate = getattr(exc, "sqlstate", None)
    if sqlstate in NON_RETRYABLE_SQLSTATES:
        return True
    message = str(exc).lower()
    return any(pattern in message for pattern in NON_RETRYABLE_PATTERNS)


def _connect(options: str) -> psycopg.Connection:
    _require_psycopg()
    host = _require_env("PGHOST")
    user = _require_env("PGUSER")
    password = _require_env("PGPASSWORD")
    database = os.environ.get("PGDATABASE") or "databricks_postgres"
    port = int(os.environ.get("PGPORT") or "5432")
    sslmode = os.environ.get("PGSSLMODE") or "require"

    # libpq falls back to PGOPTIONS in the environment when options="", so isolate it.
    saved_pgoptions = os.environ.pop("PGOPTIONS", None)
    try:
        for attempt in range(4):
            try:
                return psycopg.connect(
                    host=host,
                    port=port,
                    dbname=database,
                    user=user,
                    password=password,
                    sslmode=sslmode,
                    connect_timeout=20,
                    options=options,
                )
            except psycopg.OperationalError as exc:
                if attempt == 3 or _is_non_retryable_error(exc):
                    raise
                time.sleep(2**attempt)
    finally:
        if saved_pgoptions is not None:
            os.environ["PGOPTIONS"] = saved_pgoptions
    raise AssertionError("unreachable")


def _parse_owner_role(pg_options: str) -> str:
    cleaned = pg_options.strip()
    if not cleaned or cleaned == "-":
        return DEFAULT_OWNER_ROLE
    matches = ROLE_OPTION_RE.findall(cleaned)
    if not matches:
        return DEFAULT_OWNER_ROLE
    return validate_role_identifier(matches[-1])


def normalize_pg_options(pg_options: str) -> tuple[str, str]:
    """Return (owner_role, normalized_pg_options) ensuring -c role=<owner_role> is present."""
    cleaned = pg_options.strip()
    if not cleaned or cleaned == "-":
        return DEFAULT_OWNER_ROLE, f"-c role={DEFAULT_OWNER_ROLE}"
    matches = ROLE_OPTION_RE.findall(cleaned)
    if not matches:
        return DEFAULT_OWNER_ROLE, f"{cleaned} -c role={DEFAULT_OWNER_ROLE}"
    owner_role = validate_role_identifier(matches[-1])
    return owner_role, cleaned


def ensure_owner_role(schema: str, owner_role: str) -> None:
    _require_psycopg()
    validate_schema(schema)
    validate_role_identifier(owner_role)
    database = os.environ.get("PGDATABASE") or "databricks_postgres"
    with _connect(options="") as conn:
        current_user = conn.execute("SELECT current_user").fetchone()[0]
        existing = conn.execute(
            "SELECT rolcanlogin FROM pg_roles WHERE rolname=%s", (owner_role,)
        ).fetchone()
        if existing is None:
            conn.execute(
                sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(owner_role))
            )
        elif existing[0]:
            raise RuntimeError(
                f"{owner_role} already exists as a login role; choose a clean database."
            )
        conn.execute(
            sql.SQL("GRANT {} TO {}").format(
                sql.Identifier(owner_role), sql.Identifier(current_user)
            )
        )
        conn.execute(
            sql.SQL("GRANT CREATE ON DATABASE {} TO {}").format(
                sql.Identifier(database), sql.Identifier(owner_role)
            )
        )
        existing_schema = conn.execute(
            "SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname=%s",
            (schema,),
        ).fetchone()
        if existing_schema and existing_schema[0] != owner_role:
            raise RuntimeError(
                f"Schema {schema} belongs to {existing_schema[0]!r}. "
                "This setup does not transfer or drop existing schemas."
            )
    print(f"Ownership role ready: {owner_role}")


def run_alembic(schema: str, pg_options: str) -> None:
    validate_schema(schema)
    env = os.environ.copy()
    env.pop("DB_MODE", None)
    env["DB_SCHEMA"] = schema
    env["PGOPTIONS"] = pg_options
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=ROOT,
        env=env,
        check=True,
    )
    print("Alembic migrations applied.")


def seed_store(schema: str, pg_options: str) -> None:
    _require_psycopg()
    validate_schema(schema)
    schema_id = sql.Identifier(schema)
    with _connect(options=pg_options) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('datacart-storefront-seed'))")
        existing = conn.execute(
            sql.SQL("SELECT email FROM {}.customers WHERE id=1").format(schema_id)
        ).fetchone()
        if existing and existing[0] != "alice@example.com":
            raise RuntimeError(
                "Customer ID 1 already belongs to different data; use a dedicated database."
            )
        with conn.cursor() as cur:
            cur.executemany(
                sql.SQL(
                    "INSERT INTO {}.customers(id,name,email) VALUES(%s,%s,%s) ON CONFLICT(id) DO NOTHING"
                ).format(schema_id),
                CUSTOMERS,
            )
            for product in PRODUCTS:
                row = cur.execute(
                    sql.SQL("SELECT name FROM {}.products WHERE id=%s").format(schema_id),
                    (product[0],),
                ).fetchone()
                if row and row[0] != product[1]:
                    raise RuntimeError(
                        f"Product ID {product[0]} belongs to different data; use a dedicated database."
                    )
            cur.executemany(
                sql.SQL(
                    "INSERT INTO {}.products(id,name,price,category) VALUES(%s,%s,%s,%s) ON CONFLICT(id) DO NOTHING"
                ).format(schema_id),
                PRODUCTS,
            )
            cur.executemany(
                sql.SQL(
                    "INSERT INTO {}.inventory(id,product_id,quantity,warehouse,reorder_level) "
                    "VALUES(%s,%s,%s,'US-East',10) ON CONFLICT DO NOTHING"
                ).format(schema_id),
                [(p[0], p[0], 5 if p[0] == 3 else 50 + p[0] * 3) for p in PRODUCTS],
            )
            for oid, customer, pid, qty, status in ORDERS:
                price = Decimal(PRODUCTS[pid - 1][2])
                total = price * qty
                cur.execute(
                    sql.SQL(
                        "INSERT INTO {}.orders(id,customer_id,product_id,quantity,total,currency,status,order_date) "
                        "VALUES(%s,%s,%s,%s,%s,'USD',%s,'2026-01-15 10:00:00') ON CONFLICT(id) DO NOTHING"
                    ).format(schema_id),
                    (oid, customer, pid, qty, total, status),
                )
                cur.execute(
                    sql.SQL(
                        "INSERT INTO {}.order_items(id,order_id,product_id,quantity,unit_price,line_total) "
                        "VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(id) DO NOTHING"
                    ).format(schema_id),
                    (oid, oid, pid, qty, price, total),
                )
            cur.executemany(
                sql.SQL(
                    "UPDATE {}.products SET description=%s WHERE id=%s AND description IS NULL"
                ).format(schema_id),
                PRODUCT_DESCRIPTIONS,
            )
            cur.executemany(
                sql.SQL(
                    "INSERT INTO {}.reviews(id,product_id,customer_id,rating,title,comment,review_date) "
                    "VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(id) DO NOTHING"
                ).format(schema_id),
                REVIEWS,
            )
            tables = ("customers", "products", "inventory", "orders", "order_items", "reviews")
            for table in tables:
                sequence = cur.execute(
                    "SELECT pg_get_serial_sequence(%s,'id')", (f'"{schema}"."{table}"',)
                ).fetchone()[0]
                if not sequence:
                    raise RuntimeError(f"No serial sequence found for {schema}.{table}.id")
                max_id = cur.execute(
                    sql.SQL("SELECT COALESCE(MAX(id),1) FROM {}.{}").format(
                        schema_id, sql.Identifier(table)
                    )
                ).fetchone()[0]
                seq_name = sequence.split(".")[-1].strip('"')
                last = cur.execute(
                    sql.SQL("SELECT last_value FROM {}.{}").format(
                        schema_id, sql.Identifier(seq_name)
                    )
                ).fetchone()[0]
                cur.execute("SELECT setval(%s,%s,true)", (sequence, max(last, max_id)))

        revision = conn.execute(
            sql.SQL("SELECT version_num FROM {}.alembic_version").format(schema_id)
        ).fetchone()[0]
        counts = {
            table: conn.execute(
                sql.SQL("SELECT count(*) FROM {}.{}").format(schema_id, sql.Identifier(table))
            ).fetchone()[0]
            for table in ("customers", "products", "inventory", "orders", "order_items", "reviews")
        }
    print(f"Alembic revision: {revision}")
    print(json.dumps(counts, indent=2))


def grant_app_role(
    role_name: str,
    owner_role: str,
    max_attempts: int = 6,
    retry_delay: float = 2.0,
) -> None:
    _require_psycopg()
    validate_role_identifier(owner_role)
    role_name = role_name.strip()
    if not role_name:
        raise ValueError("Role name must not be empty.")
    for attempt in range(max_attempts):
        with _connect(options="") as conn:
            owner_exists = conn.execute(
                "SELECT 1 FROM pg_roles WHERE rolname=%s", (owner_role,)
            ).fetchone()
            if not owner_exists:
                raise RuntimeError(
                    f"Ownership role {owner_role!r} does not exist yet on this branch; "
                    "run 'make deploy-db' first."
                )
            exists = conn.execute(
                "SELECT 1 FROM pg_roles WHERE rolname=%s", (role_name,)
            ).fetchone()
            if exists:
                conn.execute(
                    sql.SQL("GRANT {} TO {}").format(
                        sql.Identifier(owner_role), sql.Identifier(role_name)
                    )
                )
                print(f"Granted {owner_role} to {role_name}")
                return
        if attempt < max_attempts - 1:
            time.sleep(retry_delay)
    raise RuntimeError(
        f"PostgreSQL role {role_name!r} does not exist yet on this branch. "
        "Create the Lakebase OAuth role first."
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--schema",
        default=os.environ.get("DB_SCHEMA") or DEFAULT_SCHEMA,
        help="Target schema (default: ecommerce)",
    )
    parser.add_argument(
        "--pg-options",
        default=os.environ.get("LAKEBASE_PG_OPTIONS") or f"-c role={DEFAULT_OWNER_ROLE}",
        help="PostgreSQL session options (default: -c role=datacart_storefront_owner)",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("setup", help="Ensure owner role, run Alembic migrations, and seed fixtures")
    grant_cmd = sub.add_parser("grant-app", help="Grant owner role to the deployed app service principal")
    grant_cmd.add_argument("--role", required=True, help="App service principal client ID / PG role")
    return parser


def main(argv: list[str] | None = None) -> None:
    os.environ.pop("PGOPTIONS", None)
    args = build_parser().parse_args(argv)
    schema = validate_schema(args.schema)
    owner_role, pg_options = normalize_pg_options(args.pg_options)

    if args.command == "setup":
        ensure_owner_role(schema, owner_role)
        run_alembic(schema, pg_options)
        seed_store(schema, pg_options)
    elif args.command == "grant-app":
        grant_app_role(args.role, owner_role)


if __name__ == "__main__":
    main()
