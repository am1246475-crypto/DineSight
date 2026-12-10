# DineSight Dashboard

React 18 + TypeScript + Vite + TanStack Query + Recharts.

## Scripts
    npm run dev        # development server
    npm run check      # typecheck + lint + unit tests (run before every pull request)
    npm run e2e        # Playwright browser tests against the built-in simulator
    npm run build      # production build into dist/ (do not commit dist/ or node_modules/)

## Addresses (hash routes)
The address bar holds the page and the shared filters, so refresh, Back/Forward and copied links all work:
`#/analytics?range=7d&cam=entrance`, `#/camera/entrance`, `#/events`. Logic: `src/lib/route.ts`, `src/hooks/useRoute.ts`.

## One build, many customers (config.json + Docker)
At start-up the dashboard reads `/config.json` and it overrides the `VITE_*` values, so the same build is installed for every customer:

    { "apiUrl": "https://api.customer.com", "errorEndpoint": "https://api.customer.com/client-errors",
      "cameras": [ { "id": "entrance", "name": "Entrance", "nameAr": "المدخل", "stream": "http://192.168.1.20:8084/entrance" } ] }

All keys are optional: `apiUrl`, `apiToken`, `showDemo`, `snapshotUrl`, `errorEndpoint`, `cameras`. A missing or broken file is ignored.

    docker compose up -d --build     # http://localhost:8080
The container (nginx) writes `config.json` from `DASHBOARD_API_URL`, `DASHBOARD_API_TOKEN`, `DASHBOARD_SNAPSHOT_URL`, `DASHBOARD_ERROR_ENDPOINT`, `DASHBOARD_SHOW_DEMO` and `DASHBOARD_CAMERAS` (a JSON array) each time it starts. See `docker-compose.yml`; `nginx.conf` has an optional `/api/` proxy block so the dashboard and the backend can share one address (`DASHBOARD_API_URL=/api`). Pass `--build-arg GIT_SHA=$(git rev-parse --short HEAD)` so the Settings page shows which build is installed.

## Settings page and error reports
- `#/settings`: capacity, long-stay limit, alert rules, sound, theme, language, and the installed version. Fields are validated and saved with one button. Values are stored in the browser (see `docs/BACKEND_REQUESTS.md` for server-side storage).
- Errors: every message is translated. If `errorEndpoint` is set, uncaught errors and page crashes are POSTed there (max 10 per page load, with version and build id). Leave it empty to switch reporting off.

## Security
- Use `https://` for `VITE_API_URL` in production (the WebSocket becomes `wss://` by itself).
- `VITE_API_TOKEN` (optional) is sent on every API call and on the WebSocket. It is readable in the built JavaScript, so it is a gate for casual visitors, not real authentication. User accounts and roles need a login endpoint in the backend: see `docs/BACKEND_REQUESTS.md`.
- Fonts are bundled (`@fontsource`), so the dashboard makes no request to Google and works on a closed network.

## Run (with the real backend)
    # 1) backend (from src/backend)
    uvicorn app:app --reload --port 8000
    # 2) dashboard (from src/dashboard)
    npm install
    cp .env.example .env.local
    npm run dev

No backend yet? Set `VITE_USE_MOCK=true` in `.env.local`.

## Contract notes
Matches `src/backend/app.py`: `GET /events` returns `{id, camera_id, track_id, event_type, timestamp, meta}`; `WS /ws/live` sends the current occupancy right after connect, then on every `POST /events`.

## Live dashboard contract (tables, room count, WebSocket)
The parsers in `src/lib/normalize.ts` accept the aliases shown in brackets, and drop malformed rows instead of crashing.

| Endpoint | Shape |
|---|---|
| `GET /tables` | `[{ "id": "T1", "name": "Table 1", "polygon": [[x,y], ...] }]`  x, y are 0..1 of the camera frame, at least 3 points  [`table_id`, `points`, `[{x,y}]`] |
| `GET /tables/status` | `[{ "table_id": "T1", "status": "occupied"/"free", "people_count": 3, "occupied_since": "ISO time" }]`  [`id`, `people`, `since`, or `duration_seconds` / `duration_minutes`] |
| `GET /room-count/history` | `[{ "timestamp": "ISO time", "count": 7 }]`  [`ts`, `room_count`, `[time, count]`] |
| `WS /ws/live` | `{type:"occupancy", current, entered, exited}`  entrance camera (computed)<br>`{type:"room_count", count, timestamp?}`  hall camera (what is really visible)<br>`{type:"table", table_id, status, people_count, occupied_since}` or `{type:"table", tables:[...]}` |

