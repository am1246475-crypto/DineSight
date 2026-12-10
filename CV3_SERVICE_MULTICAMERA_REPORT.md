# CV-3 — Service Monitoring & Multi-Camera Implementation Report

## Implemented

### Part A — Staff/table service monitoring

- Added `src/cv/service.py` with `ServiceMonitor`.
- The monitor consumes the existing track fields `track_id`, `bbox`, `is_staff`, `staff_source`, and `staff_confidence`; it does not create another staff classifier.
- Staff foot points use the bottom-centre of the bounding box and are normalized against the current frame dimensions.
- A visit candidate is opened only when the table is currently occupied, the track is explicitly classified as staff, and the track was observed outside that table before entering it. Tracks first seen already inside a table are ignored until a later observed entry.
- Passing is filtered using a configurable low-speed/stationary approximation (`stationary_speed=0.035` normalized frame diagonals per second) and the configurable minimum dwell.
- Defaults: `visit_min_s=2`, `visit_max_s=120`, `visit_debounce_s=10`, `track_grace_s=1.5`.
- A visit is emitted once when the staff member leaves the table, the track disappears beyond the grace interval, or the maximum duration is reached. A maximum-duration completion is held until the track leaves, preventing repeated events while the same staff member remains there.
- A false or unavailable `is_staff` label cancels that track's pending candidate. A table becoming free also cancels its pending visit.
- Debounce is applied per `(table_id, staff_track_id)` so two different staff members can independently visit the same table.
- Track IDs are local to the camera. A new ID starts a new candidate; no cross-camera or global ReID is attempted.
- Event envelope: `camera_id`, `track_id`, `event_type`, `table_id`, `timestamp`, and `meta` containing `table_id`, `staff_track_id`, `started_at`, `ended_at`, `dwell_s`, `confidence`, and `staff_source`.

The detector estimates that a staff member stopped near a table. It does **not** recognize conversations, order-taking, food delivery, or cleaning.

### Pipeline integration

- Integrated after staff classification and after `TableMonitor.update()` in `src/cv/main.py`.
- Added `--service-monitor`, `--no-service-monitor`, `--visit-min-s`, `--visit-max-s`, and `--visit-debounce-s`.
- Added a debug overlay for active interactions and confirmed events.
- `staff_table_visit` is written to the configured JSONL file locally by default. It is not sent to the existing API/Kafka transport unless `--service-event-dispatch` is explicitly enabled.

**Contract dependency:** the checked-in backend schema currently does not list `staff_table_visit` or a camera-heartbeat event as supported event types. Keep dispatch disabled until Data-2 confirms and implements the contract. No backend or dashboard files were changed.

### Part B — Multi-camera runner

- Added `config/cameras.yaml` with two example camera definitions (disabled until real sources are configured).
- Added `src/cv/worker.py`; each camera runs the existing `main.py` pipeline in its own OS process, isolating detector, tracker, staff, table, and service state.
- Added `src/cv/runner.py` to load/validate YAML, start enabled workers, monitor process/source health, restart failed workers with bounded exponential backoff, and shut down all workers.
- Camera configuration validates unique camera IDs, supported roles (`counting`, `tables`, `room`, `all`), non-empty valid enabled sources, plan calibration references, and unique table ownership.
- A configurable `max_workers` (default 4) prevents unbounded process creation. When multiple table-capable cameras are enabled, each must explicitly declare `table_ids`; the worker passes those IDs to the pipeline so it loads only its owned tables.
- The existing `FrameSource` reconnect behavior remains responsible for retrying a disconnected live stream. Worker heartbeats report `camera_id`, `status`, `last_frame_at`, `fps`, and `error` to an isolated callback/console interface. No unsupported heartbeat event is sent to the backend.
- Added `--cameras-config` to `src/cv/main.py` to launch the supervisor.

## Example event

```json
{
  "camera_id": "wide",
  "track_id": 17,
  "event_type": "staff_table_visit",
  "table_id": "T1",
  "timestamp": "2026-12-08T12:00:03.000Z",
  "meta": {
    "table_id": "T1",
    "staff_track_id": 17,
    "started_at": "2026-12-08T12:00:00.000Z",
    "ended_at": "2026-12-08T12:00:03.000Z",
    "dwell_s": 3.0,
    "confidence": 0.93,
    "staff_source": "zone"
  }
}
```

## Commands

```bash
# Focused service + runner + existing table/room tests
python -m pytest tests/test_cv3_service.py tests/test_cv3_runner.py tests/test_cv3_tables.py tests/test_cv3_room_count.py -q

# Relevant CV-1/CV-2/CV-3 regression set
python -m pytest tests/test_cv1_behavior.py tests/test_cv1_staff_behavior.py tests/test_cv2_calibration.py tests/test_cv2_heatmap_plan.py tests/test_cv3_room_count.py tests/test_cv3_tables.py tests/test_cv3_service.py tests/test_cv3_runner.py tests/test_is_staff_propagation.py tests/test_staff_classifier.py -q

# Single-camera service monitoring
python src/cv/main.py --mode tables --source hall.mp4 --tables-file tables.json \
  --service-monitor --visit-min-s 2 --visit-max-s 120 --visit-debounce-s 10 \
  --show --events-file service_events.jsonl

# Multi-camera supervisor (edit sources and set enabled: true first)
python src/cv/main.py --cameras-config config/cameras.yaml
```

Install `PyYAML` in the project's environment if it is not already installed: `pip install pyyaml`.

## Test results in this environment

- Focused CV-3 suite: **76 passed**.
- Relevant CV-1/CV-2/CV-3 regression suite: **141 passed**.
- `compileall` for `src/cv` and the new tests: passed.
- Synthetic demonstration: one stationary staff visit produced one `staff_table_visit`; a moving pass-through produced zero events.
- Mock-worker demonstration: one worker failure/restart did not stop the other worker; backoff, retry limit, and shutdown behavior are covered by tests.

The full repository suite and live camera/model execution could not be verified in this container because project runtime dependencies are absent, including `psycopg`, `boxmot`, and `ultralytics`. The existing backend contract test also could not be collected here because `psycopg` is missing. No physical camera was available.

## Known limitations / coordination

1. Stopping is approximated from foot-point motion; a slow pass or prolonged stationary wait can still be ambiguous. Tune `stationary_speed` and dwell thresholds with real restaurant footage. Tracks first seen already inside a table are conservatively ignored until an outside-to-inside transition is observed.
2. A track ID change is treated as a new local track; there is no cross-camera identity matching.
3. A track that disappears is held for 1.5 seconds by default. If it does not return, a visit is closed only when enough stationary evidence was accumulated.
4. `staff_table_visit` backend/Kafka dispatch must remain disabled until Data-2 confirms the event schema and persistence handling.
5. Heartbeat delivery is currently an isolated callback/console interface; Data-2 must provide the backend contract before network dispatch is added.
6. Camera calibration and `plan_id` are validated when plan-space heatmap processing is enabled. Coordinate the exact calibration ownership with CV-2.
7. Multi-camera concurrency is limited by `max_workers`; actual model throughput and GPU/CPU capacity must be measured on deployment hardware.
