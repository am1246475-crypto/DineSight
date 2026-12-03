import { ApiError } from "../api/client";
import { config } from "../config";
import { useI18n, type TFn } from "../i18n";

/** A short, human explanation for a failed request, in the language of the dashboard. */
export function describeError(e: unknown, t: TFn): string {
  if (e instanceof ApiError) {
    const path = e.path || "/";
    if (e.status === 0) return t("err.unreachable", { url: config.apiUrl });
    if (e.status === 404) return t("err.notFound", { path });
    if (e.status >= 500) return t("err.server", { path, msg: e.message });
    return t("err.other", { path, msg: e.message });
  }
  return e instanceof Error ? e.message : t("err.generic");
}

export function ErrorBox({ title, error, onRetry, busy }: { title: string; error: unknown; onRetry?: () => void; busy?: boolean }) {
  const { t } = useI18n();
  return (
    <div className="err-box" role="alert">
      <b>{title}</b>
      <span>{describeError(error, t)}</span>
      {onRetry && <button className="ghost" onClick={onRetry} disabled={busy}>{busy ? t("err.retrying") : t("err.retry")}</button>}
    </div>
  );
}

/** Shimmering placeholder. `ratio` keeps the layout from jumping when the real content arrives. */
export const SkeletonBox = ({ ratio, height, label }: { ratio?: string; height?: number; label: string }) => (
  <div className="skel-box" style={{ aspectRatio: ratio, height }} role="status" aria-label={label} />
);