- `People Inside` = hall camera (`room_count`). `Entry Counter` = entrance camera (`occupancy.current`). The gap between them is shown under the cards.
- The table map is an SVG with the same aspect ratio as the camera frame (`config.frame`, 768x432 = 16:9), so polygons never drift when the window is resized. If your camera is not 16:9, change `config.frame`.
- `table` messages patch the cached `/tables/status` data directly; `room_count` messages are appended to the chart. After a reconnect everything is refetched.
- WebSocket reconnect: 1 s, 2 s, 4 s ... up to 15 s, with a countdown and a "Retry now" button.

## What the dashboard shows (all derived from the real backend data)
- Live occupancy + capacity gauge (capacity is saved in the browser), entered/exited, period peak, average stay, last update
- Occupancy curve and hourly traffic for the chosen range (today / 24h / 7 days / all) and camera
- Per-camera breakdown, and a map of where people cross the virtual line (`meta.anchor`)
- Counting-quality hints: exits > entries, tracks that cross the line 4+ times
- Events log: filter by type, search by track_id, pause refresh, export CSV

## Structure
- `src/App.tsx` only wires providers. `src/app/dashboard.tsx` holds the shared data (live counters, tables, notifications), `src/app/Shell.tsx` the sidebar, header and routing, `src/app/pages.ts` the page list, `src/pages/*` one file per page.
- `src/api/client.ts`: the only module that talks to the backend (HTTP + WebSocket with backoff)
- `src/api/mock.ts`: in-memory simulator of the same contract
- `src/lib/analytics.ts`: pure functions that turn the events list into charts/insights
- `src/lib/tables.ts`, `src/lib/normalize.ts`: table geometry, durations, payload parsing (unit-tested in `tables.test.ts`)
- `src/hooks/useLive.ts`: the single WebSocket; `useTables.ts` / `useRoomHistory.ts`: REST data
- `src/components/`: `OccupancyCards`, `TableMap` (SVG) + `TablesPanel` (map and list), `RoomCountChart`, `ConnectionBadge`, `States` (errors, skeletons)
- `src/config.ts`: frame size (768x432) and line position (0.25) used by the crossing map; match them to `cv/counting.py`

## Forecast, Wait Estimate, Heatmap, customers/staff (CV-2/CV-3, Data-1/Data-2 contracts)
All parsers live in `src/lib/normalize.ts` and `src/lib/heatmap.ts`, accept the common aliases, and drop malformed rows instead of crashing.

| Endpoint / message | Shape the dashboard expects |
|---|---|
| `GET /tables/wait-estimate` | `{ "all_busy": false, "wait_minutes": 0, "confidence": "high", "sample_size": 0 }`. When all busy and there is no history send `wait_minutes: null` (the card then says "No estimate yet"). `confidence: "low"` or `sample_size: 0` shows the warning. |
| `GET /forecast/occupancy?hours=1\|3\|6` | `[{ "ts": "...Z", "predicted": 15, "lower": 12, "upper": 18 }]`. Optional wrapper `{ "synthetic": true, "points": [...] }`: `synthetic` shows a "Synthetic data" banner so generated data is never read as real accuracy. |
| `GET /heatmap?from&to&camera_id` | Aggregated: `{ "grid": [32, 18], "cells": [[x, y, v], ...] }` (non-zero cells only). A bare list of 60 s snapshots `[{window_start, grid, cells}]` also works and is summed in the browser. `[]` = "nothing recorded". |
| camera snapshot | `GET /cameras/{camera_id}/snapshot` (image). Another route: set `VITE_SNAPSHOT_URL` (use `{camera_id}`). The picture must be the same frame the CV used (width 768, not cropped) so the grid lines up. |
| `WS room_count` | `{type:"room_count", data:{timestamp, meta:{customers, staff}}}` or flat `{customers, staff}`. The old `people`-only event still works (shown as customers, staff card says "not reported yet"). |
| `WS forecast` | `{type:"forecast"}` = refetch; `{type:"forecast", hours:3, points:[...]}` = patch that horizon. |
| `GET /room-count/history` | rows may now carry `customer_count` / `staff_count` (or `customers` / `staff`). |

