# Staff Classifier — Test and Verification Report

Date: 2026-12-01
Module: `src/cv/staff.py`
Pipeline integration: `src/cv/main.py`
Test files:
- `tests/test_staff_classifier.py` (11 tests)
- `tests/test_is_staff_propagation.py` (2 tests)
- `tests/test_event_validation.py` (5 existing tests)

## Summary

| # | Checklist item | Status | Evidence |
|---|---|---|---|
| 1 | Staff classifier works without errors | PASS | 11 classifier tests + `staff.py --selftest` + real-video run |
| 2 | Staff Zone and Customer Zone are calibrated | NEEDS YOUR CAMERA | Zones are supported and tested with a sample; real coordinates must be drawn on the deployment camera |
| 3 | Classification stays stable after staff leaves the zone | PASS | `test_staff_keeps_label_after_leaving_zone`, `test_staff_label_survives_a_long_track_gap` |
| 4 | Customers are not easily classified as staff | PASS, with caveat | customer-zone tests + patterned-colour test + real-video visual check |
| 5 | Classification is tied to Track ID | PASS | classifier state is keyed by `track_id`; learned gallery covers new IDs |
| 6 | `is_staff` reaches CV-2 and CV-3 | PARTIAL / EXPLAINED | CV-3 receives it and enter/exit events now include `meta.is_staff`; CV-2 runs before classification and cannot contain it by design |
| 7 | Pipeline tested on a real video | PASS for `tables.mp4` | 2 staff locks, customer queue stayed unclassified |
| 8 | Test results documented | PASS | this report |

## Commands and results

Run from the repository root:

```bash
source .venv/bin/activate

python -m pytest -q
# 18 passed

python src/cv/staff.py --selftest
# selftest OK
```

Targeted classifier test output:

```text
tests/test_staff_classifier.py::test_staff_keeps_label_after_leaving_zone PASSED
tests/test_staff_classifier.py::test_staff_label_survives_a_long_track_gap PASSED
tests/test_staff_classifier.py::test_customer_queuing_at_counter_is_not_staff PASSED
tests/test_staff_classifier.py::test_customer_briefly_passing_through_zone_is_not_staff PASSED
tests/test_staff_classifier.py::test_staff_standing_in_zone_is_staff PASSED
tests/test_staff_classifier.py::test_solid_uniform_outside_zone_is_staff PASSED
tests/test_staff_classifier.py::test_scattered_uniform_colour_on_customer_is_not_staff PASSED
tests/test_staff_classifier.py::test_staff_uniform_learned_from_zone_is_transferred_to_new_track PASSED
tests/test_staff_classifier.py::test_learned_uniform_does_not_catch_a_differently_coloured_customer PASSED
tests/test_staff_classifier.py::test_non_sticky_releases_staff_after_leaving_zone PASSED
tests/test_staff_classifier.py::test_nothing_is_decided_before_min_seconds PASSED
```

CV-3 propagation tests:

```text
tests/test_is_staff_propagation.py::test_enter_event_keeps_is_staff PASSED
tests/test_is_staff_propagation.py::test_exit_event_keeps_customer_status PASSED
```

## Real-video test

Source: `tables.mp4` (the wide camera with two black-uniformed staff and customers)

Command used:

```bash
cd src/cv
python main.py \
  --source ../../tables.mp4 \
  --mode room \
  --width 640 \
  --frame-skip 15 \
  --staff-zone "0.47,0.0;0.69,0.0;0.69,0.24;0.47,0.24" \
  --customer-zone "0.47,0.24;0.72,0.24;0.72,0.38;0.47,0.38" \
  --staff-debug \
  --events-file ""
```

Observed:

```text
[init] staff classifier active (... zone=yes, customer_zone=yes, sticky=yes, learn=yes)
[staff] track 5: STAFF via zone (zone_s=3.0, zone_visits=1, ...)
[staff] track 1: STAFF via zone (zone_s=3.0, zone_visits=1, ...)
[done] frames read=1303
```

Visual check from the annotated output:

- staff behind the counter: orange `STAFF` boxes
- customers queuing in front of the counter: green boxes, no `STAFF` label
- the customer zone (cyan) and staff zone (yellow) were drawn at different places

This confirms the main scenario on real footage. It does not replace calibration on the actual deployment camera.

## Data flow for `is_staff`

Pipeline order:

```text
CV-1 detect
  -> CV-2 Tracker.update()            outputs track_id + bbox
  -> staff_clf.update()               adds is_staff to each track
  -> CV-3 ZoneCounter / TableMonitor / RoomCounter
  -> events
```

What this means:

- `is_staff` is produced immediately after CV-2, so it is present in the track objects consumed by CV-3.
- CV-2 itself (the tracker) runs before classification, so its raw output cannot contain `is_staff`. It supplies the `track_id` that the classifier uses.
- Enter/exit events now carry `meta.is_staff`, so the flag also reaches the event/backend layer.
- Table and room events are aggregate events, so a single `is_staff` value does not apply to them. They could be extended with `staff_people` / `customer_people` counts if required.

## Known limitations

1. **Zone calibration is camera-specific.** The example coordinates in this report only work for `tables.mp4`.
2. **Black uniforms are handled by appearance learning, not by an HSV hue range.** A customer wearing exactly the same plain black clothing can still be a false positive.
3. **A customer who stands inside the staff-only zone for the full dwell time can still be classified as staff** if no `--customer-zone` is configured. The zone should be an area customers never enter.
4. **A new Track ID after a long occlusion** is handled by the learned gallery, not by the Track ID itself. If the person looks different (lighting, jacket, angle), recognition can fail.

## Recommended calibration steps

1. Save a still frame with `snapShot.py`.
2. Draw the staff-only area behind the counter/kitchen with `staff.py --draw-zone`.
3. Draw the customer queue separately and pass it as `--customer-zone`.
4. Run with `--show --staff-debug`.
5. Check:
   - staff turns orange in the zone and stays orange outside
   - customers in the queue stay green
   - no customer reaches the `[staff]` debug line
6. If needed:
   - staff missed: lower `--staff-zone-dwell` to `2` or `--staff-learn-similarity` to `0.82`
   - customers misclassified: raise `--staff-zone-visits` to `2`, raise similarity to `0.90`, or use `--no-staff-learn`
