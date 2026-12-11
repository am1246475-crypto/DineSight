"""Seed a demo floor plan into a disposable test database only.

Production floor plans must be created through the reviewed operations process,
never from untrusted CV events. This helper is intentionally restricted to a
database named ``dinesight_test``.
"""
from __future__ import annotations

import argparse
import os
import re
import sys

import psycopg
from psycopg.conninfo import conninfo_to_dict
from dotenv import load_dotenv

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def _test_url() -> str:
    load_dotenv(os.path.join(PROJECT_ROOT, ".env"))
    url = os.getenv("DINESIGHT_TEST_DATABASE_URL")
    if not url:
        raise SystemExit(
            "DINESIGHT_TEST_DATABASE_URL is required; no data was written"
        )
    if conninfo_to_dict(url).get("dbname") != "dinesight_test":
        raise SystemExit("Only a database named dinesight_test is allowed")
    return url


def seed(
    slug: str,
    name: str,
    width_m: float,
    height_m: float,
    grid_cell_m: float,
    image_path: str | None = None,
    update: bool = False,
) -> dict:
    if not SLUG_RE.match(slug):
        raise ValueError(
            "slug must start with a letter/digit and contain only "
            "letters, digits, '_', '.' and '-' (max 64 chars)"
        )
    if width_m <= 0 or height_m <= 0 or grid_cell_m <= 0:
        raise ValueError("floor-plan dimensions and grid cell must be > 0")

    url = _test_url()

    with psycopg.connect(url, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM floor_plans WHERE slug = %s", (slug,))
            existing = cur.fetchone()

            if existing is not None:
                if not update:
                    raise ValueError(
                        f"floor plan slug already exists: {slug} "
                        "(pass --update to replace its dimensions)"
                    )
                cur.execute(
                    """
                    UPDATE floor_plans
                    SET name = %s,
                        width_m = %s,
                        height_m = %s,
                        grid_cell_m = %s,
                        image_path = %s,
                        updated_at = NOW()
                    WHERE slug = %s
                    RETURNING id
                    """,
                    (name, width_m, height_m, grid_cell_m, image_path, slug),
                )
                plan_id = cur.fetchone()[0]
            else:
                cur.execute(
                    """
                    INSERT INTO floor_plans
                        (name, slug, image_path, width_m, height_m, grid_cell_m)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (name, slug, image_path, width_m, height_m, grid_cell_m),
                )
                plan_id = cur.fetchone()[0]

    return {
        "id": plan_id,
        "slug": slug,
        "name": name,
        "width_m": width_m,
        "height_m": height_m,
        "grid_cell_m": grid_cell_m,
        "image_path": image_path,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--slug", required=True)
    parser.add_argument("--name", default=None)
    parser.add_argument("--width-m", type=float, required=True)
    parser.add_argument("--height-m", type=float, required=True)
    parser.add_argument("--grid-cell-m", type=float, required=True)
    parser.add_argument("--image-path", default=None)
    parser.add_argument("--update", action="store_true")
    args = parser.parse_args(argv)

    plan = seed(
        slug=args.slug,
        name=args.name or args.slug,
        width_m=args.width_m,
        height_m=args.height_m,
        grid_cell_m=args.grid_cell_m,
        image_path=args.image_path,
        update=args.update,
    )
    print(
        f"Seeded demo floor plan id={plan['id']} slug={plan['slug']} "
        f"grid_cell_m={plan['grid_cell_m']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
