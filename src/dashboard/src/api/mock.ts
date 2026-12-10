import { config } from "../config";
import type { CountEvent, EventsQuery, EventType, ForecastResult, HeatmapData, LiveMessage, Occupancy, RoomCountPoint, TableLayout, TableState, WaitEstimate } from "../types";
import { centroid } from "../lib/tables";
import { makeHeatmap } from "../lib/heatmap";

const state = { entered: 0, exited: 0, events: [] as CountEvent[] }; // events: newest first
const inside: number[] = [];
let seq = 0, tid = 0;

const makeEvent = (type: EventType, at: number): CountEvent => {
  let track: number;
  if (type === "enter") { track = ++tid; inside.push(track); }
  else track = inside.length ? inside.splice(Math.floor(Math.random() * inside.length), 1)[0] : ++tid;
  const { w, h } = config.frame;
  return {
    id: ++seq,
    camera_id: Math.random() < 0.85 ? "entrance" : "exit",
    track_id: track,
    event_type: type,
    timestamp: new Date(at).toISOString(),
    meta: { frame: Math.floor(at / 40) % 100000,
            anchor: [Math.round(w * config.lineX + (Math.random() - 0.5) * 30), Math.round(h * (0.35 + Math.random() * 0.6))] },
  };
};

function record(type: EventType, at: number) {
  state.events.unshift(makeEvent(type, at));
  if (type === "enter") state.entered++;
  else state.exited++;
}

(function seed() {
  const now = Date.now(), span = 14 * 3600_000;
  let t = now - span;
  while (t < now - 60_000) {
    t += Math.random() * (span / 150) * 2;
    const run = state.entered - state.exited;
    record(run <= 0 || Math.random() < 0.56 ? "enter" : "exit", Math.min(t, now - 30_000));
  }
})();

export const mockOccupancy = (): Occupancy => ({
  current: Math.max(state.entered - state.exited, 0), entered: state.entered, exited: state.exited,
  updated_at: state.events[0]?.timestamp ?? null,
});

export const mockEvents = ({ from, to, cameraId }: EventsQuery): CountEvent[] =>
  state.events.filter((e) =>
    (!cameraId || e.camera_id === cameraId) && (!from || e.timestamp >= from) && (!to || e.timestamp <= to));

// ---- hall camera room count (what is really visible inside; drifts away from the entrance count on purpose)
let drift = 2;
const roomNow = () => Math.max(0, mockOccupancy().current - drift);
let staffNow = 3; // staff on the floor, changes slowly like a real shift
const split = (total: number, staff: number) => { const st = Math.min(staff, total); return { count: total, customers: total - st, staff: st }; };
const roomHist: RoomCountPoint[] = [];
(function seedRoom() {
  const now = Date.now();
  let v = 4;
  for (let t = now - 3 * 3600_000; t < now; t += 60_000) {
    v = Math.max(0, Math.min(16, v + Math.round((Math.random() - 0.46) * 3)));
    roomHist.push({ t, ...split(v, 2 + (Math.floor(t / 3600_000) % 2)) });
  }
})();
export const mockRoomHistory = (): RoomCountPoint[] => roomHist.map((p) => ({ ...p }));

// ---- tables: polygons are normalized 0..1 of the 16:9 camera frame
type P = [number, number];
const rect = (cx: number, cy: number, w: number, h: number): P[] =>
  [[cx - w / 2, cy - h / 2], [cx + w / 2, cy - h / 2], [cx + w / 2, cy + h / 2], [cx - w / 2, cy + h / 2]];
const ngon = (cx: number, cy: number, r: number, n: number, rot = 0): P[] =>
  Array.from({ length: n }, (_, i) => {
    const a = rot + (i / n) * Math.PI * 2;
    return [cx + Math.cos(a) * r * (9 / 16), cy + Math.sin(a) * r] as P; // x radius is smaller: the frame is wider than tall
  });

