import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { cancelReservation, createReservation, getAvailability, getReservations, getTableLayout, updateReservation } from "../api/client";
import { useNow } from "../hooks/useNow";
import { useI18n } from "../i18n";
import { validateReservation, type ReservationError } from "../lib/reservationForm";
import { dayBounds, nextStatuses } from "../lib/service";
import type { Reservation } from "../types";
import { EmptyState } from "./EmptyState";
import { IClose, IMore, INext, IPlus, IPrev, ISearch, IUsers } from "./ServiceUi";
import { describeError, ErrorBox } from "./States";

export const STATUS_LABEL: Record<string, [string, string]> = {
  pending: ["Pending", "قيد الانتظار"], confirmed: ["Confirmed", "مؤكد"], arrived: ["Arrived", "وصل"], seated: ["Seated", "جلس"],
  completed: ["Completed", "مكتمل"], cancelled: ["Cancelled", "ملغي"], no_show: ["No-show", "لم يحضر"],
};
const PAGE = 50;
const pad = (n: number) => String(n).padStart(2, "0");
/** Date -> value of an <input type="datetime-local"> in the viewer's own time zone */
const toInput = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
const local = (iso: string) => toInput(new Date(iso));
const dayKey = (iso: string) => local(iso).slice(0, 10);
const addMin = (value: string, m: number) => { const d = new Date(value); return Number.isFinite(d.getTime()) ? toInput(new Date(d.getTime() + m * 60_000)) : ""; };
const shiftDay = (date: string, by: number) => { const d = date ? new Date(`${date}T00:00:00`) : new Date(); d.setDate(d.getDate() + by); return toInput(d).slice(0, 10); };

const EMPTY = { name: "", contact: "", party: "2", table: "", start: "", end: "", notes: "" };
/** A new booking starts at the next half hour (or 19:00 of the day being viewed) and lasts 90 minutes. */
function defaultForm(date: string) {
  const d = new Date();
  let start: Date;
  if (date && date !== toInput(d).slice(0, 10)) start = new Date(`${date}T19:00:00`);
  else { start = new Date(d.getTime() + 30 * 60_000); start.setMinutes(start.getMinutes() < 30 ? 0 : 30, 0, 0); }
  return { ...EMPTY, start: toInput(start), end: toInput(new Date(start.getTime() + 90 * 60_000)) };
}

/** a calm, repeatable colour for a guest's avatar (hash of the name) */
const hue = (s: string) => { let h = 0; for (const c of s) h = (h * 31 + c.charCodeAt(0)) % 360; return h; };

const COUNTED = (r: Reservation) => r.status !== "cancelled" && r.status !== "no_show";

