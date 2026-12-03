import { describe, expect, it } from "vitest";
import { normalizeForecast, normalizeRoomHistory, normalizeWaitEstimate, parseLiveMessage, readRoomCounts } from "./normalize";
import { anchorFor, heat, heatGradientCss, heatRgb, normalizeHeatmap, parseCells, pointToCell, sliderToRange, sumCells } from "./heatmap";
import { buildForecastRows, forecastSummary, minutesToParts } from "./forecast";
import { mockForecast, mockHeatmap } from "../api/mock";

describe("room counts: customers / staff", () => {
  it("keeps working with the old people-only event", () => {
    expect(readRoomCounts({ people: 7 })).toEqual({ count: 7 });
  });
  it("reads the new meta.customers / meta.staff shape (room_count event)", () => {
    expect(readRoomCounts({ meta: { customers: 12, staff: 3 } })).toEqual({ count: 15, customers: 12, staff: 3 });
  });
  it("reads the DB column names and derives customers from count - staff", () => {
    expect(readRoomCounts({ customer_count: 4, staff_count: 2 })).toEqual({ count: 6, customers: 4, staff: 2 });
    // real backend row: `people` equals the customer count only, so the hall total must still add the staff
    expect(readRoomCounts({ people: 42, customer_count: 42, staff_count: 5 })).toEqual({ count: 47, customers: 42, staff: 5 });
    expect(readRoomCounts({ count: 9, staff: 2 })).toEqual({ count: 9, customers: 7, staff: 2 });
  });
  it("never lets staff push customers below zero", () => {
    expect(readRoomCounts({ count: 1, staff: 3 })).toEqual({ count: 1, customers: 0, staff: 3 });
  });
  it("returns null without any count", () => {
    expect(readRoomCounts({ staff: undefined })).toBeNull();
  });
  it("history rows carry the split", () => {
    const { points, dropped } = normalizeRoomHistory([
      { ts: "2026-12-01T10:00:00Z", customer_count: 5, staff_count: 1 },
      { ts: "2026-12-01T10:01:00Z", people: 4 },
      { ts: "bad", people: 1 },
    ]);
    expect(points.map((p) => [p.count, p.customers, p.staff])).toEqual([[6, 5, 1], [4, undefined, undefined]]);
    expect(dropped).toBe(1);
  });
  it("WebSocket room_count: nested data + meta, and the flat new shape", () => {
    const a = parseLiveMessage({ type: "room_count", data: { timestamp: "2026-12-01T10:00:00Z", meta: { customers: 12, staff: 3 } } }, 1);
    expect(a).toEqual({ type: "room_count", count: 15, customers: 12, staff: 3, t: Date.parse("2026-12-01T10:00:00Z") });
    expect(parseLiveMessage({ type: "room_count", customers: 2, staff: 1 }, 5)).toEqual({ type: "room_count", count: 3, customers: 2, staff: 1, t: 5 });
  });
});

describe("normalizeForecast", () => {
  const row = { ts: "2026-12-01T12:00:00Z", predicted: 15, lower: 12, upper: 18 };
  it("parses the agreed response", () => {
    const { result, dropped } = normalizeForecast([row]);
    expect(result).toEqual({ points: [{ t: Date.parse(row.ts), predicted: 15, lower: 12, upper: 18 }], synthetic: false });
    expect(dropped).toBe(0);
  });
  it("accepts a wrapper and picks up the synthetic flag", () => {
    expect(normalizeForecast({ points: [row], synthetic: true }).result.synthetic).toBe(true);
    expect(normalizeForecast({ data_source: "synthetic", forecast: [row] }).result.synthetic).toBe(true);
    expect(normalizeForecast({ data: { source: "real", points: [row] } }).result.points).toHaveLength(1);
  });
  it("repairs bounds, sorts, and drops rows without a time or a prediction", () => {
    const { result, dropped } = normalizeForecast([
      { ts: "2026-12-01T14:00:00Z", predicted: 5, lower: 9, upper: 2 },
      { ts: "2026-12-01T13:00:00Z", predicted: 8 },
      { ts: "nope", predicted: 3 },
      { ts: "2026-12-01T15:00:00Z" },
    ]);
    expect(result.points.map((p) => [p.predicted, p.lower, p.upper])).toEqual([[8, 8, 8], [5, 5, 5]]);
    expect(dropped).toBe(2);
  });
  it("an empty list is a valid empty forecast", () => {
    expect(normalizeForecast([]).result.points).toEqual([]);
  });
  it("WebSocket forecast: patch when hours + points are sent, else just a refetch signal", () => {
    const m = parseLiveMessage({ type: "forecast", hours: 3, points: [row] });
    expect(m).toMatchObject({ type: "forecast", hours: 3, result: { points: [{ predicted: 15 }] } });
    expect(parseLiveMessage({ type: "forecast" })).toEqual({ type: "forecast" });
  });
});

