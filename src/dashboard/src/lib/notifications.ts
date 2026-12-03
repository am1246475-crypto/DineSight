import { sinceMs } from "./tables";
import type { ConnectionStatus, TableView } from "../types";

export type NotifKind = "long" | "cap-high" | "cap-full" | "hall-stale" | "conn-lost" | "gap";
export type NotifLevel = "info" | "warn" | "bad";

/** What a manager can switch on or off. Thresholds (long stay minutes, capacity) are the same ones the rest of the dashboard uses. */
export interface Rules { long: boolean; capacity: boolean; camera: boolean; connection: boolean; gap: boolean }
export const DEFAULT_RULES: Rules = { long: true, capacity: true, camera: true, connection: true, gap: false };

/** A situation that is true right now. `key` is stable while the situation lasts, so it fires once, not on every refresh. */
export interface Condition { key: string; kind: NotifKind; level: NotifLevel; vars: Record<string, string | number> }

export interface Notification extends Condition { id: string; t: number; read: boolean }

export interface Input {
  tables: TableView[]; now: number; longMin: number;
  inside?: number; capacity: number;
  hallAt?: number; entrance?: number; hall?: number;
  status: ConnectionStatus; mock?: boolean;
}

export function buildConditions(i: Input, rules: Rules): Condition[] {
  const out: Condition[] = [];
  if (rules.long) {
    for (const t of i.tables) {
      const d = sinceMs(t.since, i.now);
      // one notification per stay: the key carries the time the table was taken
      if (t.status === "occupied" && d !== null && d >= i.longMin * 60_000)
        out.push({ key: `long:${t.id}:${t.since}`, kind: "long", level: "warn", vars: { name: t.name, ms: d, min: i.longMin } });
    }
  }
  if (rules.capacity && i.inside !== undefined && i.capacity > 0) {
    const pct = Math.round((i.inside / i.capacity) * 100);
    if (pct >= 100) out.push({ key: "cap:full", kind: "cap-full", level: "bad", vars: { pct, n: i.inside } });
    else if (pct >= 80) out.push({ key: "cap:high", kind: "cap-high", level: "warn", vars: { pct, n: i.inside } });
  }
  if (rules.camera && i.hallAt && i.now - i.hallAt > 90_000)
    out.push({ key: "hall-stale", kind: "hall-stale", level: "bad", vars: { ms: i.now - i.hallAt } });
  if (rules.connection && !i.mock && i.status === "offline")
    out.push({ key: "conn-lost", kind: "conn-lost", level: "bad", vars: {} });
  if (rules.gap && i.entrance !== undefined && i.hall !== undefined && Math.abs(i.entrance - i.hall) > 2)
    out.push({ key: "gap", kind: "gap", level: "warn", vars: { n: Math.abs(i.entrance - i.hall) } });
  return out;
}

/** Edge detection: only conditions that were not active before are new. Returns the new ones and the active key set. */
export function diffConditions(prev: ReadonlySet<string>, now: Condition[]): { fresh: Condition[]; active: Set<string> } {
  const active = new Set(now.map((c) => c.key));
  return { fresh: now.filter((c) => !prev.has(c.key)), active };
}

export const MAX_NOTIFS = 100;
export const addNotifs = (list: Notification[], fresh: Notification[]): Notification[] => [...fresh, ...list].slice(0, MAX_NOTIFS);
