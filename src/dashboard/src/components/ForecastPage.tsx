import { useMemo, useState } from "react";
import { Area, CartesianGrid, ComposedChart, ErrorBar, Line, ReferenceArea, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis, type TooltipProps } from "recharts";
import type { UseQueryResult } from "@tanstack/react-query";
import { useForecast } from "../hooks/useForecast";
import { useNow } from "../hooks/useNow";
import { buildForecastRows, forecastSummary, type ChartRow } from "../lib/forecast";
import { useI18n, type StringKey, type TFn } from "../i18n";
import type { RoomCountPoint } from "../types";
import { IconAlert, IconForecast } from "./Icons";
import { ErrorBox, SkeletonBox } from "./States";

const HOURS: [number, StringKey][] = [[1, "fc.h1"], [3, "fc.h3"], [6, "fc.h6"]];
const H = 3600_000;

function Tip({ active, payload, t, locale }: TooltipProps<number, string> & { t: TFn; locale: string }) {
  const row = payload?.[0]?.payload as ChartRow | undefined;
  if (!active || !row) return null;
  const time = new Date(row.t).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" });
  return (
    <div className="chart-tip">
      {row.predicted !== undefined
        ? <><b>{t("fc.predicted")}: {Math.round(row.predicted)}</b><span>{t("fc.tipRange", { lo: Math.round(row.range![0]), hi: Math.round(row.range![1]) })}</span></>
        : <b>{t("fc.actual")}: {row.actual}</b>}
      <span>{time}</span>
    </div>
  );
}

/** Measured line (solid), predicted points + likely-range band + whiskers (dashed, shaded "forecast" zone after Now). Presentational, so it can be rendered in tests. */
export function ForecastChart({ rows, now, hours, t, locale, width, height = 300 }: {
  rows: ChartRow[]; now: number; hours: number; t: TFn; locale: string; width?: number; height?: number;
}) {
  const end = Math.max(now + 1, ...rows.map((r) => r.t));
  const hm = (v: number) => new Date(v).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" });
  const chart = (
    <ComposedChart data={rows} width={width} height={width ? height : undefined} margin={{ top: 12, right: 16, bottom: 4, left: 0 }}>
      <CartesianGrid stroke="var(--line)" vertical={false} />
      <XAxis dataKey="t" type="number" scale="time" domain={[now - hours * H, end]} tickFormatter={hm} minTickGap={48} stroke="var(--muted)" fontSize={11} />
      <YAxis stroke="var(--muted)" fontSize={11} allowDecimals={false} width={44} domain={[0, (m: number) => Math.max(m, 4)]}
             label={{ value: t("fc.yAxis"), angle: -90, position: "insideLeft", fill: "var(--muted)", fontSize: 11 }} />
      <ReferenceArea x1={now} x2={end} fill="var(--accent)" fillOpacity={0.07} />
      <ReferenceLine x={now} stroke="var(--muted)" strokeDasharray="4 4" label={{ value: t("fc.now"), position: "insideTopLeft", fill: "var(--muted)", fontSize: 11 }} />
      <Area dataKey="range" stroke="none" fill="var(--accent)" fillOpacity={0.2} isAnimationActive={false} connectNulls activeDot={false} />
      <Line dataKey="actual" stroke="var(--enter)" strokeWidth={2.5} dot={false} connectNulls isAnimationActive={false} activeDot={{ r: 4 }} />
      <Line dataKey="predicted" stroke="var(--accent)" strokeWidth={2.5} strokeDasharray="6 5" connectNulls isAnimationActive={false}
            dot={{ r: 4, fill: "var(--surface)", stroke: "var(--accent)", strokeWidth: 2 }} activeDot={{ r: 5 }}>
        <ErrorBar dataKey="err" width={7} stroke="var(--accent)" strokeWidth={1.5} />
      </Line>
      <Tooltip content={<Tip t={t} locale={locale} />} />
    </ComposedChart>
  );
  return width ? chart : <ResponsiveContainer width="100%" height={height}>{chart}</ResponsiveContainer>;
}

/** Page for GET /forecast/occupancy. Measured occupancy comes from the room-count history (customers when the split is available). */
export function ForecastPage({ history }: { history: UseQueryResult<RoomCountPoint[]> }) {
  const { t, locale } = useI18n();
  const [hours, setHours] = useState(3);
  const q = useForecast(hours);
  const now = useNow(60_000);
  const fc = q.data;
  const rows = useMemo(
    () => buildForecastRows((history.data ?? []).map((p) => ({ t: p.t, value: p.customers ?? p.count })), fc?.points ?? [], now, hours),
    [history.data, fc?.points, now, hours]);
  const sum = useMemo(() => forecastSummary(fc?.points ?? []), [fc?.points]);
  const hasActual = rows.some((r) => r.actual !== undefined);
  const hm = (v: number) => new Date(v).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" });

  return (
    <section className="card" aria-label={t("fc.title")}>
      <div className="sec-head">
        <h2><IconForecast /> {t("fc.title")} <em className="fc-badge">{t("fc.badge")}</em></h2>
        <div className="chips" role="group" aria-label={t("fc.range")}>
          {HOURS.map(([h, k]) => <button key={h} className={`chip ${hours === h ? "on" : ""}`} aria-pressed={hours === h} onClick={() => setHours(h)}>{t(k)}</button>)}
        </div>
      </div>

      {fc?.synthetic && <p className="warn-box" role="note"><IconAlert /><span><b>{t("fc.synthetic")}.</b> {t("fc.syntheticNote")}</span></p>}

      {q.isError && !fc ? <ErrorBox title={t("fc.error")} error={q.error} onRetry={() => q.refetch()} busy={q.isFetching} />
        : q.isLoading ? <SkeletonBox height={300} label={t("fc.loading")} />
        : !fc?.points.length ? <p className="empty"><span className="empty-ico"><IconForecast /></span>{t("fc.empty")}</p>
        : <>
          {q.isError && <p className="warn-box" role="alert"><span>{t("fc.stale")}</span><button className="ghost" onClick={() => q.refetch()}>↻</button></p>}
          {sum && (
            <div className="rc-stats">
              <div><span>{t("fc.next")}</span><b>{Math.round(sum.next.predicted)}</b><small>{t("fc.tipRange", { lo: Math.round(sum.next.lower), hi: Math.round(sum.next.upper) })} · {hm(sum.next.t)}</small></div>
              <div><span>{t("fc.peak")}</span><b>{Math.round(sum.peak.predicted)}</b><small>{t("fc.at", { time: hm(sum.peak.t) })}</small></div>
              <div><span>{t("fc.width")}</span><b>±{Math.round(sum.widest / 2)}</b></div>
            </div>
          )}
          <div className="fc-legend" aria-hidden="true">
            <span><i className="lg-actual" />{t("fc.actual")}</span>
            <span><i className="lg-pred" />{t("fc.predicted")}</span>
            <span><i className="lg-band" />{t("fc.band")}</span>
          </div>
          <div className="chart"><ForecastChart rows={rows} now={now} hours={hours} t={t} locale={locale} /></div>
          {!hasActual && !history.isLoading && <p className="muted">{t("fc.noActual")}</p>}
          <p className="fc-note"><IconAlert /> {t("fc.note")}</p>
        </>}
    </section>
  );
}
