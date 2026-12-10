/**
 * Demo data for the service pages (reservations, alerts, staff visits, cameras, floor plan), used only when config.useMock is on.
 * Kept in memory: a reload starts again. The rules (capacity, overlap, status changes) imitate the backend so the demo behaves
 * like it; with the real backend none of this runs.
 */
import { NEXT_STATUS } from "../lib/service";
import type { Availability, CameraInfo, FloorPlan, HeatmapData, Reservation, ReservationInput, ReservationQuery, ServiceAlert, StaffVisit } from "../types";
import { ApiError } from "./client";
import { MOCK_TABLES } from "./mock";

const MIN = 60_000;
const at = (minutes: number) => new Date(Date.now() + minutes * MIN).toISOString();
const ACTIVE = ["pending", "confirmed", "arrived", "seated"];

// ---- reservations
const booking = (id: number, name: string, table: string, party: number, start: number, status: string): Reservation => ({
  id, customer_name: name, customer_contact: null, table_id: table, party_size: party, start_at: at(start), end_at: at(start + 90),
  status, notes: null, created_at: at(-240), updated_at: at(-240),
});
const reservations: Reservation[] = [
  booking(1, "Demo guest A", "T4", 5, 60, "confirmed"),
  booking(2, "Demo guest B", "T2", 2, 180, "pending"),
  booking(3, "Demo guest C", "T7", 6, -20, "arrived"),
  booking(4, "Demo guest D", "T1", 3, -200, "completed"),
];

const seatsOf = (table: string) => MOCK_TABLES.find((t) => t.id === table)?.seats ?? null;
const overlaps = (table: string, start: string, end: string, excludeId?: number) =>
  reservations.some((r) => r.id !== excludeId && r.table_id === table && ACTIVE.includes(r.status) && r.start_at < end && r.end_at > start);

function check(r: Reservation) {
  const seats = seatsOf(r.table_id);
  if (seats === null) throw new ApiError(400, `Unknown table: ${r.table_id}`);
  if (r.party_size > seats) throw new ApiError(400, `Party size ${r.party_size} exceeds table capacity ${seats}`);
  if (!(r.end_at > r.start_at)) throw new ApiError(400, "end_at must be after start_at");
  if (ACTIVE.includes(r.status) && overlaps(r.table_id, r.start_at, r.end_at, r.id)) throw new ApiError(409, "An active reservation overlaps this time range");
}

export function mockReservations({ from, to, status, limit = 50 }: ReservationQuery): Reservation[] {
  return reservations
    .filter((r) => (!from || r.end_at >= from) && (!to || r.start_at <= to) && (!status || r.status === status))
    .sort((a, b) => b.start_at.localeCompare(a.start_at)).slice(0, limit).map((r) => ({ ...r }));
}
export function mockCreateReservation(body: ReservationInput): Reservation {
  const next: Reservation = {
    id: Math.max(0, ...reservations.map((r) => r.id)) + 1, customer_name: body.customer_name ?? null, customer_contact: body.customer_contact ?? null,
    table_id: body.table_id ?? "", party_size: body.party_size ?? 0, start_at: body.start_at ?? "", end_at: body.end_at ?? "",
    status: body.status ?? "confirmed", notes: body.notes ?? null, created_at: at(0), updated_at: at(0),
  };
  check(next);
  reservations.push(next);
  return { ...next };
}
export function mockUpdateReservation(id: number, body: ReservationInput): Reservation {
  const i = reservations.findIndex((r) => r.id === id);
  if (i === -1) throw new ApiError(404, `Reservation ${id} not found`);
  const before = reservations[i];
  if (body.status && body.status !== before.status && !NEXT_STATUS[before.status]?.includes(body.status))
    throw new ApiError(400, `Invalid status transition: ${before.status} -> ${body.status}`);
  const next = { ...before, ...body, updated_at: at(0) } as Reservation;
  // like the backend, a status change alone does not re-check the table
  if (["table_id", "party_size", "start_at", "end_at"].some((k) => k in body)) check(next);
  reservations[i] = next;
  return { ...next };
}
export function mockAvailability(p: { tableId: string; startAt: string; durationMin: number; excludeId?: number }): Availability {
  const end = new Date(Date.parse(p.startAt) + p.durationMin * MIN).toISOString();
  return { available: !overlaps(p.tableId, p.startAt, end, p.excludeId), capacity: seatsOf(p.tableId) };
}

