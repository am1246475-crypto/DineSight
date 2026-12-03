import { useEffect, useState } from "react";

/**
 * Presentation mode: a wall screen. Full screen, the screen stays awake, the cursor hides when idle.
 * `onStart` lets the caller jump to the overview.
 */
export function usePresentation(onStart: () => void) {
  const [present, setPresent] = useState(false);
  const toggle = () => {
    if (!present) document.documentElement.requestFullscreen?.().catch(() => {});
    else if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    setPresent(!present);
  };
  useEffect(() => {
    const root = document.documentElement;
    root.dataset.present = present ? "on" : "off";
    if (!present) { delete root.dataset.idle; return; }
    onStart();
    type Lock = { release: () => Promise<void> };
    let lock: Lock | undefined;
    const wake = async () => { try { lock = await (navigator as Navigator & { wakeLock?: { request: (t: "screen") => Promise<Lock> } }).wakeLock?.request("screen"); } catch { /* not supported or denied */ } };
    void wake();
    const onVisible = () => { if (document.visibilityState === "visible") void wake(); };
    let idle: ReturnType<typeof setTimeout>;
    const onMove = () => { root.dataset.idle = "off"; clearTimeout(idle); idle = setTimeout(() => { root.dataset.idle = "on"; }, 3000); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setPresent(false); };
    const onFs = () => { if (!document.fullscreenElement) setPresent(false); }; // leaving full screen with the browser's own Esc ends the mode too
    onMove();
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("mousemove", onMove);
    window.addEventListener("keydown", onKey);
    document.addEventListener("fullscreenchange", onFs);
    return () => {
      clearTimeout(idle);
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("keydown", onKey);
      document.removeEventListener("fullscreenchange", onFs);
      void lock?.release().catch(() => {});
    };
  }, [present]); // eslint-disable-line react-hooks/exhaustive-deps
  return { present, toggle };
}
