import { config, snapshotTemplate, wsUrl } from "../config";
import type { Availability, CameraInfo, ConnectionStatus, CountEvent, EventsQuery, FloorPlan, ForecastResult, HeatmapData, HeatmapQuery, LiveMessage, Occupancy, Reservation, ReservationInput, ReservationQuery, RoomCountPoint, ServiceAlert, StaffVisit, TableLayout, TableState, WaitEstimate } from "../types";
import { normalizeEvents, normalizeForecast, normalizeRoomHistory, normalizeTableLayout, normalizeTableStatus, normalizeWaitEstimate, parseLiveMessage, rec } from "../lib/normalize";
import { normalizeHeatmap } from "../lib/heatmap";
import { normalizeAlert, normalizeAlerts, normalizeAvailability, normalizeCameras, normalizeFloorPlans, normalizeReservation, normalizeReservations, normalizeVisits, parseServiceMessage } from "../lib/service";

export type { ServiceAlert } from "../types";
import { DEMO_PLAN, mockAlertAction, mockAlerts, mockAvailability, mockCameras, mockCreateReservation, mockPlanHeatmap, mockReservations, mockUpdateReservation, mockVisits } from "./mockService";
import { mockEvents, mockForecast, mockHeatmap, mockLive, mockOccupancy, mockRoomHistory, mockSnapshot, mockTableLayout, mockTableStatus, mockWaitEstimate } from "./mock";

export class ApiError extends Error {
  constructor(public status: number, message: string, public path = "") {
    super(message);
  }
}

async function http<T>(path: string, params?: URLSearchParams): Promise<T> {
  const qs = params && params.toString() ? `?${params}` : "";
  let res: Response;
  try {
    res = await fetch(`${config.apiUrl}${path}${qs}`, { headers: { Accept: "application/json", ...(config.apiToken ? { Authorization: `Bearer ${config.apiToken}` } : {}) } });
  } catch {
    throw new ApiError(0, "Cannot reach the server", path); // network down / CORS / backend not running
  }
  if (!res.ok) throw new ApiError(res.status, `${res.status} ${res.statusText}`, path);
  try { return (await res.json()) as T; }
  catch { throw new ApiError(res.status, "Response is not valid JSON", path); }
}

export const getOccupancy = async (): Promise<Occupancy> =>
  config.useMock ? mockOccupancy() : http<Occupancy>("/occupancy/current");

export const getEvents = async ({ from, to, cameraId }: EventsQuery = {}): Promise<CountEvent[]> => {
  if (config.useMock) return mockEvents({ from, to, cameraId });
  const p = new URLSearchParams();
  if (from) p.set("from", from);
  if (to) p.set("to", to);
  if (cameraId) p.set("camera_id", cameraId);
  const raw = await http<unknown>("/events", p);
  if (!Array.isArray(raw)) throw new ApiError(500, "Unexpected /events response (not a list)", "/events");
  const { events, dropped } = normalizeEvents(raw);
  if (dropped) console.warn(`[api] dropped ${dropped} malformed event(s) from /events`);
  return events;
};

/** GET /tables: table polygons (normalized 0..1). */
export const getTableLayout = async (): Promise<TableLayout[]> => {
  if (config.useMock) return mockTableLayout();
  const { tables, dropped } = normalizeTableLayout(await http<unknown>("/tables"));
  if (dropped) console.warn(`[api] dropped ${dropped} malformed table(s) from /tables`);
  return tables;
};

/** GET /tables/status: occupied / free, people and since when. */
export const getTableStatus = async (): Promise<TableState[]> => {
  if (config.useMock) return mockTableStatus();
  const { states, dropped } = normalizeTableStatus(await http<unknown>("/tables/status"));
  if (dropped) console.warn(`[api] dropped ${dropped} malformed row(s) from /tables/status`);
  return states;
};

/** GET /room-count/history: people count seen by the hall camera over time. */
export const getRoomHistory = async (cameraId?: string): Promise<RoomCountPoint[]> => {
  if (config.useMock) return mockRoomHistory();
  const { points, dropped } = normalizeRoomHistory(await http<unknown>("/room-count/history", cameraId ? new URLSearchParams({ camera_id: cameraId }) : undefined));
  if (dropped) console.warn(`[api] dropped ${dropped} malformed sample(s) from /room-count/history`);
  return points;
};

/** GET /forecast/occupancy?hours=N: predicted people per hour with lower/upper bounds. */
export const getForecast = async (hours: number): Promise<ForecastResult> => {
  if (config.useMock) return mockForecast(hours);
  const raw = await http<unknown>("/forecast/occupancy", new URLSearchParams({ hours: String(hours) }));
  if (!Array.isArray(raw) && Object.keys(rec(raw)).length === 0) throw new ApiError(500, "Unexpected /forecast/occupancy response", "/forecast/occupancy");
  const { result, dropped } = normalizeForecast(raw);
  if (dropped) console.warn(`[api] dropped ${dropped} malformed point(s) from /forecast/occupancy`);
  return result;
};

