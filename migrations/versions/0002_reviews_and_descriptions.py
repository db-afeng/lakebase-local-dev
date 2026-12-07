"""Add product descriptions and shopper reviews.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-04

Downgrade drops the reviews table (and its rows) and removes products.description.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "ecommerce"


def upgrade() -> None:
    # Every statement is IF NOT EXISTS so a partial run or a pre-existing table can be
    # brought up to the shape the storefront reads. Columns are added one by one, and
    # the index is created last, after the columns it references exist.
    op.execute(f'ALTER TABLE "{SCHEMA}".products ADD COLUMN IF NOT EXISTS description TEXT')
    op.execute(
        f"""
        CREATE TABLE IF NOT EXISTS "{SCHEMA}".reviews (
            id SERIAL PRIMARY KEY,
            product_id INTEGER NOT NULL REFERENCES "{SCHEMA}".products(id),
            customer_id INTEGER NOT NULL REFERENCES "{SCHEMA}".customers(id),
            rating SMALLINT NOT NULL CHECK (rating BETWEEN 1 AND 5),
            title VARCHAR(120),
            comment TEXT NOT NULL,
            review_date TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    for column_sql in (
        "product_id INTEGER NOT NULL",
        "customer_id INTEGER NOT NULL",
        "rating SMALLINT NOT NULL",
        "title VARCHAR(120)",
        "comment TEXT NOT NULL DEFAULT ''",
        "review_date TIMESTAMPTZ NOT NULL DEFAULT now()",
    ):
        op.execute(f'ALTER TABLE "{SCHEMA}".reviews ADD COLUMN IF NOT EXISTS {column_sql}')
    op.execute(
        f"""
        CREATE INDEX IF NOT EXISTS ix_reviews_product_review_date
        ON "{SCHEMA}".reviews (product_id, review_date DESC)
        """
    )


def downgrade() -> None:
    # Drops the reviews table, including any review rows, then the description column.
    op.execute(f'DROP TABLE IF EXISTS "{SCHEMA}".reviews')
    op.execute(f'ALTER TABLE "{SCHEMA}".products DROP COLUMN IF EXISTS description')
