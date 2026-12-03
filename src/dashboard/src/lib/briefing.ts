import type { StringKey } from "../i18n";

export interface BriefingInput {
  /** people in the hall now (undefined until the first count arrives) */
  inside?: number;
  capacity: number;
  tablesTotal: number;
  tablesBusy: number;
  longMin: number;
  longCount: number;
  longestName?: string;
  /** the backend says every table is taken */
  allBusy?: boolean;
  waitMinutes?: number | null;
  /** expected busiest hour among the predicted ones */
  peak?: { t: number; people: number; synthetic: boolean } | null;
}

export interface Line { key: StringKey; vars?: Record<string, string | number> }
export interface Briefing { headline: Line; notes: Line[] }

/**
 * One plain sentence about the room, plus at most two short follow-ups (what is slow, what is coming).
 * It only restates data the dashboard already has: nothing here is estimated beyond what the sources say.
 */
export function buildBriefing(i: BriefingInput): Briefing {
  const pct = i.capacity > 0 && i.inside !== undefined ? Math.round((i.inside / i.capacity) * 100) : undefined;
  const base = { inside: i.inside ?? 0, pct: pct ?? 0, busy: i.tablesBusy, total: i.tablesTotal };
  let headline: Line;
  if (i.inside === undefined) headline = { key: "br.waiting" };
  else if (pct !== undefined && pct >= 90) headline = { key: "br.full", vars: base };
  else if (pct !== undefined && pct >= 65) headline = { key: "br.busy", vars: base };
  else if (pct !== undefined && pct >= 25) headline = { key: "br.steady", vars: base };
  else headline = { key: "br.quiet", vars: base };

  const notes: Line[] = [];
  if (i.tablesTotal > 0 && i.tablesBusy >= i.tablesTotal && i.allBusy !== false)
    notes.push(i.waitMinutes != null ? { key: "br.noFreeWait", vars: { min: Math.max(1, Math.round(i.waitMinutes)) } } : { key: "br.noFree" });
  if (i.longCount > 0)
    notes.push(i.longCount === 1
      ? { key: "br.long1", vars: { name: i.longestName ?? "", min: i.longMin } }
      : { key: "br.longN", vars: { n: i.longCount, min: i.longMin, name: i.longestName ?? "" } });
  if (notes.length < 2 && i.peak && i.inside !== undefined && i.peak.people >= i.inside + 3)
    notes.push({ key: i.peak.synthetic ? "br.peakSample" : "br.peak", vars: { n: i.peak.people } /* time is added by the caller */ });
  if (!notes.length && i.inside !== undefined) notes.push({ key: "br.calm" });
  return { headline, notes: notes.slice(0, 2) };
}
