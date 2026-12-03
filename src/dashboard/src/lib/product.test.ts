import { describe, expect, it } from "vitest";
import { deltaVs, peakSince, sampleNear, sparkValues } from "./kpi";
import { addNotifs, buildConditions, DEFAULT_RULES, diffConditions, type Input, type Notification } from "./notifications";
import { analyzeTables } from "./tableAnalytics";
import type { TableView } from "../types";

const now = Date.parse("2026-12-01T12:00:00Z");
const MIN = 60_000;

describe("kpi deltas", () => {
  const s = [{ t: now - 60 * MIN, count: 10 }, { t: now - 30 * MIN, count: 14 }, { t: now, count: 18 }];
  it("compares with the sample from that time", () => {
    expect(deltaVs(s, now, 18, 60 * MIN)).toBe(8);
    expect(sampleNear(s, now - 31 * MIN)?.count).toBe(14);
  });
  it("never guesses when there is no sample that old", () => {
    expect(deltaVs(s, now, 18, 24 * 60 * MIN)).toBeNull();
    expect(deltaVs([], now, 18, 60 * MIN)).toBeNull();
    expect(deltaVs(s, now, undefined, 60 * MIN)).toBeNull();
  });
  it("builds a sparkline and finds the peak", () => {
    expect(sparkValues(s, now, 2 * 60 * MIN, 4).length).toBeGreaterThanOrEqual(2);
    expect(sparkValues([{ t: now, count: 3 }], now)).toEqual([]);
    expect(peakSince(s, now - 40 * MIN)).toBe(18);
    expect(peakSince([], now)).toBeNull();
  });
});

const tb = (id: string, mins: number | null): TableView => ({
  id, name: id, polygon: [[0, 0], [1, 0], [1, 1]], status: mins === null ? "free" : "occupied", people: mins === null ? 0 : 2,
  since: mins === null ? null : new Date(now - mins * MIN).toISOString(),
});
const base: Input = { tables: [], now, longMin: 60, capacity: 50, status: "live" };

describe("notification rules", () => {
  it("raises a long-stay condition once per stay", () => {
    const a = buildConditions({ ...base, tables: [tb("T1", 90), tb("T2", 20)] }, DEFAULT_RULES);
    expect(a.map((c) => c.kind)).toEqual(["long"]);
    const first = diffConditions(new Set(), a);
    expect(first.fresh).toHaveLength(1);
    const again = diffConditions(first.active, buildConditions({ ...base, now: now + MIN, tables: [tb("T1", 90)] }, DEFAULT_RULES));
    expect(again.fresh).toHaveLength(0); // same stay (same `since`) does not fire again
  });
  it("capacity: warning from 80%, critical at 100%", () => {
    expect(buildConditions({ ...base, inside: 39 }, DEFAULT_RULES)).toEqual([]);
    expect(buildConditions({ ...base, inside: 40 }, DEFAULT_RULES)[0].kind).toBe("cap-high");
    expect(buildConditions({ ...base, inside: 50 }, DEFAULT_RULES)[0].kind).toBe("cap-full");
  });
  it("camera stale, connection lost (not in demo) and rules can be switched off", () => {
    const i = { ...base, hallAt: now - 120_000, status: "offline" as const };
    expect(buildConditions(i, DEFAULT_RULES).map((c) => c.kind).sort()).toEqual(["conn-lost", "hall-stale"]);
    expect(buildConditions({ ...i, mock: true }, DEFAULT_RULES).map((c) => c.kind)).toEqual(["hall-stale"]);
    expect(buildConditions(i, { ...DEFAULT_RULES, camera: false, connection: false })).toEqual([]);
  });
  it("gap is off by default and keeps the history capped", () => {
    expect(buildConditions({ ...base, entrance: 20, hall: 10 }, DEFAULT_RULES)).toEqual([]);
    expect(buildConditions({ ...base, entrance: 20, hall: 10 }, { ...DEFAULT_RULES, gap: true })[0].kind).toBe("gap");
    const n = (i: number): Notification => ({ id: String(i), t: i, read: false, key: String(i), kind: "gap", level: "warn", vars: {} });
    expect(addNotifs(Array.from({ length: 100 }, (_, i) => n(i)), [n(999)])).toHaveLength(100);
  });
});

describe("table analytics", () => {
  const layout = [{ id: "T1", name: "T1" }, { id: "T2", name: "T2" }];
  const t0 = now - 120 * MIN;
  // T1 taken 0-40 min (since t0), free 40-60, taken again from 60 (since t0+60) until now; T2 never taken
  const snaps = [
    { t: t0, o: [["T1", 2, new Date(t0).toISOString()]] },
    { t: t0 + 40 * MIN, o: [] },
    { t: t0 + 60 * MIN, o: [["T1", 4, new Date(t0 + 60 * MIN).toISOString()]] },
  ] as Parameters<typeof analyzeTables>[0];
  const r = analyzeTables(snaps, layout, now);
  it("counts stays, average stay and utilization", () => {
    const t1 = r.rows[0];
    expect(t1.sessions).toBe(2);
    expect(t1.avgStayMs).toBe(50 * MIN); // (40 + 60) / 2
    expect(t1.longestMs).toBe(60 * MIN);
    expect(t1.utilization).toBeCloseTo(100 / 120, 3);
    expect(r.rows[1]).toMatchObject({ sessions: 0, avgStayMs: null, utilization: 0 });
  });
  it("totals and turnover", () => {
    expect(r.totals.sessions).toBe(2);
    expect(r.totals.turnover).toBeCloseTo(2 / 2 / 2, 3); // 2 stays, 2 tables, 2 hours
    expect(r.totals.spanMs).toBe(120 * MIN);
  });
  it("has no turnover without enough observed time", () => {
    expect(analyzeTables([], layout, now).totals).toMatchObject({ sessions: 0, turnover: null, avgStayMs: null });
  });
});