describe("normalizeWaitEstimate", () => {
  it("a free table means no wait", () => {
    expect(normalizeWaitEstimate({ all_busy: false, wait_minutes: 0, confidence: "high", sample_size: 0 }))
      .toEqual({ allBusy: false, waitMinutes: 0, confidence: "high", sampleSize: 0 });
  });
  it("all busy with an estimate", () => {
    expect(normalizeWaitEstimate({ all_busy: true, wait_minutes: 14.4, confidence: "LOW", sample_size: 3 }))
      .toEqual({ allBusy: true, waitMinutes: 14.4, confidence: "low", sampleSize: 3 });
  });
  it("all busy without an estimate stays null instead of becoming 0", () => {
    expect(normalizeWaitEstimate({ all_busy: true, wait_minutes: null, confidence: "low", sample_size: 0 })?.waitMinutes).toBeNull();
    expect(normalizeWaitEstimate({ all_busy: true })?.waitMinutes).toBeNull();
  });
  it("rejects payloads without all_busy and unknown confidence values", () => {
    expect(normalizeWaitEstimate({ wait_minutes: 3 })).toBeNull();
    expect(normalizeWaitEstimate("x")).toBeNull();
    expect(normalizeWaitEstimate({ all_busy: true, wait_minutes: 2, confidence: "great" })?.confidence).toBeNull();
  });
});

