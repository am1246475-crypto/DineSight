# Data-2 integration delivery report

Date: 2026-12-10
Scope: CV integration blockers, migration 006, backend event processing,
heatmap persistence, reservations, service alerts, camera health/snapshots,
WebSocket contracts, CI, and end-to-end verification.

No commit was created; all changes are in the working tree for review.

## Phase results

| Phase | Result |
| --- | --- |
| 0. Repository / Git audit | Branch `main`, HEAD `5d4a603`, clean start, no unresolved conflicts |
| CV-1 configurable windows | `src/cv/behavior.py` no longer pads windows to 600 s |
| CV-2 `[width,height]` grid | Plan/image heatmaps serialize `[w,h]`; CV tests updated |
| CV-3 payload freeze + camera config | Frozen visit payload, `config/cameras.yaml`, `--entrance-camera-id` / `--table-camera-id` |
| Migration 006 | Slug, heatmap plan metadata, reservation statuses, dual-write trigger, overlap coverage |
| Data-2 event processing | `staff_table_visit` accepted, validated, persisted atomically, deduped by table |
| Heatmap backend | Plan/image spaces stored and aggregated separately |
| Reservations | Create/list/get/patch/cancel/availability APIs + state machine + 409 conflicts |
| Service alerts | Rule evaluation, dedupe, acknowledge/resolve, session-close auto-resolve |
| Camera health/snapshot | Heartbeat ingestion, inventory/health API, existing-file snapshot endpoint |
| WebSocket | Existing messages unchanged; additive `table_service` and `alert` |
| CI | Unit job (backend + CV) and PostgreSQL integration job |
| E2E / docs | Real PostgreSQL + Kafka verification; contracts and handoff docs |

## CV fixes

### CV-1 — configurable behavior windows

- `_prune_track_history` now uses `ts - self.window_s` (it previously used
  `max(window_s, 600)`).
- Sliding features are named `distinct_tables_window` and
  `seated_ratio_window`; `window_s` / `seated_window_s` are included in output.
- `distinct_tables_10m` / `seated_ratio_5m` remain as deprecated aliases so old
  consumers keep working.
- `staff.py` prefers the new names and falls back to the aliases.
- Added deterministic tests proving a 120 s window differs from a 600 s window,
  and a 10 s seated window differs from 300 s.

### CV-2 — grid convention

- `HeatmapAggregator.create_event` now emits `meta.grid = [width, height]` for
  both image and plan spaces.
- Plan events keep `grid_shape = [rows, columns]` as CV-only metadata.
- Updated plan tests, including the 24×16 grid and x=20 acceptance case.

### CV-3 — frozen visit payload and camera configuration

- `service.py` now emits both `timestamp` and `ts`, and documents the frozen
  payload.
- `config/cameras.yaml` replaces `config/cameras (1).yaml`; it documents table
  ownership and the no-cross-camera-ReID rule.
- `main.py --mode all` supports separate `--entrance-camera-id` and
  `--table-camera-id` IDs.
- `--service-event-dispatch` help text reflects the now-validated Data-2
  contract; dispatch remains opt-in.
- `runner.py` posts best-effort camera heartbeats to `DINESIGHT_API_URL` without
  blocking supervision.

## Migration 006

File: `src/backend/migrations/006_data2_integration.sql`

1. `floor_plans.slug` (text, unique, format check) with deterministic backfill
   `plan_<id>` for existing rows.
2. `heatmap_snapshots.space`, `plan_slug`, `grid_cell_m`,
   `calibration_version`; constraints, FK to `floor_plans(slug)`, and indexes.
3. Reservation statuses `arrived`/`seated`; overlap exclusion extended to
   `pending|confirmed|arrived|seated`.
4. `reservation_events` dual-write trigger so canonical
   `event_type/old_value/new_value` and legacy `action/old_data/new_data` stay
   consistent for old and new readers.

Run against a disposable database only:

```bash
DINESIGHT_TEST_DATABASE_URL=postgresql://.../dinesight_test \
  python src/backend/migrate.py
```

The runner refuses any database whose name is not `dinesight_test`.

## Backend implementation

### Event processing (`db.py`)

- `staff_table_visit` added to allowed event types.
- `table_id` is part of the dedupe key for visits.
- `_validate_staff_visit` enforces the frozen payload.
- `_insert_staff_visit` writes the visit, creates an unknown table placeholder,
  and updates `table_service_state` in the same transaction as the event.
  Session-aware counters reset on a new session and never double-count
  out-of-order visits.
