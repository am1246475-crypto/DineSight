# Frontend handoff — Data-2

The backend work did **not** modify frontend-owned files. The dashboard merged
in PR #12 (`fea328b`) already contains reservations, alerts, cameras, and plan
heatmaps; the backend response/WebSocket shapes below were checked against that
dashboard's normalizers (`src/dashboard/src/lib/service.ts`,
`src/dashboard/src/lib/heatmap.ts`) and match them.

## No breaking changes

- Existing endpoints (`/events`, `/tables`, `/tables/status`,
  `/tables/history`, `/tables/wait-estimate`, `/occupancy/current`,
  `/forecast/occupancy`, `/forecast/accuracy`, `/room-count/history`,
  `/heatmap`) keep their response shapes. Additive fields are ignored by the
  current normalizers.
- `/ws/live` still emits `occupancy`, `room_count`, `table`, and `forecast`.
  Additional `table_service`, `alert`, `reservation`, `camera_health`, and
  `heatmap` messages are additive; unknown types are ignored safely.
- `GET /cameras/{camera_id}/snapshot` already matches
  `VITE_SNAPSHOT_URL` / the default template in `src/dashboard/src/config.ts`.
  It serves an existing file and returns 404 if none is available.

## Optional new UI surfaces

### Cameras and health

```
GET /cameras
GET /cameras/{camera_id}
```

```json
{
  "id": "wide",
  "name": "wide",
  "role": "wide",
  "enabled": true,
  "plan_id": null,
  "plan_slug": null,
  "calibration_version": null,
  "health": {
    "status": "online",
    "state": "online",
    "last_frame_at": "2026-12-10T08:00:00+00:00",
    "fps": 12.5,
    "last_error": null,
    "updated_at": "2026-12-10T08:00:01+00:00"
  }
}
```

`health.state` can be `stale` in addition to the stored statuses
(`online`, `offline`, `degraded`, `unknown`).

### Reservations

```
GET    /reservations?from&to&status&table_id&limit
POST   /reservations
GET    /reservations/availability?table_id&start_at&duration_min
GET    /reservations/{id}
PATCH  /reservations/{id}
POST   /reservations/{id}/cancel
```

Create body:

```json
{
  "table_id": "T1",
  "party_size": 2,
  "start_at": "2026-12-10T18:00:00Z",
  "duration_min": 90,
  "customer_name": "Ada",
  "customer_contact": "+100",
  "notes": "window"
}
```

- `start_at`/`end_at` are ISO-8601. Naive datetimes are interpreted in
  `VENUE_TIMEZONE` (default UTC).
- `from`/`to` return reservations that **overlap** the window
  (`end_at >= from` and `start_at <= to`), not only ones starting inside it.
- Overlapping active reservations return **409**.
- Invalid table/party/status transitions return **400**; unknown IDs return
  **404**.
- Statuses: `pending`, `confirmed`, `arrived`, `seated`, `completed`,
  `cancelled`, `no_show`.
- Reservations do not change CV table occupancy. Do not render a reservation as
  `occupied`; it is a separate concept.

### Service alerts

```
GET  /alerts?status&alert_type&table_id&session_id&limit
GET  /alerts/{id}
GET  /alerts/thresholds
POST /alerts/evaluate            body: {"now": "<optional ISO-8601>"}
POST /alerts/{id}/acknowledge
POST /alerts/{id}/resolve
```

Alert object:

```json
{
  "id": 7,
  "table_id": "T1",
  "session_id": 3,
  "alert_type": "greeting_delay",
  "status": "open",
  "created_at": "2026-12-10T08:00:00+00:00",
  "acknowledged_at": null,
  "resolved_at": null,
  "metadata": {
    "rule": "greeting_delay",
    "threshold_s": 300,
    "elapsed_s": 320.5,
    "since_attention_s": 320.5,
    "last_staff_visit_at": null,
    "people": 2
  }
}
```

- `POST /alerts/evaluate` is safe to call from a polling job; it is idempotent.
- Acknowledging a resolved alert returns **409**.
- Alerts resolve automatically when the CV session ends.

## Suggested WS handling

```ts
// useLive.ts — optional additions; unknown types are already ignored.
if (m.type === "alert") mergeAlert(m);            // alert fields are at the top level
if (m.type === "table_service") refreshTableService(m.table_id);
if (m.type === "reservation") refetchReservations();
if (m.type === "camera_health") patchCamera(m.camera);
// "heatmap" only says a window was saved; the heatmap page may ignore it or refetch.
```

`table_service` shape:

```json
{
  "type": "table_service",
  "event_type": "staff_table_visit",
  "table_id": "T1",
  "status": { "...table status object..." },
  "visit": {
    "staff_track_id": 5,
    "started_at": "2026-12-10T08:00:00+00:00",
    "ended_at": "2026-12-10T08:00:04+00:00",
    "dwell_s": 4.0,
    "confidence": 0.9,
    "staff_source": "zone"
  }
}
```

Other additive messages:

```json
{ "type": "alert", "id": 7, "table_id": "T1", "session_id": 3, "alert_type": "greeting_delay",
  "status": "open", "created_at": "...", "acknowledged_at": null, "resolved_at": null, "metadata": {} }

{ "type": "reservation", "action": "created|updated|cancelled", "reservation": { "...": "..." } }

{ "type": "camera_health", "camera": { "...": "the same object as GET /cameras/{id}" } }

{ "type": "heatmap", "camera_id": "wide", "space": "plan", "plan_id": "demo_restaurant_1",
  "grid": [24, 16], "window_s": 60, "window_start": "...", "cells_count": 42 }
```

All of these are sent after the database transaction commits. A duplicate event
(`status: "duplicate"`) is not re-broadcast. Alert acknowledge/resolve actions
also broadcast the updated alert so other open dashboards stay in sync.

## Heatmap notes

- Public `grid` is always `[width, height]`.
- `GET /heatmap` now returns `space`, `plan_id`/`plan_slug`, `grid`,
  `grid_cell_m`, and `calibration_version` in addition to the old fields.
- Pass `space=plan&plan_id=<slug>` for floor-plan heatmaps; pass
  `space=image` for camera-frame heatmaps. If both spaces exist and `space` is
  omitted, the backend returns 400.
- Snapshots for plan heatmaps can be requested with the existing
  `/cameras/{camera_id}/snapshot` route; plan-space backgrounds should be
  supplied separately by the floor-plan asset.
