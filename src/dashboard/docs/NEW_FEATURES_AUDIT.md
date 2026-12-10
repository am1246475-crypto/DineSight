# Frontend audit and contracts needed from Data-2

## Audit
1. Pages: overview, camera, tables, analytics, forecast, heatmap, events, status, settings (`src/app/pages.ts`, `src/components/`).
2. Endpoints: /occupancy/current, /events, /tables, /tables/status, /tables/wait-estimate, /room-count/history, /forecast/occupancy, /heatmap, /cameras/{id}/snapshot.
3. WebSocket: /ws/live with backoff reconnect (`src/api/client.ts`); messages occupancy, room_count, table.
4. Reusable: ApiError/http, normalizers, TanStack Query hooks, States, EmptyState, Toasts, NotificationCenter, camera config, i18n (ar/en).
5. Missing: reservations, service alerts, staff visits, camera health, floor-plan view.
6. To modify: types.ts, api/client.ts (http() is GET only), lib/normalize.ts, lib/route.ts, app/pages.ts, app/Shell.tsx, i18n, HeatmapPage.tsx.

## Needed from Data-2 (path, method, example JSON, errors)
- Reservations: list and filters, create, update, cancel, arrived, seated; table availability and capacity; conflict response body.
- Alerts: list, acknowledge, resolve (request bodies); WebSocket message; unique id.
- Staff visits: list with date, table, camera filters; meaning of "staff source".
- Cameras: list and health; status values; staleness threshold; WebSocket message.
- Floor plans: list, image URL, size; plan-space /heatmap example including grid, cell origin and window_s.
- Part F (real-time) requirements: the task text ends at its heading.
