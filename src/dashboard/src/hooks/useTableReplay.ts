import { useEffect, useMemo, useState } from "react";
import { config } from "../config";
import { mockTableHistory } from "../api/mock";
import type { TableState, TableView } from "../types";

/** One remembered moment: only the busy tables are stored (a table that is not listed was free). */
export interface Snap { t: number; o: [id: string, people: number, since: string | null][] }

const KEY = "dinesight.tableHistory";
const MAX_AGE = 6 * 3600_000;
const MAX_SNAPS = 1000;

const toSnap = (t: number, states: TableState[]): Snap => ({
  t, o: states.filter((s) => s.status === "occupied").map((s) => [s.id, s.people, s.since]),
});
const trim = (a: Snap[], now: number) => a.filter((s) => s.t >= now - MAX_AGE).slice(-MAX_SNAPS);

function load(): Snap[] {
  if (config.useMock) return mockTableHistory().map((h) => toSnap(h.t, h.states)); // the demo brings its own past
  try { const raw = localStorage.getItem(KEY); return raw ? trim(JSON.parse(raw) as Snap[], Date.now()) : []; }
  catch { return []; }
}

/** The last remembered moment at or before `at` (the first one if `at` is older than everything we have). */
export function snapAt(snaps: Snap[], at: number): Snap | undefined {
  let best: Snap | undefined;
  for (const s of snaps) { if (s.t <= at) best = s; else break; }
  return best ?? snaps[0];
}

/** Puts a remembered moment on top of the table layout. */
export function viewAt(layout: TableView[], snap: Snap | undefined): TableView[] {
  if (!snap) return layout;
  const busy = new Map(snap.o.map(([id, people, since]) => [id, { people, since }]));
  return layout.map((t) => {
    const b = busy.get(t.id);
    return b ? { ...t, status: "occupied", people: b.people, since: b.since } : { ...t, status: "free", people: 0, since: null };
  });
}

/**
 * Remembers how the tables looked over time while the dashboard runs, so the floor can be scrubbed back.
 * There is no table-history endpoint, so this memory starts when the dashboard opens (kept in the browser for up to 6 h).
 * `at` is the moment being viewed; null means live.
 */
export function useTableReplay(tables: TableView[]) {
  const [snaps, setSnaps] = useState<Snap[]>(load);
  const [at, setAt] = useState<number | null>(null);

  const known = tables.filter((t) => t.status !== "unknown");
  const sig = known.map((t) => `${t.id}:${t.status}:${t.people}`).join("|");
  useEffect(() => {
    if (!known.length) return;
    const now = Date.now();
    setSnaps((prev) => {
      const next = toSnap(now, known as unknown as TableState[]);
      const last = prev[prev.length - 1];
      if (last && JSON.stringify(last.o.map((x) => [x[0], x[1]])) === JSON.stringify(next.o.map((x) => [x[0], x[1]]))) return prev;
      const out = trim([...prev, next], now);
      if (!config.useMock) { try { localStorage.setItem(KEY, JSON.stringify(out)); } catch { /* storage full or unavailable */ } }
      return out;
    });
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sig]);

  const shown = useMemo(() => (at === null ? tables : viewAt(tables, snapAt(snaps, at))), [at, tables, snaps]);
  return { snaps, at, setAt, shown, isReplay: at !== null, since: snaps[0]?.t };
}
