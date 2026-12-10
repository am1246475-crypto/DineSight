import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { getRoomHistory } from "../api/client";
import { camLabel } from "../cameras";
import { config } from "../config";
import { Area, CartesianGrid, ComposedChart, Line, ReferenceDot, ResponsiveContainer, Tooltip, XAxis, YAxis, type TooltipProps } from "recharts";
import { useNow } from "../hooks/useNow";
import type { useRoomHistory } from "../hooks/useRoomHistory";
import { useI18n, type StringKey } from "../i18n";
import type { RoomCountPoint } from "../types";
import { EmptyState } from "./EmptyState";
import { IconPeak } from "./Icons";
import { ErrorBox, SkeletonBox } from "./States";

const DAY = 24 * 3600_000;
const RANGES = [["1h", "rc.r1h", 3600_000], ["6h", "rc.r6h", 6 * 3600_000], ["24h", "rc.r24h", DAY], ["all", "rc.rall", Infinity]] as const satisfies readonly (readonly [string, StringKey, number])[];
type R = (typeof RANGES)[number][0];

interface Row { t: number; count?: number; yday?: number }

/** People inside the hall (hall camera) over time, with an optional line for the same time yesterday. Data: GET /room-count/history + WebSocket "room_count". */
export function RoomCountChart({ query }: { query: ReturnType<typeof useRoomHistory> }) {
  const { t, locale, lang } = useI18n();
  const [camera, setCamera] = useState(""); // "" = the restaurant-wide series the dashboard already loads
  const camQ = useQuery({ queryKey: ["room-count", "history", camera], queryFn: () => getRoomHistory(camera), enabled: !!camera, refetchInterval: 60_000 });
  const view = camera ? camQ : query;
  const [range, setRange] = useState<R>("6h");
  const [cmp, setCmp] = useState(false);
  const now = useNow(30_000);
  const span = RANGES.find((r) => r[0] === range)![2];
  const all = view.data;

  const hm = (x: number) => new Date(x).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" });
  const hms = (x: number) => new Date(x).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  const day = (x: number) => new Date(x).toLocaleDateString(locale, { day: "2-digit", month: "short" });

  const pts = useMemo(() => (all ?? []).filter((p) => p.t >= now - span), [all, now, span]);
  // yesterday's samples, moved forward 24 h so they line up with today's x axis. Only when yesterday really has data in this window.
  const yday = useMemo<RoomCountPoint[]>(() => {
    if (!cmp || !all || !Number.isFinite(span)) return [];
    return all.filter((p) => p.t >= now - DAY - span && p.t <= now - DAY).map((p) => ({ ...p, t: p.t + DAY }));
  }, [all, cmp, now, span]);
  const rows = useMemo<Row[]>(() => {
    const m = new Map<number, Row>();
    for (const p of pts) m.set(p.t, { t: p.t, count: p.count });
    for (const p of yday) m.set(p.t, { ...(m.get(p.t) ?? { t: p.t }), yday: p.count });
    return [...m.values()].sort((a, b) => a.t - b.t);
  }, [pts, yday]);

  const stat = useMemo(() => {
    if (!pts.length) return null;
    const peakPt = pts.reduce((a, b) => (b.count > a.count ? b : a));
    const v = pts.map((p) => p.count);
    return { last: pts[pts.length - 1], peak: peakPt, low: Math.min(...v), avg: v.reduce((s, x) => s + x, 0) / v.length };
  }, [pts]);

  function Tip({ active, payload }: TooltipProps<number, string>) {
    const p = payload?.[0]?.payload as Row | undefined;
    if (!active || !p) return null;
    return (
      <div className="chart-tip">
        {p.count !== undefined && <b>{t(p.count === 1 ? "rc.person" : "rc.persons", { n: p.count })}</b>}
        {p.yday !== undefined && <span>{t("rc.yday")}: {p.yday}</span>}
        <span>{hms(p.t)} · {day(p.t)}</span>
      </div>
    );
  }

  const canCompare = Number.isFinite(span);
  return (
    <section className="card" aria-label={t("rc.label")}>
      <div className="sec-head">
        <h2><IconPeak /> {t("rc.title")}</h2>
        <div className="sec-r">
          <select value={camera} onChange={(e) => setCamera(e.target.value)} aria-label={t("occ.camera")}>
            <option value="">{t("occ.allCams")}</option>
            {config.cameras.map((c) => <option key={c.id} value={c.id}>{camLabel(c, lang)}</option>)}
          </select>
          {canCompare && <button className={`chip ${cmp ? "on" : ""}`} aria-pressed={cmp} onClick={() => setCmp(!cmp)}>{t("rc.cmp")}</button>}
          <div className="chips" role="group" aria-label={t("range.label")}>
            {RANGES.map(([k, l]) => <button key={k} className={`chip ${range === k ? "on" : ""}`} aria-pressed={range === k} onClick={() => setRange(k)}>{t(l)}</button>)}
          </div>
        </div>
      </div>
      {camera && <p className="muted" role="note">{t("occ.scopeCam", { cam: camLabel(config.cameras.find((c) => c.id === camera) ?? { id: camera, name: camera }, lang) })}</p>}
      {view.isError && !all ? <ErrorBox title={t("rc.loadErr")} error={view.error} onRetry={() => view.refetch()} busy={view.isFetching} />
        : view.isLoading ? <SkeletonBox height={260} label={t("rc.loading")} />
        : !pts.length ? <EmptyState title={all?.length ? t("rc.noRange") : t("rc.none")} hint={all?.length ? t("rc.noRangeSub") : t("rc.noneSub")} />
        : <>
          {view.isError && <p className="warn-box" role="alert"><span>{t("rc.stale")}</span><button className="ghost" onClick={() => view.refetch()}>{t("fl.tryAgain")}</button></p>}
          {stat && (
            <div className="rc-stats">
              <div><span>{t("rc.latest")}</span><b>{stat.last.count}</b><small>{t("rc.at", { time: hms(stat.last.t) })}</small></div>
              <div><span>{t("rc.peak")}</span><b>{stat.peak.count}</b><small>{t("rc.at", { time: hm(stat.peak.t) })}</small></div>
              <div><span>{t("rc.low")}</span><b>{stat.low}</b></div>
              <div><span>{t("rc.avg")}</span><b>{stat.avg.toFixed(1)}</b></div>
            </div>
          )}
          {cmp && (
            <p className="rc-legend"><span><i />{t("rc.now")}</span><span><i className="cmp" />{yday.length ? t("rc.yday") : `${t("rc.yday")}: ${t("ks.noCmp")}`}</span></p>
          )}
          <div className="chart"><ResponsiveContainer width="100%" height={260}>
            <ComposedChart data={rows} margin={{ top: 8, right: 12, bottom: 4, left: 0 }}>
              <defs>
                <linearGradient id="rcFill" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="var(--accent)" stopOpacity={0.45} />
                  <stop offset="100%" stopColor="var(--accent)" stopOpacity={0.02} />
                </linearGradient>
              </defs>
              <CartesianGrid stroke="var(--line)" vertical={false} />
              <XAxis dataKey="t" type="number" scale="time" domain={["dataMin", "dataMax"]} tickFormatter={hm} minTickGap={48} stroke="var(--muted)" fontSize={11} />
              <YAxis stroke="var(--muted)" fontSize={11} allowDecimals={false} width={44} domain={[0, (m: number) => Math.max(m, 4)]}
                     label={{ value: t("rc.people"), angle: -90, position: "insideLeft", fill: "var(--muted)", fontSize: 11 }} />
              <Tooltip content={<Tip />} />
              <Area type="stepAfter" dataKey="count" stroke="var(--accent)" fill="url(#rcFill)" strokeWidth={2.5} connectNulls
                    isAnimationActive animationDuration={600} activeDot={{ r: 5 }} />
              {yday.length > 0 && <Line type="stepAfter" dataKey="yday" stroke="var(--muted)" strokeDasharray="5 4" strokeWidth={1.8} dot={false} connectNulls isAnimationActive={false} />}
              {stat && stat.peak.count > 0 && (
                <ReferenceDot x={stat.peak.t} y={stat.peak.count} r={5} fill="var(--warn)" stroke="var(--surface)" strokeWidth={2}
                              label={{ value: t("rc.peakAt", { n: stat.peak.count }), position: "top", fill: "var(--warn)", fontSize: 11 }} />
              )}
            </ComposedChart>
          </ResponsiveContainer></div>
        </>}
    </section>
  );
}
