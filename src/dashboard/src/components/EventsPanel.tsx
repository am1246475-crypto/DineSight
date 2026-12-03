import { useMemo, useState } from "react";
import { toCsv } from "../lib/analytics";
import { useI18n } from "../i18n";
import type { CountEvent } from "../types";
import { EmptyState } from "./EmptyState";

const fmtFor = (locale: string) => (iso: string) =>
  new Date(iso).toLocaleString(locale, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" });

interface Props { events: CountEvent[]; paused: boolean; onPause: (p: boolean) => void; error: boolean }

export function EventsPanel({ events, paused, onPause, error }: Props) {
  const { t, locale } = useI18n();
  const fmt = fmtFor(locale);
  const [type, setType] = useState("");
  const [q, setQ] = useState("");
  const rows = useMemo(
    () => events.filter((e) => (!type || e.event_type === type) && (!q || String(e.track_id).includes(q.trim()))),
    [events, type, q],
  );

  const exportCsv = () => {
    const url = URL.createObjectURL(new Blob([toCsv(rows)], { type: "text/csv;charset=utf-8" }));
    const a = document.createElement("a");
    a.href = url; a.download = `events-${new Date().toISOString().slice(0, 10)}.csv`; a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <>
      <div className="toolbar">
        <select value={type} onChange={(e) => setType(e.target.value)} aria-label={t("evp.type")}>
          <option value="">{t("evp.all")}</option><option value="enter">{t("ev.enter")}</option><option value="exit">{t("ev.exit")}</option>
        </select>
        <input placeholder={t("evp.search")} value={q} onChange={(e) => setQ(e.target.value)} inputMode="numeric" />
        <button className="ghost" onClick={() => onPause(!paused)}>{paused ? t("evp.resume") : t("evp.pause")}</button>
        <button onClick={exportCsv} disabled={!rows.length}>{t("evp.export", { n: rows.length })}</button>
      </div>
      {error ? <p className="alert" role="alert">{t("evp.err")}</p>
        : !rows.length ? <EmptyState title={t("evp.none")} hint={t("evp.noneSub")} /> : (
        <div className="scroll"><table>
          <thead><tr><th>{t("evp.time")}</th><th>{t("evp.camera")}</th><th>{t("evp.track")}</th><th>{t("evp.event")}</th><th>{t("evp.frame")}</th></tr></thead>
          <tbody>
            {rows.slice(0, 100).map((e, i) => (
              <tr key={e.id ?? `${e.timestamp}-${e.track_id}-${i}`}>
                <td>{fmt(e.timestamp)}</td><td>{e.camera_id}</td><td>{e.track_id}</td>
                <td><span className={`tag ${e.event_type}`}>{e.event_type === "enter" ? t("ev.enter") : t("ev.exit")}</span></td>
                <td>{e.meta?.frame ?? "–"}</td>
              </tr>
            ))}
          </tbody>
        </table></div>
      )}
      {rows.length > 100 && <p className="muted">{t("evp.showing", { n: rows.length })}</p>}
    </>
  );
}
