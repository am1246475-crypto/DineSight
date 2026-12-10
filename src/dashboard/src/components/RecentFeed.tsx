import { useState } from "react";
import { camLabel } from "../cameras";
import { config } from "../config";
import { useNow } from "../hooks/useNow";
import { useI18n } from "../i18n";
import { agoText } from "../lib/duration";
import type { CountEvent } from "../types";
import { EmptyState } from "./EmptyState";
import { IconIn, IconOut } from "./Icons";

/** The latest 6 entries and exits, short and readable. */
export function RecentFeed({ events }: { events: CountEvent[] }) {
  const { t, lang } = useI18n();
  const now = useNow(10_000);
  const [camera, setCamera] = useState(""); // filters the events already loaded; nothing is summed across cameras
  const latest = [...events].filter((e) => !camera || e.camera_id === camera).sort((a, b) => Date.parse(b.timestamp) - Date.parse(a.timestamp)).slice(0, 6);
  return (
    <section className="card">
      <div className="sec-head"><h2>{t("rf.title")}</h2>
        <select value={camera} onChange={(e) => setCamera(e.target.value)} aria-label={t("occ.camera")}>
          <option value="">{t("occ.allCams")}</option>
          {config.cameras.map((c) => <option key={c.id} value={c.id}>{camLabel(c, lang)}</option>)}
        </select>
      </div>
      {latest.length === 0 ? <EmptyState title={t("rf.none")} hint={t("rf.noneSub")} /> : (
        <ul className="feed">
          {latest.map((e, i) => (
            <li key={e.id ?? `${e.timestamp}-${i}`} className={e.event_type}>
              <span className="feed-ico">{e.event_type === "enter" ? <IconIn /> : <IconOut />}</span>
              <span className="feed-txt"><b>{e.event_type === "enter" ? t("ev.enter") : t("ev.exit")} · {e.camera_id} #{e.track_id}</b></span>
              <small className="feed-time">{agoText(now - Date.parse(e.timestamp), t)}</small>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
