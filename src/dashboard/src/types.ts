// Mirrors the backend contract (src/backend/app.py + db.py)
export type EventType = "enter" | "exit";

export interface CountEvent {
  id?: number;
  camera_id: string;
  track_id: number;
  event_type: EventType;
  timestamp: string; // ISO 8601
  meta: { frame?: number; anchor?: [number, number] } & Record<string, unknown>;
}

export interface Occupancy {
  current: number;
  entered: number;
  exited: number;
  updated_at?: string | null;
}

/** WebSocket /ws/live: three message types (all normalized in lib/normalize.ts before they reach the UI). */
export interface OccupancyMessage extends Occupancy { type: "occupancy" }
/** People currently visible by the hall camera (the "real" count, as opposed to the entrance-computed one). */
export interface RoomCountMessage { type: "room_count"; count: number; customers?: number; staff?: number; t: number /* epoch ms */ }
export interface TableMessage { type: "table"; tables: TableState[] }
/** Sent when new predictions are ready. With `hours` + `result` the cache is patched; without them the forecast is refetched. */
export interface ForecastMessage { type: "forecast"; hours?: number; result?: ForecastResult }
/** `alert`: a new or updated service alert (the backend sends the alert row itself). `visit`: from the `table_service` message. */
export interface AlertMessage { type: "alert"; alert: ServiceAlert }
export interface VisitMessage { type: "visit"; visit: StaffVisit }
export type LiveMessage = OccupancyMessage | RoomCountMessage | TableMessage | ForecastMessage | AlertMessage | VisitMessage;

export interface EventsQuery {
  from?: string;
  to?: string;
  cameraId?: string;
}

export type ConnectionStatus = "connecting" | "live" | "offline";
export type Preset = "today" | "24h" | "7d" | "all";

/** GET /tables: the geometry of one table. polygon points are normalized 0..1 (x right, y down) of the camera frame. */
export interface TableLayout {
  id: string;
  name: string;
  polygon: [number, number][];
}

/** GET /tables/status (and WS "table"): the live state of one table. */
export interface TableState {
  id: string;
  status: "free" | "occupied";
  people: number;
  since: string | null; // ISO time the table became occupied
}

/** Layout + state merged for rendering. "unknown" = layout loaded but the status endpoint failed. */
export interface TableView extends TableLayout {
  status: "free" | "occupied" | "unknown";
  people: number;
  since: string | null;
}

/**
 * One sample of the hall-camera people count.
 * `count` = everybody the camera sees; `customers` / `staff` are the split (absent while the CV still sends the old `people`-only event).
 */
export interface RoomCountPoint { t: number; count: number; customers?: number; staff?: number }

/** GET /forecast/occupancy?hours=N: one predicted hour. `t` is epoch ms (the API sends `ts` as ISO). */
export interface ForecastPoint { t: number; predicted: number; lower: number; upper: number }
export interface ForecastResult { points: ForecastPoint[]; /** true when the backend says the model ran on generated data, not real history */ synthetic: boolean }

/** GET /tables/wait-estimate */
export type Confidence = "high" | "medium" | "low";
export interface WaitEstimate {
  allBusy: boolean;
  /** null = all tables are busy but the backend has no estimate (no history). Never invented here. */
  waitMinutes: number | null;
  confidence: Confidence | null;
  sampleSize: number;
}

/** GET /heatmap: cells summed over the selected period. Cells are [x, y, value] on a w x h grid, only non-zero ones. */
export interface HeatmapMeta {
  space: "image" | "plan";
  planId?: string;
  gridCellM?: number;
  calibrationVersion?: string;
  windowS?: number;
}
export interface HeatmapData {
  /** absent on old responses, which are always image-space */
  meta?: HeatmapMeta;
  w: number; h: number;
  cells: [number, number, number][];
  max: number; total: number;
  /** how many 60 s snapshots were summed (0 when the backend sends pre-aggregated cells without saying) */
  windows: number;
  /** rows/cells that failed validation and were left out */
  dropped: number;
}
export interface HeatmapQuery { from: string; to: string; cameraId: string }

// ------------------------------------------------------------------ service features (Data-2 contracts, see src/backend/services/*.py)
export type AlertStatus = "open" | "acknowledged" | "resolved";
/** GET /alerts, POST /alerts/{id}/acknowledge|resolve, and the `alert` WebSocket message. */
export interface ServiceAlert {
  id: number; table_id: string; session_id: number | null; alert_type: string; status: AlertStatus; created_at: string;
  acknowledged_at: string | null; resolved_at: string | null; metadata: Record<string, unknown> | null;
}

export const RESERVATION_STATUSES = ["pending", "confirmed", "arrived", "seated", "completed", "cancelled", "no_show"] as const;
export type ReservationStatus = (typeof RESERVATION_STATUSES)[number];
/** GET /reservations. `status` stays a string so a status added by the backend later is shown, not dropped. */
export interface Reservation {
  id: number; customer_name: string | null; customer_contact: string | null; table_id: string; party_size: number;
  start_at: string; end_at: string; status: string; notes: string | null; created_at: string | null; updated_at: string | null;
}
/** Body of POST /reservations and PATCH /reservations/{id}. Every field of a PATCH is optional. */
export interface ReservationInput {
  customer_name?: string; customer_contact?: string | null; party_size?: number; table_id?: string;
  start_at?: string; end_at?: string; status?: string; notes?: string | null;
}
/** GET /reservations/availability */
export interface Availability { available: boolean; capacity: number | null }
export interface ReservationQuery { from?: string; to?: string; status?: string; limit?: number }

/** GET /cameras: `state` is the backend's verdict (online | offline | degraded | stale | unknown). Source URLs/credentials are never part of it. */
export interface CameraHealthInfo { state: string; status: string | null; last_frame_at: string | null; fps: number | null; last_error: string | null; updated_at: string | null }
export interface CameraInfo { id: string; name: string; role: string | null; enabled: boolean; plan_id: string | null; calibration_version: string | null; health: CameraHealthInfo | null }

/** A staff_table_visit event (GET /events + the `table_service` WebSocket message). A detection, not a confirmed order. */
export interface StaffVisit {
  id: string; camera_id: string | null; table_id: string; staff_track_id: number | null; started_at: string | null; ended_at: string | null;
  dwell_s: number | null; confidence: number | null; staff_source: string | null;
}

/** One entry of public/floorplans.json */
export interface FloorPlan { id: string; name: string; image: string }
