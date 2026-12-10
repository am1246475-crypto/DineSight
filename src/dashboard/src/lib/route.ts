import type { Preset } from "../types";

export type Page = "overview" | "camera" | "tables" | "analytics" | "forecast" | "heatmap" | "events" | "alerts" | "reservations" | "status" | "settings";
export const PAGE_IDS: readonly Page[] = ["overview", "camera", "tables", "analytics", "forecast", "heatmap", "events", "alerts", "reservations", "status", "settings"];
export const PRESET_IDS: readonly Preset[] = ["today", "24h", "7d", "all"];

/**
 * The address bar is the single source of truth for "where am I":
 *   #/analytics?range=7d&cam=entrance      page + the shared filters
 *   #/camera/entrance                      the Camera page with one camera open large
 * so refresh, Back/Forward and copied links all land on the same view.
 */
export interface Route {
  page: Page;
  /** camera open large on the Camera page (null = the grid) */
  focus: string | null;
  range: Preset;
  cam: string;
}

export const DEFAULT_ROUTE: Route = { page: "overview", focus: null, range: "all", cam: "" };

export function parseHash(hash: string): Route {
  const raw = hash.replace(/^#\/?/, "");
  const [path = "", query = ""] = raw.split("?");
  const [pageRaw = "", ...rest] = path.split("/");
  const page = (PAGE_IDS as readonly string[]).includes(pageRaw) ? (pageRaw as Page) : "overview";
  const params = new URLSearchParams(query);
  const rangeRaw = params.get("range") ?? "";
  const range = (PRESET_IDS as readonly string[]).includes(rangeRaw) ? (rangeRaw as Preset) : DEFAULT_ROUTE.range;
  let focus: string | null = null;
  if (page === "camera" && rest[0]) { try { focus = decodeURIComponent(rest[0]); } catch { focus = null; } }
  return { page, focus, range, cam: params.get("cam") ?? "" };
}

export function buildHash(r: Route): string {
  const path = r.page === "camera" && r.focus ? `camera/${encodeURIComponent(r.focus)}` : r.page;
  const p = new URLSearchParams();
  if (r.range !== DEFAULT_ROUTE.range) p.set("range", r.range);
  if (r.cam) p.set("cam", r.cam);
  const qs = p.toString();
  return `#/${path}${qs ? `?${qs}` : ""}`;
}
