-- Migration 006: Data-2 integration layer
-- Additive migration: preserves existing rows and columns.
--
-- 1. Textual floor-plan slug used by CV calibration (`plan_id`).
-- 2. Plan-space metadata on heatmap snapshots.
-- 3. Reservation statuses used by the Data-2 reservation API.
-- 4. Dual-write guard for reservation_events legacy/canonical columns.

-- ---------------------------------------------------------------------------
-- 1. Floor plan slug
-- ---------------------------------------------------------------------------
ALTER TABLE floor_plans
    ADD COLUMN IF NOT EXISTS slug TEXT;

-- Deterministic backfill so every existing plan has a stable, addressable
-- identifier. Operators can rename a slug to match a CV calibration file.
UPDATE floor_plans
SET slug = 'plan_' || id
WHERE slug IS NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'uq_floor_plans_slug'
          AND conrelid = 'floor_plans'::regclass
    ) THEN
        ALTER TABLE floor_plans
            ADD CONSTRAINT uq_floor_plans_slug UNIQUE (slug);
    END IF;
END $$;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'chk_floor_plans_slug_format'
          AND conrelid = 'floor_plans'::regclass
    ) THEN
        ALTER TABLE floor_plans
            ADD CONSTRAINT chk_floor_plans_slug_format
            CHECK (
                slug IS NULL
                OR slug ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$'
            );
    END IF;
END $$;

-- ---------------------------------------------------------------------------
-- 2. Heatmap plan metadata
-- ---------------------------------------------------------------------------
ALTER TABLE heatmap_snapshots
    ADD COLUMN IF NOT EXISTS space TEXT NOT NULL DEFAULT 'image',
    ADD COLUMN IF NOT EXISTS plan_slug TEXT,
    ADD COLUMN IF NOT EXISTS grid_cell_m DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS calibration_version TEXT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'chk_heatmap_snapshots_space'
          AND conrelid = 'heatmap_snapshots'::regclass
    ) THEN
        ALTER TABLE heatmap_snapshots
            ADD CONSTRAINT chk_heatmap_snapshots_space
            CHECK (space IN ('image', 'plan'));
    END IF;
END $$;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'chk_heatmap_snapshots_plan_metadata'
          AND conrelid = 'heatmap_snapshots'::regclass
    ) THEN
        ALTER TABLE heatmap_snapshots
            ADD CONSTRAINT chk_heatmap_snapshots_plan_metadata
            CHECK (
                space = 'image'
                OR (
                    plan_slug IS NOT NULL
                    AND grid_cell_m IS NOT NULL
                    AND grid_cell_m > 0
                    AND calibration_version IS NOT NULL
                )
            );
    END IF;
END $$;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'fk_heatmap_snapshots_plan_slug'
          AND conrelid = 'heatmap_snapshots'::regclass
    ) THEN
        ALTER TABLE heatmap_snapshots
            ADD CONSTRAINT fk_heatmap_snapshots_plan_slug
            FOREIGN KEY (plan_slug)
            REFERENCES floor_plans(slug)
            ON DELETE SET NULL;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_heatmap_plan_window
    ON heatmap_snapshots (plan_slug, window_start DESC);

CREATE INDEX IF NOT EXISTS idx_heatmap_space_window
    ON heatmap_snapshots (space, window_start DESC);

-- ---------------------------------------------------------------------------
-- 3. Reservation statuses
-- ---------------------------------------------------------------------------
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'reservations_status_check'
          AND conrelid = 'reservations'::regclass
    ) THEN
        ALTER TABLE reservations
            DROP CONSTRAINT reservations_status_check;
    END IF;

    ALTER TABLE reservations
        ADD CONSTRAINT reservations_status_check
        CHECK (status IN (
            'pending', 'confirmed', 'arrived', 'seated',
            'completed', 'cancelled', 'no_show'
        ));
END $$;

-- Extend overlap protection to arrived/seated rows. These statuses were not
-- allowed before this migration, so no existing row can violate the new
-- constraint.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'reservations_no_active_overlap'
          AND conrelid = 'reservations'::regclass
    ) THEN
        ALTER TABLE reservations
            DROP CONSTRAINT reservations_no_active_overlap;
    END IF;

    ALTER TABLE reservations
        ADD CONSTRAINT reservations_no_active_overlap
        EXCLUDE USING GIST (
            table_id WITH =,
            tstzrange(start_at, end_at, '[)') WITH &&
        )
        WHERE (status IN ('pending', 'confirmed', 'arrived', 'seated'));
END $$;

-- ---------------------------------------------------------------------------
-- 4. reservation_events legacy/canonical dual-write guard
-- ---------------------------------------------------------------------------
-- Canonical columns: event_type / old_value / new_value (Migration 005).
-- Legacy columns:   action / old_data / new_data (Migration 003).
-- The trigger fills whichever side a writer left empty on INSERT. Existing
-- readers stay valid; the legacy columns can be deprecated later.
CREATE OR REPLACE FUNCTION dinesight_sync_reservation_event_fields()
RETURNS TRIGGER AS $$
BEGIN
    NEW.event_type := COALESCE(NULLIF(NEW.event_type, ''), NEW.action);
    NEW.action := COALESCE(NULLIF(NEW.action, ''), NEW.event_type);

    NEW.old_value := COALESCE(NEW.old_value, NEW.old_data);
    NEW.old_data := COALESCE(NEW.old_data, NEW.old_value);

    NEW.new_value := COALESCE(NEW.new_value, NEW.new_data);
    NEW.new_data := COALESCE(NEW.new_data, NEW.new_value);

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_reservation_events_dual_write
    ON reservation_events;

CREATE TRIGGER trg_reservation_events_dual_write
    BEFORE INSERT ON reservation_events
    FOR EACH ROW
    EXECUTE FUNCTION dinesight_sync_reservation_event_fields();
