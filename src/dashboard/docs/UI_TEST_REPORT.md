# UI testing report: Forecast, Wait Estimate, Heatmap, Occupancy

How to read the **Status** column:
- **Checked** = I ran it (typecheck, lint, or a script) and it passed.
- **Test written** = an automated test exists but has NOT been run yet. Run it and fill in the result.
- **Manual** = needs a person, a browser or a live backend. Fill in the result.

Commands (from `src/dashboard`):

    npm run check          # typecheck + lint + unit tests (vitest)
    npx playwright install chromium   # once
    npm run e2e            # browser tests (they answer the API themselves, no backend needed)

## Phase 5 checklist

| # | Item | How it is covered | Status | Result / date |
|---|------|-------------------|--------|---------------|
| 1 | Forecast with real API responses | `e2e/forecast.spec.ts` (answers `/forecast/occupancy` in the backend's real shape `[{ts, predicted, lower, upper}]`; checks `hours=1/3/6`, labels, error, empty). Unit: `contracts.test.ts` > normalizeForecast | Passed (e2e) | e2e 27/27 passed, 2026-12-03 |
| 1b | Forecast against the running backend | Open `#/forecast` with `VITE_USE_MOCK=false`; try 1h / 3h / 6h; stop the backend and check the error + Retry | Manual | **Passed** (2026-12-03): chart, prediction range and "predicted" label shown; 1h / 3h / 6h change the chart. Stopping the backend to see the error + Retry by hand was not done (covered by e2e) |
| 2 | Wait Estimate: free table | `e2e/wait-estimate.spec.ts` ("Available Now") | Passed (e2e) | e2e 27/27 passed, 2026-12-03 |
| 2 | Wait Estimate: all occupied, high / low confidence, null estimate, server error | same file | Passed (e2e) | e2e 27/27 passed, 2026-12-03 |
| 2b | Wait Estimate refreshes after a table changes | WebSocket `table` message invalidates the query (`useLive.ts`); poll every 30 s as backup. Steps: free → Available Now; both occupied → no estimate + low confidence; free again → back to Available Now with no reload | Manual (live backend) | **Passed** (2026-12-03): with all tables busy the card showed an estimate plus the low-confidence warning ("based on only 2 past sessions"); after `table_free` it changed to Available Now with no reload, and back after `table_occupied` |
| 3 | Heatmap: canvas, cells painted, `camera_id/from/to` sent | `e2e/heatmap.spec.ts` | Passed (e2e) | e2e 27/27 passed, 2026-12-03 |
| 3 | Heatmap: other camera, other period | `e2e/heatmap.spec.ts` | Passed (e2e) | e2e 27/27 passed, 2026-12-03 |
| 3 | Heatmap: empty period (backend answers grid 0x0) | `contracts.test.ts` + `e2e/heatmap.spec.ts`. **Bug fixed**: it used to show an error | Checked (logic script) + Passed (e2e) | e2e 27/27 passed, 2026-12-03 |
| 3b | Heatmap against the running backend | Camera "wide" with 6 seeded windows; move the slider; pick another camera | Manual | **Passed** (2026-12-03): coloured cells shown, slider changes the numbers, another camera shows the empty state |
| 3 | Heatmap grid aligned with the camera image | the stage takes the snapshot's own aspect ratio; e2e asserts 16:9 | Test written. Final check by eye with a real snapshot | Manual **TODO** |
| 3 | Heatmap background snapshot from the backend | needs `GET /cameras/{camera_id}/snapshot` on the backend, **which does not exist yet** (or set `snapshotUrl` in `public/config.json`). Until then the page shows "snapshot isn't available" and draws on a plain background | **Blocked (backend)** | |
| 4 | Customer / Staff counts | `e2e/occupancy.spec.ts` (new split, and old people-only sample). Unit: `contracts.test.ts` > room counts | Passed (e2e) | e2e 27/27 passed, 2026-12-03 |
| 4b | Customer / Staff counts against the running backend | After posting a `room_count` with customers 42 and staff 5, the Occupancy card should show 42 and 5 | Manual | **Passed** (2026-12-03) after a fix: Customers 42 and Staff 5 shown, "Updated 1 min ago". The first run exposed a bug (see 4c) |
| 4c | Hall total = customers + staff | The backend stores the old `people` field as the CUSTOMER count only. The dashboard used `people` as the hall total, so the entrance-vs-hall difference ignored staff (-34 instead of -39). **Bug fixed** in `readRoomCounts` (`src/lib/normalize.ts`): with a customer count present, total = customers + staff. New assertion with the real backend shape inside an existing test in `contracts.test.ts` | Passed (manual, real backend) | Difference showed -39 after the fix, 2026-12-03 |
| 5 | Responsive layout | phone-width (390 px) no-sideways-scroll tests for Forecast and Heatmap; CSS added at 560 px for the new components | Test written. Also look at it on a real phone and at 768 px | Manual **TODO** (390 / 768 px: Forecast, Heatmap, Overview) |
| 6 | Loading and error states | error + empty covered in e2e for all three. Loading skeletons: see each component | Passed (e2e) (error/empty), Manual (loading: throttle the network in DevTools, **TODO**) | e2e 27/27 passed, 2026-12-03 |
| 7 | Existing dashboard still works | `e2e/occupancy.spec.ts` last test, existing `navigation.spec.ts` and `settings.spec.ts` | Passed (e2e) / existing | e2e 27/27 passed, 2026-12-03 |

## What was actually run for this report

| Check | Result |
|-------|--------|
| `tsc --noEmit` (src) | passed |
| `eslint src` | passed |
| `e2e/*.ts` type check | passed |
| `normalizeHeatmap` empty-response fix (script that runs the real function) | passed |
| `vitest` (`npm test`, run by the project owner on Windows) | **passed: 107/107** (8 files), 2026-12-03 |
| Playwright (`npm run e2e`, run by the project owner on Windows) | **passed: 27/27**, 2026-12-03 (includes the 4 existing navigation/settings tests) |
| Real backend: data seeding | **done** (2026-12-03): `PUT /tables` saved 2 tables; 48 `room_count` events saved; 6 heatmap windows saved |
| Real backend: `GET /heatmap?camera_id=wide&from&to` | **passed** (2026-12-03): `grid_w 32`, `grid_h 18`, `snapshots_count 6` |
| Real backend: Wait Estimate in the browser (busy + estimate + low confidence, live refresh) | **passed** (2026-12-03) |
| Real backend: Forecast (1h / 3h / 6h) in the browser | **passed** (2026-12-03) |
| Real backend: Heatmap (cells, slider, other camera) in the browser | **passed** (2026-12-03) |
| Real backend: Customers / Staff in the browser | **passed** (2026-12-03): 42 / 5 shown; hall total fixed (see 4c) |
| `vitest` after the `readRoomCounts` fix (`npm test`, run by the project owner on Windows) | **passed: 107/107** (8 files), 2026-12-03 |

## Notes for the backend team

- `GET /cameras/{camera_id}/snapshot` does not exist yet, so the Heatmap has no camera background from the backend.
- The `people` field of `room_count` equals the customer count only; the total is `customer_count + staff_count`. The dashboard now uses the latter.
- The existing hall-camera readings (Nov 19-21) all have `staff_count = 0`: the real camera does not detect staff yet, so Staff shows 0 with real data.
- With an empty `restaurant_tables` list, `GET /tables/wait-estimate` answers `all_busy: false`, so the card would say "Available Now" with no tables at all.
- Forecast hours are computed in UTC, so peak hours can be shifted from local time.
