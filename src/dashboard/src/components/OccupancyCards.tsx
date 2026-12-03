import type { ReactNode } from "react";
import { discrepancy } from "../lib/tables";
import type { ConnectionStatus, Occupancy, RoomCountPoint } from "../types";
import { useCountUp } from "./Widgets";
import { Skel, useFlash } from "./Kpis";
import { IconCam, IconIn, IconOut, IconUsers } from "./Icons";
import { useNow } from "../hooks/useNow";
import { useI18n } from "../i18n";

function Card({ icon, label, source, badge, tone, value, loading, foot }: {
  icon: ReactNode; label: string; source: string; badge?: string; tone: string;
  value?: number; loading: boolean; foot?: ReactNode;
}) {
  const shown = useCountUp(value);
  const flash = useFlash(value);
  return (
    <div className={`card oc t-${tone}`}>
      <span className="k-label">{icon}{label}{badge && <em className={`oc-badge ${tone}`}>{badge}</em>}</span>
      {value !== undefined ? <b className={`oc-num ${flash ? "flash" : ""}`}>{shown}</b> : loading ? <Skel big /> : <b className="oc-num none">–</b>}
      <small className="oc-src">{source}</small>
      {foot && <small className="oc-foot">{foot}</small>}
    </div>
  );
}

/**
 * Five counters. Two of them answer the same question in different ways and must never be confused:
 *  - Customers / Staff: what the hall camera actually sees right now (room_count: meta.customers + meta.staff).
 *  - Entry Counter: what the entrance camera computed (entered - exited).
 * An old-format room_count (only `people`) still works: it is shown as customers and the staff card says it isn't reported yet.
 * The difference line compares the entrance counter with the hall TOTAL (customers + staff), because the entrance counts everyone who walks in.
 */
export function OccupancyCards({ occ, room, status }: { occ?: Occupancy; room?: RoomCountPoint; status: ConnectionStatus }) {
  const { t, locale } = useI18n();
  const now = useNow(1000);
  const d = discrepancy(occ?.current, room?.count);
  const loading = status === "connecting";
  const age = room ? Math.max(0, Math.round((now - room.t) / 1000)) : null;
  const ageText = age === null ? "" : age < 60 ? t("t.s", { n: age }) : t("t.min", { n: Math.floor(age / 60) });
  const clock = (ms: number) => new Date(ms).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  const updated = room ? t("oc.updated", { age: ageText, time: clock(room.t) }) : loading ? undefined : t("oc.waiting");
  return (
    <section aria-label={t("nav.overview")} className="oc-wrap">
      <div className="oc-grid">
        <Card tone="inside" icon={<IconUsers />} label={t("oc.customers")} badge={t("oc.actual")} value={room?.customers ?? room?.count} loading={loading}
              source={t("oc.customersSrc")} foot={updated} />
        <Card tone="staff" icon={<IconUsers />} label={t("oc.staff")} value={room?.staff} loading={loading} source={t("oc.staffSrc")}
              foot={room && room.staff === undefined ? t("oc.noStaff") : undefined} />
        <Card tone="entry" icon={<IconCam />} label={t("oc.entry")} badge={t("oc.computed")} value={occ?.current} loading={loading} source={t("oc.entrySrc")} />
        <Card tone="enter" icon={<IconIn />} label={t("oc.entered")} value={occ?.entered} loading={loading} source={t("oc.sinceStart")} />
        <Card tone="exit" icon={<IconOut />} label={t("oc.exited")} value={occ?.exited} loading={loading} source={t("oc.sinceStart")} />
      </div>
      {d && (
        <p className={`oc-diff ${d.level}`} role="status">
          <b>{d.level === "match" ? t("oc.match") : t("oc.diff", { d: `${d.diff > 0 ? "+" : ""}${d.diff}` })}</b>
          <span>
            {d.level === "match" && t("oc.msgMatch")}
            {d.diff > 0 && t("oc.msgMore", { n: Math.abs(d.diff) })}
            {d.diff < 0 && t("oc.msgLess", { n: Math.abs(d.diff) })}
            {room?.staff !== undefined && ` ${t("oc.diffNote")}`}
          </span>
        </p>
      )}
    </section>
  );
}
