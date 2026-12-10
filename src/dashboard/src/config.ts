import { cameras, type CameraDef } from "./cameras";

const env = import.meta.env as Record<string, string | undefined>;
const trimSlash = (s: string) => s.replace(/\/+$/, "");

/**
 * Demo scenario switch. A saved choice (?demo=1 / ?demo=0 in the address) wins over VITE_USE_MOCK,
 * so the same build can be shown live or as a self-playing demo without touching .env files.
 */
const DEMO_KEY = "dinesight.demo";
function readMock(): boolean {
  const fromEnv = env.VITE_USE_MOCK === "true";
  try {
    const q = new URLSearchParams(location.search).get("demo");
    if (q === "1" || q === "0") localStorage.setItem(DEMO_KEY, q);
    const saved = localStorage.getItem(DEMO_KEY);
    if (saved === "1") return true;
    if (saved === "0") return false;
  } catch { /* no window / storage (tests, private mode) */ }
  return fromEnv;
}
/** Saves the choice and reloads, because the data layer is chosen once at start-up. */
export function setDemo(on: boolean) {
  try { localStorage.setItem(DEMO_KEY, on ? "1" : "0"); } catch { /* ignore */ }
  location.reload();
}

/**
 * Settings that differ per customer. Defaults come from the build (VITE_* variables), and a `config.json`
 * served next to index.html overrides them at start-up, so ONE build can be installed for every customer.
 */
export interface RuntimeConfig {
  /** backend address; a path such as "/api" means "same host as the dashboard" (behind a reverse proxy) */
  apiUrl?: string;
  /** optional shared token sent with every API call (see README > Security) */
  apiToken?: string;
  showDemo?: boolean;
  /** heatmap background route, {camera_id} is replaced */
  snapshotUrl?: string;
  /** where browser errors are POSTed (leave empty to switch reporting off) */
  errorEndpoint?: string;
  /** a still photo of the restaurant drawn under the table map (same view/16:9 as the table polygons), e.g. "/restaurant.jpg" */
  floorImage?: string;
  /** replaces the camera list in src/cameras.ts */
  cameras?: CameraDef[];
}

const apiUrl = trimSlash(env.VITE_API_URL ?? "http://localhost:8000");

export const config = {
  useMock: readMock(),
  /** the "Demo scenario" button is hidden from customers unless VITE_SHOW_DEMO=true */
  showDemoControl: env.VITE_SHOW_DEMO === "true",
  apiUrl,
  apiToken: env.VITE_API_TOKEN || (undefined as string | undefined),
  snapshotUrl: env.VITE_SNAPSHOT_URL || "",
  errorEndpoint: env.VITE_ERROR_ENDPOINT || "",
  // Camera frame size and the virtual line position (see cv/counting.py DEFAULT_LINE = x 0.25)
  frame: { w: 768, h: 432 },
  lineX: 0.25,
  // Table polygons are normalized 0..1 of this frame, so the map must keep its aspect ratio (768x432 = 16:9)
  // Optional processed stream (MJPEG). When empty, the page plays the sample video instead.
  streamUrl: env.VITE_STREAM_URL || undefined,
  videoFile: "/case.mp4",
  /** optional still photo shown under the table map instead of the live camera (set it in config.json or VITE_FLOOR_IMAGE) */
  floorImage: env.VITE_FLOOR_IMAGE || "",
  // The list of cameras (and their numbers) lives in src/cameras.ts, or in config.json
  cameras,
};

/** Background picture route of a camera for the Heatmap page. */
export const snapshotTemplate = () => config.snapshotUrl || `${config.apiUrl}/cameras/{camera_id}/snapshot`;

/** ws:// or wss:// address of a backend path. Works for "https://host" and for a relative "/api". */
export function wsUrl(path: string): string {
  if (config.apiUrl.startsWith("/")) return `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}${config.apiUrl}${path}`;
  return `${config.apiUrl.replace(/^http/, "ws")}${path}`;
}

const str = (v: unknown) => (typeof v === "string" && v.trim() ? v.trim() : undefined);

export function applyRuntimeConfig(rc: RuntimeConfig) {
  const u = str(rc.apiUrl); if (u) config.apiUrl = trimSlash(u);
  const tk = str(rc.apiToken); if (tk) config.apiToken = tk;
  if (typeof rc.showDemo === "boolean") config.showDemoControl = rc.showDemo;
  const sn = str(rc.snapshotUrl); if (sn) config.snapshotUrl = sn;
  const fi = str(rc.floorImage); if (fi) config.floorImage = fi;
  const ee = str(rc.errorEndpoint); if (ee) config.errorEndpoint = ee;
  if (Array.isArray(rc.cameras)) {
    const next = rc.cameras
      .filter((c): c is CameraDef => !!c && typeof c.id === "string" && typeof c.name === "string")
      .map((c) => ({ id: c.id, name: c.name, nameAr: str(c.nameAr), stream: str(c.stream) }));
    if (next.length) cameras.splice(0, cameras.length, ...next); // in place: everything already holds this array
  }
  try {
    if (location.protocol === "https:" && config.apiUrl.startsWith("http:") && !config.apiUrl.includes("//localhost")) {
      console.error(`[config] this page is served over https but the API address is ${config.apiUrl}: browsers block it (mixed content). Use https:// (wss:// follows automatically).`);
    }
  } catch { /* no window (tests) */ }
}

/** Reads /config.json once at start-up. A missing or broken file is fine: the build defaults stay. */
export async function loadRuntimeConfig() {
  try {
    const res = await fetch(`${import.meta.env.BASE_URL}config.json`, { cache: "no-store" });
    if (!res.ok || !(res.headers.get("content-type") ?? "").includes("json")) return; // a dev server answers unknown files with index.html
    applyRuntimeConfig((await res.json()) as RuntimeConfig);
  } catch { /* offline, or not valid JSON: keep the defaults */ }
}
