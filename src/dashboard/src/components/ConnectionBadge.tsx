import { config } from "../config";
import { useNow } from "../hooks/useNow";
import { useI18n } from "../i18n";
import type { Retry } from "../hooks/useLive";
import type { ConnectionStatus } from "../types";

const secs = (retry: Retry | undefined, now: number) => (retry ? Math.max(0, Math.ceil((retry.at - now) / 1000)) : 0);

/** Small status indicator for the header: Live / Connecting / Reconnecting in Ns. */
export function ConnectionBadge({ status, retry }: { status: ConnectionStatus; retry?: Retry }) {
  const now = useNow(1000);
  const { t } = useI18n();
  const text = config.useMock ? t("conn.demo") : status === "live" ? t("conn.live") : status === "connecting" ? t("conn.connecting")
    : retry ? t("conn.retrying", { s: secs(retry, now) }) : t("conn.offline");
  return <span className="status" role="status" aria-live="polite"><span className={`dot ${config.useMock ? "live" : status}`} />{text}</span>;
}

/** Shown under the header while the live feed is down, so nobody trusts stale numbers by mistake. */
export function OfflineBanner({ status, retry, onRetry }: { status: ConnectionStatus; retry?: Retry; onRetry: () => void }) {
  const now = useNow(1000);
  const { t } = useI18n();
  if (config.useMock || status !== "offline") return null;
  return (
    <div className="offline-banner" role="alert">
      <span><b>{t("conn.lostT")}</b> {t("conn.lostD")} {retry ? t("conn.reconnect", { s: secs(retry, now), n: retry.attempt }) : t("conn.reconnecting")}</span>
      <button className="ghost" onClick={onRetry}>{t("conn.retryNow")}</button>
    </div>
  );
}
