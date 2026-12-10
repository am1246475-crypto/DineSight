import { afterEach, describe, expect, it, vi } from "vitest";
import { alertAction, api, createReservation, getAlerts, getAvailability, getCameras, getReservations, updateReservation } from "../api/client";
import { config } from "../config";
import { makeHeatmap, normalizeHeatmap, planOverlayStatus } from "./heatmap";
import { cameraDisplayState, dayBounds, mergeAlert, mergeVisit, nextStatuses, normalizeAlert, normalizeAlerts, normalizeCamera, normalizeCameras, normalizeFloorPlans, normalizeReservation, normalizeReservations, normalizeVisit, normalizeVisits, parseServiceMessage, safeError } from "./service";
import { json } from "../test/utils";

const alert = (o: Record<string, unknown> = {}) => ({ id: 1, table_id: "T1", session_id: 5, alert_type: "overstay", status: "open", created_at: "2026-12-10T08:00:00Z", acknowledged_at: null, resolved_at: null, metadata: { elapsed_s: 600 }, ...o });
const reservation = (o: Record<string, unknown> = {}) => ({ id: 3, customer_name: "Ada", customer_contact: "01", table_id: "T1", party_size: 2, start_at: "2026-12-10T18:00:00Z", end_at: "2026-12-10T19:00:00Z", status: "confirmed", notes: null, created_at: "2026-12-09T10:00:00Z", updated_at: "2026-12-09T10:00:00Z", ...o });
const camera = (o: Record<string, unknown> = {}) => ({ id: "wide", name: "Wide", role: "hall", enabled: true, plan_id: 1, plan_slug: "hall", calibration_version: "v2", created_at: "x", health: { status: "online", state: "online", last_frame_at: "2026-12-10T08:00:00Z", fps: 14.5, last_error: null, updated_at: new Date().toISOString() }, ...o });

const mock = config.useMock;
afterEach(() => { vi.unstubAllGlobals(); config.useMock = mock; });
const stub = (...answers: Response[]) => { config.useMock = false; const f = vi.fn(); answers.forEach((a) => f.mockResolvedValueOnce(a)); vi.stubGlobal("fetch", f); return f; };

describe("API requests use the right payloads", () => {
  it("creates and updates a reservation with the documented fields", async () => {
    const f = stub(json(reservation(), 201), json(reservation({ status: "arrived" })));
    const body = { customer_name: "Ada", party_size: 2, table_id: "T1", start_at: "2026-12-10T18:00:00.000Z", end_at: "2026-12-10T19:00:00.000Z" };
    expect((await createReservation(body))?.customer_name).toBe("Ada");
    expect(f.mock.calls[0][0]).toMatch(/\/reservations$/);
    expect(f.mock.calls[0][1]).toMatchObject({ method: "POST", body: JSON.stringify(body) });
    expect((await updateReservation(3, { status: "arrived" }))?.status).toBe("arrived");
    expect(f.mock.calls[1][0]).toMatch(/\/reservations\/3$/);
    expect(f.mock.calls[1][1]).toMatchObject({ method: "PATCH", body: '{"status":"arrived"}' });
  });
  it("sends reservation list filters and availability parameters", async () => {
    const f = stub(json([]), json({ available: true, capacity: 4 }));
    await getReservations({ from: "a", to: "b", status: "seated", limit: 100 });
    const u = new URL(String(f.mock.calls[0][0]));
    expect([u.searchParams.get("from"), u.searchParams.get("to"), u.searchParams.get("status"), u.searchParams.get("limit")]).toEqual(["a", "b", "seated", "100"]);
    expect(await getAvailability({ tableId: "T1", startAt: "s", durationMin: 60, excludeId: 3 })).toEqual({ available: true, capacity: 4 });
    const a = new URL(String(f.mock.calls[1][0]));
    expect([a.searchParams.get("table_id"), a.searchParams.get("duration_min"), a.searchParams.get("exclude_reservation_id")]).toEqual(["T1", "60", "3"]);
  });
  it("acknowledges and resolves alerts with POST and returns the updated alert", async () => {
    const f = stub(json(alert({ status: "acknowledged" })), json(alert({ status: "resolved" })));
    expect((await alertAction(1, "acknowledge"))?.status).toBe("acknowledged");
    expect((await alertAction(1, "resolve"))?.status).toBe("resolved");
    expect(f.mock.calls.map((c) => [c[0], c[1].method])).toEqual([[expect.stringMatching(/\/alerts\/1\/acknowledge$/), "POST"], [expect.stringMatching(/\/alerts\/1\/resolve$/), "POST"]]);
  });
  it("shows the backend's own message for conflicts", async () => {
    stub(json({ detail: "Table T1 is already booked" }, 409));
    await expect(api("/reservations", "POST", {})).rejects.toThrow("Table T1 is already booked");
  });
  it("rejects an answer that is not a list", async () => {
    stub(json({ oops: 1 }), json("x"));
    await expect(getAlerts()).rejects.toThrow("not a list");
    await expect(getCameras()).rejects.toThrow("not a list");
  });
});

