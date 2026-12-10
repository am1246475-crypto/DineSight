import { useMemo, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTableName } from "../hooks/useTableName";
import { useNow } from "../hooks/useNow";
import { alertAction, getAlerts } from "../api/client";
import { mergeAlert } from "../lib/service";
import type { ServiceAlert } from "../types";
import { useI18n } from "../i18n";
import { alertLabel } from "../lib/serviceAlerts";
import { EmptyState } from "./EmptyState";
import { ago, IAlertTri, IBellRing, ICheck, IEyeOff, IHourglass, IInbox, ITable, IUsers, spanOf } from "./ServiceUi";
import { describeError, ErrorBox, SkeletonBox } from "./States";

type Tab = "active" | "open" | "acknowledged" | "resolved";
const TABS: Tab[] = ["active", "open", "acknowledged", "resolved"];
const ICONS: Record<string, () => ReactNode> = { greeting_delay: IBellRing, no_service_attention: IEyeOff, overstay: IHourglass };
const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : null);

/** open alerts are amber, turn red once the time limit is passed; acknowledged is blue; resolved is green */
function toneOf(a: ServiceAlert): "warn" | "bad" | "info" | "ok" {
  if (a.status === "resolved") return "ok";
  if (a.status === "acknowledged") return "info";
  const e = num(a.metadata?.elapsed_s), l = num(a.metadata?.threshold_s);
  return e !== null && l !== null && e > l ? "bad" : "warn";
}

