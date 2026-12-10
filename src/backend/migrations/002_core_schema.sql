-- Migration 002: Core database schema
-- Additive migration: preserve existing tables and records.

-- 1. Floor plans
CREATE TABLE IF NOT EXISTS floor_plans (
    id BIGSERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    image_path TEXT,
    width_m DOUBLE PRECISION,
    height_m DOUBLE PRECISION,
    grid_cell_m DOUBLE PRECISION,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (width_m IS NULL OR width_m > 0),
    CHECK (height_m IS NULL OR height_m > 0),
    CHECK (grid_cell_m IS NULL OR grid_cell_m > 0)
);

-- 2. Extend existing cameras table.
ALTER TABLE cameras
    ADD COLUMN IF NOT EXISTS name TEXT,
    ADD COLUMN IF NOT EXISTS source_ref TEXT,
    ADD COLUMN IF NOT EXISTS enabled BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS plan_id BIGINT REFERENCES floor_plans(id),
    ADD COLUMN IF NOT EXISTS calibration_ref TEXT,
    ADD COLUMN IF NOT EXISTS calibration_version TEXT,
    ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

-- Keep the existing id and role columns for backward compatibility.
UPDATE cameras
SET name = id
WHERE name IS NULL;

-- 3. Extend existing restaurant tables.
ALTER TABLE restaurant_tables
    ADD COLUMN IF NOT EXISTS name TEXT,
    ADD COLUMN IF NOT EXISTS seats INTEGER,
    ADD COLUMN IF NOT EXISTS zone TEXT,
    ADD COLUMN IF NOT EXISTS plan_id BIGINT REFERENCES floor_plans(id),
    ADD COLUMN IF NOT EXISTS plan_polygon JSONB,
    ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

UPDATE restaurant_tables
SET name = id
WHERE name IS NULL;

-- 4. Support many-to-many camera/table visibility.
CREATE TABLE IF NOT EXISTS camera_table_visibility (
    camera_id TEXT NOT NULL REFERENCES cameras(id) ON DELETE CASCADE,
    table_id TEXT NOT NULL REFERENCES restaurant_tables(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (camera_id, table_id)
);

-- Preserve the current camera/table relationship.
INSERT INTO camera_table_visibility (camera_id, table_id)
SELECT camera_id, id
FROM restaurant_tables
WHERE camera_id IS NOT NULL
ON CONFLICT DO NOTHING;

-- 5. Extend existing table sessions.
ALTER TABLE table_sessions
    ADD COLUMN IF NOT EXISTS camera_id TEXT REFERENCES cameras(id),
    ADD COLUMN IF NOT EXISTS seated_source TEXT,
    ADD COLUMN IF NOT EXISTS closed_reason TEXT,
    ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

-- Backfill camera information from the table's current camera.
UPDATE table_sessions AS sessions
SET camera_id = tables.camera_id
FROM restaurant_tables AS tables
WHERE sessions.table_id = tables.id
  AND sessions.camera_id IS NULL;

-- Only one active session per table.
CREATE UNIQUE INDEX IF NOT EXISTS uq_table_sessions_one_active
    ON table_sessions(table_id)
    WHERE ended_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_table_sessions_camera_started
    ON table_sessions(camera_id, started_at DESC);

-- 6. Link current table status to its active session.
ALTER TABLE table_status
    ADD COLUMN IF NOT EXISTS session_id BIGINT
    REFERENCES table_sessions(id) ON DELETE SET NULL;

UPDATE table_status AS status
SET session_id = sessions.id
FROM table_sessions AS sessions
WHERE sessions.table_id = status.table_id
  AND sessions.ended_at IS NULL
  AND status.session_id IS NULL;

-- 7. Useful indexes.
CREATE INDEX IF NOT EXISTS idx_cameras_plan_id
    ON cameras(plan_id);

CREATE INDEX IF NOT EXISTS idx_restaurant_tables_plan_id
    ON restaurant_tables(plan_id);

CREATE INDEX IF NOT EXISTS idx_camera_table_visibility_table
    ON camera_table_visibility(table_id);
