import { useMemo } from "react";
import { useNow } from "../hooks/useNow";
import { useI18n, type StringKey } from "../i18n";
import { fmtDur } from "../lib/duration";
import { buildAlerts } from "../lib/tables";
import type { TableView } from "../types";
import { IconAlert } from "./Icons";

interface Props { tables: TableView[]; longMin: number; entrance?: number; hall?: number; hallAt?: number }

/** What needs a manager's eyes right now. Shows nothing until there is data, and one quiet line when all is well. */
export function Attention({ tables, longMin, entrance, hall, hallAt }: Props) {
  const now = useNow(5_000);
  const { t } = useI18n();
  const alerts = useMemo(() => buildAlerts({ tables, now, longMin, entrance, hall, hallAt }), [tables, now, longMin, entrance, hall, hallAt]);
  const v = (vars: Record<string, string | number> = {}) => ({ ...vars, ...(typeof vars.ms === "number" ? { dur: fmtDur(vars.ms, t) } : {}) });
  if (entrance === undefined && hall === undefined && !tables.length) return null;
  if (!alerts.length) return <p className="att-ok" role="status">{t("br.calm")}</p>;
  return (
    <section className="att" aria-label={t("att.title")}>
      <h2>{t("att.title")} <em className="pill">{alerts.length}</em></h2>
      <ul>
        {alerts.map((a) => (
          <li key={a.id} className={`att-item ${a.level}`} role={a.level === "bad" ? "alert" : undefined}>
            <IconAlert />
            <div><b>{a.tk ? t(a.tk as StringKey, v(a.vars)) : a.title}</b><span>{a.dk ? t(a.dk as StringKey, v(a.vars)) : a.detail}</span></div>
          </li>
        ))}
      </ul>
    </section>
  );
}