export function AlertsPage() {
  const { t, lang, locale } = useI18n();
  const L = (en: string, ar: string) => (lang === "ar" ? ar : en);
  const qc = useQueryClient();
  const tableName = useTableName();
  const now = useNow(30_000);
  const [status, setStatus] = useState<Tab>("active");
  const [type, setType] = useState("");
  const [limit, setLimit] = useState(50);
  const q = useQuery({ queryKey: ["alerts"], queryFn: () => getAlerts(), refetchInterval: 30_000 }); // new alerts arrive over the WebSocket (useLive); this poll is only a safety net
  const act = useMutation({
    mutationFn: (v: { id: number; action: "acknowledge" | "resolve" }) => alertAction(v.id, v.action),
    // the backend answers with the updated alert: the card changes at once, and a repeat of the same message cannot add a second card
    onSuccess: (a) => { if (a) qc.setQueryData<ServiceAlert[]>(["alerts"], (prev) => (prev ? mergeAlert(prev, a) : [a])); },
    onError: () => qc.invalidateQueries({ queryKey: ["alerts"] }), // e.g. someone else already resolved it: show the real state
  });

  const all = useMemo(() => q.data ?? [], [q.data]);
  const counts = useMemo(() => {
    const open = all.filter((a) => a.status === "open"), ack = all.filter((a) => a.status === "acknowledged");
    const longest = open.reduce((m, a) => Math.max(m, now - Date.parse(a.created_at)), 0);
    return { active: open.length + ack.length, open: open.length, acknowledged: ack.length, resolved: all.length - open.length - ack.length, longest };
  }, [all, now]);
  const rows = all.filter((a) => (status === "active" ? a.status !== "resolved" : a.status === status) && (!type || a.alert_type === type));

  const headline = counts.open
    ? L(`${counts.open} waiting for a response · longest ${spanOf(counts.longest, "en")}`, `${counts.open} تنتظر ردًا · الأطول ${spanOf(counts.longest, "ar")}`)
    : L("Nothing is waiting for a response", "لا يوجد ما ينتظر ردًا");

  return (
    <section className="card svc" aria-label={t("nav.alerts")}>
      <div className="svc-head">
        <h2 className="svc-title">{t("nav.alerts")}</h2>
        <p className={`al-headline ${counts.open ? "hot" : ""}`} aria-live="polite">{q.data && <><span className="al-pulse" aria-hidden="true" />{headline}</>}</p>
      </div>

      <div className="svc-bar">
        <div className="seg" role="group" aria-label={t("al.status")}>
          {TABS.map((s) => (
            <button key={s} className={`seg-b ghost ${status === s ? "on" : ""}`} aria-pressed={status === s} onClick={() => { setStatus(s); setLimit(50); }}>
              {t(`al.${s}`)}<i>{counts[s]}</i>
            </button>
          ))}
        </div>
        <select className="svc-select" value={type} onChange={(e) => { setType(e.target.value); setLimit(50); }} aria-label={t("al.type")}>
          <option value="">{t("al.allTypes")}</option>
          {["greeting_delay", "no_service_attention", "overstay"].map((v) => <option key={v} value={v}>{alertLabel(v, lang)}</option>)}
        </select>
      </div>

      {act.isError && <p className="warn-box" role="alert"><span>{describeError(act.error, t)}</span></p>}
      {act.isSuccess && <p className="svc-flash" role="status">{L("Done", "تم تنفيذ العملية")}</p>}
      {q.isError && <ErrorBox title={t("al.error")} error={q.error} onRetry={() => q.refetch()} busy={q.isFetching} />}
      {q.isLoading && <div className="al-list"><SkeletonBox height={104} label={L("Loading", "جارٍ التحميل")} /></div>}
      {q.data && !rows.length && (
        <EmptyState icon={<IInbox />} title={t("al.empty")} />
      )}

      <div className="al-list">
        {rows.slice(0, limit).map((a) => {
          const tone = toneOf(a);
          const Icon = ICONS[a.alert_type] ?? IAlertTri;
          const elapsed = num(a.metadata?.elapsed_s), threshold = num(a.metadata?.threshold_s), people = num(a.metadata?.people);
          const lastVisit = typeof a.metadata?.last_staff_visit_at === "string" ? a.metadata.last_staff_visit_at : null;
          const over = elapsed !== null && threshold !== null && elapsed > threshold;
          const pct = elapsed !== null && threshold ? Math.min(100, (elapsed / threshold) * 100) : 0;
          const created = new Date(a.created_at);
          return (
            <article key={a.id} className="al-card" data-alert-id={a.id} data-status={a.status} data-tone={tone}>
              <span className="al-ico" aria-hidden="true"><Icon /></span>
              <div className="al-body">
                <div className="al-top">
                  <b className="al-title">{alertLabel(a.alert_type, lang)}</b>
                  <span className={`chip st-${a.status}`}>{t(`al.${a.status}`)}</span>
                </div>
                <div className="al-sub">
                  <span className="al-tbl"><ITable />{tableName(a.table_id) ?? t("al.table", { id: a.table_id })}</span>
                  <time dateTime={a.created_at} title={created.toLocaleString(locale)}>{ago(now - created.getTime(), lang)}</time>
                  {a.session_id !== null && <span className="al-dim">{t("al.session", { id: a.session_id })}</span>}
                  {people !== null && <span className="al-dim"><IUsers />{people}</span>}
                </div>
                {elapsed !== null && threshold !== null && threshold > 0 ? (
                  <div className={`al-meter ${over ? "over" : ""}`}>
                    <div className="al-meter-h">
                      <span>{t("al.elapsed", { n: Math.round(elapsed / 60) })}</span>
                      <span>{over ? L(`${Math.round((elapsed - threshold) / 60)} min over the ${Math.round(threshold / 60)} min limit`, `تجاوز الحد (${Math.round(threshold / 60)} د) بمقدار ${Math.round((elapsed - threshold) / 60)} د`) : L(`Limit ${Math.round(threshold / 60)} min`, `الحد ${Math.round(threshold / 60)} د`)}</span>
                    </div>
                    <div className="al-track" role="presentation"><i style={{ width: `${pct}%` }} /></div>
                  </div>
                ) : elapsed !== null ? (
                  <p className="al-dim al-line">{t("al.elapsed", { n: Math.round(elapsed / 60) })}</p>
                ) : null}
                {lastVisit && <p className="al-dim al-line">{L("Last staff visit", "آخر زيارة من الموظفين")} {new Date(lastVisit).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" })}</p>}
              </div>
              <div className="al-act">
                {a.status === "open" && <button className="svc-btn" disabled={act.isPending} onClick={() => act.mutate({ id: a.id, action: "acknowledge" })}>{t("al.ack")}</button>}
                {a.status !== "resolved" && (
                  <button className={`svc-btn ${a.status === "open" ? "ghost" : ""}`} disabled={act.isPending} onClick={() => act.mutate({ id: a.id, action: "resolve" })}>{t("al.resolve")}</button>
                )}
                {a.status === "resolved" && <span className="al-done"><ICheck />{L("Closed", "مغلق")}</span>}
              </div>
            </article>
          );
        })}
      </div>
      {rows.length > limit && <button className="ghost svc-more" onClick={() => setLimit(limit + 50)}>{L("Show more", "عرض المزيد")}</button>}
    </section>
  );
}