export const MOCK_TABLES: { id: string; name: string; polygon: P[]; seats: number }[] = [
  { id: "T1", name: "Table 1", polygon: ngon(0.12, 0.2, 0.1, 8), seats: 4 },
  { id: "T2", name: "Table 2", polygon: ngon(0.3, 0.2, 0.1, 8), seats: 4 },
  { id: "T3", name: "Table 3", polygon: rect(0.5, 0.2, 0.15, 0.17), seats: 4 },
  { id: "T4", name: "Table 4", polygon: rect(0.72, 0.2, 0.2, 0.16), seats: 6 },
  { id: "T5", name: "Table 5", polygon: rect(0.92, 0.22, 0.11, 0.2), seats: 2 },
  { id: "T6", name: "Table 6", polygon: rect(0.14, 0.52, 0.15, 0.17), seats: 4 },
  { id: "T7", name: "Table 7", polygon: rect(0.36, 0.52, 0.2, 0.16), seats: 6 },
  { id: "T8", name: "Table 8", polygon: ngon(0.6, 0.52, 0.11, 6, Math.PI / 6), seats: 4 },
  { id: "T9", name: "Table 9", polygon: ngon(0.82, 0.54, 0.1, 8), seats: 4 },
  { id: "T10", name: "Table 10", polygon: rect(0.2, 0.84, 0.2, 0.15), seats: 6 },
  { id: "T11", name: "Table 11", polygon: [[0.46, 0.76], [0.62, 0.78], [0.6, 0.93], [0.44, 0.92]], seats: 4 },
  { id: "T12", name: "Table 12", polygon: [[0.74, 0.77], [0.9, 0.75], [0.92, 0.92], [0.76, 0.94]], seats: 4 },
];
// ---- the "day at the restaurant" scenario: a 6-minute loop with a lunch rush and a dinner rush.
// Tables fill and empty to follow this curve, so the briefing line, alerts, wait estimate and forecast all change during a demo.
const LOOP_MS = 6 * 60_000;
const bump = (x: number, c: number, w: number) => Math.exp(-(((x - c) / w) ** 2));
/** Target share of busy tables (0..1) at a moment of the loop. */
export const scenarioLevel = (at: number): number => {
  const p = (at % LOOP_MS) / LOOP_MS;
  return Math.max(0.1, Math.min(0.97, 0.16 + 0.8 * bump(p, 0.3, 0.13) + 0.65 * bump(p, 0.76, 0.11)));
};
const occupy = (seats: number, at: number): TableState => {
  // a quarter of the parties arrived a while ago, so some stays are already long
  const ago = Math.random() < 0.25 ? (30 + Math.floor(Math.random() * 60)) * 60_000 : Math.floor(Math.random() * 20) * 60_000;
  return { id: "", status: "occupied", people: 1 + Math.floor(Math.random() * seats), since: new Date(at - ago).toISOString() };
};
const tState = new Map<string, TableState>(MOCK_TABLES.map((t) => [t.id, { id: t.id, status: "free", people: 0, since: null } as TableState]));
(function seedTables() {
  const now = Date.now();
  const want = Math.round(scenarioLevel(now) * MOCK_TABLES.length);
  [...MOCK_TABLES].sort(() => Math.random() - 0.5).slice(0, want).forEach((t) => tState.set(t.id, { ...occupy(t.seats, now), id: t.id }));
})();

export const mockTableLayout = (): TableLayout[] => MOCK_TABLES.map(({ id, name, polygon }) => ({ id, name, polygon }));
export const mockTableStatus = (): TableState[] => [...tState.values()].map((s) => ({ ...s }));

/** Moves the tables one step toward the scenario level. Returns the tables that changed (0, 1 or 2). */
function stepTables(): TableState[] {
  const now = Date.now();
  const target = scenarioLevel(now);
  const list = (status: TableState["status"]) => [...tState.values()].filter((s) => s.status === status);
  const frac = list("occupied").length / MOCK_TABLES.length;
  const out: TableState[] = [];
  const open = () => {
    const free = list("free");
    if (!free.length) return;
    const pick = free[Math.floor(Math.random() * free.length)];
    const seats = MOCK_TABLES.find((m) => m.id === pick.id)?.seats ?? 4;
    const next = { ...occupy(seats, now), id: pick.id };
    tState.set(pick.id, next); out.push(next);
  };
  const close = () => {
    const busy = list("occupied");
    if (!busy.length) return;
    // the longest stays leave first
    const oldest = [...busy].sort((a, b) => Date.parse(a.since ?? "") - Date.parse(b.since ?? ""))[Math.random() < 0.7 ? 0 : Math.floor(Math.random() * busy.length)];
    const next: TableState = { id: oldest.id, status: "free", people: 0, since: null };
    tState.set(oldest.id, next); out.push(next);
  };
  if (frac < target - 0.04) { open(); if (frac < target - 0.2) open(); }
  else if (frac > target + 0.04) { close(); if (frac > target + 0.2) close(); }
  else if (Math.random() < 0.3) (Math.random() < 0.5 ? open : close)();
  return out;
}

