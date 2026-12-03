import type { ForecastPoint } from "../types";

export interface ChartRow {
  t: number;
  actual?: number;
  predicted?: number;
  /** [lower, upper] for the shaded band */
  range?: [number, number];
  /** [predicted - lower, upper - predicted] for the whisker on each predicted hour (also visible when there is only one point) */
  err?: [number, number];
}

/**
 * Measured occupancy of the last `hours` + the predicted hours, in one time-sorted list for the chart.
 * Measured data is thinned to `maxActual` points so a long history doesn't make the chart heavy.
 */
export function buildForecastRows(actual: { t: number; value: number }[], forecast: ForecastPoint[], now: number, hours: number, maxActual = 240): ChartRow[] {
  const from = now - hours * 3600_000;
  const inWindow = actual.filter((p) => p.t >= from && p.t <= now);
  const stride = Math.max(1, Math.ceil(inWindow.length / maxActual));
  const rows: ChartRow[] = inWindow.filter((_, i) => i % stride === 0 || i === inWindow.length - 1).map((p) => ({ t: p.t, actual: p.value }));
  for (const f of forecast) rows.push({ t: f.t, predicted: f.predicted, range: [f.lower, f.upper], err: [f.predicted - f.lower, f.upper - f.predicted] });
  return rows.sort((a, b) => a.t - b.t);
}

/** First predicted hour, the expected peak and the widest uncertainty. null when there are no predictions. */
export function forecastSummary(points: ForecastPoint[]) {
  if (!points.length) return null;
  const peak = points.reduce((a, b) => (b.predicted > a.predicted ? b : a));
  const widest = Math.max(...points.map((p) => p.upper - p.lower));
  return { next: points[0], peak, widest };
}

/** 90 -> {h: 1, m: 30}; rounds to whole minutes. */
export function minutesToParts(minutes: number): { h: number; m: number } {
  const r = Math.max(0, Math.round(minutes));
  return { h: Math.floor(r / 60), m: r % 60 };
}
