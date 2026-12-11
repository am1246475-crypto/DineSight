"""Seed the synthetic demo floor plan into a disposable test database.

Safety:
- Only a database whose name is exactly ``dinesight_test`` is accepted.
- Synthetic dimensions are written as NULL in the legacy metre-named columns
  (``width_m``/``height_m``/``grid_cell_m``). They are never presented as real
  measurements.
- Table plan polygons are stored in ``restaurant_tables.plan_polygon`` in
  synthetic units; image-space polygons are the fixture-provided normalized
  camera-frame polygons.

This is a demo/test helper, not a production data migration.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Optional

import psycopg
from dotenv import load_dotenv
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.cv.synthetic_calibration import (  # noqa: E402
    SyntheticFloorPlan,
    load_synthetic_floor_plan,
)

DEFAULT_FIXTURE = PROJECT_ROOT / "config" / "synthetic_floor_plan.yaml"


def _require_test_database(url: str) -> str:
    if not isinstance(url, str) or not url.strip():
        raise ValueError("A test database URL is required")

    details = conninfo_to_dict(url)
    if details.get("dbname") != "dinesight_test":
        raise ValueError(
            "Refusing to seed a database that is not named dinesight_test"
        )
    return url


def _test_url() -> str:
    load_dotenv(PROJECT_ROOT / ".env")
    url = os.getenv("DINESIGHT_TEST_DATABASE_URL")
    if not url:
        raise SystemExit(
            "DINESIGHT_TEST_DATABASE_URL is required; no data was written"
        )
    return _require_test_database(url)


def seed_synthetic_floor_plan(
    plan: SyntheticFloorPlan,
    url: str,
    *,
    calibration_path: Optional[str] = None,
) -> dict:
    """Upsert one synthetic plan, its camera and its tables.

    Idempotent: re-running updates the same plan/table rows.
    """

    url = _require_test_database(url)

    with psycopg.connect(url, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO floor_plans
                    (name, slug, image_path, width_m, height_m, grid_cell_m)
                VALUES (%s, %s, NULL, NULL, NULL, NULL)
                ON CONFLICT (slug) DO UPDATE SET
                    name = EXCLUDED.name,
                    updated_at = NOW()
                RETURNING id
                """,
                (plan.name, plan.plan_id),
            )
            plan_row_id = cur.fetchone()[0]

            cur.execute(
                """
                INSERT INTO cameras (id, role)
                VALUES (%s, 'general')
                ON CONFLICT (id) DO NOTHING
                """,
                (plan.table_camera_id,),
            )
            cur.execute(
                """
                UPDATE cameras
                SET plan_id = %s,
                    calibration_ref = COALESCE(%s, calibration_ref)
                WHERE id = %s
                """,
                (plan_row_id, calibration_path, plan.table_camera_id),
            )

            for table in plan.tables:
                image_polygon = table.get("image_polygon_normalized") or []
                cur.execute(
                    """
                    INSERT INTO restaurant_tables
                        (
                            id, camera_id, polygon, source, active, name,
                            seats, zone, plan_id, plan_polygon
                        )
                    VALUES (%s, %s, %s, 'synthetic', TRUE, %s, %s, %s, %s, %s)
                    ON CONFLICT (id) DO UPDATE SET
                        camera_id = EXCLUDED.camera_id,
                        polygon = EXCLUDED.polygon,
                        source = EXCLUDED.source,
                        active = TRUE,
                        name = EXCLUDED.name,
                        seats = EXCLUDED.seats,
                        zone = EXCLUDED.zone,
                        plan_id = EXCLUDED.plan_id,
                        plan_polygon = EXCLUDED.plan_polygon,
                        updated_at = NOW()
                    """,
                    (
                        table["table_id"],
                        plan.table_camera_id,
                        Jsonb(image_polygon),
                        table["table_id"],
                        table["seats"],
                        table.get("zone"),
                        plan_row_id,
                        Jsonb(table["plan_polygon"]),
                    ),
                )

    return {
        "plan_id": plan.plan_id,
        "floor_plan_row_id": plan_row_id,
        "camera_id": plan.table_camera_id,
        "tables": [table["table_id"] for table in plan.tables],
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fixture",
        default=str(DEFAULT_FIXTURE),
        help="Synthetic floor-plan YAML fixture",
    )
    parser.add_argument(
        "--calibration-path",
        default=None,
        help="Optional synthetic calibration JSON path to record on the camera",
    )
    args = parser.parse_args(argv)

    plan = load_synthetic_floor_plan(args.fixture)
    result = seed_synthetic_floor_plan(
        plan,
        _test_url(),
        calibration_path=args.calibration_path,
    )
    print(
        "Seeded synthetic plan "
        f"slug={result['plan_id']} id={result['floor_plan_row_id']} "
        f"camera={result['camera_id']} tables={','.join(result['tables'])}"
    )
    print(
        "Reminder: this is synthetic test data; no real measurements were "
        "written."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