/** A few hours of past table states that follow the same scenario, so the replay slider has something to show in a demo. */
export function mockTableHistory(hours = 3): { t: number; states: TableState[] }[] {
  const end = Date.now(), step = 3 * 60_000;
  const open = new Map<string, TableState>();
  const out: { t: number; states: TableState[] }[] = [];
  // the scenario loop is 6 minutes, so stretch it: one simulated step = one point of a slower daily curve
  for (let t = end - hours * 3600_000; t < end - 60_000; t += step) {
    const day = (t % (hours * 3600_000)) / (hours * 3600_000);
    const target = Math.max(0.1, Math.min(0.97, 0.18 + 0.78 * bump(day, 0.28, 0.14) + 0.6 * bump(day, 0.78, 0.12)));
    const want = Math.round(target * MOCK_TABLES.length);
    while (open.size > want) { const k = [...open.keys()][Math.floor(Math.random() * open.size)]; open.delete(k); }
    while (open.size < want) {
      const free = MOCK_TABLES.filter((m) => !open.has(m.id));
      if (!free.length) break;
      const m = free[Math.floor(Math.random() * free.length)];
      open.set(m.id, { id: m.id, status: "occupied", people: 1 + Math.floor(Math.random() * m.seats), since: new Date(t).toISOString() });
    }
    out.push({ t, states: [...open.values()] });
  }
  return out;
}

let tick = 0;
export function mockLive(onMsg: (m: LiveMessage) => void): () => void {
  const id = setInterval(() => {
    const run = state.entered - state.exited;
    const level = scenarioLevel(Date.now()), rising = level >= scenarioLevel(Date.now() - 20_000);
    record(run <= 0 || Math.random() < (rising ? 0.68 : 0.36) ? "enter" : "exit", Date.now());
    const o = mockOccupancy();
    onMsg({ type: "occupancy", current: o.current, entered: o.entered, exited: o.exited });
    drift = Math.max(-1, Math.min(5, drift + (Math.random() < 0.3 ? (Math.random() < 0.5 ? -1 : 1) : 0)));
    if (Math.random() < 0.1) staffNow = Math.max(1, Math.min(5, staffNow + (Math.random() < 0.5 ? -1 : 1)));
    const sample = { t: Date.now(), ...split(roomNow(), staffNow) };
    roomHist.push(sample);
    onMsg({ type: "room_count", ...sample });
    const moved = stepTables();
    if (moved.length) onMsg({ type: "table", tables: moved });
    if (++tick % 20 === 0) onMsg({ type: "forecast" }); // "new predictions are ready": the page refetches
  }, 3000);
  return () => clearInterval(id);
}

// ---- wait estimate. Add ?mock=busy (low confidence) or ?mock=busy-high to the page URL to see the "all tables busy" states.
export function mockWaitEstimate(): WaitEstimate {
  const force = typeof location !== "undefined" ? new URLSearchParams(location.search).get("mock") : null;
  if (force === "busy") return { allBusy: true, waitMinutes: 14, confidence: "low", sampleSize: 3 };
  if (force === "busy-high") return { allBusy: true, waitMinutes: 9, confidence: "high", sampleSize: 42 };
  const seated = [...tState.values()].filter((s) => s.status === "occupied");
  if (seated.length < MOCK_TABLES.length) return { allBusy: false, waitMinutes: 0, confidence: "high", sampleSize: 0 };
  const left = seated.map((s) => Math.max(0, 45 - (Date.now() - Date.parse(s.since ?? new Date().toISOString())) / 60_000));
  return { allBusy: true, waitMinutes: Math.round(Math.min(...left)), confidence: "low", sampleSize: 3 };
}

