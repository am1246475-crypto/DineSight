import type { Page, Route } from "@playwright/test";

/**
 * Real-API mode for the browser tests: ?demo=0 switches the dashboard off the built-in simulator, and every call it then
 * makes to the backend address is answered here with whatever the test supplies. No backend or camera is needed, but the
 * dashboard runs its real fetch -> normalize -> render path (the simulator skips all of that).
 */
export const API = "http://localhost:8000";

/** A valid grey 16x9 PNG, used as the camera snapshot (16:9 like the real frames). */
// Buffer comes from Node (Playwright runs this file in Node); read through globalThis so no @types/node is needed
export const PNG = (globalThis as unknown as { Buffer: { from(s: string, enc: string): never } }).Buffer.from("iVBORw0KGgoAAAANSUhEUgAAABAAAAAJCAIAAAC0SDtlAAAAEUlEQVR4nGNoIBEwjGoYFBoAGJ/YAfh07lQAAAAASUVORK5CYII=", "base64");

export interface Fixture {
  forecast?: unknown | number;       // body, or an HTTP status to fail with
  waitEstimate?: unknown | number;
  heatmap?: unknown | number;
  snapshot?: "ok" | number;
  roomHistory?: unknown;
  tablesStatus?: unknown;
  alerts?: unknown;
  reservations?: unknown;
  cameras?: unknown;
  floorplans?: unknown;
  planHeatmap?: unknown | number;
}

export const HOUR = 3600_000;
const nextHour = () => Math.ceil(Date.now() / HOUR) * HOUR;
export const forecastBody = (n: number) =>
  Array.from({ length: n }, (_, i) => ({ ts: new Date(nextHour() + i * HOUR).toISOString(), predicted: 10 + i, lower: 6 + i, upper: 14 + i }));

export const requests: string[] = [];

export async function mockApi(page: Page, f: Fixture = {}) {
  requests.length = 0;
  const reply = (route: Route, v: unknown) =>
    typeof v === "number" ? route.fulfill({ status: v, contentType: "application/json", body: JSON.stringify({ detail: "boom" }) })
      : route.fulfill({ status: 200, contentType: "application/json", headers: { "access-control-allow-origin": "*" }, body: JSON.stringify(v) });
  // the floor-plan list is a static file of the dashboard itself, and its image is a 16:9 picture
  await page.route("**/floorplans.json", (route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(f.floorplans ?? []) }));
  await page.route("**/hall.png", (route) => route.fulfill({ status: 200, contentType: "image/png", body: PNG }));
  await page.route(`${API}/**`, async (route) => {
    const u = new URL(route.request().url());
    requests.push(u.pathname + u.search);
    const cors = { "access-control-allow-origin": "*" };
    switch (u.pathname) {
      case "/forecast/occupancy": return reply(route, f.forecast ?? forecastBody(+(u.searchParams.get("hours") ?? 3)));
      case "/tables/wait-estimate": return reply(route, f.waitEstimate ?? { all_busy: false, wait_minutes: 0, confidence: "high", sample_size: 0 });
      case "/heatmap": if (u.searchParams.get("space") === "plan") return reply(route, f.planHeatmap ?? { space: "plan", plan_id: "hall", grid_cell_m: 0.5, calibration_version: "v1", grid: [16, 9], window_s: 60, cells: [[2, 2, 4], [8, 4, 9]] });
        return reply(route, f.heatmap ?? { camera_id: u.searchParams.get("camera_id"), grid_w: 32, grid_h: 18, cells: [[3, 3, 5], [10, 8, 20]], snapshots_count: 6 });
      case "/room-count/history": return reply(route, f.roomHistory ?? [{ id: 1, camera_id: "wide", timestamp: new Date().toISOString(), people: 9, customer_count: 7, staff_count: 2 }]);
      case "/occupancy/current": return reply(route, { current: 9, entered: 30, exited: 21, in_room: 9 });
      case "/tables": return reply(route, []);
      case "/tables/status": return reply(route, f.tablesStatus ?? []);
      case "/events": return reply(route, []);
      case "/alerts": return reply(route, f.alerts ?? []);
      case "/reservations": return reply(route, f.reservations ?? []);
      case "/reservations/availability": return reply(route, { available: true, capacity: 4 });
      case "/cameras": return reply(route, f.cameras ?? []);
    }
    if (/^\/cameras\/[^/]+\/snapshot$/.test(u.pathname)) {
      return f.snapshot === undefined || f.snapshot === "ok" ? route.fulfill({ status: 200, contentType: "image/png", headers: cors, body: PNG })
        : route.fulfill({ status: f.snapshot, headers: cors, body: "" });
    }
    return route.fulfill({ status: 404, headers: cors, body: "" });
  });
}

/** ?demo=0 is remembered in localStorage, so it is enough to pass it on the first load. */
export const live = (hash: string) => `/?demo=0#/${hash}`;
