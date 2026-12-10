import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTableName } from "../hooks/useTableName";
import { getStaffVisits } from "../api/client";
import { camLabel } from "../cameras";
import { config } from "../config";
import { useI18n } from "../i18n";
import { EmptyState } from "./EmptyState";
import { spanOf } from "./ServiceUi";
import { ErrorBox, SkeletonBox } from "./States";

const today = () => new Date().toLocaleDateString("en-CA");

/** Detected staff-table visits for one day. New visits arrive over the WebSocket (see useLive) and are merged into this list. */
export function StaffVisits() {
  const { lang, locale } = useI18n();
  const L = (en: string, ar: string) => (lang === "ar" ? ar : en);
  const tableName = useTableName();
  const [date, setDate] = useState(today);
  const [camera, setCamera] = useState("");
  const [table, setTable] = useState("");
  const [limit, setLimit] = useState(50);
  const q = useQuery({ queryKey: ["staff-visits", date, camera], enabled: !!date, refetchInterval: 60_000, queryFn: () => getStaffVisits({ date, cameraId: camera || undefined }) });
  const all = q.data ?? [];
  const time = (v: string | null) => (v ? new Date(v).toLocaleString(locale) : "-");
  const rows = all.filter((v) => !table || v.table_id === table);
  const secs = (n: number | null) => (n === null ? "-" : n < 60 ? `${n} ${L("s", "ث")}` : spanOf(n * 1000, lang));
  const clock = (v: string | null) => (v ? new Date(v).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" }) : "-");
  return (
    <section className="card svc" aria-label={L("Detected staff-table visits", "زيارات الموظفين المرصودة للترابيزات")}>
      <div className="svc-head">
        <h2 className="svc-title sv-title">{L("Detected staff-table visits", "زيارات الموظفين المرصودة للترابيزات")}</h2>
        <div className="sv-filters">
          <input type="date" value={date} onChange={(e) => { setDate(e.target.value); setLimit(50); }} aria-label={L("Date", "التاريخ")} />
          <select className="svc-select" value={camera} onChange={(e) => setCamera(e.target.value)} aria-label={L("Camera", "الكاميرا")}>
            <option value="">{L("All cameras", "كل الكاميرات")}</option>
            {config.cameras.map((c) => <option key={c.id} value={c.id}>{camLabel(c, lang)}</option>)}
          </select>
          <select className="svc-select" value={table} onChange={(e) => setTable(e.target.value)} aria-label={L("Table", "الترابيزة")}>
            <option value="">{L("All tables", "كل الترابيزات")}</option>
            {[...new Set(all.map((v) => v.table_id))].map((id) => <option key={id} value={id}>{tableName(id) ?? id}</option>)}
          </select>
        </div>
      </div>
      {q.isError && <ErrorBox title={L("Could not load visits", "تعذر تحميل الزيارات")} error={q.error} onRetry={() => q.refetch()} busy={q.isFetching} />}
      {q.isLoading && <SkeletonBox height={80} label={L("Loading", "جارٍ التحميل")} />}
      {q.data && !rows.length && <EmptyState title={L("No visits for these filters", "لا توجد زيارات مطابقة")} />}
      {rows.length > 0 && (
        <div className="sv-wrap">
          <table className="sv-table">
            <thead>
              <tr>
                <th>{L("Table", "الترابيزة")}</th><th>{L("Camera", "الكاميرا")}</th><th>{L("Time", "الوقت")}</th>
                <th>{L("Time at table", "المدة عند الترابيزة")}</th><th>{L("Staff track", "رقم تتبع الموظف")}</th><th>{L("Confidence", "الثقة")}</th>
              </tr>
            </thead>
            <tbody>
              {rows.slice(0, limit).map((v) => (
                <tr key={v.id} data-visit-id={v.id}>
                  <td><span className="al-tbl">{tableName(v.table_id) ?? v.table_id}</span></td>
                  <td>{v.camera_id ?? "-"}</td>
                  <td title={`${time(v.started_at)} - ${time(v.ended_at)}`}>{clock(v.started_at)} – {clock(v.ended_at)}</td>
                  <td>{secs(v.dwell_s)}</td>
                  <td>{v.staff_track_id ?? "-"}</td>
                  <td>{v.confidence != null ? <span className="sv-conf"><span className="al-track" role="presentation"><i style={{ width: `${Math.round(v.confidence * 100)}%` }} /></span>{Math.round(v.confidence * 100)}%</span> : "-"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {rows.length > limit && <button className="ghost svc-more" onClick={() => setLimit(limit + 50)}>{L("Show more", "عرض المزيد")}</button>}
    </section>
  );
}
