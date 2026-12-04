from fastapi import APIRouter, Query, HTTPException
from psycopg import errors as pg_errors
from pydantic import BaseModel, ConfigDict, Field

from server.db import pool, DB_SCHEMA
from server.routes.cart import DEMO_CUSTOMER_ID
from server.schema_detector import (
    table_exists,
    column_exists,
    get_promotions_table,
    invalidate_cache,
    reviews_available,
)

router = APIRouter(prefix="/shop")


class ReviewIn(BaseModel):
    """A shopper review. Surrounding whitespace is stripped before the length checks."""

    model_config = ConfigDict(str_strip_whitespace=True)

    rating: int = Field(ge=1, le=5)
    title: str | None = Field(default=None, max_length=120)
    comment: str = Field(min_length=1, max_length=2000)


def _get_active_promos(cur) -> dict[int, dict]:
    """Fetch active promotions keyed by product_id. Returns empty dict if table missing."""
    promo_table = get_promotions_table(cur.connection)
    if not promo_table:
        return {}
    try:
        # Savepoint so a failed promo read cannot abort the caller's transaction.
        with cur.connection.transaction():
            cur.execute(
                f"""
                SELECT product_id, badge_text, discount_pct, sale_price, promo_type
                FROM {DB_SCHEMA}.{promo_table}
                WHERE is_active = true
                """
            )
            rows = cur.fetchall()
    except Exception:
        return {}
    return {
        r[0]: {"badge_text": r[1], "discount_pct": float(r[2]), "sale_price": float(r[3]) if r[3] else None, "promo_type": r[4]}
        for r in rows
    }


def _apply_promos(products: list[dict], promos: dict[int, dict]):
    """Merge promo data into product dicts."""
    for p in products:
        promo = promos.get(p["id"])
        if promo:
            p["badge_text"] = promo["badge_text"]
            p["discount_pct"] = promo["discount_pct"]
            p["sale_price"] = promo["sale_price"]