- The Heatmap camera list is `src/cameras.ts`. The heatmap `camera_id` the CV sends (`hall` in the task) must match a camera `id` there (the current list uses `wide`).
- The Wait Estimate card refetches on every WebSocket `table` message (same mechanism as the table map) plus a 30 s poll.
- Demo states without a backend (`VITE_USE_MOCK=true`): add `?mock=busy` or `?mock=busy-high` to the URL to see the "all tables busy" wait estimate.
- Tests: `npm test` (contract parsers, heatmap math, chart data, and server-rendered states of the cards).

## Features

- **Design system.** `src/theme.css` is the single source of colours, type and shape (tokens at the top). Blue is the brand colour with a soft glow on selections only; green / amber / red are reserved for state. Font: Inter, with IBM Plex Sans Arabic for Arabic. The old per-version token overrides and the "v11 warm charcoal" block were removed from `styles.css`.
- **Overview.** One insight line (`Briefing`), then a KPI strip (`KpiStrip`): people inside with change vs 1 h ago and vs yesterday plus a sparkline, tables taken, average stay, wait for a table, peak in range. Comparisons are shown only when a sample from that time exists (`lib/kpi.ts`), never guessed.
- **Shared filters.** The range and camera filters live in the header and apply to Overview, Analytics and Events.
- **Notification center** (bell in the header). Alerts are edge-triggered (one per situation) and kept in the browser (last 100): table stays too long, near/at capacity, hall camera silent, live connection lost, optional entrance-vs-hall gap. Each rule can be switched off. Logic: `lib/notifications.ts`, `hooks/useNotifications.ts`.
- **Table analytics page.** Utilization, seatings, average / longest stay and turnover per table (`lib/tableAnalytics.ts`). There is no table-history endpoint, so it uses what the dashboard has watched since it was opened (the same memory as Replay). The memory now lives in `App` so it keeps recording on every page.
- **Command palette.** `Ctrl/Cmd + K` (physical key, works on an Arabic layout): go to any page, switch theme / language, presentation mode, exports, notifications.
- **Charts.** Peak marker, "compare with yesterday" line, one tooltip style, short animations, helpful empty states (`EmptyState`).
- **Shell.** Grouped, collapsible sidebar. Pages are separate chunks (loaded on first visit) and `ErrorBoundary` wraps each page so one failing widget does not blank the dashboard. A branch selector will come back when the backend has a branch concept.
- **Translation.** The remaining English-only text (KPI cards, charts, events log, feed, connection banner, alerts, toasts) is in `i18n/strings.ts`; times use the active locale; table text alignment follows the writing direction.
- **Tables refresh.** The table layout used to be cached for 5 minutes, so moving or adding tables did not show up. It is now re-checked every 20 s and on tab focus, and refetched at once when a WebSocket message names a table the map does not know.
- **PDF report.** Blue branding and an executive-summary paragraph.
- Tests: `npm test` (new: `lib/product.test.ts`, `components/product.test.tsx`).
- **Replay.** The scrubber under the floor (`hooks/useTableReplay.ts`) rewinds the tables. There is no table-history endpoint, so it remembers what the dashboard saw since it was opened (kept in the browser for up to 6 h). In the demo it starts with 3 h of generated history.
- **Demo scenario.** Open the page with `?demo=1`, or set `VITE_SHOW_DEMO=true` to show the button in the `More` menu (`?demo=0` turns it off). The choice is saved and overrides `VITE_USE_MOCK`. It plays a 6-minute "day": a lunch rush and a dinner rush (`scenarioLevel` in `api/mock.ts`), so tables fill and empty, the wait estimate appears, and the sentence on top changes.
- **Presentation mode.** `P` or the `Presentation` button: full screen, overview only, the screen stays awake, the cursor hides when idle, a big clock. `Esc` leaves.

## Floor-plan heatmap
List your floor plans in `public/floorplans.json` (`[{ "id": "hall", "name": "Hall", "image": "/hall.png" }]`, `id` = the `plan_id` the CV sends). Put the image next to it in `public/`. See `docs/DELIVERY_NEW_FEATURES.md`.
