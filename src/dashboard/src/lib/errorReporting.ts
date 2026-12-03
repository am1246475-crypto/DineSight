import { config } from "../config";
import { buildInfo } from "./buildInfo";

let sent = 0;
const seen = new Set<string>();

/**
 * Sends a browser error to config.errorEndpoint (POST, JSON text). Off when no endpoint is set.
 * At most 10 reports per page load and each message once, so a loop cannot flood the server.
 */
export function reportError(error: unknown, where: string) {
  const url = config.errorEndpoint;
  if (!url || sent >= 10) return;
  const e = error instanceof Error ? error : new Error(String(error));
  const key = `${where}:${e.message}`;
  if (seen.has(key)) return;
  seen.add(key); sent++;
  const body = JSON.stringify({
    message: e.message, stack: e.stack?.slice(0, 4000), where, page: location.hash,
    version: buildInfo.version, build: buildInfo.time, commit: buildInfo.commit,
    ua: navigator.userAgent, ts: new Date().toISOString(),
  });
  try {
    // text/plain keeps this a "simple" request, so the browser does not need a CORS preflight for it
    if (navigator.sendBeacon?.(url, new Blob([body], { type: "text/plain" }))) return;
    void fetch(url, { method: "POST", headers: { "Content-Type": "text/plain" }, body, keepalive: true }).catch(() => {});
  } catch { /* reporting must never break the app */ }
}

export function installGlobalErrorReporting() {
  window.addEventListener("error", (e) => reportError(e.error ?? e.message, "window"));
  window.addEventListener("unhandledrejection", (e) => reportError(e.reason, "promise"));
}