@router.get("/products")
def list_products(
    category: str = Query("", description="Filter by category"),
    search: str = Query("", description="Search by product name"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """Browse the product catalog with optional category/search filters."""
    reviews_active = reviews_available()
    loyalty_active = column_exists("customers", "loyalty_points")

    with pool.connection() as conn:
        with conn.cursor() as cur:
            conditions = []
            params: list = []

            if category:
                conditions.append("p.category = %s")
                params.append(category)
            if search:
                conditions.append("p.name ILIKE %s")
                params.append(f"%{search}%")

            where = ("WHERE " + " AND ".join(conditions)) if conditions else ""

            review_select = ""
            review_join = ""
            if reviews_active:
                review_select = ", COALESCE(ROUND(AVG(r.rating)::numeric, 1), 0) AS avg_rating, COUNT(r.id) AS review_count"
                review_join = f"LEFT JOIN {DB_SCHEMA}.reviews r ON r.product_id = p.id"

            loyalty_select = ""
            if loyalty_active:
                loyalty_select = ", FLOOR(p.price)::INT AS loyalty_points_earned"

            description_select = ", p.description" if column_exists("products", "description", conn) else ""

            cur.execute(
                f"""
                SELECT p.id, p.name, p.price, p.category,
                       COALESCE(i.quantity, 0) AS stock,
                       i.reorder_level
                       {description_select}
                       {review_select}
                       {loyalty_select}
                FROM {DB_SCHEMA}.products p
                LEFT JOIN {DB_SCHEMA}.inventory i ON i.product_id = p.id
                {review_join}
                {where}
                GROUP BY p.id, p.name, p.price, p.category, i.quantity, i.reorder_level
                ORDER BY p.id
                LIMIT %s OFFSET %s
                """,
                params + [limit, offset],
            )
            rows = cur.fetchall()
            cols = [d.name for d in cur.description]

            cur.execute(
                f"SELECT DISTINCT category FROM {DB_SCHEMA}.products ORDER BY category"
            )
            categories = [r[0] for r in cur.fetchall()]

            # The total follows the same filters as the list, so the header count matches the grid.
            cur.execute(f"SELECT count(*) FROM {DB_SCHEMA}.products p {where}", params)
            total = cur.fetchone()[0]

            promos = _get_active_promos(cur)

    products = [dict(zip(cols, r)) for r in rows]
    if not reviews_active:
        for p in products:
            p["avg_rating"] = 0
            p["review_count"] = 0

    _apply_promos(products, promos)

    return {
        "products": products,
        "categories": categories,
        "total": total,
    }


@router.get("/products/{product_id}")
def get_product(product_id: int):
    """Get full product detail with reviews and stock info."""
    reviews_active = reviews_available()
    loyalty_active = column_exists("customers", "loyalty_points")

    with pool.connection() as conn:
        with conn.cursor() as cur:
            loyalty_select = ", FLOOR(p.price)::INT AS loyalty_points_earned" if loyalty_active else ""
            description_select = ", p.description" if column_exists("products", "description", conn) else ""

            cur.execute(
                f"""
                SELECT p.id, p.name, p.price, p.category,
                       COALESCE(i.quantity, 0) AS stock,
                       i.warehouse, i.reorder_level
                       {description_select}
                       {loyalty_select}
                FROM {DB_SCHEMA}.products p
                LEFT JOIN {DB_SCHEMA}.inventory i ON i.product_id = p.id
                WHERE p.id = %s
                """,
                (product_id,),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Product not found")

            cols = [d.name for d in cur.description]
            product = dict(zip(cols, row))

            reviews = []
            avg_rating = 0.0
            review_count = 0

            if reviews_active:
                cur.execute(
                    f"""
                    SELECT r.id, r.rating, r.title, r.comment, r.review_date, c.name AS reviewer
                    FROM {DB_SCHEMA}.reviews r
                    JOIN {DB_SCHEMA}.customers c ON c.id = r.customer_id
                    WHERE r.product_id = %s
                    ORDER BY r.review_date DESC, r.id DESC LIMIT 20
                    """,
                    (product_id,),
                )
                reviews = [
                    {
                        "id": r[0],
                        "rating": r[1],
                        "title": r[2],
                        "comment": r[3],
                        "review_date": str(r[4]) if r[4] else None,
                        "reviewer": r[5],
                    }
                    for r in cur.fetchall()
                ]

                cur.execute(
                    f"""
                    SELECT COALESCE(ROUND(AVG(rating)::numeric, 1), 0), COUNT(*)
                    FROM {DB_SCHEMA}.reviews WHERE product_id = %s
                    """,
                    (product_id,),
                )
                agg = cur.fetchone()
                avg_rating = float(agg[0])
                review_count = agg[1]

            product["avg_rating"] = avg_rating
            product["review_count"] = review_count

            # Apply promotion if active
            promos = _get_active_promos(cur)
            promo = promos.get(product_id)
            if promo:
                product["badge_text"] = promo["badge_text"]
                product["discount_pct"] = promo["discount_pct"]
                product["sale_price"] = promo["sale_price"]

    return {"product": product, "reviews": reviews}


@router.post("/products/{product_id}/reviews", status_code=201)
def create_review(product_id: int, review: ReviewIn):
    """Post a review as the demo customer. Responds 201 with the new review id."""
    if not reviews_available():
        raise HTTPException(
            status_code=503,
            detail="Reviews are not available for this database yet.",
        )

    try:
        with pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(f"SELECT id FROM {DB_SCHEMA}.products WHERE id = %s", (product_id,))
                if cur.fetchone() is None:
                    raise HTTPException(status_code=404, detail="Product not found")

                cur.execute(
                    f"""
                    INSERT INTO {DB_SCHEMA}.reviews (product_id, customer_id, rating, title, comment)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (product_id, DEMO_CUSTOMER_ID, review.rating, review.title or None, review.comment),
                )
                review_id = cur.fetchone()[0]
            conn.commit()
    except HTTPException:
        raise
    except pg_errors.ForeignKeyViolation:
        # The only foreign key left after the product check is the demo customer row.
        raise HTTPException(
            status_code=409,
            detail=f"Demo customer {DEMO_CUSTOMER_ID} does not exist; seed the database.",
        )
    except Exception as e:
        if "does not exist" in str(e):
            invalidate_cache()
            raise HTTPException(status_code=503, detail="Reviews are not available for this database yet.")
        raise

    return {"id": review_id}


@router.get("/featured")
def featured_products():
    """Get top-rated and best-selling products for the homepage.

    Each optional section runs inside its own savepoint, so a failure in one section
    rolls back only that section. The core counts at the end always run.
    """
    reviews_active = reviews_available()
    order_items_active = table_exists("order_items") and table_exists("orders")
    loyalty_active = column_exists("customers", "loyalty_points")
    promo_table = get_promotions_table()

    loyalty_select = ", FLOOR(p.price)::INT AS loyalty_points_earned" if loyalty_active else ""

    with pool.connection() as conn:
        with conn.cursor() as cur:
            # Top rated products (needs reviews table)
            top_rated: list[dict] = []
            if reviews_active:
                try:
                    with conn.transaction():
                        cur.execute(
                            f"""
                            SELECT p.id, p.name, p.price, p.category,
                                   COALESCE(i.quantity, 0) AS stock,
                                   i.reorder_level,
                                   ROUND(AVG(r.rating)::numeric, 1) AS avg_rating,
                                   COUNT(r.id) AS review_count
                                   {loyalty_select}
                            FROM {DB_SCHEMA}.products p
                            LEFT JOIN {DB_SCHEMA}.inventory i ON i.product_id = p.id
                            JOIN {DB_SCHEMA}.reviews r ON r.product_id = p.id
                            GROUP BY p.id, p.name, p.price, p.category, i.quantity, i.reorder_level
                            HAVING COUNT(r.id) >= 2
                            ORDER BY avg_rating DESC, review_count DESC
                            LIMIT 8
                            """
                        )
                        rows = cur.fetchall()
                        cols = [d.name for d in cur.description]
                    top_rated = [dict(zip(cols, r)) for r in rows]
                except Exception:
                    top_rated = []

            # Best sellers by units sold. Sales are pre-aggregated (cancelled orders excluded)
            # and ratings are a separate CTE, so the joins cannot multiply units sold.
            best_sellers: list[dict] = []
            best_sellers_unavailable = False
            if order_items_active:
                ratings_cte = ""
                ratings_join = ""
                rating_cols = ", 0 AS avg_rating, 0 AS review_count"
                if reviews_active:
                    ratings_cte = f""",
                        ratings AS (
                            SELECT product_id,
                                   ROUND(AVG(rating)::numeric, 1) AS avg_rating,
                                   COUNT(*)::int AS review_count
                            FROM {DB_SCHEMA}.reviews
                            GROUP BY product_id
                        )"""
                    ratings_join = "LEFT JOIN ratings rt ON rt.product_id = p.id"
                    rating_cols = ", COALESCE(rt.avg_rating, 0) AS avg_rating, COALESCE(rt.review_count, 0) AS review_count"
                try:
                    with conn.transaction():
                        cur.execute(
                            f"""
                            WITH sales AS (
                                SELECT oi.product_id, SUM(oi.quantity)::int AS units_sold
                                FROM {DB_SCHEMA}.order_items oi
                                JOIN {DB_SCHEMA}.orders o ON o.id = oi.order_id
                                WHERE o.status <> 'cancelled'
                                GROUP BY oi.product_id
                            ),
                            stock AS (
                                SELECT product_id, SUM(quantity)::int AS quantity, SUM(reorder_level)::int AS reorder_level
                                FROM {DB_SCHEMA}.inventory
                                GROUP BY product_id
                            ){ratings_cte}
                            SELECT p.id, p.name, p.price, p.category,
                                   COALESCE(st.quantity, 0) AS stock,
                                   st.reorder_level,
                                   s.units_sold
                                   {rating_cols}
                                   {loyalty_select}
                            FROM sales s
                            JOIN {DB_SCHEMA}.products p ON p.id = s.product_id
                            LEFT JOIN stock st ON st.product_id = p.id
                            {ratings_join}
                            ORDER BY s.units_sold DESC, p.id
                            LIMIT 8
                            """
                        )
                        rows = cur.fetchall()
                        cols = [d.name for d in cur.description]
                    best_sellers = [dict(zip(cols, r)) for r in rows]
                except Exception:
                    best_sellers_unavailable = True
            else:
                best_sellers_unavailable = True

            # Spring Sale deals (needs promotions synced table)
            promo_deals: list[dict] = []
            if promo_table:
                try:
                    with conn.transaction():
                        cur.execute(
                            f"""
                            SELECT p.id, p.name, p.price, p.category,
                                   COALESCE(i.quantity, 0) AS stock,
                                   i.reorder_level,
                                   pr.badge_text, pr.discount_pct, pr.sale_price
                                   {loyalty_select}
                            FROM {DB_SCHEMA}.{promo_table} pr
                            JOIN {DB_SCHEMA}.products p ON p.id = pr.product_id
                            LEFT JOIN {DB_SCHEMA}.inventory i ON i.product_id = p.id
                            WHERE pr.is_active = true
                            ORDER BY pr.discount_pct DESC
                            LIMIT 8
                            """
                        )
                        rows = cur.fetchall()
                        cols = [d.name for d in cur.description]
                    promo_deals = [dict(zip(cols, r)) for r in rows]
                    for pd in promo_deals:
                        pd["avg_rating"] = 0
                        pd["review_count"] = 0
                except Exception:
                    promo_deals = []

            # Fetch promos to overlay on top_rated and best_sellers
            promos = _get_active_promos(cur)

            # Store-wide stats for the banner (core tables, always run)
            cur.execute(f"SELECT count(*) FROM {DB_SCHEMA}.products")
            total_products = cur.fetchone()[0]
            cur.execute(f"SELECT count(DISTINCT category) FROM {DB_SCHEMA}.products")
            total_categories = cur.fetchone()[0]

    # Ensure top_rated have review_count if not from query
    for p in top_rated:
        if "review_count" not in p:
            p["review_count"] = 0

    # Apply promo overlays to top_rated and best_sellers
    _apply_promos(top_rated, promos)
    _apply_promos(best_sellers, promos)

    return {
        "top_rated": top_rated,
        "best_sellers": best_sellers,
        "best_sellers_unavailable": best_sellers_unavailable,
        "reviews_unavailable": not reviews_active,
        "promo_deals": promo_deals,
        "total_products": total_products,
        "total_categories": total_categories,
    }
