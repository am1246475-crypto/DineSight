-- Migration 004: Event Schema Contract v2

ALTER TABLE events
    ADD COLUMN IF NOT EXISTS event_uid TEXT,
    ADD COLUMN IF NOT EXISTS schema_version INTEGER NOT NULL DEFAULT 1,
    ADD COLUMN IF NOT EXISTS camera_role TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS uq_events_event_uid
    ON events(event_uid)
    WHERE event_uid IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_events_camera_ts
    ON events(camera_id, ts DESC);

CREATE INDEX IF NOT EXISTS idx_events_schema_version
    ON events(schema_version);
