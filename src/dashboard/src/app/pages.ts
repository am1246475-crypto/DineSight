import { IconCam, IconClock, IconForecast, IconHeat, IconPeak, IconSettings, IconTable, IconUsers } from "../components/Icons";
import { IconPulse } from "../components/StatusPage";
import type { StringKey } from "../i18n";
import type { Page } from "../lib/route";
import type { EventsQuery, Preset } from "../types";

export const PAGES: [Page, StringKey, () => JSX.Element][] = [
  ["overview", "nav.overview", IconUsers], ["camera", "nav.camera", IconCam], ["tables", "nav.tables", IconTable], ["analytics", "nav.analytics", IconPeak],
  ["forecast", "nav.forecast", IconForecast], ["heatmap", "nav.heatmap", IconHeat], ["events", "nav.events", IconClock], ["alerts", "nav.alerts", IconClock], ["reservations", "nav.reservations", IconTable], ["status", "nav.status", IconPulse], ["settings", "nav.settings", IconSettings],
];
/** the sidebar is grouped, so a growing list of pages stays easy to scan */
export const GROUPS: [StringKey, Page[]][] = [["nav.g.live", ["overview", "camera", "tables", "alerts", "reservations"]], ["nav.g.insights", ["analytics", "forecast", "heatmap", "events"]], ["nav.g.system", ["status", "settings"]]];
/** pages where the shared range + camera filters in the header apply */
export const FILTERED: Page[] = ["overview", "analytics", "events"];
export const PRESETS: [Preset, StringKey][] = [["today", "range.today"], ["24h", "range.24h"], ["7d", "range.7d"], ["all", "range.all"]];
export const pageTitleKey = (p: Page): StringKey => PAGES.find((x) => x[0] === p)![1];

export function rangeFor(p: Preset): EventsQuery {
  const now = Date.now();
  if (p === "all") return {};
  if (p === "today") { const d = new Date(); d.setHours(0, 0, 0, 0); return { from: d.toISOString() }; }
  return { from: new Date(now - (p === "24h" ? 1 : 7) * 86400_000).toISOString() };
}
