import type { Snap } from "../hooks/useTableReplay";

export interface TableStat {
  id: string; name: string;
  /** share of the observed time the table was taken, 0..1 */
  utilization: number;
  sessions: number;
  avgStayMs: number | null;
  longestMs: number | null;
  /** average people seated while taken */
  avgPeople: number | null;
}
export interface TableTotals {
  sessions: number; avgStayMs: number | null; utilization: number | null;
  /** sessions per table per hour (null until at least 10 minutes were observed) */
  turnover: number | null;
  spanMs: number;
}
export interface TableAnalytics { rows: TableStat[]; totals: TableTotals }

/**
 * Per-table numbers from the snapshots the dashboard has seen (see useTableReplay). There is no table-history endpoint,
 * so this only covers the time the dashboard has been watching: `totals.spanMs` says how long that is.
 * A snapshot is valid until the next one; a stay starts at the table's `since` and ends when it first shows free.
 */
export function analyzeTables(snaps: Snap[], layout: { id: string; name: string }[], now: number): TableAnalytics {
  const sorted = [...snaps].sort((a, b) => a.t - b.t);
  const first = sorted[0]?.t ?? now;
  const spanMs = Math.max(0, now - first);

  const rows: TableStat[] = layout.map((tb) => {
    let occMs = 0, peopleSum = 0, peopleN = 0;
    const stays: number[] = [];
    let cur: { key: string; start: number } | null = null;
    sorted.forEach((s, idx) => {
      const until = sorted[idx + 1]?.t ?? now;
      const e = s.o.find((x) => x[0] === tb.id);
      if (e) {
        occMs += Math.max(0, until - s.t);
        peopleSum += e[1]; peopleN++;
        const parsed = e[2] ? Date.parse(e[2]) : NaN;
        const key = e[2] ?? (cur ? cur.key : `n${s.t}`);
        if (!cur || cur.key !== key) {
          if (cur) stays.push(Math.max(0, s.t - cur.start)); // the table changed hands without showing free in between
          cur = { key, start: Number.isNaN(parsed) ? s.t : Math.min(parsed, s.t) };
        }
      } else if (cur) {
        stays.push(Math.max(0, s.t - cur.start));
        cur = null;
      }
    });
    let sessions = stays.length;
    if (cur) { stays.push(Math.max(0, now - (cur as { start: number }).start)); sessions++; }
    const avg = stays.length ? stays.reduce((a, b) => a + b, 0) / stays.length : null;
    return {
      id: tb.id, name: tb.name,
      utilization: spanMs > 0 ? Math.min(1, occMs / spanMs) : 0,
      sessions, avgStayMs: avg, longestMs: stays.length ? Math.max(...stays) : null,
      avgPeople: peopleN ? peopleSum / peopleN : null,
    };
  });

  const sessions = rows.reduce((s, r) => s + r.sessions, 0);
  const weighted = rows.filter((r) => r.avgStayMs !== null);
  const totalStay = weighted.reduce((s, r) => s + (r.avgStayMs as number) * r.sessions, 0);
  const staySessions = weighted.reduce((s, r) => s + r.sessions, 0);
  return {
    rows,
    totals: {
      sessions,
      avgStayMs: staySessions ? totalStay / staySessions : null,
      utilization: rows.length && spanMs > 0 ? rows.reduce((s, r) => s + r.utilization, 0) / rows.length : null,
      turnover: rows.length && spanMs >= 10 * 60_000 ? sessions / rows.length / (spanMs / 3_600_000) : null,
      spanMs,
    },
  };
}
