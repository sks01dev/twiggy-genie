import json
import os
import time
from pathlib import Path
import psycopg
from dotenv import load_dotenv

load_dotenv()


def seed_database(database_url: str, data_dir: Path) -> tuple[int, int]:
    t0 = time.time()
    restaurants = json.loads((data_dir / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((data_dir / "dishes.json").read_text(encoding="utf-8"))
    schema_sql = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")

    print(f"Loaded {len(restaurants)} restaurants, {len(dishes)} dishes. Connecting...", flush=True)
    with psycopg.connect(database_url, connect_timeout=15) as conn:
        with conn.cursor() as cur:
            cur.execute(schema_sql)
            print("Schema ready. Upserting restaurants...", flush=True)

            r_sql = """
                INSERT INTO restaurants (
                  id, name, city, cuisine, description, lat, lng,
                  rating, open_hours, is_open, price_band
                )
                VALUES (
                  %(id)s, %(name)s, %(city)s, %(cuisine)s, %(description)s, %(lat)s, %(lng)s,
                  %(rating)s, %(open_hours)s, %(is_open)s, %(price_band)s
                )
                ON CONFLICT (id) DO UPDATE SET
                  name = EXCLUDED.name,
                  city = EXCLUDED.city,
                  cuisine = EXCLUDED.cuisine,
                  description = EXCLUDED.description,
                  lat = EXCLUDED.lat,
                  lng = EXCLUDED.lng,
                  rating = EXCLUDED.rating,
                  open_hours = EXCLUDED.open_hours,
                  is_open = EXCLUDED.is_open,
                  price_band = EXCLUDED.price_band
            """
            cur.executemany(r_sql, restaurants)
            print(f"Restaurants done ({time.time() - t0:.1f}s). Upserting dishes...", flush=True)

            d_sql = """
                INSERT INTO dishes (
                  id, restaurant_id, name, veg_type, jain_friendly,
                  spice_level, allergens, price, prep_minutes, rating
                )
                VALUES (
                  %(id)s, %(restaurant_id)s, %(name)s, %(veg_type)s, %(jain_friendly)s,
                  %(spice_level)s, %(allergens)s::jsonb, %(price)s, %(prep_minutes)s, %(rating)s
                )
                ON CONFLICT (id) DO UPDATE SET
                  restaurant_id = EXCLUDED.restaurant_id,
                  name = EXCLUDED.name,
                  veg_type = EXCLUDED.veg_type,
                  jain_friendly = EXCLUDED.jain_friendly,
                  spice_level = EXCLUDED.spice_level,
                  allergens = EXCLUDED.allergens,
                  price = EXCLUDED.price,
                  prep_minutes = EXCLUDED.prep_minutes,
                  rating = EXCLUDED.rating
            """
            dish_rows = [{**d, "allergens": json.dumps(d.get("allergens", []))} for d in dishes]
            batch_size = 500
            for i in range(0, len(dish_rows), batch_size):
                cur.executemany(d_sql, dish_rows[i : i + batch_size])
                print(f"  dishes {min(i + batch_size, len(dish_rows))}/{len(dish_rows)} ({time.time() - t0:.1f}s)", flush=True)

        conn.commit()
    print(f"Committed in {time.time() - t0:.1f}s.", flush=True)
    return len(restaurants), len(dishes)


if __name__ == "__main__":
    db_url = os.environ["DATABASE_URL"]
    data_dir = Path(os.environ.get("DATA_DIR", "./data"))
    r_count, d_count = seed_database(db_url, data_dir)
    print(f"Seeded {r_count} restaurants and {d_count} dishes.")
