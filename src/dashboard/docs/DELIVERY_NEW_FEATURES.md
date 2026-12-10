# New features: delivery notes (frontend)

## 1. Audit summary
See `NEW_FEATURES_AUDIT.md`. The architecture is unchanged: one React Query cache, one WebSocket (`connectLive` + `useLive`), one API client (`src/api/client.ts`). Nothing was rewritten; the existing pages, charts, i18n (EN/AR) and the blue theme are untouched.

## 2. Files
Created: `src/lib/service.ts` (normalizers, merge rules, camera state, WebSocket envelopes), `src/components/HeatmapModes.tsx`, `src/test/utils.tsx`, `src/lib/service.test.ts`, `src/components/service.dom.test.tsx`, `e2e/service.spec.ts`, `public/floorplans.json`, `docs/screenshots/`.
Modified: `src/types.ts` (service types), `src/api/client.ts` (typed, centralized requests), `src/hooks/useLive.ts` (alert / visit messages, resync), `src/lib/heatmap.ts` (`planOverlayStatus`), `src/components/{AlertsPage,ReservationsPage,CameraHealth,StaffVisits,PlanHeatmap}.tsx`, `src/app/Shell.tsx`, `src/styles.css` (status chips), `e2e/helpers.ts`, `package.json` (dev dependencies: jsdom, @testing-library/*).
Removed: `src/components/features.test.tsx` (its cases are covered, more strictly, by `service.dom.test.tsx`).

## 3. Pages and components
Reservations (list, filters, search, details, create, edit, cancel, status buttons); Service alerts + Detected staff-table visits (same page); Cameras page with read-only camera health; Heatmap page with two modes (Camera image / Floor plan).

## 4. API endpoints integrated
`GET/POST /reservations`, `GET /reservations/availability`, `PATCH /reservations/{id}`, `POST /reservations/{id}/cancel`; `GET /alerts`, `POST /alerts/{id}/acknowledge|resolve` (the answer is the updated alert, the card changes from it); `GET /cameras`; `GET /events` (staff_table_visit); `GET /heatmap?space=image|plan&plan_id&camera_id&from&to`; existing endpoints unchanged. Reservation date/status filters and the page size (`limit`, "Show more") are applied by the backend.

## 5. WebSocket events
Handled: `occupancy`, `room_count`, `table`, `forecast` (existing), `alert` (merged by id into the alerts list: no duplicate cards, never back to an older status), `table_service` / `staff_table_visit` (merged into today's visit lists, camera-filtered lists are refetched). After a reconnect alerts, visits, reservations, camera health and heatmaps are refetched, because messages sent while offline are lost.
Not sent by the backend today (so these poll): alert acknowledge/resolve (the UI updates from the POST answer; other screens see it on the next poll), reservations (15 s), camera health (10 s), heatmap (60 s). Nothing was invented: when Data-2 adds these messages only `parseServiceMessage` and `useLive` need a case.

## 6. Screenshots
Cannot be produced in the build sandbox (no browser). Run `SCREENSHOTS=1 npm run e2e`: it writes desktop and tablet pictures of Reservations, Alerts, Cameras and the floor-plan Heatmap to `docs/screenshots/`.

## 7. Image space vs plan space
Image space: cells are normalized to the camera frame; the canvas takes the snapshot's own aspect ratio and the grid covers the whole picture (unchanged). Plan space: the backend returns cells for one `plan_id` in the plan's grid (`grid`, `grid_cell_m`, `calibration_version`, `window_s`). The overlay is drawn over the floor-plan image, in the image's own proportions, only when (`planOverlayStatus`): the data is plan-space, belongs to the requested plan, has a calibration version, and the grid's w/h matches the image's w/h within 3 %. Otherwise a message says why and nothing is drawn (no claim of physical positions without calibration). Cameras are never merged in the browser: the "all cameras" view is whatever the backend aggregates per plan.

## 8. Tests
`npm run check` (typecheck + lint + 181 unit/component tests, 12 files) and `npm run build` pass. Case numbers of the task: API 1-5 `service.test.ts`; reservations 6-12, alerts 13-17, heatmap 18-21, cameras 22-23, WebSocket 24-27 in `service.dom.test.tsx` (jsdom, mocked fetch and a fake WebSocket, including reconnect with timers). Browser tests: `npm run e2e` (`e2e/service.spec.ts`, desktop and tablet).

## 9. Responsive check
`e2e/service.spec.ts` checks that Reservations and Alerts do not scroll sideways at 1366 px and 820 px (tablet), and the layout has a `max-width: 1024px` rule so action rows wrap. This was not run in the build sandbox: please run it once locally.

## 10. Known limitations / pending
- Not run against the live backend or a real browser yet (no browser in the sandbox): run `npm run e2e`, then try the pages with Data-2.
- `public/floorplans.json` is empty (`[]`): add `{ "id": "<plan slug>", "name": "...", "image": "/file.png" }` per plan, with the same `id` the CV sends as `plan_id`. Grid origin top-left is still an assumption to confirm with CV-2.
- The WS visit message carries no `camera_id`, so a live-added visit shows `-` as camera until the next refresh.
- `/events` is not paginated by the backend: visits of one day are fetched whole and paged on screen only. Alerts are fetched with `limit=500`.
- Alert evaluation (`POST /alerts/evaluate`) needs a scheduled caller on the backend.
- Camera enable/disable, restarting and editing are not offered: the backend has no such endpoints, the page is read-only.

## 11. Follow-up
- Demo mode (`VITE_USE_MOCK=true`) now has in-memory data for Reservations, Alerts, Staff visits, Cameras and the floor-plan Heatmap (`src/api/mockService.ts`, `public/demo-plan.svg`). With the real backend it is not used.
- Alerts, visits and reservations show the table name from `GET /tables` (the id while unknown).
- Screenshots (demo data, desktop) are in `docs/screenshots/`. Browser tests: 36 passed (fixed an ambiguous locator in `e2e/service.spec.ts`).
- Replaces the "not run in a browser" note above for demo mode and mocked-API browser tests; the live backend is still untested.
