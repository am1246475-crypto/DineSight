import { useMemo } from "react";
import { useNow } from "../hooks/useNow";
import { useI18n } from "../i18n";
import { fmtDur } from "../lib/duration";
import { analyzeTables } from "../lib/tableAnalytics";
import type { Snap } from "../hooks/useTableReplay";
import type { TableView } from "../types";
import { EmptyState } from "./EmptyState";
import { IconClock, IconTable } from "./Icons";

const pct = (v: number) => `${Math.round(v * 100)}%`;

/** Which tables earn their space: utilization, seatings and stay length per table, from what the dashboard has watched. */
export function TableAnalyticsPage({ snaps, tables }: { snaps: Snap[]; tables: TableView[] }) {
  const { t, locale, dir } = useI18n();
  const now = useNow(30_000);
  const { rows, totals } = useMemo(() => analyzeTables(snaps, tables.map((x) => ({ id: x.id, name: x.name })), now), [snaps, tables, now]);

  if (!tables.length || snaps.length < 2) return <section className="card"><EmptyState title={t("ta.empty")} hint={t("ta.emptySub")} icon={<IconTable />} /></section>;

  const byUse = [...rows].sort((a, b) => b.utilization - a.utilization);
  const top = byUse.slice(0, 5), low = [...byUse].reverse().slice(0, 5);
  const since = new Date(snaps[0].t).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" });
  const note = t("ta.note", { time: since, span: fmtDur(totals.spanMs, t) });

  return (
    <>
      <p className="muted ta-note">{note}</p>
      <section className="ta-top">
        <div className="card kpi-card"><span className="kpi-l"><IconTable />{t("ta.util")}</span><b className="kpi-v">{totals.utilization === null ? "–" : pct(totals.utilization)}</b></div>
        <div className="card kpi-card"><span className="kpi-l"><IconTable />{t("ta.sessions")}</span><b className="kpi-v">{totals.sessions}</b></div>
        <div className="card kpi-card"><span className="kpi-l"><IconClock />{t("ta.avgStay")}</span><b className="kpi-v">{totals.avgStayMs === null ? "–" : fmtDur(totals.avgStayMs, t)}</b></div>
        <div className="card kpi-card"><span className="kpi-l"><IconClock />{t("ta.turnover")}</span>
          <b className="kpi-v">{totals.turnover === null ? "–" : totals.turnover.toFixed(2)}</b><div className="kpi-foot"><span>{t("ta.perHour")}</span></div></div>
      </section>
      <div className="ta-grid">
        <section className="card">
          <h2>{t("ta.busiest")}</h2>
          <ol className="ta-rank">{top.map((r) => (
            <li key={r.id}><b>{r.name}</b><span className="ta-bar" role="progressbar" aria-valuenow={Math.round(r.utilization * 100)} aria-valuemin={0} aria-valuemax={100}><i style={{ width: pct(r.utilization) }} /></span><span className="ta-tag hot">{pct(r.utilization)}</span></li>
          ))}</ol>
          <h2 style={{ marginTop: 18 }}>{t("ta.quietest")}</h2>
          <ol className="ta-rank">{low.map((r) => (
            <li key={r.id}><b>{r.name}</b><span className="ta-bar"><i style={{ width: pct(r.utilization) }} /></span><span className="ta-tag cold">{pct(r.utilization)}</span></li>
          ))}</ol>
        </section>
        <section className="card">
          <h2>{t("ta.all")}</h2>
          <div className="scroll"><table dir={dir}>
            <thead><tr><th>{t("ta.colTable")}</th><th>{t("ta.colUtil")}</th><th>{t("ta.colSessions")}</th><th>{t("ta.colStay")}</th><th>{t("ta.colLongest")}</th><th>{t("ta.colPeople")}</th></tr></thead>
            <tbody>{[...rows].sort((a, b) => a.id.localeCompare(b.id, undefined, { numeric: true })).map((r) => (
              <tr key={r.id}>
                <td><b>{r.name}</b></td><td>{pct(r.utilization)}</td><td>{r.sessions}</td>
                <td>{r.avgStayMs === null ? "–" : fmtDur(r.avgStayMs, t)}</td><td>{r.longestMs === null ? "–" : fmtDur(r.longestMs, t)}</td>
                <td>{r.avgPeople === null ? "–" : r.avgPeople.toFixed(1)}</td>
              </tr>
            ))}</tbody>
          </table></div>
        </section>
      </div>
    </>
  );
}
