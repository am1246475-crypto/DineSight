import type { HeatmapData, HeatmapMeta } from "../types";
import { num, rec } from "./normalize";

export const DEFAULT_GRID = { w: 32, h: 18 } as const;
export const MAX_GRID = 256;

const isInt = (n: number | undefined): n is number => n !== undefined && Number.isInteger(n);

/** grid as [w, h], {w, h}, {width, height} or grid_w / grid_h (the DB columns). null if missing or not a sane size. */
function readGrid(o: Record<string, unknown>): { w: number; h: number } | null {
  const g = o.grid ?? rec(o.meta).grid;
  let w: number | undefined, h: number | undefined;
  if (Array.isArray(g)) { w = num(g[0]); h = num(g[1]); }
  else if (g && typeof g === "object") { const r = rec(g); w = num(r.w ?? r.width); h = num(r.h ?? r.height); }
  else { w = num(o.grid_w); h = num(o.grid_h); }
  return isInt(w) && isInt(h) && w >= 1 && h >= 1 && w <= MAX_GRID && h <= MAX_GRID ? { w, h } : null;
}

/** true only for the explicit "no grid at all" answer: grid_w and grid_h (or grid) are both exactly 0. A one-sided 0 stays invalid. */
function isNoGrid(o: Record<string, unknown>): boolean {
  const g = o.grid;
  if (Array.isArray(g)) return num(g[0]) === 0 && num(g[1]) === 0;
  return num(o.grid_w) === 0 && num(o.grid_h) === 0;
}

const text = (v: unknown) => (typeof v === "string" && v !== "") || typeof v === "number" ? String(v) : undefined;

/** CV-2 metadata. undefined = none sent (old image-space answer); null = unusable (unknown space, or plan space without plan_id). */
function readMeta(o: Record<string, unknown>): HeatmapMeta | null | undefined {
  const m = { ...rec(o.meta), ...o };
  if (m.space == null) return m.plan_id == null ? undefined : null;
  if (m.space !== "image" && m.space !== "plan") return null;
  const planId = text(m.plan_id);
  if (m.space === "plan" && !planId) return null;
  return { space: m.space, planId, gridCellM: num(m.grid_cell_m), calibrationVersion: text(m.calibration_version), windowS: num(m.window_s) };
}

/** Snapshots may be summed only if they share space, plan, cell size and calibration. */
const metaKey = (m?: HeatmapMeta) => JSON.stringify([m?.space ?? "image", m?.planId, m?.gridCellM, m?.calibrationVersion]);

/** [x, y, value] or {x, y, value|count|v}. Zero cells are skipped silently; out-of-range, fractional or negative ones are counted as dropped. */
export function parseCells(raw: unknown, w: number, h: number): { cells: [number, number, number][]; dropped: number } {
  const arr = Array.isArray(raw) ? raw : [];
  const cells: [number, number, number][] = [];
  let dropped = 0;
  for (const c of arr) {
    const r = rec(c);
    const x = Array.isArray(c) ? num(c[0]) : num(r.x);
    const y = Array.isArray(c) ? num(c[1]) : num(r.y);
    const v = Array.isArray(c) ? num(c[2]) : num(r.value ?? r.count ?? r.v);
    if (!isInt(x) || !isInt(y) || v === undefined || x < 0 || y < 0 || x >= w || y >= h || v < 0) { dropped++; continue; }
    if (v > 0) cells.push([x, y, v]);
  }
  return { cells, dropped };
}

/** Sums cells that share a coordinate (several snapshots, or a sloppy backend). */
export function sumCells(parts: [number, number, number][][], w: number): [number, number, number][] {
  const acc = new Map<number, number>();
  for (const cells of parts) for (const [x, y, v] of cells) acc.set(y * w + x, (acc.get(y * w + x) ?? 0) + v);
  return [...acc].map(([k, v]) => [k % w, Math.floor(k / w), v] as [number, number, number]);
}

export function makeHeatmap(w: number, h: number, cells: [number, number, number][], windows = 0, dropped = 0): HeatmapData {
  let max = 0, total = 0;
  for (const [, , v] of cells) { if (v > max) max = v; total += v; }
  return { w, h, cells, max, total, windows, dropped };
}

/**
 * GET /heatmap. Accepts either
 *  - one aggregated object   { grid: [32, 18], cells: [[x, y, v], ...] }       (what the Data-1 aggregation returns)
 *  - a list of snapshots     [{ window_start, grid, cells }, ...]              (summed here)
 * Returns null when the payload is neither. An empty list is a valid "nothing recorded" answer.
 */
