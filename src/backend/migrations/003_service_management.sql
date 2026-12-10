-- Migration 003: Reservations and service management
-- Additive migration: preserve existing data.

-- 1. Enable GiST support for reservation overlap protection.
CREATE EXTENSION IF NOT EXISTS btree_gist;

-- 2. Reservations.
CREATE TABLE IF NOT EXISTS reservations (
    id BIGSERIAL PRIMARY KEY,
    customer_name TEXT,
    customer_contact TEXT,
    table_id TEXT NOT NULL REFERENCES restaurant_tables(id),
    party_size INTEGER NOT NULL,
    start_at TIMESTAMPTZ NOT NULL,
    end_at TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL DEFAULT 'confirmed',
    notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CHECK (party_size > 0),
    CHECK (end_at > start_at),
    CHECK (status IN (
        'pending', 'confirmed', 'cancelled',
        'completed', 'no_show'
    ))
);

-- Prevent overlapping active reservations for the same table.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'reservations_no_active_overlap'
          AND conrelid = 'reservations'::regclass
    ) THEN
        ALTER TABLE reservations
            ADD CONSTRAINT reservations_no_active_overlap
            EXCLUDE USING GIST (
                table_id WITH =,
                tstzrange(start_at, end_at, '[)') WITH &&
            )
            WHERE (status IN ('pending', 'confirmed'));
    END IF;
END
$$;

CREATE INDEX IF NOT EXISTS idx_reservations_table_start
    ON reservations(table_id, start_at);

CREATE INDEX IF NOT EXISTS idx_reservations_status_start
    ON reservations(status, start_at);

-- 3. Reservation change history.
ALTER TABLE table_sessions
    ADD COLUMN IF NOT EXISTS reservation_id BIGINT
    REFERENCES reservations(id);


CREATE TABLE IF NOT EXISTS reservation_events (
    id BIGSERIAL PRIMARY KEY,
    reservation_id BIGINT NOT NULL
        REFERENCES reservations(id) ON DELETE RESTRICT,
    action TEXT NOT NULL,
    old_data JSONB,
    new_data JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_reservation_events_reservation
    ON reservation_events(reservation_id, created_at DESC);

-- 4. Staff visits to restaurant tables.
CREATE TABLE IF NOT EXISTS staff_table_visits (
    id BIGSERIAL PRIMARY KEY,
    event_id BIGINT UNIQUE
        REFERENCES events(id) ON DELETE SET NULL,
    table_id TEXT NOT NULL REFERENCES restaurant_tables(id),
    staff_track_id INTEGER NOT NULL,
    camera_id TEXT NOT NULL REFERENCES cameras(id),
    started_at TIMESTAMPTZ NOT NULL,
    ended_at TIMESTAMPTZ,
    dwell_s INTEGER,
    confidence DOUBLE PRECISION,
    staff_source TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CHECK (ended_at IS NULL OR ended_at >= started_at),
    CHECK (dwell_s IS NULL OR dwell_s >= 0),
    CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1)
);

CREATE INDEX IF NOT EXISTS idx_staff_visits_table_started
    ON staff_table_visits(table_id, started_at DESC);

CREATE INDEX IF NOT EXISTS idx_staff_visits_camera_started
    ON staff_table_visits(camera_id, started_at DESC);

-- 5. Service alerts.
CREATE TABLE IF NOT EXISTS service_alerts (
    id BIGSERIAL PRIMARY KEY,
    table_id TEXT REFERENCES restaurant_tables(id),
    session_id BIGINT REFERENCES table_sessions(id),
    alert_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    acknowledged_at TIMESTAMPTZ,
    resolved_at TIMESTAMPTZ,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,

    CHECK (table_id IS NOT NULL OR session_id IS NOT NULL),
    CHECK (status IN ('open', 'acknowledged', 'resolved', 'dismissed')),
    CHECK (resolved_at IS NULL OR resolved_at >= created_at)
);

-- Avoid duplicate unresolved alerts for the same table/session/type.
CREATE UNIQUE INDEX IF NOT EXISTS uq_service_alerts_unresolved
    ON service_alerts (
        COALESCE(table_id, ''),
        COALESCE(session_id, 0),
        alert_type
    )
    WHERE status IN ('open', 'acknowledged');

CREATE INDEX IF NOT EXISTS idx_service_alerts_status_created
    ON service_alerts(status, created_at DESC);

-- 6. Current service state per table.
CREATE TABLE IF NOT EXISTS table_service_state (
    table_id TEXT PRIMARY KEY
        REFERENCES restaurant_tables(id) ON DELETE CASCADE,
    session_id BIGINT REFERENCES table_sessions(id) ON DELETE SET NULL,
    last_staff_visit_at TIMESTAMPTZ,
    visit_count INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CHECK (visit_count >= 0)
);

-- 7. Camera health monitoring.
CREATE TABLE IF NOT EXISTS camera_health (
    camera_id TEXT PRIMARY KEY
        REFERENCES cameras(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'unknown',
    last_frame_at TIMESTAMPTZ,
    fps DOUBLE PRECISION,
    last_error TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CHECK (status IN ('unknown', 'online', 'offline', 'degraded')),
    CHECK (fps IS NULL OR fps >= 0)
);