/** Guests expected in each hour of one day: every booking counts in each hour it overlaps. */
function HourStrip({ list, day, now, L }: { list: Reservation[]; day: string; now: number; L: (en: string, ar: string) => string }) {
  const model = useMemo(() => {
    const live = list.filter((r) => COUNTED(r) && dayKey(r.start_at) === day);
    if (!live.length) return null;
    const first = Math.min(...live.map((r) => new Date(r.start_at).getHours()));
    const last = Math.max(...live.map((r) => { const e = new Date(r.end_at); return dayKey(r.end_at) !== day ? 24 : e.getMinutes() || e.getSeconds() ? e.getHours() + 1 : e.getHours(); }));
    const lo = Math.min(11, first), hi = Math.min(24, Math.max(23, last));
    const hours = [];
    for (let h = lo; h < hi; h++) {
      const a = new Date(`${day}T${pad(h)}:00:00`).getTime(), b = a + 3_600_000;
      hours.push({ h, n: live.filter((r) => Date.parse(r.start_at) < b && Date.parse(r.end_at) > a).reduce((s, r) => s + r.party_size, 0) });
    }
    const peak = hours.reduce((m, x) => (x.n > m.n ? x : m), hours[0]);
    return { hours, peak };
  }, [list, day]);
  if (!model) return null;
  const { hours, peak } = model;
  const nowHour = dayKey(new Date(now).toISOString()) === day ? new Date(now).getHours() : -1;
  const peakText = L(`Busiest at ${pad(peak.h)}:00 with ${peak.n} guests`, `الذروة عند ${pad(peak.h)}:00 بعدد ${peak.n} ضيف`);
  return (
    <div className="rv-strip">
      <div className="rv-strip-h"><b>{L("Guests by hour", "الضيوف حسب الساعة")}</b><span>{peakText}</span></div>
      <div className="rv-bars" role="img" aria-label={`${L("Guests by hour", "الضيوف حسب الساعة")}. ${peakText}`}>
        {hours.map(({ h, n }) => (
          <div key={h} className={`rv-bc ${h === peak.h && n > 0 ? "peak" : ""} ${h === nowHour ? "now" : ""}`} title={`${pad(h)}:00 · ${n} ${L("guests", "ضيف")}`}>
            <div className="col"><i style={{ height: `${peak.n ? Math.max(n ? 8 : 0, (n / peak.n) * 100) : 0}%` }} /></div>
            <span>{pad(h)}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

export function ReservationsPage() {
  const { lang, locale, t } = useI18n();
  const L = (en: string, ar: string) => (lang === "ar" ? ar : en);
  const label = (s: string) => STATUS_LABEL[s]?.[lang === "ar" ? 1 : 0] ?? s;
  const qc = useQueryClient();
  const now = useNow(30_000);
  const [date, setDate] = useState("");
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const [form, setForm] = useState(EMPTY);
  const [editing, setEditing] = useState<number | null>(null);
  const [drawer, setDrawer] = useState(false);
  const [invalid, setInvalid] = useState<string[]>([]);
  const [limit, setLimit] = useState(PAGE);
  const [open, setOpen] = useState<number | null>(null);
  const [flash, setFlash] = useState("");

  // date and status are filtered by the backend; the list grows page by page ("Show more" raises the limit)
  const bounds = dayBounds(date);
  const q = useQuery({
    queryKey: ["reservations", "list", date, status, limit], refetchInterval: 15_000, placeholderData: (prev) => prev,
    queryFn: () => getReservations({ ...(bounds ?? {}), status: status || undefined, limit }),
  });
  const tables = useQuery({ queryKey: ["tables", "layout-form"], queryFn: getTableLayout });
  const tableName = (id: string) => tables.data?.find((x) => x.id === id)?.name ?? id;
  const minutes = Math.round((Date.parse(form.end) - Date.parse(form.start)) / 60_000);
  // capacity and conflicts come from the backend; the save request is still the final check
  const avail = useQuery({
    queryKey: ["reservations", "availability", form.table, form.start, minutes, editing], enabled: drawer && !!form.table && minutes > 0,
    queryFn: () => getAvailability({ tableId: form.table, startAt: new Date(form.start).toISOString(), durationMin: minutes, excludeId: editing ?? undefined }),
  });
  const capacity = avail.data?.capacity ?? undefined;

  const close = () => { setDrawer(false); setEditing(null); setInvalid([]); save.reset(); };
  const patchList = (r: Reservation | null) => {
    if (!r) return;
    qc.setQueriesData<Reservation[]>({ queryKey: ["reservations", "list"] }, (prev) => (Array.isArray(prev) ? prev.map((x) => (x.id === r.id ? r : x)) : prev));
  };
  const save = useMutation({
    mutationFn: (v: { kind: "create" | "edit" | "status" | "cancel"; id?: number; body?: Parameters<typeof createReservation>[0] }) =>
      v.kind === "create" ? createReservation(v.body ?? {}) : v.kind === "cancel" ? cancelReservation(v.id!) : updateReservation(v.id!, v.body ?? {}),
    onSuccess: (r, v) => {
      patchList(r); // the row shows the new status at once
      if (v.kind === "create" || v.kind === "edit") { setForm(EMPTY); setEditing(null); setInvalid([]); setDrawer(false); }
      setFlash(v.kind === "create" ? L("Reservation created", "تم إنشاء الحجز") : v.kind === "cancel" ? L("Reservation cancelled", "تم إلغاء الحجز") : L("Done", "تم تنفيذ العملية"));
      void qc.invalidateQueries({ queryKey: ["reservations"] });
    },
  });
  useEffect(() => { if (!flash) return; const id = setTimeout(() => setFlash(""), 4000); return () => clearTimeout(id); }, [flash]);
  useEffect(() => {
    if (!drawer) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") close(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const submit = () => {
    const errors: ReservationError[] = validateReservation({ name: form.name, partySize: Number(form.party), start: form.start, end: form.end, tableCapacity: capacity });
    const msgs: string[] = [];
    if (errors.includes("name")) msgs.push(L("Customer name is required.", "اسم العميل مطلوب."));
    if (errors.includes("partySize")) msgs.push(L("Party size must be a positive number.", "عدد الأفراد لازم يكون رقم موجب."));
    if (errors.includes("time")) msgs.push(L("End time must be after the start time.", "وقت النهاية لازم يكون بعد البداية."));
    if (!form.table) msgs.push(L("Choose a table.", "اختر الترابيزة."));
    if (errors.includes("capacity")) msgs.push(L(`This table seats ${capacity}.`, `سعة الترابيزة ${capacity} أفراد.`));
    setInvalid(msgs);
    if (msgs.length) return;
    save.mutate({
      kind: editing === null ? "create" : "edit", id: editing ?? undefined,
      body: { customer_name: form.name.trim(), customer_contact: form.contact || null, party_size: Number(form.party), table_id: form.table, start_at: new Date(form.start).toISOString(), end_at: new Date(form.end).toISOString(), notes: form.notes || null },
    });
  };
  const openNew = () => { save.reset(); setEditing(null); setInvalid([]); setForm(defaultForm(date)); setDrawer(true); };
  const openEdit = (r: Reservation) => {
    save.reset(); setEditing(r.id); setInvalid([]);
    setForm({ name: r.customer_name ?? "", contact: r.customer_contact ?? "", party: String(r.party_size), table: r.table_id, start: local(r.start_at), end: local(r.end_at), notes: r.notes ?? "" });
    setDrawer(true);
  };
  const set = (k: keyof typeof EMPTY, v: string) => setForm((f) => ({ ...f, [k]: v }));
  const party = Number(form.party) || 0;

  const needle = search.trim().toLowerCase();
  const list = useMemo(() => q.data ?? [], [q.data]);
  const rows = useMemo(() => list
    .filter((r) => !needle || `${r.customer_name ?? ""} ${r.customer_contact ?? ""} ${r.table_id} ${tableName(r.table_id)}`.toLowerCase().includes(needle))
    .sort((a, b) => Date.parse(a.start_at) - Date.parse(b.start_at)),
  [list, needle, tables.data]); // eslint-disable-line react-hooks/exhaustive-deps
  const groups = useMemo(() => {
    const m = new Map<string, Reservation[]>();
    for (const r of rows) { const k = dayKey(r.start_at); m.set(k, [...(m.get(k) ?? []), r]); }
    return [...m.entries()];
  }, [rows]);
  const stats = useMemo(() => {
    const active = list.filter((r) => ["pending", "confirmed", "arrived", "seated"].includes(r.status));
    return {
      total: list.length,
      upcoming: list.filter((r) => ["pending", "confirmed"].includes(r.status) && Date.parse(r.start_at) >= now).length,
      guests: active.reduce((s, r) => s + r.party_size, 0),
      seated: list.filter((r) => r.status === "seated").length,
    };
  }, [list, now]);

  const today = toInput(new Date(now)).slice(0, 10);
  const dayTitle = (k: string) => {
    if (k === today) return L("Today", "اليوم");
    if (k === shiftDay(today, 1)) return L("Tomorrow", "غدًا");
    if (k === shiftDay(today, -1)) return L("Yesterday", "أمس");
    return new Date(`${k}T00:00:00`).toLocaleDateString(locale, { weekday: "long", day: "numeric", month: "long" });
  };
  const clock = (iso: string) => new Date(iso).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" });
  const hint = (r: Reservation) => {
    if (r.status !== "pending" && r.status !== "confirmed") return null;
    const m = Math.round((Date.parse(r.start_at) - now) / 60_000);
    if (m > 0 && m <= 120) return { text: L(`in ${m} min`, `بعد ${m} د`), late: false, soon: m <= 30 };
    if (m < 0 && m >= -240) return { text: L(`${-m} min late`, `متأخر ${-m} د`), late: true, soon: false };
    return null;
  };
  const busy = save.isPending;
  const failure = save.isError ? describeError(save.error, t) : "";
  const SEGMENTS = ["", ...Object.keys(STATUS_LABEL)];
  const stripDay = date || today;
  const stripShown = list.some((r) => COUNTED(r) && dayKey(r.start_at) === stripDay);

  return (
    <section className="card svc rv" aria-label={t("nav.reservations")}>
      <div className="svc-head">
        <h2 className="svc-title">{t("nav.reservations")}</h2>
        <button className="rv-new" onClick={openNew}><IPlus /> {L("New reservation", "حجز جديد")}</button>
      </div>

      <div className={`rv-overview ${stripShown ? "" : "solo"}`}>
        <div className="rv-stats" aria-label={L("Summary of the list below", "ملخص القائمة")}>
          <div className="rv-stat"><b>{stats.total}</b><span>{L("Bookings", "الحجوزات")}</span></div>
          <div className="rv-stat"><b>{stats.upcoming}</b><span>{L("Upcoming", "القادمة")}</span></div>
          <div className="rv-stat"><b>{stats.guests}</b><span>{L("Guests expected", "الضيوف المتوقعون")}</span></div>
          <div className="rv-stat"><b>{stats.seated}</b><span>{L("Seated now", "جالسون الآن")}</span></div>
        </div>
        <HourStrip list={list} day={stripDay} now={now} L={L} />
      </div>

      <div className="svc-bar">
        <div className="rv-date">
          <div className="rv-nav">
            <button className="ghost rv-ico" aria-label={L("Previous day", "اليوم السابق")} onClick={() => { setDate(shiftDay(date, -1)); setLimit(PAGE); }}><IPrev /></button>
            <input type="date" value={date} onChange={(e) => { setDate(e.target.value); setLimit(PAGE); }} aria-label={L("Date", "التاريخ")} />
            <button className="ghost rv-ico" aria-label={L("Next day", "اليوم التالي")} onClick={() => { setDate(shiftDay(date, 1)); setLimit(PAGE); }}><INext /></button>
          </div>
          <div className="seg">
            <button className={`seg-b ghost ${date === today ? "on" : ""}`} aria-pressed={date === today} onClick={() => { setDate(today); setLimit(PAGE); }}>{L("Today", "اليوم")}</button>
            <button className={`seg-b ghost ${date === "" ? "on" : ""}`} aria-pressed={date === ""} onClick={() => { setDate(""); setLimit(PAGE); }}>{L("All dates", "كل التواريخ")}</button>
          </div>
        </div>
        <label className="rv-search"><ISearch />
          <input type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder={L("Search name, contact or table", "بحث بالاسم أو التواصل أو الترابيزة")} aria-label={L("Search", "بحث")} />
        </label>
      </div>
      <div className="seg rv-segs" role="group" aria-label={L("Status", "الحالة")}>
        {SEGMENTS.map((s) => (
          <button key={s || "all"} className={`seg-b rv-seg ghost ${s ? `s-${s}` : ""} ${status === s ? "on" : ""}`} aria-pressed={status === s} onClick={() => { setStatus(s); setLimit(PAGE); }}>
            {s && <span className="sd" aria-hidden="true" />}{s ? label(s) : L("All statuses", "كل الحالات")}
          </button>
        ))}
      </div>

      {flash && <p className="svc-flash" role="status">{flash}</p>}
      {!drawer && failure && <div className="warn-box" role="alert"><span>{failure}</span></div>}
      {q.isError && <ErrorBox title={L("Could not load reservations", "تعذر تحميل الحجوزات")} error={q.error} onRetry={() => q.refetch()} busy={q.isFetching} />}
      {q.isLoading && <div className="rv-list" role="status" aria-label={L("Loading", "جارٍ التحميل")}>{[0, 1, 2].map((i) => <div key={i} className="rv-row rv-skel skel-box" />)}</div>}
      {q.data && !rows.length && (
        <EmptyState title={L("No reservations", "لا توجد حجوزات")} />
      )}

      {groups.map(([k, items]) => (
        <div key={k} className="rv-group">
          <h3 className="rv-day">{dayTitle(k)} <small>{items.length}</small></h3>
          <div className="rv-list">
            {items.map((r) => {
              const h = hint(r);
              const next = nextStatuses(r.status).filter((s) => s !== "cancelled");
              const [primary, ...others] = next;
              const name = r.customer_name ?? "-";
              return (
                <div key={r.id} className="rv-row" data-reservation-id={r.id} data-status={r.status} data-soon={h?.soon ? "" : undefined}>
                  <div className="rv-main">
                    <div className="rv-time"><b>{clock(r.start_at)}</b><small>{L("until", "حتى")} {clock(r.end_at)}</small></div>
                    <div className="rv-guest">
                      <span className="rv-av" style={{ ["--h" as string]: hue(name) }} aria-hidden="true">{name.trim().charAt(0).toUpperCase() || "?"}</span>
                      <div><b>{name}</b>{r.customer_contact && <small>{r.customer_contact}</small>}</div>
                    </div>
                    <div className="rv-meta">
                      <span className="rv-pill" title={L("Party size", "عدد الأفراد")}><IUsers /> {r.party_size}</span>
                      <span className="rv-pill tbl" title={L("Table", "الترابيزة")}>{tableName(r.table_id)}</span>
                    </div>
                    <div className="rv-state">
                      <span className={`chip st-${r.status}`}>{label(r.status)}</span>
                      {h && <small className={h.late ? "late" : ""}>{h.text}</small>}
                    </div>
                    <div className="rv-act">
                      {primary && <button className="svc-btn" disabled={busy} onClick={() => save.mutate({ kind: "status", id: r.id, body: { status: primary } })}>{label(primary)}</button>}
                      <button className="ghost svc-btn" aria-expanded={open === r.id} onClick={() => setOpen(open === r.id ? null : r.id)}>{L("Details", "التفاصيل")}</button>
                      {(others.length > 0 || nextStatuses(r.status).length > 0) && (
                        <details className="more rv-menu">
                          <summary aria-label={L("More actions", "المزيد")}><IMore /></summary>
                          <div className="more-pop">
                            {others.map((s) => <button key={s} className="ghost" disabled={busy} onClick={(e) => { e.currentTarget.closest("details")?.removeAttribute("open"); save.mutate({ kind: "status", id: r.id, body: { status: s } }); }}>{label(s)}</button>)}
                            <button className="ghost" onClick={(e) => { e.currentTarget.closest("details")?.removeAttribute("open"); openEdit(r); }}>{L("Edit", "تعديل")}</button>
                            <button className="ghost danger" disabled={busy} onClick={(e) => { e.currentTarget.closest("details")?.removeAttribute("open"); if (window.confirm(L("Cancel this reservation?", "إلغاء هذا الحجز؟"))) save.mutate({ kind: "cancel", id: r.id }); }}>{L("Cancel reservation", "إلغاء الحجز")}</button>
                          </div>
                        </details>
                      )}
                    </div>
                  </div>
                  {open === r.id && (
                    <dl className="rv-detail" aria-label={L("Reservation details", "تفاصيل الحجز")}>
                      <div><dt>{L("Contact", "التواصل")}</dt><dd>{r.customer_contact ?? "-"}</dd></div>
                      <div><dt>{L("Party size", "عدد الأفراد")}</dt><dd>{r.party_size}</dd></div>
                      <div><dt>{L("Notes", "ملاحظات")}</dt><dd>{r.notes ?? "-"}</dd></div>
                      <div><dt>{L("Created", "أنشئ")}</dt><dd>{r.created_at ? new Date(r.created_at).toLocaleString(locale) : "-"}</dd></div>
                      <div><dt>{L("Updated", "آخر تحديث")}</dt><dd>{r.updated_at ? new Date(r.updated_at).toLocaleString(locale) : "-"}</dd></div>
                    </dl>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      ))}
      {(q.data?.length ?? 0) >= limit && limit < 1000 && <button className="ghost rv-more" disabled={q.isFetching} onClick={() => setLimit(Math.min(1000, limit + PAGE))}>{L("Show more", "عرض المزيد")}</button>}

      {drawer && (
        <div className="rv-layer">
          <div className="rv-scrim" onClick={close} />
          <aside className="rv-drawer" role="dialog" aria-modal="true" aria-label={editing === null ? L("Book a table", "حجز ترابيزة") : L("Edit reservation", "تعديل الحجز")}>
            <div className="rv-dh">
              <h3>{editing === null ? L("Book a table", "حجز ترابيزة") : L("Edit reservation", "تعديل الحجز")}</h3>
              <button className="ghost rv-ico" aria-label={L("Close", "إغلاق")} onClick={close}><IClose /></button>
            </div>
            <div className="rv-form">
              <label className="rv-f wide"><span>{L("Customer name", "اسم العميل")}</span><input autoFocus value={form.name} onChange={(e) => set("name", e.target.value)} /></label>
              <label className="rv-f"><span>{L("Contact", "التواصل")}</span><input value={form.contact} onChange={(e) => set("contact", e.target.value)} inputMode="tel" /></label>
              <div className="rv-f">
                <label htmlFor="rv-party"><span>{L("Party size", "عدد الأفراد")}</span></label>
                <div className="rv-step">
                  <button type="button" className="ghost" aria-label={L("Fewer guests", "أقل")} disabled={party <= 1} onClick={() => set("party", String(Math.max(1, party - 1)))}>−</button>
                  <input id="rv-party" type="number" min={1} value={form.party} onChange={(e) => set("party", e.target.value)} />
                  <button type="button" className="ghost" aria-label={L("More guests", "أكثر")} onClick={() => set("party", String(party + 1))}>+</button>
                </div>
              </div>
              <label className="rv-f wide"><span>{L("Table", "الترابيزة")}</span>
                <select value={form.table} onChange={(e) => set("table", e.target.value)}>
                  <option value="" />{(tables.data ?? []).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
                </select>
              </label>
              <label className="rv-f"><span>{L("Start", "البداية")}</span><input type="datetime-local" value={form.start} onChange={(e) => set("start", e.target.value)} /></label>
              <label className="rv-f"><span>{L("End", "النهاية")}</span><input type="datetime-local" value={form.end} onChange={(e) => set("end", e.target.value)} /></label>
              <div className="rv-f wide rv-dur" role="group" aria-label={L("Duration", "المدة")}>
                <span>{L("Duration", "المدة")}</span>
                <div className="seg">
                  {[60, 90, 120, 180].map((m) => (
                    <button key={m} type="button" className={`seg-b ghost ${minutes === m ? "on" : ""}`} aria-pressed={minutes === m} disabled={!form.start} onClick={() => set("end", addMin(form.start, m))}>{`${m / 60} ${L("h", "س")}`}</button>
                  ))}
                </div>
                {minutes > 0 && <small>{minutes} {L("min", "د")}</small>}
              </div>
              <label className="rv-f wide"><span>{L("Notes", "ملاحظات")}</span><textarea rows={3} value={form.notes} onChange={(e) => set("notes", e.target.value)} /></label>

              {avail.data && (
                <p className={`rv-avail ${avail.data.available ? "ok" : "bad"}`}>
                  <b>{L("Table capacity", "سعة الترابيزة")}</b>: {capacity ?? "-"}
                  {!avail.data.available && <span> · {L("Already booked at this time", "محجوزة في هذا الوقت")}</span>}
                </p>
              )}
              {(invalid.length > 0 || failure) && (
                <div className="warn-box" role="alert">{invalid.map((m) => <span key={m}>{m} </span>)}{failure && <span>{failure}</span>}</div>
              )}
            </div>
            <div className="rv-df">
              <button className="ghost" onClick={close}>{L("Discard", "تجاهل")}</button>
              <button onClick={submit} disabled={busy}>{editing === null ? L("Create reservation", "إنشاء حجز") : L("Save changes", "حفظ التعديل")}</button>
            </div>
          </aside>
        </div>
      )}
    </section>
  );
}
