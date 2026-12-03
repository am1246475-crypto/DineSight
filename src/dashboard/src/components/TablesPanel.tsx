import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNow } from "../hooks/useNow";
import { usePersisted } from "../hooks/usePersisted";
import type { useTables } from "../hooks/useTables";
import { useTableReplay } from "../hooks/useTableReplay";
import { useI18n } from "../i18n";
import { fmtDur, peopleText } from "../lib/duration";
import { byName, sinceMs, tablesToCsv, tableStats } from "../lib/tables";
import { FloorBackdrop } from "./FloorBackdrop";
import { IconDownload, IconTable } from "./Icons";
import { Replay } from "./Replay";
import { ErrorBox, SkeletonBox } from "./States";
import { isLong, TableMap } from "./TableMap";
import { config } from "../config";

type F = "all" | "free" | "occupied";

/** ids whose status changed since the previous render; they stay flagged for 1.5 s (used to pulse the table). */
function useChanged(tables: { id: string; status: string }[]) {
  const [changed, setChanged] = useState<string[]>([]);
  const prev = useRef<Record<string, string>>({});
  useEffect(() => {
    const ch = tables.filter((t) => prev.current[t.id] && prev.current[t.id] !== t.status).map((t) => t.id);
    prev.current = Object.fromEntries(tables.map((t) => [t.id, t.status]));
    if (!ch.length) return;
    setChanged(ch);
    const id = setTimeout(() => setChanged([]), 1500);
    return () => clearTimeout(id);
  }, [tables]);
  return changed;
}

const LIMITS = [30, 45, 60, 90, 120];

