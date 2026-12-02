-- DineSight Data-1 Analytics Migration

-- 1. Separate customer and staff counts.
ALTER TABLE room_counts
ADD COLUMN IF NOT EXISTS customer_count INTEGER;

ALTER TABLE room_counts
ADD COLUMN IF NOT EXISTS staff_count INTEGER;

-- Backfill legacy records.
-- The previous CV contract used "people" as customer count.
UPDATE room_counts
SET customer_count = people
WHERE customer_count IS NULL;

UPDATE room_counts
SET staff_count = 0
WHERE staff_count IS NULL;

ALTER TABLE room_counts
ALTER COLUMN customer_count SET DEFAULT 0;

ALTER TABLE room_counts
ALTER COLUMN customer_count SET NOT NULL;

ALTER TABLE room_counts
ALTER COLUMN staff_count SET DEFAULT 0;

ALTER TABLE room_counts
ALTER COLUMN staff_count SET NOT NULL;


-- 2. Store table session duration.
ALTER TABLE table_sessions
ADD COLUMN IF NOT EXISTS session_duration_s INTEGER;

-- Backfill completed legacy sessions.
UPDATE table_sessions
SET session_duration_s = GREATEST(
    0,
    ROUND(EXTRACT(EPOCH FROM (ended_at - started_at)))::INTEGER
)
WHERE ended_at IS NOT NULL
  AND session_duration_s IS NULL;


-- 3. Store heatmap snapshots.
CREATE TABLE IF NOT EXISTS heatmap_snapshots (
    id BIGSERIAL PRIMARY KEY,
    camera_id TEXT NOT NULL REFERENCES cameras(id),
    window_start TIMESTAMPTZ NOT NULL,
    grid_w INTEGER NOT NULL CHECK (grid_w > 0),
    grid_h INTEGER NOT NULL CHECK (grid_h > 0),
    cells JSONB NOT NULL CHECK (jsonb_typeof(cells) = 'array'),
    created_at TIMESTAMPTZ DEFAULT NOW()
);


-- 4. Store Kafka message identities.
-- This table must be written in the same transaction as the event.
CREATE TABLE IF NOT EXISTS processed_kafka_messages (
    topic TEXT NOT NULL,
    partition_id INTEGER NOT NULL,
    message_offset BIGINT NOT NULL,
    processed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (topic, partition_id, message_offset)
);


-- 5. Analytics indexes.
CREATE INDEX IF NOT EXISTS idx_room_counts_camera_ts
ON room_counts (camera_id, ts DESC);

CREATE INDEX IF NOT EXISTS idx_table_sessions_started_at
ON table_sessions (started_at);

CREATE INDEX IF NOT EXISTS idx_heatmap_camera_window
ON heatmap_snapshots (camera_id, window_start DESC);
