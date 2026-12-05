# Staff Classifier — Root-Cause Fix and Verification Report

Date: 2026-12-05
Module: `src/cv/staff.py`
Pipeline integration: `src/cv/main.py`, `src/cv/tracking.py`, `src/cv/counting.py`
Test files:
- `tests/test_staff_classifier.py` (17 tests)
- `tests/test_is_staff_propagation.py` (2 tests)

## Summary

| # | Checklist item | Status | Evidence |
|---|---|---|---|
| 1 | Staff classifier works without errors | PASS | 17 classifier tests + `staff.py --selftest` + real-video run |
| 2 | Staff Zone and Customer Zone are calibrated | NEEDS YOUR CAMERA | Zones are supported and tested with a sample; real coordinates must be drawn on the deployment camera |
| 3 | Classification stays stable after staff leaves the zone | PASS | sticky label + `test_staff_keeps_label_after_leaving_zone` + long-gap test |
| 4 | Customers are not easily classified as staff | PASS for the reproduced cases | customer-zone veto, contrastive gallery, achromatic guard, identity guard |
| 5 | Classification is tied to Track ID | PASS | state keyed by `track_id`; ReID/colour galleries cover new IDs |
| 6 | `is_staff` reaches CV-2 and CV-3 | PARTIAL / EXPLAINED | CV-3 receives it; enter/exit events carry `meta.is_staff`; CV-2 runs before classification by design |
| 7 | Pipeline tested on a real video | PASS for `tables.mp4` | 2 staff locks, customer queue stayed unclassified |
| 8 | Test results documented | PASS | this report |

## Root causes found after the first rewrite

The first rewrite fixed the obvious dwell/ratio problems, but four independent
failure paths remained. All four were reproduced with failing tests before the
fix.

### 1. The colour rule ignored the customer zone

`by_color` fired for anyone wearing the `--uniform` colour, even while standing
in the `--customer-zone`. Reproduced as: customer in the queue + red uniform
colour -> `is_staff=True`.

**Fix:** the colour rule now requires `not in_customer_zone`.

### 2. One-sided learned gallery (black-uniform cascade)

The learned gallery stored only staff appearances. A black uniform histogram is
almost identical for every black-clad person, so after one black-uniformed
staff member was confirmed, every black-clad customer matched with
`similarity = 1.0`. Reproduced as: black customer outside the zone ->
`is_staff=True`, source `learned`.

**Fix:** the classifier now also learns **customer negatives** from the
customer zone and requires

```text
staff_similarity - customer_similarity >= learn_margin
```

When staff and customers genuinely wear the same colour, the classifier
abstains instead of guessing.

### 3. Lifetime ratios inside the new learned/colour rules

`learn_ratio` and `color_ratio` were accumulated over the whole track lifetime.
This is the same bug the first rewrite fixed for the zone: once a track matched
for a few samples, it could never fall below the threshold again. Reproduced by
a track that changes from black to red: it stayed eligible for the learned
rule forever.

**Fix:**

- all colour/learned ratios are computed over a sliding `evidence_window_s`
  window (default 6 s), and
- the learned rule additionally requires the **current** EMA appearance to
  match (`similarity >= learn_similarity`).

### 4. Sticky re-latch defeated the identity guard

A track that had ever spent 3 s in the zone had `zone_s >= zone_dwell_s`
forever. After an identity release, the next frame re-latched from those old
zone seconds, so a customer who inherited a waiter's track id became staff
again.

**Fix:** after an explicit release, the zone rule requires **current** zone
evidence. Sticky behaviour is unchanged for tracks that were not released.

### 5. Achromatic colour transfer is inherently ambiguous

Black, white and grey uniforms have almost zero saturation; their HSV
histograms cannot separate staff from customers. Reproduced as: black staff in
the zone, then a black customer outside -> `is_staff=True` when no customer
zone was configured.

**Fix:** learned colour transfer for achromatic appearances is **off by
default** (`--staff-learn-achromatic` to opt in, only advisable together with a
customer zone). Black uniforms are still handled by:

1. the exclusive staff zone (`by_zone`),
2. the sticky label, and
3. the tracker's deep-ReID feature (`--with-reid`, opt-in because it is slower).

### 6. Tracker id swaps transferred the staff label

The classifier keys state by `track_id`. If CV-2 (or a merger) gives a
customer the id of a lost staff track, the customer inherited the sticky label.

**Fix:** every staff latch stores the track's deep-ReID feature. If the track's
feature later diverges below `identity_release_similarity` for
`identity_release_s` seconds, the label is released. A new track id whose
feature matches a staff feature inherits the label (`staff_source=identity`),
which also handles black uniforms across occlusions.

### 7. `--no-staff-sticky` did not reach CV-3