// ---- forecast: lunch + dinner bumps around the latest measured level. Flagged synthetic, like the real backend must do.
export function mockForecast(hours: number): ForecastResult {
  const last = roomHist[roomHist.length - 1];
  const level = last?.customers ?? last?.count ?? 6;
  const start = new Date(); start.setMinutes(0, 0, 0);
  const bump = (h: number, c: number) => Math.exp(-((h - c) ** 2) / 4.5);
  const points = Array.from({ length: hours }, (_, i) => {
    const t = start.getTime() + (i + 1) * 3600_000;
    const h = new Date(t).getHours() + new Date(t).getMinutes() / 60;
    const predicted = Math.max(0, Math.round(level * 0.35 + 3 + 11 * (bump(h, 13.5) + bump(h, 20))));
    const width = Math.max(2, Math.round(predicted * (0.18 + i * 0.04)));
    return { t, predicted, lower: Math.max(0, predicted - width), upper: predicted + width };
  });
  return { points, synthetic: true };
}

// ---- heatmap: hot spots around the tables and along the entrance path. Deterministic, so the picture doesn't flicker on refetch.
const hash = (x: number, y: number) => { const n = Math.sin(x * 127.1 + y * 311.7) * 43758.5453; return n - Math.floor(n); };
export function mockHeatmap({ from, to }: { from: string; to: string; cameraId: string }): HeatmapData {
  const W = 32, H = 18;
  const minutes = Math.max(1, (Date.parse(to) - Date.parse(from)) / 60_000);
  const spots = MOCK_TABLES.map((t, i) => { const [cx, cy] = centroid(t.polygon); return { cx, cy, w: 0.5 + ((i * 37) % 10) / 10, s: 0.05 }; });
  spots.push({ cx: 0.25, cy: 0.6, w: 1.4, s: 0.09 }, { cx: 0.25, cy: 0.9, w: 1, s: 0.07 }); // people walking in
  const cells: [number, number, number][] = [];
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    const px = (x + 0.5) / W, py = (y + 0.5) / H;
    const f = spots.reduce((a, s) => a + s.w * Math.exp(-(((px - s.cx) * 16 / 9) ** 2 + (py - s.cy) ** 2) / (2 * s.s ** 2)), 0);
    const v = Math.round(minutes * 0.5 * f * (0.7 + 0.6 * hash(x, y)));
    if (v > 0) cells.push([x, y, v]);
  }
  return makeHeatmap(W, H, cells, Math.round(minutes));
}

// ---- camera background: a drawn floor plan with the mock tables, as a data URL
let snap: string | undefined;
export function mockSnapshot(): string {
  if (snap) return snap;
  const { w, h } = config.frame;
  const c = document.createElement("canvas"); c.width = w; c.height = h;
  const g = c.getContext("2d");
  if (!g) return (snap = "");
  const floor = g.createLinearGradient(0, 0, 0, h); floor.addColorStop(0, "#2b3036"); floor.addColorStop(1, "#1b1f24");
  g.fillStyle = floor; g.fillRect(0, 0, w, h);
  g.strokeStyle = "rgba(255,255,255,.05)"; g.lineWidth = 1;
  for (let x = 0; x < w; x += 48) { g.beginPath(); g.moveTo(x, 0); g.lineTo(x, h); g.stroke(); }
  g.font = "600 13px sans-serif"; g.textAlign = "center"; g.textBaseline = "middle";
  for (const t of MOCK_TABLES) {
    g.beginPath(); t.polygon.forEach(([x, y], i) => (i ? g.lineTo(x * w, y * h) : g.moveTo(x * w, y * h))); g.closePath();
    g.fillStyle = "#6b4f3a"; g.fill(); g.strokeStyle = "#8a6a4f"; g.lineWidth = 2; g.stroke();
    const [cx, cy] = centroid(t.polygon); g.fillStyle = "rgba(255,255,255,.75)"; g.fillText(t.id, cx * w, cy * h);
  }
  return (snap = c.toDataURL("image/png"));
}