describe("alerts", () => {
  it("normalizes a row and drops broken ones", () => {
    expect(normalizeAlert(alert())).toMatchObject({ id: 1, table_id: "T1", status: "open", session_id: 5 });
    expect(normalizeAlerts([alert(), { id: "x" }, null]).dropped).toBe(2);
  });
  it("nullable fields are handled", () => {
    expect(normalizeAlert(alert({ session_id: null, metadata: null }))).toMatchObject({ session_id: null, metadata: null });
  });
  it("one alert is one card: a repeated message does not add a second one", () => {
    const a = normalizeAlert(alert())!;
    const once = mergeAlert([], a);
    expect(mergeAlert(once, a)).toBe(once);
    expect(mergeAlert(once, { ...a }).length).toBe(1);
  });
  it("a late message never moves an alert back to an older status", () => {
    const resolved = normalizeAlert(alert({ status: "resolved" }))!;
    const list = mergeAlert([], resolved);
    expect(mergeAlert(list, normalizeAlert(alert({ status: "open" }))!)[0].status).toBe("resolved");
    expect(mergeAlert([normalizeAlert(alert())!], normalizeAlert(alert({ status: "acknowledged" }))!)[0].status).toBe("acknowledged");
  });
  it("newest first", () => {
    const l = mergeAlert(mergeAlert([], normalizeAlert(alert({ id: 1 }))!), normalizeAlert(alert({ id: 2, created_at: "2026-12-10T09:00:00Z" }))!);
    expect(l.map((a) => a.id)).toEqual([2, 1]);
  });
});

describe("reservations", () => {
  it("normalizes and keeps unknown statuses visible", () => {
    expect(normalizeReservation(reservation({ status: "waitlist" }))?.status).toBe("waitlist");
    expect(normalizeReservations([reservation(), { id: 1 }]).dropped).toBe(1);
  });
  it("nullable customer fields", () => {
    expect(normalizeReservation(reservation({ customer_name: null, customer_contact: null }))).toMatchObject({ customer_name: null, customer_contact: null });
  });
  it("shows only the status changes the backend allows", () => {
    expect(nextStatuses("pending")).toEqual(["confirmed", "cancelled"]);
    expect(nextStatuses("confirmed")).toContain("arrived");
    expect(nextStatuses("completed")).toEqual([]);
    expect(nextStatuses("no_show")).toEqual([]);
  });
  it("day filter becomes a local day range", () => {
    const b = dayBounds("2026-12-10")!;
    expect(Date.parse(b.to) - Date.parse(b.from)).toBe(86_400_000 - 1);
    expect(dayBounds("")).toBeNull();
  });
});

describe("cameras", () => {
  it("normalizes health and never copies source credentials", () => {
    const c = normalizeCamera(camera({ source: "rtsp://admin:pw@10.0.0.5/stream", rtsp_url: "rtsp://admin:pw@x" }))!;
    expect(JSON.stringify(c)).not.toContain("pw@");
    expect(c.health).toMatchObject({ state: "online", fps: 14.5 });
    expect(normalizeCameras([camera(), { name: "no id" }]).dropped).toBe(1);
  });
  it("a camera without health is unknown, not online", () => {
    expect(cameraDisplayState(normalizeCamera(camera({ health: null }))!)).toBe("unknown");
  });
  it("disabled wins, stale is not offline, degraded reads as unhealthy", () => {
    expect(cameraDisplayState(normalizeCamera(camera({ enabled: false }))!)).toBe("disabled");
    const h = (state: string, extra = {}) => normalizeCamera(camera({ health: { state, status: state, last_frame_at: null, fps: null, last_error: null, updated_at: new Date().toISOString(), ...extra } }))!;
    expect(cameraDisplayState(h("stale"))).toBe("stale");
    expect(cameraDisplayState(h("offline"))).toBe("offline");
    expect(cameraDisplayState(h("degraded"))).toBe("unhealthy");
  });
  it("an old report is shown as stale instead of claiming online", () => {
    const c = normalizeCamera(camera())!;
    expect(cameraDisplayState(c, Date.parse(c.health!.updated_at!) + 10 * 60_000)).toBe("stale");
  });
  it("masks credentials in errors", () => {
    expect(safeError("cannot open rtsp://admin:secret@10.0.0.5/live")).not.toContain("secret");
    expect(safeError(null)).toBeNull();
  });
});

