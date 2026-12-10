import { RESERVATION_STATUSES, type LiveMessage, type Availability, type CameraInfo, type FloorPlan, type Reservation, type ServiceAlert, type StaffVisit } from "../types";
import { num, rec } from "./normalize";

const str = (v: unknown): string | null => (typeof v === "string" && v !== "" ? v : null);
const iso = (v: unknown): string | null => { const s = str(v); return s && Number.isFinite(Date.parse(s)) ? s : null; };
const list = (raw: unknown): unknown[] => (Array.isArray(raw) ? raw : []);

// ------------------------------------------------------------------ alerts
const ALERT_RANK = { open: 0, acknowledged: 1, resolved: 2 } as const;

export function normalizeAlert(raw: unknown): ServiceAlert | null {
  const r = rec(raw);
  const id = num(r.id), table = r.table_id == null ? null : String(r.table_id), created = iso(r.created_at);
  if (id === undefined || !Number.isInteger(id) || !table || !created || typeof r.alert_type !== "string") return null;
  const status = r.status === "acknowledged" || r.status === "resolved" ? r.status : "open";
  return {
    id, table_id: table, session_id: num(r.session_id) ?? null, alert_type: r.alert_type, status, created_at: created,
    acknowledged_at: iso(r.acknowledged_at), resolved_at: iso(r.resolved_at),
    metadata: r.metadata && typeof r.metadata === "object" && !Array.isArray(r.metadata) ? (r.metadata as Record<string, unknown>) : null,
  };
}
export function normalizeAlerts(raw: unknown): { alerts: ServiceAlert[]; dropped: number } {
  const alerts: ServiceAlert[] = [];
  let dropped = 0;
  for (const x of list(raw)) { const a = normalizeAlert(x); if (a) alerts.push(a); else dropped++; }
  return { alerts: mergeAlerts([], alerts), dropped };
}
/** An alert never moves backwards (resolved -> open): a late or repeated message must not undo a newer state. */
export const isNewerOrSame = (next: ServiceAlert, prev: ServiceAlert) => ALERT_RANK[next.status] >= ALERT_RANK[prev.status];
/** Inserts or updates one alert by id (no duplicate cards), newest first. Returns the same array when nothing changed. */
export function mergeAlert(list: ServiceAlert[], a: ServiceAlert): ServiceAlert[] {
  const i = list.findIndex((x) => x.id === a.id);
  if (i === -1) return [a, ...list].sort((x, y) => Date.parse(y.created_at) - Date.parse(x.created_at));
  if (!isNewerOrSame(a, list[i]) || JSON.stringify(list[i]) === JSON.stringify(a)) return list;
  const copy = list.slice();
  copy[i] = a;
  return copy;
}
export const mergeAlerts = (list: ServiceAlert[], more: ServiceAlert[]) => more.reduce(mergeAlert, list);

// ------------------------------------------------------------------ reservations
export function normalizeReservation(raw: unknown): Reservation | null {
  const r = rec(raw);
  const id = num(r.id), party = num(r.party_size), start = iso(r.start_at), end = iso(r.end_at);
  if (id === undefined || party === undefined || !start || !end || r.table_id == null || typeof r.status !== "string") return null;
  return {
    id, customer_name: str(r.customer_name), customer_contact: str(r.customer_contact), table_id: String(r.table_id), party_size: party,
    start_at: start, end_at: end, status: r.status, notes: str(r.notes), created_at: iso(r.created_at), updated_at: iso(r.updated_at),
  };
}
export function normalizeReservations(raw: unknown): { reservations: Reservation[]; dropped: number } {
  const reservations: Reservation[] = [];
  let dropped = 0;
  for (const x of list(raw)) { const v = normalizeReservation(x); if (v) reservations.push(v); else dropped++; }
  return { reservations, dropped };
}
export function normalizeAvailability(raw: unknown): Availability {
  const r = rec(raw);
  return { available: r.available === true, capacity: num(r.capacity) ?? null };
}
/** mirrors the backend's allowed transitions (src/backend/services/reservations.py); the backend stays the judge */
export const NEXT_STATUS: Record<string, string[]> = {
  pending: ["confirmed", "cancelled"], confirmed: ["arrived", "seated", "completed", "no_show", "cancelled"],
  arrived: ["seated", "completed", "no_show", "cancelled"], seated: ["completed", "cancelled"],
};
export const nextStatuses = (s: string): string[] => NEXT_STATUS[s] ?? [];
export const isKnownReservationStatus = (s: string) => (RESERVATION_STATUSES as readonly string[]).includes(s);
/** local calendar day -> ISO bounds for ?from&to */
export function dayBounds(date: string): { from: string; to: string } | null {
  const d = new Date(`${date}T00:00:00`);
  if (!date || !Number.isFinite(d.getTime())) return null;
  return { from: d.toISOString(), to: new Date(d.getTime() + 86_400_000 - 1).toISOString() };
}

