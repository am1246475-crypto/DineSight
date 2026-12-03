import { useMemo } from "react";
import { useNow } from "../hooks/useNow";
import { useWaitEstimate } from "../hooks/useWaitEstimate";
import { useI18n } from "../i18n";
import type { Analytics } from "../lib/analytics";
import { fmtDur } from "../lib/duration";
import { deltaVs, sparkValues } from "../lib/kpi";
import { tableStats } from "../lib/tables";
import type { RoomCountPoint, TableView } from "../types";
import { IconClock, IconPeak, IconTable, IconUsers } from "./Icons";
import { Spark, useCountUp } from "./Widgets";

const H = 3600_000;

function Delta({ v, label }: { v: number | null; label: string }) {
  if (v === null) return null;
  const cls = v > 0 ? "up" : v < 0 ? "down" : "flat";
  return <span title={label}><span className={`delta-chip ${cls}`}>{v > 0 ? "▲" : v < 0 ? "▼" : "•"} {Math.abs(v)}</span> <small>{label}</small></span>;
}

/** The first thing on the overview: five numbers, each with a comparison, the way an operations console starts. */
export function KpiStrip({ inside, capacity, tables, history, a }: {
  inside?: number; capacity: number; tables: TableView[]; history?: RoomCountPoint[]; a: Analytics;
}) {
  const { t } = useI18n();
  const now = useNow(15_000);
  const wait = useWaitEstimate();
  const shown = useCountUp(inside);
  const busy = tables.filter((x) => x.status === "occupied").length;
  const pct = capacity > 0 && inside !== undefined ? Math.round((inside / capacity) * 100) : null;
  const dHour = deltaVs(history, now, inside, H);
  const dDay = deltaVs(history, now, inside, 24 * H);
  const spark = useMemo(() => sparkValues(history, now), [history, now]);
  const { avg } = useMemo(() => tableStats(tables, now), [tables, now]);
  const w = wait.data;
  const waitText = !tables.length ? "–" : !w ? "–" : !w.allBusy ? t("ks.waitFree") : w.waitMinutes === null ? t("ks.waitNone") : t("t.min", { n: Math.round(w.waitMinutes) });
  const tone = pct !== null && pct >= 100 ? "t-bad" : pct !== null && pct >= 80 ? "t-warn" : "";

  return (
    <section className="kpi-strip" aria-label={t("nav.overview")}>
      <div className={`card kpi-card ${tone}`}>
        <span className="kpi-l"><IconUsers />{t("ks.inside")}</span>
        <b className="kpi-v">{inside === undefined ? "–" : shown}{pct !== null && <small>{pct}%</small>}</b>
        <div className="kpi-foot">
          <span>
            {dHour === null && dDay === null ? t("ks.noCmp") : <><Delta v={dHour} label={t("ks.vsHour")} />{dDay !== null && <> <Delta v={dDay} label={t("ks.vsDay")} /></>}</>}
          </span>
          {spark.length > 1 && <Spark values={spark} />}
        </div>
      </div>
      <div className="card kpi-card">
        <span className="kpi-l"><IconTable />{t("ks.tables")}</span>
        <b className="kpi-v">{tables.length ? busy : "–"}<small>{tables.length ? t("ks.of", { n: tables.length }) : ""}</small></b>
        <div className="kpi-foot"><span>{tables.length ? `${Math.round((busy / tables.length) * 100)}%` : ""}</span></div>
      </div>
      <div className="card kpi-card">
        <span className="kpi-l"><IconClock />{t("ks.stay")}</span>
        <b className="kpi-v">{avg === null ? "–" : fmtDur(avg, t)}</b>
        <div className="kpi-foot"><span>{t("ks.stayNow")}</span></div>
      </div>
      <div className={`card kpi-card ${w?.allBusy ? "t-warn" : ""}`}>
        <span className="kpi-l"><IconClock />{t("ks.wait")}</span>
        <b className="kpi-v">{waitText}</b>
        <div className="kpi-foot"><span>{w?.allBusy && w.waitMinutes !== null && w.confidence === "low" ? t("we.low") : ""}</span></div>
      </div>
      <div className="card kpi-card">
        <span className="kpi-l"><IconPeak />{t("ks.peak")}</span>
        <b className="kpi-v">{a.series.length ? a.peak : "–"}<small>{a.series.length ? t("ks.peakSub") : ""}</small></b>
        <div className="kpi-foot">{a.series.length > 0 && a.trend.occ.length > 1 && <><span /><Spark values={a.trend.occ} /></>}</div>
      </div>
    </section>
  );
}