export function normalizeHeatmap(raw: unknown): HeatmapData | null {
  const top = rec(raw);
  const snaps = Array.isArray(raw) ? raw : ["snapshots", "windows", "items"].map((k) => top[k]).find(Array.isArray);
  if (snaps) {
    let grid: { w: number; h: number } | null = null;
    const parts: [number, number, number][][] = [];
    let dropped = 0, windows = 0;
    let meta: HeatmapMeta | undefined, key: string | undefined;
    for (const s of snaps as unknown[]) {
      const o = rec(s);
      const g = readGrid(o);
      if (!g || (grid && (g.w !== grid.w || g.h !== grid.h))) { dropped++; continue; } // mixed grid sizes can't be summed
      const m = readMeta(o);
      // refuse the whole answer: showing only one plan's share would look like the full period
      if (m === null || (key !== undefined && metaKey(m) !== key)) return null;
      key = metaKey(m); meta = m;
      grid ??= g;
      const { cells, dropped: d } = parseCells(o.cells ?? rec(o.meta).cells, g.w, g.h);
      parts.push(cells); dropped += d; windows++;
    }
    const g = grid ?? DEFAULT_GRID;
    return { ...makeHeatmap(g.w, g.h, sumCells(parts, g.w), windows, dropped), ...(meta && { meta }) };
  }
  // the backend answers "nothing recorded" as { grid_w: 0, grid_h: 0, cells: [], snapshots_count: 0 }: that is an empty period, not an error
  if (Array.isArray(top.cells) && top.cells.length === 0 && isNoGrid(top)) return makeHeatmap(DEFAULT_GRID.w, DEFAULT_GRID.h, [], 0, 0);
  const g = readGrid(top);
  if (!g || !Array.isArray(top.cells)) return null;
  const { cells, dropped } = parseCells(top.cells, g.w, g.h);
  // snapshots_count = how many 60 s windows the backend summed (shown as "covered time")
  const windows = Math.max(0, Math.round(num(top.snapshots_count) ?? 0));
  const meta = readMeta(top);
  if (meta === null) return null;
  return { ...makeHeatmap(g.w, g.h, sumCells([cells], g.w), windows, dropped), ...(meta && { meta }) };
}

// ------------------------------------------------------------------ colours
type RGB = [number, number, number];
const STOPS: RGB[] = [[59, 130, 246], [34, 211, 238], [250, 204, 21], [239, 68, 68]]; // blue -> cyan -> yellow -> red
const lerp = (a: number, b: number, k: number) => a + (b - a) * k;

/** 0..1 intensity of a cell. The 0.6 exponent keeps low-traffic cells visible next to one very hot cell. */
export const heat = (v: number, max: number) => (max > 0 ? Math.pow(Math.min(1, Math.max(0, v / max)), 0.6) : 0);

export function heatRgb(t: number): RGB {
  const k = Math.min(1, Math.max(0, t)) * (STOPS.length - 1);
  const i = Math.min(STOPS.length - 2, Math.floor(k));
  const f = k - i;
  return [0, 1, 2].map((c) => Math.round(lerp(STOPS[i][c], STOPS[i + 1][c], f))) as RGB;
}
export const heatCss = (t: number, alpha = 1) => { const [r, g, b] = heatRgb(t); return `rgba(${r},${g},${b},${alpha})`; };
export const heatGradientCss = () => `linear-gradient(90deg, ${[0, 0.25, 0.5, 0.75, 1].map((t) => heatCss(t)).join(", ")})`;

// ------------------------------------------------------------------ geometry + time
/** Pixel position inside the picture -> grid cell, or null outside. The grid always covers the whole picture. */
export function pointToCell(px: number, py: number, width: number, height: number, w: number, h: number): [number, number] | null {
  if (width <= 0 || height <= 0 || px < 0 || py < 0 || px >= width || py >= height) return null;
  return [Math.floor((px / width) * w), Math.floor((py / height) * h)];
}

export const SLIDER_STEP_MIN = 15;

/** The slider covers the last `spanMin` minutes ending at the next quarter hour. a, b are positions in 15-minute steps from its left end. */
export function anchorFor(now: number): number {
  const q = SLIDER_STEP_MIN * 60_000;
  return Math.ceil(now / q) * q;
}
export function sliderToRange(anchor: number, spanMin: number, a: number, b: number): { from: string; to: string } {
  const units = Math.round(spanMin / SLIDER_STEP_MIN);
  const lo = Math.max(0, Math.min(units - 1, Math.round(Math.min(a, b))));
  const hi = Math.max(lo + 1, Math.min(units, Math.round(Math.max(a, b)))); // never an empty period
  const start = anchor - spanMin * 60_000;
  const at = (u: number) => new Date(start + u * SLIDER_STEP_MIN * 60_000).toISOString();
  return { from: at(lo), to: at(hi) };
}

// ------------------------------------------------------------------ plan space
export type PlanOverlay = "ok" | "empty" | "not-plan" | "wrong-plan" | "uncalibrated" | "pending" | "mismatch";
/**
 * Whether plan-space cells may be drawn over a floor-plan image. They are drawn only for the plan that was asked for, with calibration metadata,
 * and when the grid has the picture's proportions (so nothing is stretched). Anything else gets a message instead of a misleading overlay.
 */
export function planOverlayStatus(d: HeatmapData | undefined, planId: string, imageRatio: number | undefined, tolerance = 0.03): PlanOverlay {
  if (!d || !d.cells.length) return "empty";
  if (d.meta?.space !== "plan") return "not-plan";
  if (d.meta.planId !== planId) return "wrong-plan";
  if (!d.meta.calibrationVersion) return "uncalibrated";
  if (!imageRatio) return "pending";
  return Math.abs(d.w / d.h / imageRatio - 1) < tolerance ? "ok" : "mismatch";
}
