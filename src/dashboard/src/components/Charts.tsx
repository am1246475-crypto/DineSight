import { Area, AreaChart, Bar, BarChart, CartesianGrid, Legend, ReferenceLine, ResponsiveContainer,
         Scatter, ScatterChart, Tooltip, XAxis, YAxis } from "recharts";
import { useI18n } from "../i18n";
import { EmptyState } from "./EmptyState";
import { config } from "../config";
import type { Analytics } from "../lib/analytics";

const tip = { contentStyle: { background: "var(--surface)", border: "1px solid var(--line)", borderRadius: 8, color: "var(--ink)" } };
const hmFor = (locale: string) => (t: number) => new Date(t).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" });
const ANIM = { isAnimationActive: true, animationDuration: 600, animationEasing: "ease-out" as const };

export function OccupancyChart({ series, cap }: { series: Analytics["series"]; cap: number }) {
  const { t, locale } = useI18n();
  const hm = hmFor(locale);
  if (series.length < 2) return <EmptyState title={t("ch.noEvents")} hint={t("ch.noEventsSub")} />;
  const top = Math.max(...series.map((s) => s.v));
  const showCap = top >= cap * 0.5; // only draw the capacity line when it is in a readable range
  return (
    <div className="chart"><ResponsiveContainer width="100%" height={240}>
      <AreaChart data={series}>
        <defs>
          <linearGradient id="occFill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--accent)" stopOpacity={0.45} />
            <stop offset="100%" stopColor="var(--accent)" stopOpacity={0.02} />
          </linearGradient>
        </defs>
        <CartesianGrid stroke="var(--line)" vertical={false} />
        <XAxis dataKey="t" type="number" domain={["dataMin", "dataMax"]} tickFormatter={hm} stroke="var(--muted)" fontSize={11} />
        <YAxis stroke="var(--muted)" fontSize={11} allowDecimals={false} width={30}
               domain={[0, (m: number) => Math.max(m, showCap ? cap : 0, 4)]} />
        <Tooltip {...tip} labelFormatter={hm} formatter={(v) => [v, t("ch.occupancy")]} />
        {showCap && <ReferenceLine y={cap} stroke="var(--bad)" strokeDasharray="5 4" label={{ value: t("ch.capacity"), fill: "var(--bad)", fontSize: 11, position: "insideTopLeft" }} />}
        <Area type="monotone" dataKey="v" stroke="var(--accent)" fill="url(#occFill)" strokeWidth={2.5} {...ANIM} />
      </AreaChart>
    </ResponsiveContainer></div>
  );
}

export function HourlyChart({ data }: { data: Analytics["hourly"] }) {
  const { t } = useI18n();
  if (!data.some((d) => d.enter || d.exit)) return <EmptyState title={t("ch.noData")} hint={t("ch.noDataSub")} />;
  return (
    <div className="chart"><ResponsiveContainer width="100%" height={240}>
      <BarChart data={data}>
        <CartesianGrid stroke="var(--line)" vertical={false} />
        <XAxis dataKey="hour" stroke="var(--muted)" fontSize={11} interval={2} />
        <YAxis stroke="var(--muted)" fontSize={11} allowDecimals={false} width={30} />
        <Tooltip {...tip} cursor={{ fill: "var(--line)", opacity: 0.4 }} />
        <Legend formatter={(v) => (v === "enter" ? t("ch.enter") : t("ch.exit"))} />
        <Bar dataKey="enter" fill="var(--enter)" radius={[4, 4, 0, 0]} {...ANIM} />
        <Bar dataKey="exit" fill="var(--exit)" radius={[4, 4, 0, 0]} {...ANIM} />
      </BarChart>
    </ResponsiveContainer></div>
  );
}

export function CamerasPanel({ cameras }: { cameras: Analytics["cameras"] }) {
  const { t } = useI18n();
  if (!cameras.length) return <EmptyState title={t("ch.noData")} hint={t("ch.noDataSub")} />;
  const max = Math.max(...cameras.map((c) => c.enter + c.exit), 1);
  return (
    <ul className="cams">
      {cameras.map((c) => (
        <li key={c.id}>
          <div><b>{c.id}</b><span>{t("ch.inOut", { e: c.enter, x: c.exit })}</span></div>
          <div className="bar"><i className="e" style={{ width: `${(c.enter / max) * 100}%` }} /><i className="x" style={{ width: `${(c.exit / max) * 100}%` }} /></div>
        </li>
      ))}
    </ul>
  );
}

/** Where people cross the virtual line (meta.anchor, in frame pixels): helps you tune the line. */
export function CrossingMap({ points }: { points: Analytics["crossings"] }) {
  const { t } = useI18n();
  if (!points.length) return <EmptyState title={t("ch.noCross")} hint={t("ch.noDataSub")} />;
  const { w, h } = config.frame;
  return (
    <div className="chart"><ResponsiveContainer width="100%" height={240}>
      <ScatterChart margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
        <CartesianGrid stroke="var(--line)" />
        <XAxis type="number" dataKey="x" domain={[0, w]} stroke="var(--muted)" fontSize={11} />
        <YAxis type="number" dataKey="y" domain={[0, h]} reversed stroke="var(--muted)" fontSize={11} width={30} />
        <ReferenceLine x={w * config.lineX} stroke="var(--warn)" strokeDasharray="4 4" />
        <Tooltip {...tip} cursor={{ strokeDasharray: "3 3" }} />
        <Scatter data={points.filter((p) => p.type === "enter")} fill="var(--enter)" fillOpacity={0.7} {...ANIM} />
        <Scatter data={points.filter((p) => p.type === "exit")} fill="var(--exit)" fillOpacity={0.7} {...ANIM} />
      </ScatterChart>
    </ResponsiveContainer></div>
  );
}
