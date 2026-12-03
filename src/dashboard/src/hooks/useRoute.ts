import { useCallback, useEffect, useState } from "react";
import { buildHash, parseHash, type Route } from "../lib/route";

/** Hash router in ~20 lines: no dependency, works from any static host (no server rewrites needed). */
export function useRoute() {
  const [route, setRoute] = useState<Route>(() => parseHash(location.hash));
  useEffect(() => {
    const on = () => setRoute(parseHash(location.hash));
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);

  /** replace = true for filter tweaks, so Back goes to the previous page and not through every chip click */
  const go = useCallback((patch: Partial<Route>, replace = false) => {
    const next = { ...parseHash(location.hash), ...patch };
    if (next.page !== "camera") next.focus = null;
    const hash = buildHash(next);
    if (hash === location.hash) return;
    if (replace) { history.replaceState(null, "", hash); setRoute(parseHash(hash)); }
    else location.hash = hash; // fires hashchange
  }, []);
  return [route, go] as const;
}