describe("heatmap contract", () => {
  it("parses the aggregated response and excludes zero cells", () => {
    const d = normalizeHeatmap({ grid: [32, 18], cells: [[0, 0, 3], [5, 7, 12], [9, 9, 0]] })!;
    expect([d.w, d.h, d.total, d.max]).toEqual([32, 18, 15, 12]);
    expect(d.cells).toEqual([[0, 0, 3], [5, 7, 12]]);
    expect(d.dropped).toBe(0);
  });
  it("accepts grid_w / grid_h and {x,y,value} cells", () => {
    const d = normalizeHeatmap({ grid_w: 4, grid_h: 2, cells: [{ x: 3, y: 1, value: 2 }] })!;
    expect(d.cells).toEqual([[3, 1, 2]]);
  });
  it("sums a list of 60 s snapshots cell by cell", () => {
    const d = normalizeHeatmap([
      { window_start: "2026-12-01T10:00:00Z", grid: [32, 18], cells: [[1, 1, 2], [2, 2, 5]] },
      { window_start: "2026-12-01T10:01:00Z", grid: [32, 18], cells: [[1, 1, 3]] },
    ])!;
    expect(d.cells).toContainEqual([1, 1, 5]);
    expect(d.cells).toContainEqual([2, 2, 5]);
    expect(d.windows).toBe(2);
    expect(d.total).toBe(10);
  });
  it("drops invalid cells and snapshots with a different grid, but keeps the rest", () => {
    const d = normalizeHeatmap([
      { grid: [32, 18], cells: [[32, 0, 1], [0, 18, 1], [-1, 0, 1], [1.5, 0, 1], [0, 0, -2], [0, 0, "x"], [3, 3, 4]] },
      { grid: [16, 9], cells: [[1, 1, 9]] },
    ])!;
    expect(d.cells).toEqual([[3, 3, 4]]);
    expect(d.dropped).toBe(7);
  });
  it("an empty list is 'nothing recorded', garbage is rejected", () => {
    expect(normalizeHeatmap([])).toMatchObject({ w: 32, h: 18, cells: [], total: 0 });
    expect(normalizeHeatmap(null)).toBeNull();
    expect(normalizeHeatmap({ grid: [0, 18], cells: [] })).toBeNull();
    expect(normalizeHeatmap({ grid: [999, 18], cells: [] })).toBeNull();
    expect(normalizeHeatmap({ cells: [[0, 0, 1]] })).toBeNull();
  });
  it("the backend's 'no data' answer (grid 0x0, no cells) is an empty period, not an error", () => {
    const d = normalizeHeatmap({ camera_id: "wide", grid_w: 0, grid_h: 0, cells: [], snapshots_count: 0 })!;
    expect(d).toMatchObject({ w: 32, h: 18, cells: [], total: 0, windows: 0 });
    expect(normalizeHeatmap({ grid: [0, 0], cells: [] })).toMatchObject({ cells: [] });
    expect(normalizeHeatmap({ grid_w: 0, grid_h: 18, cells: [] })).toBeNull(); // one-sided 0 is still garbage
    expect(normalizeHeatmap({ grid_w: 0, grid_h: 0, cells: [[0, 0, 1]] })).toBeNull();
  });
  it("snapshots_count of the aggregated response becomes the covered windows", () => {
    expect(normalizeHeatmap({ grid_w: 4, grid_h: 2, cells: [[1, 1, 2]], snapshots_count: 12 })!.windows).toBe(12);
  });
  it("sumCells merges duplicates", () => {
    expect(sumCells([[[0, 0, 1]], [[0, 0, 2], [1, 0, 1]]], 4).sort()).toEqual([[0, 0, 3], [1, 0, 1]]);
  });
  it("parseCells reports what it dropped", () => {
    expect(parseCells([[0, 0, 1], [9, 9, 1]], 4, 4)).toEqual({ cells: [[0, 0, 1]], dropped: 1 });
    expect(parseCells("nope", 4, 4)).toEqual({ cells: [], dropped: 0 });
  });
});