/** GET /tables/wait-estimate: is a table free, and if not, how long until one is. */
export const getWaitEstimate = async (): Promise<WaitEstimate> => {
  if (config.useMock) return mockWaitEstimate();
  const est = normalizeWaitEstimate(await http<unknown>("/tables/wait-estimate"));
  if (!est) throw new ApiError(500, "Unexpected /tables/wait-estimate response", "/tables/wait-estimate");
  return est;
};

/** GET /heatmap?from&to&camera_id: visit counts per grid cell, summed over the period. */
export const getHeatmap = async ({ from, to, cameraId }: HeatmapQuery): Promise<HeatmapData> => {
  if (config.useMock) return mockHeatmap({ from, to, cameraId });
  const p = new URLSearchParams({ from, to, camera_id: cameraId, space: "image" });
  const data = normalizeHeatmap(await http<unknown>("/heatmap", p));
  if (!data) throw new ApiError(500, "Unexpected /heatmap response", "/heatmap");
  if (data.dropped) console.warn(`[api] dropped ${data.dropped} invalid heatmap cell(s)/window(s)`);
  return data;
};

/** URL of the clean background frame of a camera (CV-1 snapshot.py saves one per camera). Used by the Heatmap canvas. */
export const getSnapshotUrl = (cameraId: string): string =>
  config.useMock ? mockSnapshot() : snapshotTemplate().replace("{camera_id}", encodeURIComponent(cameraId));

export interface LiveConnection {
  close: () => void;
  /** Skip the backoff wait and reconnect right now ("Retry now" button). */
  reconnect: () => void;
}

/**
 * Single entry point for live data: mock, or WebSocket /ws/live with automatic reconnect
 * (exponential backoff 1s, 2s, 4s ... capped at 15s, with a little jitter).
 * onRetry(attempt, delayMs) tells the UI when the next attempt is coming so it can show a countdown.
 */
export function connectLive(
  onMsg: (m: LiveMessage) => void,
  onStatus: (s: ConnectionStatus) => void,
  onRetry?: (attempt: number, delayMs: number) => void,
): LiveConnection {
  if (config.useMock) {
    onStatus("live");
    return { close: mockLive(onMsg), reconnect: () => {} };
  }
  let ws: WebSocket | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let attempt = 0;
  let closed = false;

  const detach = (s?: WebSocket) => { if (s) { s.onopen = s.onmessage = s.onclose = s.onerror = null; } };

  const open = () => {
    clearTimeout(timer);
    detach(ws);
    try { ws?.close(); } catch { /* already closed */ }
    onStatus("connecting");
    // browsers cannot set headers on a WebSocket, so the token goes in the query string
    const sock = new WebSocket(`${wsUrl("/ws/live")}${config.apiToken ? `?token=${encodeURIComponent(config.apiToken)}` : ""}`);
    ws = sock;
    sock.onopen = () => {
      // messages sent while disconnected are lost, so refetch what depends on them
      attempt = 0; onStatus("live");
    };
    sock.onmessage = (e) => {
      try {
        const raw = JSON.parse(e.data);
        const m = parseLiveMessage(raw) ?? parseServiceMessage(raw);
        if (m) onMsg(m);
      } catch { /* ignore malformed frames */ }
    };
    sock.onerror = () => { /* a close event always follows; reconnect is handled there */ };
    sock.onclose = () => {
      if (closed || ws !== sock) return;
      onStatus("offline");
      const delay = Math.min(1000 * 2 ** attempt, 15_000) + Math.random() * 400;
      attempt++;
      onRetry?.(attempt, delay);
      timer = setTimeout(open, delay);
    };
  };
  open();
  return {
    close: () => { closed = true; clearTimeout(timer); detach(ws); ws?.close(); },
    reconnect: () => { if (!closed) { attempt = 0; open(); } },
  };
}

