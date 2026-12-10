import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { getCameras } from "../api/client";
import { useI18n } from "../i18n";
import { cameraDisplayState, safeError, type CameraDisplayState } from "../lib/service";
import { EmptyState } from "./EmptyState";
import { ErrorBox, SkeletonBox } from "./States";

const STATE: Record<CameraDisplayState, [string, string]> = {
  online: ["Online", "متصلة"], offline: ["Offline", "غير متصلة"], unhealthy: ["Unhealthy", "بها مشكلة"],
  stale: ["Stale data", "بيانات قديمة"], unknown: ["Unknown", "غير معروفة"], disabled: ["Disabled", "معطلة"],
};

/** Read-only: the backend offers no camera controls. Health comes from GET /cameras (polled: the backend sends no camera WebSocket message). */
export function CameraHealth() {
  const { lang, locale } = useI18n();
  const L = (en: string, ar: string) => (lang === "ar" ? ar : en);
  const [picked, setPicked] = useState("");
  const q = useQuery({ queryKey: ["camera-health"], queryFn: getCameras, refetchInterval: 10_000 });
  const when = (v: string | null | undefined) => (v ? new Date(v).toLocaleString(locale) : "-");
  const shown = q.data?.filter((c) => !picked || c.id === picked) ?? [];
  return (
    <section className="card" aria-label={L("Camera health", "حالة الكاميرات")}>
      <div className="sec-head">
        <h2>{L("Camera health", "حالة الكاميرات")}</h2>
        <select value={picked} onChange={(e) => setPicked(e.target.value)} aria-label={L("Camera", "الكاميرا")}>
          <option value="">{L("All cameras", "كل الكاميرات")}</option>
          {q.data?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
      </div>
      {q.isError && <ErrorBox title={L("Could not load camera health", "تعذر تحميل حالة الكاميرات")} error={q.error} onRetry={() => q.refetch()} busy={q.isFetching} />}
      {q.isError && q.data && <p className="muted">{L("Showing the last data received; it may be out of date.", "نعرض آخر بيانات وصلت وقد تكون قديمة.")}</p>}
      {q.isLoading && <SkeletonBox height={80} label={L("Loading", "جارٍ التحميل")} />}
      {q.data && !q.data.length && <EmptyState title={L("No cameras configured", "لا توجد كاميرات")} />}
      {shown.map((c) => {
        const s = cameraDisplayState(c);
        const err = safeError(c.health?.last_error ?? null);
        return (
          <div className="sec-head" key={c.id} data-camera-id={c.id} data-state={s}>
            <div>
              <b>{c.name}</b> <span className={`chip st-cam-${s}`}>{STATE[s][lang === "ar" ? 1 : 0]}</span>
              <div className="muted">{c.id} | {c.role ?? "-"} | {c.enabled ? L("Enabled", "مفعّلة") : L("Disabled", "معطلة")} | FPS {c.health?.fps ?? "-"} | {L("Last frame", "آخر إطار")}: {when(c.health?.last_frame_at)}</div>
              {s === "stale" && <div className="muted">{L("No recent frames. This is not a confirmed offline status.", "لا توجد إطارات حديثة. هذا ليس تأكيدًا بأن الكاميرا متوقفة.")}</div>}
              {c.health?.updated_at && <div className="muted">{L("Reported", "آخر تقرير")}: {when(c.health.updated_at)}</div>}
              {err && <div className="muted">{err}</div>}
            </div>
          </div>
        );
      })}
    </section>
  );
}