describe("heatmap geometry + colours", () => {
  it("maps a pixel to the grid cell over the whole picture", () => {
    expect(pointToCell(0, 0, 640, 360, 32, 18)).toEqual([0, 0]);
    expect(pointToCell(639, 359, 640, 360, 32, 18)).toEqual([31, 17]);
    expect(pointToCell(320, 180, 640, 360, 32, 18)).toEqual([16, 9]);
    expect(pointToCell(640, 10, 640, 360, 32, 18)).toBeNull();
    expect(pointToCell(-1, 10, 640, 360, 32, 18)).toBeNull();
    expect(pointToCell(5, 5, 0, 0, 32, 18)).toBeNull();
  });
  it("intensity is 0..1 and monotonic; the ramp runs blue -> red", () => {
    expect(heat(0, 10)).toBe(0); expect(heat(10, 10)).toBe(1); expect(heat(99, 10)).toBe(1); expect(heat(5, 0)).toBe(0);
    expect(heat(2, 10)).toBeLessThan(heat(6, 10));
    expect(heatRgb(0)).toEqual([59, 130, 246]); expect(heatRgb(1)).toEqual([239, 68, 68]);
    expect(heatGradientCss()).toMatch(/^linear-gradient\(90deg, rgba\(59,130,246,1\)/);
  });
  it("slider -> time range: 15 minute steps, anchored to the next quarter hour, never empty", () => {
    const anchor = anchorFor(Date.parse("2026-12-01T10:07:00Z"));
    expect(new Date(anchor).toISOString()).toBe("2026-12-01T10:15:00.000Z");
    expect(anchorFor(anchor)).toBe(anchor);
    const r = sliderToRange(anchor, 1440, 92, 96);
    expect(r).toEqual({ from: "2026-12-01T09:15:00.000Z", to: "2026-12-01T10:15:00.000Z" });
    const swapped = sliderToRange(anchor, 1440, 96, 92);
    expect(swapped).toEqual(r);
    const zero = sliderToRange(anchor, 1440, 50, 50);
    expect(Date.parse(zero.to) - Date.parse(zero.from)).toBe(15 * 60_000);
    const end = sliderToRange(anchor, 360, 24, 24);
    expect(end.to).toBe("2026-12-01T10:15:00.000Z");
  });
});

describe("forecast chart data", () => {
  const NOW = Date.parse("2026-12-01T12:00:00Z");
  const fc = [{ t: NOW + 3600_000, predicted: 15, lower: 12, upper: 18 }, { t: NOW + 2 * 3600_000, predicted: 9, lower: 5, upper: 14 }];
  it("merges measured (only the last `hours`) and predicted rows, sorted", () => {
    const actual = [{ t: NOW - 4 * 3600_000, value: 1 }, { t: NOW - 3600_000, value: 6 }, { t: NOW - 60_000, value: 8 }, { t: NOW + 60_000, value: 99 }];
    const rows = buildForecastRows(actual, fc, NOW, 3);
    expect(rows.map((r) => [r.actual, r.predicted])).toEqual([[6, undefined], [8, undefined], [undefined, 15], [undefined, 9]]);
    expect(rows[2].err).toEqual([3, 3]);
    expect(rows[2].range).toEqual([12, 18]);
  });
  it("thins a long history", () => {
    const actual = Array.from({ length: 1000 }, (_, i) => ({ t: NOW - 3 * 3600_000 + i * 10_000, value: i % 10 }));
    expect(buildForecastRows(actual, [], NOW, 3, 100).length).toBeLessThanOrEqual(101);
  });
  it("summarises next hour, peak and widest range", () => {
    const s = forecastSummary(fc)!;
    expect(s.next.predicted).toBe(15); expect(s.peak.predicted).toBe(15); expect(s.widest).toBe(9);
    expect(forecastSummary([])).toBeNull();
  });
  it("minutesToParts", () => {
    expect(minutesToParts(0)).toEqual({ h: 0, m: 0 });
    expect(minutesToParts(89.6)).toEqual({ h: 1, m: 30 });
  });
});

describe("mock backend follows the contract", () => {
  it("mockForecast is hourly, ordered, bounded and flagged synthetic", () => {
    for (const hours of [1, 3, 6]) {
      const r = mockForecast(hours);
      expect(r.points).toHaveLength(hours);
      expect(r.synthetic).toBe(true);
      for (const p of r.points) {
        expect(p.lower).toBeLessThanOrEqual(p.predicted);
        expect(p.predicted).toBeLessThanOrEqual(p.upper);
      }
    }
  });
  it("mockHeatmap returns only valid non-zero cells inside 32x18 and grows with the period", () => {
    const small = mockHeatmap({ from: "2026-12-01T10:00:00Z", to: "2026-12-01T10:30:00Z", cameraId: "wide" });
    const big = mockHeatmap({ from: "2026-12-01T10:00:00Z", to: "2026-12-01T16:00:00Z", cameraId: "wide" });
    expect([small.w, small.h]).toEqual([32, 18]);
    expect(small.cells.every(([x, y, v]) => x >= 0 && x < 32 && y >= 0 && y < 18 && v > 0)).toBe(true);
    expect(big.total).toBeGreaterThan(small.total);
    expect(normalizeHeatmap({ grid: [small.w, small.h], cells: small.cells })!.total).toBe(small.total);
  });
});
