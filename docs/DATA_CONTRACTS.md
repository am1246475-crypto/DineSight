# DineSight data contracts (Data-2)

This document freezes the contracts shared by the CV pipeline, the backend,
the database, and the dashboard. Anything marked **frozen** must be changed only
with a coordinated CV + backend release.

## 1. Heatmap grid convention — `[width, height]`

Every public grid uses JSON `[width, height]` (columns then rows):

```json
{"grid": [24, 16], "cells": [[20, 15, 3]]}
```

- `grid[0]` = width = number of columns = valid `x` range `0..grid[0]-1`.
- `grid[1]` = height = number of rows = valid `y` range `0..grid[1]-1`.
- `grid_shape = [rows, columns]` exists only in CV plan metadata and is
  **not** a public API dimension.
- The backend validator, `HeatmapPayload`, `POST /heatmap`, `GET /heatmap`,
  `heatmap_snapshots.grid_w/grid_h`, and the dashboard all use `[width, height]`.

Plan-space grids are derived as:

```
grid_width  = ceil(plan_width_m  / grid_cell_m)
grid_height = ceil(plan_height_m / grid_cell_m)
```

### Synthetic plan data (test only)

Synthetic calibration reuses the same numeric fields and adds explicit labels.
If `meta.units == "synthetic_u"` (and `meta.synthetic` is `true`), the numeric
`grid_cell_m`/plan dimensions are **abstract synthetic units, not metres**. The
`grid_cell_m` key is retained only for backend compatibility. Synthetic
`calibration_version` values always start with `synthetic-`. Synthetic data must
never be used for real-world spatial analysis. See
`docs/SYNTHETIC_CALIBRATION.md`.

## 2. CV heatmap event

```json
{
  "camera_id": "wide",
  "event_type": "heatmap",
  "track_id": null,
  "timestamp": "2026-12-01T12:01:00+00:00",
  "meta": {
    "space": "plan",
    "plan_id": "restaurant_1",
    "grid": [24, 16],
    "grid_shape": [16, 24],
    "grid_cell_m": 0.5,
    "calibration_version": "cam-v3",
    "window_s": 60,
    "window_start": "2026-12-01T12:00:00+00:00",
    "cells": [[12, 12, 4]],
    "dropped_invalid": 0,
    "dropped_out_of_bounds": 0
  }
}
```

Rules:

- `plan_id` is the **textual floor-plan slug** and maps to
  `floor_plans.slug` (migration 006). It is never cast to `BIGINT`.
- The plan row must exist before a plan heatmap is accepted. Create/rename it
  first; migration 006 backfills existing plans as `plan_<id>`.
- Image-space events use `"space": "image"` and omit plan metadata.
- Duplicate logical snapshots are keyed by
  `(camera_id, window_start, space, COALESCE(plan_slug, ''))`.
- Aggregation never mixes image and plan snapshots. Plan aggregation also
  refuses mixed floor plans or mixed `grid_cell_m` values.
- `GET /heatmap` accepts `from`, `to`, `camera_id`, `space` (`image|plan`), and
  `plan_id` (slug). Omitting `space` when both spaces exist returns 400.

## 3. `staff_table_visit` — frozen payload

```json
{
  "camera_id": "wide",
  "track_id": 5,
  "event_type": "staff_table_visit",
  "timestamp": "2026-12-01T12:00:05+00:00",
  "ts": "2026-12-01T12:00:05+00:00",
  "meta": {
    "table_id": "T1",
    "staff_track_id": 5,
    "started_at": "2026-12-01T12:00:01+00:00",
    "ended_at": "2026-12-01T12:00:05+00:00",
    "dwell_s": 4.0,
    "confidence": 0.9,
    "staff_source": "zone"
  }
}
```

Backend acceptance:

- `meta.table_id` and `meta.started_at` are required.
- `staff_track_id` (or top-level `track_id`) must be a non-negative integer.
- `ended_at >= started_at`; `dwell_s >= 0` (derived when omitted).
- `confidence` is `0..1`; `staff_source` is an optional string.
- Event dedupe key includes `table_id`, so visits to different tables at the
  same timestamp are distinct rows.
- Persistence is atomic with the event:
  - row in `staff_table_visits`,
  - placeholder `restaurant_tables` row if the table is unknown,
  - `table_service_state` counter update, reset on a new CV table session.
- Replayed event / duplicate `event_uid` is reported as `duplicate` and never
  raises.

Semantics (important):

- A visit proves only that a track classified as staff was near an occupied
  table. It does **not** prove an order, delivery, payment, or cleaning.
- Visits are **camera-local**. Two cameras observing the same table may emit
  independent visits; there is no cross-camera ReID or identity merging.
- CV dispatches visits only with `--service-event-dispatch`; without it the CV
  writes them to its local JSONL file.

## 3.1 Behavior feature dictionary — frozen for `staff.py`

`BehaviorTracker.update()` attaches `behavior` to each track dictionary. The
classifier reads `behavior` when behavior analysis is enabled. If it is disabled
or unavailable, `staff.py` returns the neutral result
`(0.0, False, "unavailable", ...)`; no field below is required to exist.