describe("staff visits and WebSocket envelopes", () => {
  const ev = { id: 9, camera_id: "wide", track_id: 4, event_type: "staff_table_visit", timestamp: "2026-12-10T08:00:00Z", meta: { table_id: "T2", staff_track_id: 4, started_at: "2026-12-10T08:00:00Z", ended_at: "2026-12-10T08:01:00Z", dwell_s: 60, confidence: 0.9 } };
  it("reads a visit from an event", () => {
    expect(normalizeVisit(ev)).toMatchObject({ id: "9", table_id: "T2", staff_track_id: 4, dwell_s: 60, confidence: 0.9, camera_id: "wide" });
    expect(normalizeVisit({ ...ev, event_type: "enter" })).toBeNull();
    expect(normalizeVisits([ev, { event_type: "staff_table_visit", meta: {} }])).toHaveLength(1);
  });
  it("parses the table_service message and the alert message the backend sends", () => {
    const v = parseServiceMessage({ type: "table_service", event_type: "staff_table_visit", table_id: "T2", status: null, visit: { staff_track_id: 4, started_at: "2026-12-10T08:00:00Z", ended_at: null, dwell_s: null, confidence: null, staff_source: "uniform" } });
    expect(v).toMatchObject({ type: "visit", visit: { table_id: "T2", staff_source: "uniform" } });
    expect(parseServiceMessage({ type: "alert", ...alert() })).toMatchObject({ type: "alert", alert: { id: 1 } });
    expect(parseServiceMessage({ type: "alert" })).toBeNull();
    expect(parseServiceMessage({ type: "nope" })).toBeNull();
  });
  it("a repeated visit is not added twice", () => {
    const v = normalizeVisit(ev)!;
    const l = mergeVisit([], v);
    expect(mergeVisit(l, { ...v, id: "other" })).toBe(l);
  });
});

describe("floor plans and heatmaps", () => {
  const snap = (o: Record<string, unknown> = {}) => ({ space: "plan", plan_id: "hall", grid_cell_m: 0.5, calibration_version: "v2", grid: [16, 9], window_s: 60, cells: [[1, 1, 3]], ...o });
  it("reads plan-space metadata", () => {
    expect(normalizeHeatmap(snap())!.meta).toEqual({ space: "plan", planId: "hall", gridCellM: 0.5, calibrationVersion: "v2", windowS: 60 });
  });
  it("floor plan list ignores broken entries", () => {
    expect(normalizeFloorPlans([{ id: "hall", name: "Hall", image: "/hall.png" }, { id: "x" }, 5])).toEqual([{ id: "hall", name: "Hall", image: "/hall.png" }]);
    expect(normalizeFloorPlans("nope")).toEqual([]);
  });
  const hm = (o: Record<string, unknown> = {}) => normalizeHeatmap(snap(o))!;
  it("draws only an aligned, calibrated overlay of the requested plan", () => {
    expect(planOverlayStatus(hm(), "hall", 16 / 9)).toBe("ok");
    expect(planOverlayStatus(hm(), "hall", 1.01 * 16 / 9)).toBe("ok");
  });
  it("does not stretch: a different proportion is refused", () => {
    expect(planOverlayStatus(hm(), "hall", 4 / 3)).toBe("mismatch");
  });
  it("handles missing or invalid calibration and metadata safely", () => {
    expect(planOverlayStatus(hm({ calibration_version: undefined }), "hall", 16 / 9)).toBe("uncalibrated");
    expect(normalizeHeatmap(snap({ plan_id: undefined }))).toBeNull();
    expect(normalizeHeatmap(snap({ space: "sphere" }))).toBeNull();
    expect(planOverlayStatus(hm({ plan_id: "terrace" }), "hall", 16 / 9)).toBe("wrong-plan");
    expect(planOverlayStatus(normalizeHeatmap({ grid: [4, 2], cells: [[0, 0, 1]] })!, "hall", 2)).toBe("not-plan");
    expect(planOverlayStatus(hm(), "hall", undefined)).toBe("pending");
  });
  it("empty data is an empty state", () => {
    expect(planOverlayStatus(makeHeatmap(16, 9, []), "hall", 16 / 9)).toBe("empty");
    expect(planOverlayStatus(undefined, "hall", 16 / 9)).toBe("empty");
    expect(planOverlayStatus(normalizeHeatmap({ grid_w: 0, grid_h: 0, cells: [], snapshots_count: 0 })!, "hall", 2)).toBe("empty");
  });
  it("legacy image-space answers keep working", () => {
    const d = normalizeHeatmap({ grid: [32, 18], cells: [[0, 0, 2]] })!;
    expect(d).toMatchObject({ w: 32, h: 18, total: 2 });
    expect(d.meta).toBeUndefined();
  });
});
