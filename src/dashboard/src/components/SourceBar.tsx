import { useEffect, useState } from "react";
import { config } from "../config";
import { ago } from "../lib/analytics";
import { useI18n, type StringKey } from "../i18n";
import type { ConnectionStatus, CountEvent } from "../types";

const WS: Record<ConnectionStatus, StringKey> = { connecting: "src.connecting", live: "src.connected", offline: "src.disconnected" };

/** Says where the numbers come from, and whether the pipeline looks alive. */
export function SourceBar({ status, events }: { status: ConnectionStatus; events: CountEvent[] }) {
  const { t } = useI18n();
  const [now, setNow] = useState(Date.now());
  useEffect(() => { const id = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(id); }, []);

  if (config.useMock) {
    return <div className="banner sim" role="status">{t("src.demo")}</div>;
  }
  const times = events.map((e) => Date.parse(e.timestamp));
  const last = times.length ? Math.max(...times) : null;
  const age = last === null ? null : now - last;
  const rate = times.filter((t) => now - t < 5 * 60_000).length / 5;
  return (
    <div className="banner real" role="status">
      <span>{t("src.source")}: <b>{config.apiUrl}</b></span>
      <span>{t("src.link")}: <b className={status}>{t(WS[status])}</b></span>
      <span>{t("src.last")}: <b>{age === null ? t("src.none") : t("src.ago", { t: ago(age) })}</b></span>
      <span>{t("src.rate")}: <b>{rate.toFixed(1)}</b> {t("src.rateUnit")}</span>
      {age !== null && age > 10 * 60_000 && <span className="stale">{t("src.stale")}</span>}
    </div>
  );
}
