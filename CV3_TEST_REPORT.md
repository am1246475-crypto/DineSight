# CV-3 — Customer Counting & Table Occupancy: Test Report

## What was integrated

| File | Change |
|------|--------|
| `src/cv/room_count.py` | New CV-3 room counter: separates **customers** from **staff**, excludes staff from customer counts, emits `room_count` on change + reporting interval. Old main.py API is preserved. |
| `src/cv/tables.py` | New CV-3 table monitor: staff exclusion, `track_id` de-duplication, `table_occupied` / `table_free` without duplicates, full session tracking (`started_at`, `ended_at`, `session_duration_s`, `max_people`). |
| `src/cv/common.py` | Shared timestamp helpers, `StaffMemory` (sticky `is_staff`), Kafka / in-memory publishers. |
| `src/cv/main.py` | Small compatibility edits only: `free` status colour, room-count log line, and end-of-stream table-session flush. Heatmap code untouched. |
| `tests/test_cv3_room_count.py` | 14 room-counting tests. |
| `tests/test_cv3_tables.py` | 28 table-occupancy/session/regression tests. |
| `tests/test_cv3_backend_contract.py` | 2 tests validating CV-3 events against the existing backend `Event` schema. |

No backend database code and no frontend code were changed. The heatmap implementation was not modified.

## Event contract

The CV-3 fields required by the task are present. Two additive fields keep the
existing backend/DB contract working (`src/backend/app.py`, `src/backend/db.py`):

```jsonc
// room_count
{"camera_id":"wide","track_id":null,"event_type":"room_count","timestamp":"...",
 "meta":{"customers":8,"staff":3,"people":8}}   // people == customers (backend field)

// table_occupied
{"camera_id":"wide","track_id":null,"event_type":"table_occupied","table_id":"T1",
 "timestamp":"...","meta":{"table_id":"T1","people":2}}

// table_free
{"camera_id":"wide","track_id":null,"event_type":"table_free","table_id":"T1",
 "timestamp":"...","meta":{"table_id":"T1","people":0,
 "session_duration_s":1250,"max_people":4,"started_at":"...","ended_at":"..."}}
```

`meta.people` / `meta.table_id` are required by the current backend schema.
`meta.customers`, `meta.staff`, top-level `table_id`, and the session fields are
the CV-3 additions.

## Test execution

```text
$ .venv/bin/python -m pytest -q
64 passed, 4 warnings
```

New CV-3 tests: **44 passed** (14 room counting + 28 tables/sessions/regression + 2 backend contract).

Coverage maps directly to the task requirements:

**Room counting**
- one customer -> 1
- three customers + two staff -> `customers=3`, `staff=2`
- staff entering/leaving never changes the customer count
- customer entering/leaving updates the count
- missing / `None` / duplicate track ids handled safely
- no duplicate event while the count is unchanged
- heartbeat / reporting interval
- sticky staff label prevents classifier flicker
- room polygon filtering, Kafka publisher, event contract

**Table occupancy**
- free -> occupied emits exactly one event
- occupied -> free emits exactly one event
- repeated occupied frames emit no duplicates
- staff near a table never occupies it or inflates `people`
- multiple customers counted correctly; duplicate track ids counted once
- two tables operate independently
- walk-through does not open a session

**Table sessions**
- session starts at first customer presence
- duration is calculated correctly
- `max_people` updates during the session
- session state resets after `table_free`
- a new independent session starts when the table is occupied again
- short detection gaps / tracking loss do not immediately free the table
- end-of-stream `flush()` closes open sessions
- durations are identical for frame skips `1, 2, 5, 12` and for `12/24/30 fps`

**Regression**
- full existing suite still passes (CV-1 staff, CV-2 tracking/recovery, event validation)
- frame skipping does not break occupancy transitions
- tracking loss does not create incorrect free events

Per-module self-tests also pass:

```text
$ cd src/cv && python room_count.py --selftest   # selftest OK
$ cd src/cv && python tables.py --selftest       # selftest OK
```

## Real-video demonstration (`tables.mp4`)

### Table occupancy + sessions

```bash
cd src/cv
python main.py --mode tables --source ../../tables.mp4 \
  --tables-file ../../tables.json --camera-id wide \
  --frame-skip 10 --width 640 --conf 0.35 --imgsz 640 \
  --events-file /tmp/cv3_tables_events.jsonl \
  --out-video /tmp/cv3_tables_demo.avi
```

Result from the real video (1303 frames, 43 s):

```text
[event] table_occupied table=T1  people=1  (video 7.0s)
[event] table_occupied table=T3  people=2  (video 16.0s)
[event] table_free     table=T1  people=0  (video 29.7s)
[event] table_occupied table=T4  people=3  (video 37.7s)
[event] table_free     table=T3  duration=32s  max_people=2  (flush)
[event] table_free     table=T4  duration=11s  max_people=3  (flush)
[done] frames read=1303  tables occupied now=0/6  sent=0  rejected=0
```

No duplicate occupied/free events were produced.

### Customer vs staff room counting (CV-1 `is_staff` + CV-2 tracking)

```bash
cd src/cv
python main.py --mode room --source ../../tables.mp4 --camera-id wide \
  --frame-skip 10 --width 640 --conf 0.35 --imgsz 640 --count-interval 5 \
  --staff-zone "0.44,0.0;0.66,0.0;0.66,0.30;0.44,0.30" \
  --staff-min-seconds 1.5 \
  --events-file /tmp/cv3_room_events.jsonl
```

Selected real events:

```text
[event] room_count customers=5 staff=0  (video 9.7s)
[event] room_count customers=4 staff=1  (video 11.3s)
[event] room_count customers=2 staff=2  (video 15.3s)
[event] room_count customers=6 staff=1  (video 28.7s)
[event] room_count customers=5 staff=0  (video 35.0s)
```

Staff were kept in a separate field and never added to `customers`.

### Artifacts

- `cv3_demo/tables_events.jsonl` — real-video table events
- `cv3_demo/room_events.jsonl` — real-video room-count events
- `cv3_demo/tables_demo.avi` — annotated output video (10th frame, 640 px)
- `cv3_demo/tables_demo_frame.jpg` — annotated frame with occupied/free table overlays

## Reproduce everything

```bash
# all automated tests
.venv/bin/python -m pytest -q

# CV-3 only
.venv/bin/python -m pytest tests/test_cv3_room_count.py tests/test_cv3_tables.py \
  tests/test_cv3_backend_contract.py -q
```