/** JSON request that surfaces the backend's own `detail` message (conflicts, capacity, invalid transitions). */
export async function api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${config.apiUrl}${path}`, {
      method, body: body === undefined ? undefined : JSON.stringify(body),
      headers: { Accept: "application/json", ...(body === undefined ? {} : { "Content-Type": "application/json" }), ...(config.apiToken ? { Authorization: `Bearer ${config.apiToken}` } : {}) },
    });
  } catch { throw new ApiError(0, "Cannot reach the server", path); }
  const json = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, typeof json?.detail === "string" ? json.detail : `${res.status} ${res.statusText}`, path);
  return json as T;
}

const query = (o: Record<string, string | number | undefined>) => new URLSearchParams(Object.entries(o).filter((e): e is [string, string | number] => e[1] !== undefined && e[1] !== "").map(([k, v]) => [k, String(v)]));

// ---- alerts
/** GET /alerts */
export async function getAlerts(limit = 500): Promise<ServiceAlert[]> {
  if (config.useMock) return mockAlerts();
  const raw = await http<unknown>("/alerts", new URLSearchParams({ limit: String(limit) }));
  if (!Array.isArray(raw)) throw new ApiError(500, "Unexpected /alerts response (not a list)", "/alerts");
  const { alerts, dropped } = normalizeAlerts(raw);
  if (dropped) console.warn(`[api] dropped ${dropped} malformed alert(s) from /alerts`);
  return alerts;
}
/** POST /alerts/{id}/acknowledge | resolve: returns the updated alert (the backend answers with it) so the UI can update without a refetch. */
export async function alertAction(id: number, action: "acknowledge" | "resolve"): Promise<ServiceAlert | null> {
  if (config.useMock) return mockAlertAction(id, action);
  return normalizeAlert(await api<unknown>(`/alerts/${id}/${action}`, "POST"));
}

// ---- reservations
/** GET /reservations: filters are applied by the backend; `limit` grows with "Show more". */
export async function getReservations({ from, to, status, limit = 50 }: ReservationQuery = {}): Promise<Reservation[]> {
  if (config.useMock) return mockReservations({ from, to, status, limit });
  const raw = await http<unknown>("/reservations", query({ from, to, status, limit }));
  if (!Array.isArray(raw)) throw new ApiError(500, "Unexpected /reservations response (not a list)", "/reservations");
  const { reservations, dropped } = normalizeReservations(raw);
  if (dropped) console.warn(`[api] dropped ${dropped} malformed reservation(s) from /reservations`);
  return reservations;
}
export const createReservation = async (body: ReservationInput): Promise<Reservation | null> =>
  config.useMock ? mockCreateReservation(body) : normalizeReservation(await api<unknown>("/reservations", "POST", body));
export const updateReservation = async (id: number, body: ReservationInput): Promise<Reservation | null> =>
  config.useMock ? mockUpdateReservation(id, body) : normalizeReservation(await api<unknown>(`/reservations/${id}`, "PATCH", body));
export const cancelReservation = async (id: number): Promise<Reservation | null> =>
  config.useMock ? mockUpdateReservation(id, { status: "cancelled" }) : normalizeReservation(await api<unknown>(`/reservations/${id}/cancel`, "POST"));
/** GET /reservations/availability (`excludeId` = the reservation being edited, so it does not conflict with itself) */
export async function getAvailability(p: { tableId: string; startAt: string; durationMin: number; excludeId?: number }): Promise<Availability> {
  if (config.useMock) return mockAvailability(p);
  return normalizeAvailability(await api<unknown>(`/reservations/availability?${query({ table_id: p.tableId, start_at: p.startAt, duration_min: p.durationMin, exclude_reservation_id: p.excludeId })}`));
}

// ---- cameras
/** GET /cameras */
export async function getCameras(): Promise<CameraInfo[]> {
  if (config.useMock) return mockCameras();
  const raw = await http<unknown>("/cameras");
  if (!Array.isArray(raw)) throw new ApiError(500, "Unexpected /cameras response (not a list)", "/cameras");
  const { cameras, dropped } = normalizeCameras(raw);
  if (dropped) console.warn(`[api] dropped ${dropped} malformed camera(s) from /cameras`);
  return cameras;
}

// ---- staff visits (the backend exposes them as events of type staff_table_visit)
export async function getStaffVisits({ date, cameraId }: { date: string; cameraId?: string }): Promise<StaffVisit[]> {
  if (config.useMock) return mockVisits(date, cameraId);
  const from = new Date(`${date}T00:00:00`);
  const raw = await http<unknown>("/events", query({ from: from.toISOString(), to: new Date(from.getTime() + 86_400_000 - 1).toISOString(), camera_id: cameraId }));
  if (!Array.isArray(raw)) throw new ApiError(500, "Unexpected /events response (not a list)", "/events");
  return normalizeVisits(raw.filter((e) => e?.event_type === "staff_table_visit"));
}

// ---- floor plans
/** public/floorplans.json: [{ id, name, image }]. A missing file is "no plans configured", not an error. */
export async function getFloorPlans(): Promise<FloorPlan[]> {
  if (config.useMock) return [DEMO_PLAN];
  let res: Response;
  try { res = await fetch("/floorplans.json", { headers: { Accept: "application/json" } }); } catch { return []; }
  if (!res.ok) return [];
  return normalizeFloorPlans(await res.json().catch(() => []));
}
/** GET /heatmap?space=plan&plan_id=...: the backend sums per plan; the frontend never merges cameras itself. */
export async function getPlanHeatmap({ planId, from, to, cameraId }: { planId: string; from: string; to: string; cameraId?: string }): Promise<HeatmapData> {
  if (config.useMock) return mockPlanHeatmap(planId);
  const data = normalizeHeatmap(await api<unknown>(`/heatmap?${query({ space: "plan", plan_id: planId, from, to, camera_id: cameraId })}`));
  if (!data) throw new ApiError(500, "Invalid heatmap metadata", "/heatmap");
  return data;
}