| field | type | unit | meaning | window | missing default |
| --- | --- | --- | --- | --- | --- |
| `table_visits` | int | count | closed table visits | `window_s` | `0` |
| `distinct_tables_window` | int | count | distinct tables visited | `window_s` | `0` |
| `distinct_tables_10m` | int | count | deprecated alias of `distinct_tables_window` | `window_s` | `0` |
| `seated_ratio_window` | float 0..1 | ratio | fraction of sampled time seated | `seated_window_s` | `0.0` |
| `seated_ratio_5m` | float 0..1 | ratio | deprecated alias of `seated_ratio_window` | `seated_window_s` | `0.0` |
| `window_s` | float | seconds | active main window | — | constructor value |
| `seated_window_s` | float | seconds | active seated window | — | constructor value |
| `seated_s` | float | seconds | time seated | `seated_window_s` | `0.0` |
| `service_zone_entries` | int | count | confirmed service-zone entries | `window_s` | `0` |
| `corridor_ratio` | float 0..1 | ratio | fraction of sampled time in a service corridor | `window_s` | `0.0` |
| `table_approach_events` | int | count | table-approach events | `window_s` | `0` |
| `path_length` | float | normalized frame units | accumulated foot-point path length | `window_s` | `0.0` |
| `customer_zone_ratio` | float 0..1 | ratio | fraction of sampled time in a customer zone | `window_s` | `0.0` |
| `observed_s` | float | seconds | time since this track was first observed | state lifetime | `0.0` |

Notes:

- Defaults are `window_s=600`, `seated_window_s=300`. Both are configurable and
  are **not** padded to fixed 5-/10-minute minimums.
- `distinct_tables_10m` and `seated_ratio_5m` are kept only for backward
  compatibility; new code must read the `_window` names.
- Behavior evidence is **camera-local**. Tracks are per camera; there is no
  cross-camera identity merge or behavior aggregation.

## 4. Reservations

Statuses: `pending`, `confirmed`, `arrived`, `seated`, `completed`,
`cancelled`, `no_show`.

Allowed transitions:

| from | to |
| --- | --- |
| `pending` | `confirmed`, `cancelled` |
| `confirmed` | `arrived`, `seated`, `completed`, `cancelled`, `no_show` |
| `arrived` | `seated`, `completed`, `cancelled`, `no_show` |
| `seated` | `completed`, `cancelled` |
| `completed` / `cancelled` / `no_show` | terminal |

- New reservations must be `pending` or `confirmed`.
- Active reservations (`pending`, `confirmed`, `arrived`, `seated`) are
  protected by a GiST exclusion constraint on the same table and time range.
  Conflicts return HTTP 409.
- Reservations and CV occupancy are separate. Creating/seating a reservation
  never changes `table_status`. A `seated` transition only links the
  reservation to an existing open `table_sessions` row.
- `reservation_events` is dual-written: canonical
  `event_type/old_value/new_value` and legacy `action/old_data/new_data` are
  filled by both the service and the migration-006 trigger. Legacy columns can
  be deprecated only after all readers migrate.

## 5. Service alerts

Rules evaluated against open occupied table sessions:

| rule | default threshold | env var |
| --- | --- | --- |
| `greeting_delay` | no staff visit within 300 s of session start | `GREETING_DELAY_S` |
| `no_service_attention` | 900 s with no staff visit | `NO_SERVICE_ATTENTION_S` |
| `overstay` | session open 5400 s | `OVERSTAY_S` |

- Evaluation is idempotent; the partial unique index
  `uq_service_alerts_unresolved` plus `ON CONFLICT DO NOTHING` prevents
  duplicate open alerts.
- Alerts resolve automatically when their CV session ends.
- Acknowledging a resolved alert returns 409; acknowledge/resolve are
  idempotent for their own state.

## 6. Camera health and snapshots

`POST /cameras/{camera_id}/heartbeat` body:

```json
{"status": "running", "last_frame_at": "2026-12-01T12:00:00+00:00",
 "fps": 12.5, "error": null}
```

- Accepted statuses map to DB values:
  `running|online|healthy -> online`, `disconnected|offline|failed|stopped ->
  offline`, `starting|connecting|unknown -> unknown`, `degraded -> degraded`.
- `GET /cameras` and `GET /cameras/{id}` return inventory plus health. A health
  `state` of `stale` is computed when an `online` camera has not produced a
  frame for `CAMERA_STALE_AFTER_S` (default 30 s).
- `GET /cameras/{camera_id}/snapshot` serves an existing file from
  `SNAPSHOT_DIR` (default `<repo>/snaps`) as `image/jpeg`/`image/png`. It never
  generates or fabricates an image; missing snapshots return 404.
- The multi-camera runner posts heartbeats when `DINESIGHT_API_URL` is set
  (for example `http://localhost:8000`). Posting is best-effort, asynchronous,
  and never blocks supervision.

## 7. WebSocket `/ws/live`

Existing dashboard message types are unchanged:

- `occupancy`: `current`, `entered`, `exited`, `in_room`
- `room_count`: `data`
- `table`: `table_id`, `event_type`, `status`
- `forecast`: `hours`, `camera_id`, `predictions`

Additive types (safe for the current dashboard to ignore):

- `table_service`: staff visit metadata for a table
- `alert`: a created or state-changed (`acknowledged`/`resolved`) service alert; alert fields are at the top level
- `reservation`: `action` (`created|updated|cancelled`) and the reservation row
- `camera_health`: the updated camera object
- `heatmap`: saved heatmap metadata (`space`, `plan_id`, `grid`, `window_start`, `cells_count`)

All additive messages are published only after the database transaction that
produced them has committed. Duplicate saved events are not re-broadcast.

## 8. Configuration

| variable | purpose |
| --- | --- |
| `VENUE_TIMEZONE` | interprets naive reservation datetimes (default `UTC`) |
| `SNAPSHOT_DIR` | directory searched by the snapshot endpoint |
| `CAMERA_STALE_AFTER_S` | online camera staleness threshold |
| `DINESIGHT_API_URL` | enables CV runner heartbeat posting |
| `GREETING_DELAY_S` | greeting-delay rule threshold |
| `NO_SERVICE_ATTENTION_S` | no-service rule threshold |
| `OVERSTAY_S` | overstay rule threshold |