// ---- alerts
const alert = (id: number, table: string, type: string, ago: number, threshold: number): ServiceAlert => ({
  id, table_id: table, session_id: 100 + id, alert_type: type, status: "open", created_at: at(-ago),
  acknowledged_at: null, resolved_at: null, metadata: { threshold_s: threshold, elapsed_s: threshold + ago * 60, people: 2 },
});
const alerts: ServiceAlert[] = [alert(1, "T3", "greeting_delay", 2, 300), alert(2, "T8", "no_service_attention", 6, 900), alert(3, "T10", "overstay", 11, 5400)];

export const mockAlerts = (): ServiceAlert[] => alerts.map((a) => ({ ...a }));
export function mockAlertAction(id: number, action: "acknowledge" | "resolve"): ServiceAlert {
  const a = alerts.find((x) => x.id === id);
  if (!a) throw new ApiError(404, `Alert ${id} not found`);
  if (action === "resolve") { a.status = "resolved"; a.resolved_at ??= at(0); }
  else if (a.status === "resolved") throw new ApiError(409, "Resolved alerts cannot be acknowledged");
  else { a.status = "acknowledged"; a.acknowledged_at ??= at(0); }
  return { ...a };
}

// ---- staff visits (only for today)
export function mockVisits(date: string, cameraId?: string): StaffVisit[] {
  if (date !== new Date().toLocaleDateString("en-CA") || (cameraId && cameraId !== "wide")) return [];
  const dayStart = new Date(`${date}T00:00:00`).getTime();
  return ["T1", "T6", "T3", "T9", "T1"].map((table, i) => {
    const start = Math.max(dayStart, Date.now() - (i + 1) * 9 * MIN);
    return {
      id: `demo-${i}`, camera_id: "wide", table_id: table, staff_track_id: 21 + (i % 3), started_at: new Date(start).toISOString(),
      ended_at: new Date(start + 40_000).toISOString(), dwell_s: 40, confidence: 0.82, staff_source: "demo",
    };
  });
}

// ---- cameras
export function mockCameras(): CameraInfo[] {
  const cam = (id: string, name: string, state: string, fps: number, error: string | null): CameraInfo => ({
    id, name, role: id, enabled: true, plan_id: "demo-hall", calibration_version: "demo",
    health: { state, status: state, last_frame_at: at(state === "stale" ? -3 : 0), fps, last_error: error, updated_at: at(0) },
  });
  return [cam("entrance", "Entrance", "online", 24, null), cam("exit", "Exit", "stale", 0, null), cam("wide", "Hall", "degraded", 9, "Low frame rate (demo)")];
}

// ---- floor plan
export const DEMO_PLAN: FloorPlan = { id: "demo-hall", name: "Demo hall", image: "/demo-plan.svg" };
export function mockPlanHeatmap(planId: string): HeatmapData {
  const w = 32, h = 18;
  const cells: [number, number, number][] = [];
  for (let x = 0; x < w; x++) for (let y = 0; y < h; y++) {
    const v = Math.round(MOCK_TABLES.reduce((sum, t) => {
      const cx = t.polygon.reduce((a, p) => a + p[0], 0) / t.polygon.length, cy = t.polygon.reduce((a, p) => a + p[1], 0) / t.polygon.length;
      return sum + 12 * Math.exp(-(((x + 0.5) / w - cx) ** 2 * 3 + ((y + 0.5) / h - cy) ** 2) / 0.004);
    }, 0));
    if (v > 0) cells.push([x, y, v]);
  }
  return {
    meta: { space: "plan", planId, gridCellM: 0.5, calibrationVersion: "demo", windowS: 60 },
    w, h, cells, max: Math.max(...cells.map((c) => c[2])), total: cells.reduce((a, c) => a + c[2], 0), windows: 1, dropped: 0,
  };
}