`TableMonitor` and `RoomCounter` kept their own `StaffMemory(sticky=True)`
regardless of the CLI flag, so a released track could remain staff in the
aggregate counts.

**Fix:** `main.py` now passes `sticky_staff=args.staff_sticky` to both
analyzers.

## How the decision now works

```text
zone dwell (exclusive staff zone, customer-zone veto)
  > identity (deep-ReID feature matches zone-confirmed staff)
  > uniform colour (calibrated HSV range)
  > learned colour (chromatic only, recent window, customer-negative margin)
```

Once staff, the label is sticky. It is released only when:

- `--no-staff-sticky` is used and the evidence has been absent for
  `--staff-release-after` seconds, or
- the same track id's deep-ReID feature shows a different person for
  `--staff-identity-release` seconds.

## Commands and results

Run from the repository root:

```bash
source .venv/bin/activate

python -m pytest -q
# 98 passed, 32 skipped

python src/cv/staff.py --selftest
# selftest OK
```

Targeted tests:

```text
tests/test_staff_classifier.py .................  (17 passed)
tests/test_is_staff_propagation.py ..             (2 passed)
```

New regression tests:

```text
test_uniform_colour_in_customer_zone_is_not_staff
test_black_customer_is_not_staff_after_black_staff_was_learned
test_achromatic_transfer_is_disabled_by_default
test_reid_feature_transfers_staff_label_to_new_track_id
test_reid_feature_does_not_transfer_to_a_different_person
test_sticky_staff_is_released_when_track_id_is_reused_by_another_person
```

## Real-video test

Source: `tables.mp4` (wide camera with two black-uniformed staff and customers)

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
[init] staff classifier active (zone=yes, customer_zone=yes, uniform=no, ...)
[staff] track 5: STAFF via zone (zone_s=3.0, zone_visits=1, ... neg=0.86, sat=21)
[staff] track 1: STAFF via zone (zone_s=3.0, zone_visits=1, ... neg=0.90, sat=21)
```

The `neg=0.86/0.90` values are the important part: the customers' appearance is
almost identical to the staff's black uniform, so the old learned rule would
have labelled every black-clad customer as staff. The new margin blocks that,
while the zone rule still locks both real staff members.

Visual check:

- staff behind the counter: orange `STAFF` boxes
- customers queuing in front of the counter: green boxes, no `STAFF` label
- the customer zone (cyan) and staff zone (yellow) were drawn at different places

## Data flow for `is_staff`

```text
CV-1 detect
  -> CV-2 Tracker.update()            outputs track_id + bbox + feature/feature_type
  -> staff_clf.update()               adds is_staff + staff_source + debug fields
  -> CV-3 ZoneCounter / TableMonitor / RoomCounter
  -> events
```

- `is_staff` is produced immediately after CV-2, so it is present in the track
  objects consumed by CV-3.
- CV-2 itself runs before classification, so its raw output cannot contain
  `is_staff`. It supplies the `track_id` and the deep-ReID feature.
- Enter/exit events carry `meta.is_staff`; table/room events are aggregate.
- `feature` is an additive field on tracker output. It does not change CV-1 or
  the CV-2 track id/bbox contract.

## Known limitations

1. **Zone calibration is camera-specific.** The example coordinates only work
   for `tables.mp4`.
2. **Identical clothing is fundamentally ambiguous** when only colour is
   available. The classifier now abstains (margin) instead of guessing; use the
   staff zone and/or ReID.
3. **A customer who stands inside the staff-only zone for the full dwell time**
   can still be classified as staff if no `--customer-zone` is configured. The
   zone should be an area customers never enter.
4. **New Track ID after a long occlusion** is handled by the deep-ReID feature
   and the learned gallery. If ReID is disabled and the uniform is achromatic,
   the person must re-enter the staff zone to be re-confirmed.
5. **ReID thresholds are conservative defaults.** Tune
   `--staff-identity-similarity` (default `0.72`) if a known returning staff
   member is missed.

## Recommended calibration steps

1. Save a still frame with `snapShot.py`.
2. Draw the staff-only area behind the counter/kitchen with
   `staff.py --draw-zone`.
3. Draw the customer queue separately and pass it as `--customer-zone`.
4. Run with `--show --staff-debug`.
5. Check:
   - staff turns orange in the zone and stays orange outside
   - customers in the queue stay green
   - `neg` is high when customers wear the same colour as staff (that is
     expected; the margin is what protects you)
6. Tuning:
   - staff missed in the zone: lower `--staff-zone-dwell` to `2`
   - customers misclassified: raise `--staff-zone-visits` to `2`, raise
     `--staff-learn-similarity` to `0.90`, or use `--no-staff-learn`
   - black customers misclassified without a customer zone: keep
     `--staff-learn-achromatic` off (default)
   - returning staff missed after occlusion: keep `--with-reid` on and lower
     `--staff-identity-similarity` slightly
