# What the dashboard needs from the backend

These are the items that cannot be solved in the frontend. Each one removes a limitation the dashboard has today.

## 1. Events: pagination and server-side totals
Today `GET /events` returns every event and the browser counts them (`src/lib/analytics.ts`), refreshed every 15 s. With weeks of data this gets slow.
- `GET /events?from&to&camera_id&limit=100&cursor=...` -> `{ items: [...], next_cursor, total }`
- `GET /stats/hourly?from&to&camera_id` -> `[{ hour: "ISO", entered, exited, peak }]`
- `GET /stats/summary?from&to&camera_id` -> `{ entered, exited, peak, avg_stay_minutes }`

## 2. Table history
The Tables page only knows what the dashboard watched since it was opened, so numbers reset on refresh.
- `GET /tables/history?from&to` -> `[{ table_id, occupied_since, freed_at, people_max }]` (one row per seating)

## 3. Settings stored on the server
Capacity, long-stay limit and alert rules are saved in each browser, so two screens can disagree.
- `GET /settings` and `PUT /settings` -> `{ capacity, long_stay_minutes, alerts: {...} }`

## 4. Authentication
- `POST /auth/login` -> token; every endpoint and `WS /ws/live?token=` checks it; roles: `manager` (settings) and `viewer`.
- Until then the dashboard can send a shared token (`VITE_API_TOKEN`), see README > Security.
- Camera snapshots and MJPEG streams are loaded by `<img>`/`<video>`, which cannot send an Authorization header: they need a signed URL or a cookie.

## 5. Branches
The branch selector was removed because the backend has no branch concept. When it does: `GET /branches` and a `branch_id` parameter on every endpoint.

## 6. Error reports from the browser (optional)
When `errorEndpoint` is set, the dashboard sends `POST /client-errors` with a JSON body (the content type is `text/plain` so no CORS preflight is needed: parse the body as JSON yourself):
`{ message, stack, where: "window"|"promise"|"boundary", page, version, build, commit, ua, ts }`. Store it or forward it to your logging tool. Reply `204`.
