-- Migration 005: Service event contract alignment

-- 1. Align reservation event column names while preserving legacy columns.
ALTER TABLE reservation_events
    ADD COLUMN IF NOT EXISTS event_type TEXT,
    ADD COLUMN IF NOT EXISTS old_value JSONB,
    ADD COLUMN IF NOT EXISTS new_value JSONB;

UPDATE reservation_events
SET
    event_type = COALESCE(event_type, action),
    old_value = COALESCE(old_value, old_data),
    new_value = COALESCE(new_value, new_data);

ALTER TABLE reservation_events
    ALTER COLUMN event_type SET NOT NULL;

-- 2. Add event UID to staff visits.
ALTER TABLE staff_table_visits
    ADD COLUMN IF NOT EXISTS event_uid TEXT;

-- Backfill event UIDs for visits linked to existing events.
UPDATE staff_table_visits AS visits
SET event_uid = events.event_uid
FROM events
WHERE visits.event_id = events.id
  AND visits.event_uid IS NULL
  AND events.event_uid IS NOT NULL;

-- Prevent duplicate source event UIDs in staff visits.
CREATE UNIQUE INDEX IF NOT EXISTS uq_staff_table_visits_event_uid
    ON staff_table_visits(event_uid)
    WHERE event_uid IS NOT NULL;

-- 3. Ensure restaurant tables have an update timestamp.
ALTER TABLE restaurant_tables
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ DEFAULT NOW();

