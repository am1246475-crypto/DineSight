import { useEffect, useRef } from "react";
import { useNow } from "../hooks/useNow";
import type { useNotifications } from "../hooks/useNotifications";
import { useI18n, type StringKey } from "../i18n";
import { agoText, fmtDur } from "../lib/duration";
import type { Rules } from "../lib/notifications";
import { IconAlert, IconBell, IconInfo } from "./Icons";

const RULES: [keyof Rules, StringKey][] = [["long", "nt.r.long"], ["capacity", "nt.r.capacity"], ["camera", "nt.r.camera"], ["connection", "nt.r.connection"], ["gap", "nt.r.gap"]];

type Hub = ReturnType<typeof useNotifications>;

/** The bell in the header: a history of alerts (not just toasts), what is unread, and which rules are on. */
export function NotificationCenter({ hub, open, onOpen }: { hub: Hub; open: boolean; onOpen: (o: boolean) => void }) {
  const { t, locale } = useI18n();
  const now = useNow(30_000);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) onOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") onOpen(false); };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", esc); };
  }, [open, onOpen]);

  const text = (k: string, v: Record<string, string | number>) => {
    const vars = { ...v, ...(typeof v.ms === "number" ? { dur: fmtDur(v.ms, t) } : {}) };
    return t(k as StringKey, vars);
  };

  return (
    <div className="more" ref={box}>
      <button className="ghost bell" aria-label={t("hdr.notif")} aria-expanded={open} title={t("hdr.notif")}
              onClick={() => { onOpen(!open); }}>
        <IconBell />
        {hub.unread > 0 && <span className="badge" aria-label={String(hub.unread)}>{hub.unread > 9 ? "9+" : hub.unread}</span>}
      </button>
      {open && (
        <div className="notif-pop" role="dialog" aria-label={t("nt.title")}>
          <div className="notif-head">
            <b>{t("nt.title")}</b>
            <div className="notif-toolbar">
              <button className="ghost" onClick={hub.markAllRead} disabled={!hub.unread}>{t("nt.markRead")}</button>
              <button className="ghost" onClick={hub.clear} disabled={!hub.list.length}>{t("nt.clear")}</button>
            </div>
          </div>
          {hub.list.length === 0 ? (
            <div className="empty-state"><span className="empty-ico"><IconBell /></span><b>{t("nt.none")}</b><small>{t("nt.noneSub")}</small></div>
          ) : (
            <ul className="notif-list">
              {hub.list.slice(0, 30).map((n) => (
                <li key={n.id} className={`notif-item ${n.level} ${n.read ? "" : "unread"}`}>
                  <span className="notif-ico">{n.level === "info" ? <IconInfo /> : <IconAlert />}</span>
                  <span className="notif-txt"><b>{text(`nt.${n.kind}.t`, n.vars)}</b><span>{text(`nt.${n.kind}.d`, n.vars)}</span></span>
                  <time className="notif-time" dateTime={new Date(n.t).toISOString()} title={new Date(n.t).toLocaleString(locale)}>{agoText(now - n.t, t)}</time>
                </li>
              ))}
            </ul>
          )}
          <div className="notif-rules">
            <h3>{t("nt.rules")}</h3>
            {RULES.map(([k, label]) => (
              <label key={k} className="rule">
                <span>{t(label)}</span>
                <input type="checkbox" checked={hub.rules[k]} onChange={(e) => hub.setRules({ ...hub.rules, [k]: e.target.checked })} />
              </label>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
