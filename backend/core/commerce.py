import hashlib
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import psycopg
from psycopg.rows import dict_row

from backend.core.eta import compute_eta_minutes
from backend.core.guardrails import (
    GuardrailError,
    assert_allergens_ok,
    assert_diet_ok,
    assert_restaurant_open,
    requires_high_value_ack,
    sanitize_description,
)

STATUS_STAGES = [
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
]


def _db_url(database_url: str | None = None) -> str:
    url = database_url or os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set.")
    return url


def _cart_hash(user_id: str, items: list[dict[str, Any]]) -> str:
    canonical = [
        {
            "dish_id": row["dish_id"],
            "restaurant_id": row["restaurant_id"],
            "quantity": int(row["quantity"]),
            "price": int(row["price"]),
        }
        for row in sorted(items, key=lambda r: r["dish_id"])
    ]
    payload = json.dumps({"user_id": user_id, "items": canonical}, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _advance_status(status: str, created_at: datetime, now: datetime) -> str:
    if status in {"CANCELLED", "DELIVERED"}:
        return status
    elapsed_seconds = max(0.0, (now - created_at).total_seconds())
    step = min(len(STATUS_STAGES) - 1, int(elapsed_seconds // 15))
    current_idx = STATUS_STAGES.index(status) if status in STATUS_STAGES else 0
    return STATUS_STAGES[max(current_idx, step)]


def _get_user(cur: psycopg.Cursor[Any], user_id: str) -> dict[str, Any]:
    cur.execute("SELECT * FROM users WHERE id = %s", (user_id,))
    user = cur.fetchone()
    if not user:
        raise KeyError(f"User {user_id} not found.")
    return user


def _fetch_cart_rows(cur: psycopg.Cursor[Any], user_id: str) -> list[dict[str, Any]]:
    cur.execute(
        """
        SELECT
          ci.id AS cart_item_id,
          ci.dish_id,
          ci.quantity,
          d.name AS dish_name,
          d.price,
          d.prep_minutes,
          d.veg_type,
          d.jain_friendly,
          d.allergens,
          d.restaurant_id,
          r.name AS restaurant_name,
          r.is_open,
          r.lat AS r_lat,
          r.lng AS r_lng
        FROM cart_items ci
        JOIN dishes d ON d.id = ci.dish_id
        JOIN restaurants r ON r.id = d.restaurant_id
        WHERE ci.user_id = %s
        ORDER BY d.id
        """,
        (user_id,),
    )
    return list(cur.fetchall())


def search_restaurants(
    city: str | None = None,
    cuisine: str | None = None,
    open_only: bool = True,
    max_price_band: int | None = None,
    database_url: str | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if city:
        clauses.append("LOWER(city) = LOWER(%s)")
        params.append(city.strip())
    if cuisine:
        clauses.append("LOWER(cuisine) LIKE LOWER(%s)")
        params.append(f"%{cuisine.strip()}%")
    if open_only:
        clauses.append("is_open = TRUE")
    if max_price_band is not None:
        clauses.append("price_band <= %s")
        params.append(int(max_price_band))

    sql = "SELECT * FROM restaurants"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY rating DESC, id ASC LIMIT 50"

    with psycopg.connect(_db_url(database_url), row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()

    return [
        {
            **r,
            "description": sanitize_description(r["description"]),
        }
        for r in rows
    ]


def get_menu(
    restaurant_id: str,
    user_id: str | None = None,
    veg_only: bool = False,
    max_spice: int | None = None,
    database_url: str | None = None,
) -> dict[str, Any]:
    with psycopg.connect(_db_url(database_url), row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM restaurants WHERE id = %s", (restaurant_id,))
            restaurant = cur.fetchone()
            if not restaurant:
                raise KeyError(f"Restaurant {restaurant_id} not found.")

            user_diet: str | None = None
            user_allergens: list[str] = []
            if user_id:
                user = _get_user(cur, user_id)
                user_diet = user["diet"]
                user_allergens = list(user["allergens"] or [])

            cur.execute(
                "SELECT * FROM dishes WHERE restaurant_id = %s ORDER BY id ASC",
                (restaurant_id,),
            )
            dishes = list(cur.fetchall())

    filtered: list[dict[str, Any]] = []
    for d in dishes:
        allergens = list(d["allergens"] or [])
        if veg_only and d["veg_type"] != "veg":
            continue
        if max_spice is not None and int(d["spice_level"]) > int(max_spice):
            continue
        blocked = False
        if user_diet:
            try:
                assert_diet_ok(user_diet, d["veg_type"], bool(d["jain_friendly"]))
                assert_allergens_ok(user_allergens, allergens)
            except GuardrailError:
                blocked = True
        filtered.append({**d, "allergens": allergens, "safe_for_user": not blocked})

    return {
        "restaurant": {
            **restaurant,
            "description": sanitize_description(restaurant["description"]),
        },
        "dishes": filtered,
    }


def add_to_cart(
    user_id: str,
    dish_id: str,
    quantity: int = 1,
    database_url: str | None = None,
) -> dict[str, Any]:
    if int(quantity) <= 0:
        raise ValueError("Quantity must be positive.")

    with psycopg.connect(_db_url(database_url), row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            user = _get_user(cur, user_id)
            cur.execute(
                """
                SELECT d.*, r.is_open, r.id AS r_id
                FROM dishes d
                JOIN restaurants r ON r.id = d.restaurant_id
                WHERE d.id = %s
                """,
                (dish_id,),
            )
            dish = cur.fetchone()
            if not dish:
                raise KeyError(f"Dish {dish_id} not found.")

            assert_restaurant_open(bool(dish["is_open"]), dish["r_id"])
            assert_diet_ok(user["diet"], dish["veg_type"], bool(dish["jain_friendly"]))
            assert_allergens_ok(list(user["allergens"] or []), list(dish["allergens"] or []))

            existing_items = _fetch_cart_rows(cur, user_id)
            other_restaurants = {r["restaurant_id"] for r in existing_items if r["restaurant_id"] != dish["restaurant_id"]}
            if other_restaurants:
                raise GuardrailError(
                    "MULTI_RESTAURANT_CART",
                    "Cart already contains items from another restaurant. Clear cart first.",
                )

            cur.execute(
                """
                INSERT INTO cart_items (id, user_id, dish_id, quantity)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (user_id, dish_id) DO UPDATE
                  SET quantity = cart_items.quantity + EXCLUDED.quantity
                """,
                (f"ci_{uuid.uuid4().hex[:12]}", user_id, dish_id, int(quantity)),
            )
        conn.commit()

    return view_cart(user_id=user_id, database_url=database_url)


def view_cart(user_id: str, database_url: str | None = None) -> dict[str, Any]:
    with psycopg.connect(_db_url(database_url), row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            _get_user(cur, user_id)
            rows = _fetch_cart_rows(cur, user_id)

    subtotal = sum(int(r["price"]) * int(r["quantity"]) for r in rows)
    restaurant_id = rows[0]["restaurant_id"] if rows else None
    return {
        "user_id": user_id,
        "restaurant_id": restaurant_id,
        "items": [
            {
                "dish_id": r["dish_id"],
                "dish_name": r["dish_name"],
                "quantity": int(r["quantity"]),
                "price": int(r["price"]),
                "line_total": int(r["price"]) * int(r["quantity"]),
                "prep_minutes": int(r["prep_minutes"]),
                "allergens": list(r["allergens"] or []),
            }
            for r in rows
        ],
        "subtotal": subtotal,
        "cart_hash": _cart_hash(user_id, rows) if rows else "",
    }


def preview_order(
    user_id: str,
    delivery_address: str | None = None,
    database_url: str | None = None,
) -> dict[str, Any]:
    with psycopg.connect(_db_url(database_url), row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            user = _get_user(cur, user_id)
            rows = _fetch_cart_rows(cur, user_id)
            if not rows:
                raise ValueError("Cart is empty.")

            restaurant_id = rows[0]["restaurant_id"]
            assert_restaurant_open(bool(rows[0]["is_open"]), restaurant_id)

            for r in rows:
                assert_diet_ok(user["diet"], r["veg_type"], bool(r["jain_friendly"]))
                assert_allergens_ok(list(user["allergens"] or []), list(r["allergens"] or []))

            subtotal = sum(int(r["price"]) * int(r["quantity"]) for r in rows)
            high_value_ack = requires_high_value_ack(subtotal)
            max_prep = max(int(r["prep_minutes"]) for r in rows)
            eta = compute_eta_minutes(
                max_prep,
                float(rows[0]["r_lat"]),
                float(rows[0]["r_lng"]),
                user["lat"],
                user["lng"],
            )
            c_hash = _cart_hash(user_id, rows)
            conf_id = f"conf_{uuid.uuid4().hex[:14]}"
            expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)

            cur.execute(
                """
                INSERT INTO order_confirmations (
                  id, user_id, cart_hash, subtotal, requires_high_value_ack, expires_at
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (conf_id, user_id, c_hash, subtotal, high_value_ack, expires_at),
            )
        conn.commit()

    address = (delivery_address or user["address"] or f"{user['city']} default address").strip()
    return {
        "confirmation_id": conf_id,
        "restaurant_id": restaurant_id,
        "subtotal": subtotal,
        "estimated_eta_minutes": eta,
        "delivery_address": address,
        "requires_high_value_ack": high_value_ack,
        "expires_at": expires_at.isoformat(),
    }


def place_order(
    user_id: str,
    confirmation_id: str,
    confirm_high_value: bool = False,
    delivery_address: str | None = None,
    database_url: str | None = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    with psycopg.connect(_db_url(database_url), row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            user = _get_user(cur, user_id)
            cur.execute(
                "SELECT * FROM order_confirmations WHERE id = %s AND user_id = %s FOR UPDATE",
                (confirmation_id, user_id),
            )
            conf = cur.fetchone()
            if not conf:
                raise GuardrailError("INVALID_CONFIRMATION", "Confirmation ID not found.")
            if conf["used_at"] is not None:
                raise GuardrailError("CONFIRMATION_REUSED", "Confirmation ID already used.")
            if conf["expires_at"] <= now:
                raise GuardrailError("CONFIRMATION_EXPIRED", "Confirmation ID expired.")

            rows = _fetch_cart_rows(cur, user_id)
            if not rows:
                raise ValueError("Cart is empty.")

            current_hash = _cart_hash(user_id, rows)
            if current_hash != conf["cart_hash"]:
                raise GuardrailError("CART_CHANGED", "Cart changed since preview; re-preview required.")

            subtotal = sum(int(r["price"]) * int(r["quantity"]) for r in rows)
            if requires_high_value_ack(subtotal) and not confirm_high_value:
                raise GuardrailError(
                    "HIGH_VALUE_ACK_REQUIRED",
                    "Order exceeds ₹2,000; explicit confirm_high_value=true required.",
                )

            restaurant_id = rows[0]["restaurant_id"]
            assert_restaurant_open(bool(rows[0]["is_open"]), restaurant_id)
            for r in rows:
                assert_diet_ok(user["diet"], r["veg_type"], bool(r["jain_friendly"]))
                assert_allergens_ok(list(user["allergens"] or []), list(r["allergens"] or []))

            max_prep = max(int(r["prep_minutes"]) for r in rows)
            eta = compute_eta_minutes(
                max_prep,
                float(rows[0]["r_lat"]),
                float(rows[0]["r_lng"]),
                user["lat"],
                user["lng"],
            )
            address = (delivery_address or user["address"] or f"{user['city']} default address").strip()
            order_id = f"ord_{uuid.uuid4().hex[:12]}"
            items_snapshot = [
                {
                    "dish_id": r["dish_id"],
                    "dish_name": r["dish_name"],
                    "quantity": int(r["quantity"]),
                    "price": int(r["price"]),
                }
                for r in rows
            ]

            cur.execute(
                """
                INSERT INTO orders (
                  id, user_id, restaurant_id, status, total, eta_minutes, delivery_address, items_json
                )
                VALUES (%s, %s, %s, 'PLACED', %s, %s, %s, %s::jsonb)
                """,
                (order_id, user_id, restaurant_id, subtotal, eta, address, json.dumps(items_snapshot)),
            )
            cur.execute(
                "UPDATE order_confirmations SET used_at = %s WHERE id = %s",
                (now, confirmation_id),
            )
            cur.execute("DELETE FROM cart_items WHERE user_id = %s", (user_id,))
        conn.commit()

    return {
        "order_id": order_id,
        "status": "PLACED",
        "restaurant_id": restaurant_id,
        "total": subtotal,
        "eta_minutes": eta,
        "delivery_address": address,
        "items": items_snapshot,
    }


def track_order(order_id: str, user_id: str, database_url: str | None = None) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    with psycopg.connect(_db_url(database_url), row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM orders WHERE id = %s AND user_id = %s",
                (order_id, user_id),
            )
            order = cur.fetchone()
            if not order:
                raise KeyError(f"Order {order_id} not found.")

            next_status = _advance_status(order["status"], order["created_at"], now)
            if next_status != order["status"]:
                cur.execute(
                    "UPDATE orders SET status = %s, updated_at = %s WHERE id = %s",
                    (next_status, now, order_id),
                )
                order["status"] = next_status
                order["updated_at"] = now
        conn.commit()

    return {
        "order_id": order["id"],
        "restaurant_id": order["restaurant_id"],
        "status": order["status"],
        "total": int(order["total"]),
        "eta_minutes": int(order["eta_minutes"]),
        "delivery_address": order["delivery_address"],
        "items": list(order["items_json"] or []),
    }


def cancel_order(order_id: str, user_id: str, database_url: str | None = None) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    with psycopg.connect(_db_url(database_url), row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM orders WHERE id = %s AND user_id = %s FOR UPDATE",
                (order_id, user_id),
            )
            order = cur.fetchone()
            if not order:
                raise KeyError(f"Order {order_id} not found.")

            current_status = _advance_status(order["status"], order["created_at"], now)
            if current_status in {"OUT_FOR_DELIVERY", "DELIVERED"}:
                raise GuardrailError(
                    "CANNOT_CANCEL",
                    f"Order cannot be cancelled once {current_status}.",
                )
            if current_status == "CANCELLED":
                return {"order_id": order_id, "status": "CANCELLED"}

            cur.execute(
                "UPDATE orders SET status = 'CANCELLED', updated_at = %s WHERE id = %s",
                (now, order_id),
            )
        conn.commit()

    return {"order_id": order_id, "status": "CANCELLED"}


def clear_cart(user_id: str, database_url: str | None = None) -> dict[str, Any]:
    with psycopg.connect(_db_url(database_url), row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            _get_user(cur, user_id)
            cur.execute("DELETE FROM cart_items WHERE user_id = %s", (user_id,))
        conn.commit()
    return view_cart(user_id=user_id, database_url=database_url)


def list_orders(user_id: str, limit: int = 5, database_url: str | None = None) -> list[dict[str, Any]]:
    now = datetime.now(timezone.utc)
    with psycopg.connect(_db_url(database_url), row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            _get_user(cur, user_id)
            cur.execute(
                "SELECT * FROM orders WHERE user_id = %s ORDER BY created_at DESC LIMIT %s",
                (user_id, int(limit)),
            )
            rows = list(cur.fetchall())
            for order in rows:
                next_status = _advance_status(order["status"], order["created_at"], now)
                if next_status != order["status"]:
                    cur.execute(
                        "UPDATE orders SET status = %s, updated_at = %s WHERE id = %s",
                        (next_status, now, order["id"]),
                    )
                    order["status"] = next_status
        conn.commit()
    return [
        {
            "order_id": o["id"],
            "restaurant_id": o["restaurant_id"],
            "status": o["status"],
            "total": int(o["total"]),
            "eta_minutes": int(o["eta_minutes"]),
            "delivery_address": o["delivery_address"],
            "items": list(o["items_json"] or []),
        }
        for o in rows
    ]