- Heatmap persistence now stores space/plan metadata, validates the plan row,
  and dedupes on `(camera, window_start, space, plan_slug)` when no Kafka
  identity is present.
- Aggregation adds `space`, `plan_slug`/`plan_id`, `grid`, `grid_cell_m`,
  `calibration_version`, and refuses mixed spaces, plans, cell sizes, or grids.

### API (`app.py`, `routes/`, `services/`)

New endpoints:

```
GET    /reservations
POST   /reservations
GET    /reservations/availability
GET    /reservations/{id}
PATCH  /reservations/{id}
POST   /reservations/{id}/cancel

GET    /alerts
GET    /alerts/{id}
GET    /alerts/thresholds
POST   /alerts/evaluate
POST   /alerts/{id}/acknowledge
POST   /alerts/{id}/resolve

GET    /cameras
GET    /cameras/{id}
POST   /cameras/{id}/heartbeat
GET    /cameras/{id}/snapshot
```

Changed endpoints:

- `POST /events` accepts `staff_table_visit`.
- `POST /heatmap` accepts `space`, `plan_id`/`plan_slug`, `grid_cell_m`,
  `calibration_version`.
- `GET /heatmap` accepts `space` and `plan_id`.

WebSocket `/ws/live` keeps `occupancy`, `room_count`, `table`, `forecast` and
adds `table_service` and `alert`.

## Verification evidence

All commands were run locally on 2026-12-10.

```bash
# Unit + integration, disposable PostgreSQL at 127.0.0.1:55432/dinesight_test
TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:55432/dinesight_test \
  .venv/bin/python -m pytest tests -q
# 265 passed, 1 skipped
```

The single skip is `test_kafka_broker_pg.py` without `KAFKA_TEST_BOOTSTRAP`.
With the local broker (`127.0.0.1:9092`) it passes:

```bash
KAFKA_TEST_BOOTSTRAP=127.0.0.1:9092 \
TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:55432/dinesight_test \
  .venv/bin/python -m pytest tests/integration/test_kafka_broker_pg.py -q
# 1 passed
```

Migration runner on a freshly recreated `dinesight_test`:

```bash
DINESIGHT_TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:55432/dinesight_test \
  .venv/bin/python src/backend/migrate.py
# Applied: 001 ... 006
```

Confirmed columns after migration:

```
heatmap_snapshots: id, camera_id, window_start, grid_w, grid_h, cells,
                   created_at, space, plan_slug, grid_cell_m, calibration_version
floor_plans.slug
```

Focused new-test counts:

- `tests/test_data2_validation.py` — 13 unit tests
- `tests/test_data2_api.py` — 14 HTTP contract tests
- `tests/test_data2_contract.py` — 2 CV→backend contract tests
- `tests/integration/test_data2_pg.py` — 12 real-PostgreSQL tests

## Limitations and dependencies

1. **No real camera footage or credentials.** Snapshot lookup and camera
   configuration were verified structurally; the example cameras remain
   `enabled: false`. Real RTSP validation requires the customer environment.
2. **No cross-camera identity.** Visits and heatmaps are camera-local. Two
   cameras may emit duplicate visits for the same physical table. This is
   documented, not silently deduplicated.
3. **Plan slugs must exist.** CV `plan_id` must equal `floor_plans.slug`.
   Migration 006 backfills existing plans as `plan_<id>`; rename the slug to
   match the CV calibration before enabling plan heatmaps.
4. **Alert thresholds are import-time env values.** Changing them requires a
   backend restart.
5. **Reservation capacity checks use table `seats` when present.** Tables
   without `seats` accept any party size.
6. **CV visit dispatch remains opt-in** (`--service-event-dispatch`). Existing
   deployments keep local-only behavior until the flag is enabled.
7. **No commit.** The user has not authorized a commit; all work is staged in
   the working tree only.

## Deviation / incident disclosure

During an early unit-test run, one availability test was not mocked and issued a
single read-only `SELECT` against the `DATABASE_URL` configured in `.env`. The
query failed because that database lacks the migration-002 `seats` column. No
rows were written and the test was immediately changed to mock the service. All
subsequent database tests and all migrations used the disposable
`127.0.0.1:55432/dinesight_test` database only.