// ------------------------------------------------------------------ cameras
export function normalizeCamera(raw: unknown): CameraInfo | null {
  const r = rec(raw);
  if (typeof r.id !== "string" || !r.id) return null;
  // only whitelisted fields are copied: whatever else the backend sends (source URLs, credentials) never reaches the UI
  const h = r.health && typeof r.health === "object" ? rec(r.health) : null;
  const status = str(h?.status);
  const state = str(h?.state) ?? status ?? "unknown";
  return {
    id: r.id, name: str(r.name) ?? r.id, role: str(r.role), enabled: r.enabled !== false, plan_id: str(r.plan_slug) ?? str(r.plan_id), calibration_version: str(r.calibration_version),
    health: h ? { state, status, last_frame_at: iso(h.last_frame_at), fps: num(h.fps) ?? null, last_error: str(h.last_error), updated_at: iso(h.updated_at) } : null,
  };
}
export function normalizeCameras(raw: unknown): { cameras: CameraInfo[]; dropped: number } {
  const cameras: CameraInfo[] = [];
  let dropped = 0;
  for (const x of list(raw)) { const c = normalizeCamera(x); if (c) cameras.push(c); else dropped++; }
  return { cameras, dropped };
}
export type CameraDisplayState = "online" | "offline" | "unhealthy" | "disabled" | "stale" | "unknown";
/**
 * What to show for a camera. "stale" (backend: last frame older than its limit) is NOT the same as "offline" (the worker reported a failure),
 * and a report that itself is very old (updated_at) also reads as stale: we do not know, so we do not claim offline or online.
 */
export function cameraDisplayState(c: CameraInfo, now = Date.now(), reportMaxAgeMs = 120_000): CameraDisplayState {
  if (!c.enabled) return "disabled";
  const s = c.health?.state ?? "unknown";
  const age = c.health?.updated_at ? now - Date.parse(c.health.updated_at) : undefined;
  if (s === "online" && age !== undefined && age > reportMaxAgeMs) return "stale";
  if (s === "online" || s === "offline" || s === "stale" || s === "unknown") return s;
  if (s === "degraded" || s === "unhealthy") return "unhealthy";
  return "unknown";
}
/** error text for display: URLs with credentials are masked and nothing is exposed beyond a short line */
export const safeError = (e: string | null) => (e ? e.replace(/\/\/[^/\s@]*@/g, "//***@").replace(/(rtsp|rtmp|https?):\/\/\S+/gi, "$1://***").slice(0, 200) : null);

// ------------------------------------------------------------------ staff visits (from /events and the table_service message)
export function normalizeVisit(raw: unknown): StaffVisit | null {
  const r = rec(raw);
  if (r.event_type !== undefined && r.event_type !== "staff_table_visit") return null;
  const meta = rec(r.meta);
  const table = r.table_id ?? meta.table_id;
  if (table == null || table === "") return null;
  const started = iso(meta.started_at ?? r.started_at ?? r.timestamp);
  const track = num(meta.staff_track_id ?? r.staff_track_id ?? r.track_id) ?? null;
  const id = r.id != null ? String(r.id) : `${table}|${track}|${started}`; // WebSocket messages carry no id
  return {
    id, camera_id: str(r.camera_id), table_id: String(table), staff_track_id: track, started_at: started, ended_at: iso(meta.ended_at ?? r.ended_at),
    dwell_s: num(meta.dwell_s ?? r.dwell_s) ?? null, confidence: num(meta.confidence ?? r.confidence) ?? null, staff_source: str(meta.staff_source ?? r.staff_source),
  };
}
export function normalizeVisits(raw: unknown): StaffVisit[] {
  return list(raw).map(normalizeVisit).filter((v): v is StaffVisit => v !== null)
    .sort((a, b) => Date.parse(b.started_at ?? "") - Date.parse(a.started_at ?? ""));
}
/** a repeated visit (same id, or the same table + staff track + start) is one record */
export function mergeVisit(list: StaffVisit[], v: StaffVisit): StaffVisit[] {
  const dup = list.some((x) => x.id === v.id || (x.table_id === v.table_id && x.staff_track_id === v.staff_track_id && x.started_at === v.started_at && v.started_at !== null));
  return dup ? list : [v, ...list];
}

// ------------------------------------------------------------------ floor plans
export function normalizeFloorPlans(raw: unknown): FloorPlan[] {
  return list(raw).flatMap((x) => {
    const r = rec(x);
    return typeof r.id === "string" && r.id && typeof r.image === "string" && r.image ? [{ id: r.id, name: str(r.name) ?? r.id, image: r.image }] : [];
  });
}

// ------------------------------------------------------------------ WebSocket envelopes the backend really sends (src/backend/app.py, routes/alerts.py)
/** {type:"alert", ...alert row} and {type:"table_service", event_type:"staff_table_visit", table_id, visit:{...}}. Anything else (or malformed) is null. */
export function parseServiceMessage(raw: unknown): LiveMessage | null {
  const r = rec(raw);
  if (r.type === "alert") { const alert = normalizeAlert(r); return alert ? { type: "alert", alert } : null; }
  if (r.type === "table_service" && r.event_type === "staff_table_visit") {
    const visit = normalizeVisit({ table_id: r.table_id, ...rec(r.visit) });
    return visit ? { type: "visit", visit } : null;
  }
  return null;
}
