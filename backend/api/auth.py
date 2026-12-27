import hashlib
import json
import os
import secrets
from typing import Any

import psycopg
from fastapi import Header, HTTPException
from psycopg.rows import dict_row


def _db_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set.")
    return url


def hash_password(password: str) -> str:
    salt = os.environ.get("AUTH_SALT", "twiggy-genie-salt")
    return hashlib.sha256(f"{salt}:{password}".encode("utf-8")).hexdigest()


def get_or_create_eval_user(
    user_id: str = "eval_user",
    diet: str = "veg",
    allergens: list[str] | None = None,
    budget: int = 1500,
    city: str = "Bengaluru",
    address: str = "Indiranagar, Bengaluru",
    lat: float = 12.9784,
    lng: float = 77.6408,
) -> dict[str, Any]:
    allergen_list = list(allergens or [])
    token = f"tg_eval_{secrets.token_urlsafe(18)}"

    with psycopg.connect(_db_url(), row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            existing = cur.fetchone()
            if existing:
                cur.execute(
                    "UPDATE users SET diet = %s, allergens = %s::jsonb WHERE id = %s RETURNING *",
                    (diet, json.dumps(allergen_list), user_id),
                )
                updated = cur.fetchone()
                conn.commit()
                return dict(updated)

            cur.execute(
                """
                INSERT INTO users (
                  id, email, password_hash, address, city, lat, lng,
                  diet, allergens, budget, api_token
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
                RETURNING *
                """,
                (
                    user_id,
                    f"{user_id}@eval.local",
                    hash_password(secrets.token_hex(8)),
                    address,
                    city,
                    lat,
                    lng,
                    diet,
                    json.dumps(allergen_list),
                    int(budget),
                    token,
                ),
            )
            user = cur.fetchone()
        conn.commit()
    return dict(user)


def rotate_user_token(user_id: str) -> str:
    new_token = f"tg_eval_{secrets.token_urlsafe(18)}"
    with psycopg.connect(_db_url(), row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE users SET api_token = %s WHERE id = %s RETURNING api_token",
                (new_token, user_id),
            )
            row = cur.fetchone()
        conn.commit()
    if not row:
        raise KeyError(f"User {user_id} not found.")
    return str(row["api_token"])


def require_user(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token.")
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise HTTPException(status_code=401, detail="Empty Bearer token.")

    with psycopg.connect(_db_url(), row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM users WHERE api_token = %s", (token,))
            user = cur.fetchone()
    if not user:
        raise HTTPException(status_code=401, detail="Invalid Bearer token.")
    return dict(user)
