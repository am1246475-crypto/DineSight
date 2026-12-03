import { useMemo } from "react";
import { useI18n } from "../i18n";
import { useNow } from "../hooks/useNow";
import type { Snap } from "../hooks/useTableReplay";

interface Props { snaps: Snap[]; at: number | null; onAt: (t: number | null) => void; total: number }

/** Scrubber under the floor: drag back to see how the tables looked, drag to the end (or press Live) to return. */
export function Replay({ snaps, at, onAt, total }: Props) {
  const { t, locale } = useI18n();
  const now = useNow(5_000);
  const first = snaps[0]?.t ?? now;
  const span = Math.max(1, now - first);
  const clock = (ms: number) => new Date(ms).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" });

  // busy-table count over time, drawn as a step line behind the slider
  const path = useMemo(() => {
    if (snaps.length < 2 || !total) return "";
    const pts = snaps.map((s) => [((s.t - first) / span) * 100, 100 - (s.o.length / total) * 100] as const);
    pts.push([100, pts[pts.length - 1][1]]);
    return pts.map(([x, y], i) => (i ? `H${x.toFixed(2)}V${y.toFixed(1)}` : `M${x.toFixed(2)},${y.toFixed(1)}`)).join("");
  }, [snaps, first, span, total]);

  if (snaps.length < 2) return <p className="rp-empty muted">{t("rp.empty")}</p>;
  const value = at ?? now;
  return (
    <div className="replay">
      <div className="rp-head">
        <b>{t("rp.label")}</b>
        <span className="muted">{t("rp.note")}</span>
        <button className={`chip ${at === null ? "on" : ""}`} aria-pressed={at === null} onClick={() => onAt(null)}>{at === null ? t("fl.live") : t("rp.back")}</button>
      </div>
      <div className="rp-track" title={t("rp.hint")}>
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"><path d={path} /></svg>
        <input type="range" min={first} max={now} step={1000} value={Math.min(Math.max(value, first), now)}
               aria-label={t("rp.label")} aria-valuetext={at === null ? t("fl.live") : clock(at)}
               onChange={(e) => { const v = Number(e.target.value); onAt(now - v < 20_000 ? null : v); }} />
      </div>
      <div className="rp-axis" aria-hidden="true"><small>{clock(first)}</small><small>{at === null ? t("fl.live") : clock(at)}</small><small>{clock(now)}</small></div>
    </div>
  );
}