/** The live floor: the table polygons over the hall camera (or a plan), the replay scrubber, and the table list. */
export function TablesSection({ data, replay, longMin, onLongMin }: { data: ReturnType<typeof useTables>; replay: ReturnType<typeof useTableReplay>; longMin: number; onLongMin: (m: number) => void }) {
  const { t, locale } = useI18n();
  const { isLoading, layoutError, statusError, layoutLoaded, refetch, isFetching } = data;
  const wall = useNow(10_000);
  const tables = replay.shown;
  const now = replay.at ?? wall; // while replaying, "occupied for" is measured at the replayed moment
  const [filter, setFilter] = useState<F>("all");
  const [selected, setSelected] = useState<string | null>(null);
  const [bg, setBg] = usePersisted<"camera" | "plan">("dinesight.floorBg", "camera");
  const [bgOff, setBgOff] = useState(false); // the camera picture can't be shown (no stream / no file)
  const onUnavailable = useCallback(() => setBgOff(true), []);
  const changed = useChanged(tables);
  const sorted = useMemo(() => [...tables].sort(byName), [tables]);

  const busy = tables.filter((x) => x.status === "occupied");
  const free = tables.filter((x) => x.status === "free").length;
  const seated = busy.reduce((s, x) => s + x.people, 0);
  const { avg, longest } = tableStats(tables, now);
  const exportTables = () => {
    const url = URL.createObjectURL(new Blob([tablesToCsv(tables, now)], { type: "text/csv;charset=utf-8" }));
    const a = Object.assign(document.createElement("a"), { href: url, download: `dinesight-tables-${new Date(now).toISOString().slice(0, 16).replace(/[:T]/g, "-")}.csv` });
    a.click();
    URL.revokeObjectURL(url);
  };
  const pct = tables.length ? Math.round((busy.length / tables.length) * 100) : 0;
  const shown = sorted.filter((x) => filter === "all" || x.status === filter);
  const showCam = bg === "camera" && !bgOff;
  const ratio = `${config.frame.w} / ${config.frame.h}`;
  const FILTERS: [F, string][] = [["all", t("fl.all")], ["free", t("fl.free")], ["occupied", t("fl.occupied")]];
  const stateLabel = (s: string) => (s === "occupied" ? t("fl.occupied") : s === "free" ? t("fl.free") : t("fl.unknown"));

  return (
    <section className={`card floor-card ${replay.isReplay ? "is-replay" : ""}`} aria-label={t("fl.title")}>
      <div className="sec-head">
        <h2><IconTable /> {t("fl.title")}
          <em className={`pill floor-mode ${replay.isReplay ? "replay" : "ok"}`}>{replay.isReplay ? t("fl.replay", { time: new Date(now).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" }) }) : t("fl.live")}</em>
        </h2>
        <div className="sec-r floor-tools">
          {isFetching && !isLoading && <span className="pill">{t("fl.refreshing")}</span>}
          <div className="chips" role="group" aria-label={t("fl.bgLabel")}>
            <button className={`chip ${bg === "camera" ? "on" : ""}`} aria-pressed={bg === "camera"} onClick={() => { setBg("camera"); setBgOff(false); }}>{t("fl.bgCamera")}</button>
            <button className={`chip ${bg === "plan" ? "on" : ""}`} aria-pressed={bg === "plan"} onClick={() => setBg("plan")}>{t("fl.bgPlan")}</button>
          </div>
          <div className="chips" role="group" aria-label={t("fl.filterLabel")}>
            {FILTERS.map(([k, l]) => <button key={k} className={`chip ${filter === k ? "on" : ""}`} aria-pressed={filter === k} onClick={() => setFilter(k)}>{l}</button>)}
          </div>
        </div>
      </div>

      {layoutError ? <ErrorBox title={t("fl.loadErr")} error={layoutError} onRetry={refetch} busy={isFetching} />
        : isLoading ? <SkeletonBox ratio={ratio} label={t("fl.loadingMap")} />
        : layoutLoaded && tables.length === 0 ? <p className="empty">{t("fl.noTables")}</p>
        : <>
          {statusError && (
            <div className="warn-box" role="alert">
              <span>{t("fl.statusDown", { msg: statusError.message })}</span>
              <button className="ghost" onClick={refetch} disabled={isFetching}>{t("fl.tryAgain")}</button>
            </div>
          )}
          {bg === "camera" && bgOff && <p className="muted floor-note" role="status">{t("fl.camOff")}</p>}

          <TableMap tables={tables} now={now} longMin={longMin} filter={filter} selected={selected} changed={changed} onSelect={setSelected}
                    backdrop={showCam ? <FloorBackdrop onUnavailable={onUnavailable} /> : undefined} />

          <div className="legend">
            <span><i className="sw free" />{t("fl.free")}</span><span><i className="sw occupied" />{t("fl.occupied")}</span><span><i className="sw long" />{t("fl.over", { min: longMin })}</span>
            {statusError && <span><i className="sw unknown" />{t("fl.unknown")}</span>}
            <label className="limit">{t("fl.longAfter")}
              <select value={longMin} onChange={(e) => onLongMin(Number(e.target.value))} aria-label={t("fl.limitLabel")}>
                {LIMITS.map((m) => <option key={m} value={m}>{t("t.min", { n: m })}</option>)}
              </select>
            </label>
          </div>

          <Replay snaps={replay.snaps} at={replay.at} onAt={replay.setAt} total={tables.length} />

          <div className="tbl-stats">
            <div className="stat"><b>{tables.length}</b><span>{t("fl.stTables")}</span></div>
            <div className="stat free"><b>{free}</b><span>{t("fl.stFree")}</span></div>
            <div className="stat occupied"><b>{busy.length}</b><span>{t("fl.stOcc")}</span></div>
            <div className="stat"><b>{seated}</b><span>{t("fl.stSeated")}</span></div>
            {avg !== null && <div className="stat"><b>{fmtDur(avg, t)}</b><span>{t("fl.stAvg")}</span></div>}
            {longest && <div className="stat"><b>{longest.name}</b><span>{t("fl.stLongest", { d: fmtDur(longest.ms, t) })}</span></div>}
            <div className="gauge" aria-hidden="true"><i style={{ width: `${pct}%` }} /></div>
          </div>

          <details className="tlist-details">
            <summary>{t("fl.list")} <em className="pill">{tables.length}</em></summary>
            <div className="tlist-wrap">
              <table className="tlist">
                <thead><tr><th>{t("fl.colTable")}</th><th>{t("fl.colStatus")}</th><th>{t("fl.colPeople")}</th><th>{t("fl.colFor")}</th></tr></thead>
                <tbody>
                  {shown.map((x) => {
                    const d = sinceMs(x.since, now);
                    return (
                      <tr key={x.id} className={`${selected === x.id ? "sel" : ""} ${changed.includes(x.id) ? "changed" : ""}`}
                          onClick={() => setSelected(selected === x.id ? null : x.id)}>
                        <td><b>{x.id}</b>{x.name !== x.id && <small>{x.name}</small>}</td>
                        <td><span className={`st ${x.status} ${isLong(x, now, longMin) ? "long" : ""}`}>{stateLabel(x.status)}</span></td>
                        <td>{x.status === "occupied" ? peopleText(x.people, t) : "–"}</td>
                        <td>{x.status === "occupied" && d !== null ? fmtDur(d, t) : "–"}</td>
                      </tr>
                    );
                  })}
                  {shown.length === 0 && <tr><td colSpan={4} className="empty">{t("fl.noRows")}</td></tr>}
                </tbody>
              </table>
            </div>
          </details>
          <button className="ghost btn-ico export-tables" onClick={exportTables} disabled={!tables.length}><IconDownload /> {t("fl.export")}</button>
        </>}
    </section>
  );
}
