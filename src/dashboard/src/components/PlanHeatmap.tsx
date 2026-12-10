import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { getFloorPlans, getPlanHeatmap } from "../api/client";
import { camLabel } from "../cameras";
import { config } from "../config";
import { useI18n } from "../i18n";
import { heat, heatCss, heatGradientCss, planOverlayStatus, type PlanOverlay } from "../lib/heatmap";
import { EmptyState } from "./EmptyState";
import { ErrorBox, SkeletonBox } from "./States";

const CELL_PX = 8; // canvas resolution per grid cell: one element draws any number of cells

/** Floor-plan (plan-space) heatmap: the backend sums the cameras of one plan; the cells are drawn over the plan image in its own proportions. */
export function PlanHeatmap() {
  const { lang, locale } = useI18n();
  const L = (en: string, ar: string) => (lang === "ar" ? ar : en);
  const plans = useQuery({ queryKey: ["floorplans"], queryFn: getFloorPlans, staleTime: 300_000 });
  const [picked, setPicked] = useState("");
  const [camera, setCamera] = useState("");
  const [hours, setHours] = useState(24);
  const [size, setSize] = useState<{ src: string; ratio: number }>();
  const [imgFailed, setImgFailed] = useState<string>();
  const plan = plans.data?.find((p) => p.id === picked) ?? plans.data?.[0];
  const q = useQuery({
    queryKey: ["plan-heatmap", plan?.id, camera, hours], enabled: !!plan, refetchInterval: 60_000, placeholderData: (prev) => prev,
    queryFn: () => { const to = new Date(); return getPlanHeatmap({ planId: plan!.id, cameraId: camera || undefined, from: new Date(to.getTime() - hours * 3600_000).toISOString(), to: to.toISOString() }); },
  });
  const d = q.data;
  const ratio = plan && size?.src === plan.image ? size.ratio : undefined;
  const overlay: PlanOverlay = plan ? planOverlayStatus(d, plan.id, ratio) : "empty";
  const canvas = useRef<HTMLCanvasElement>(null);
  const hot = useMemo(() => (d?.cells ?? []).reduce((m, c) => Math.max(m, c[2]), 0), [d]);

  useEffect(() => {
    const c = canvas.current, ctx = c?.getContext?.("2d");
    if (!c || !ctx || !d || overlay !== "ok") return;
    c.width = d.w * CELL_PX; c.height = d.h * CELL_PX;
    for (const [x, y, v] of d.cells) { ctx.fillStyle = heatCss(heat(v, d.max), 0.65); ctx.fillRect(x * CELL_PX, y * CELL_PX, CELL_PX, CELL_PX); }
  }, [d, overlay]);

  const warn: Partial<Record<PlanOverlay, [string, string]>> = {
    "not-plan": ["The backend answered with image-space data for this floor plan, so nothing is drawn.", "الباك إند رجّع بيانات صورة وليس مخطط، لذلك لا نرسم شيئًا."],
    "wrong-plan": ["The data belongs to a different floor plan, so it is not shown.", "البيانات تخص مخططًا آخر، لذلك لا نعرضها."],
    uncalibrated: ["Calibration is missing, so positions are not shown. Physical positions cannot be claimed without it.", "المعايرة ناقصة، لذلك لا نعرض المواقع ولا ندّعي دقة المكان الفعلي."],
    mismatch: ["The grid does not have this image's proportions, so the overlay is not shown (it would be distorted).", "الشبكة لا تطابق أبعاد الصورة، لذلك لا نعرض الطبقة لأنها ستتشوّه."],
  };
  const meta = d?.meta;
  const when = (iso: string) => new Date(iso).toLocaleString(locale, { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
  return (
    <section className="card" aria-label={L("Floor-plan heatmap", "خريطة الحرارة على المخطط")}>
      <div className="sec-head">
        <h2>{L("Floor-plan heatmap", "خريطة الحرارة على المخطط")}</h2>
        <select value={plan?.id ?? ""} onChange={(e) => setPicked(e.target.value)} aria-label={L("Floor plan", "المخطط")} disabled={!plans.data?.length}>
          {plans.data?.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
        <select value={camera} onChange={(e) => setCamera(e.target.value)} aria-label={L("Camera", "الكاميرا")}>
          <option value="">{L("All cameras of this plan", "كل كاميرات المخطط")}</option>
          {config.cameras.map((c) => <option key={c.id} value={c.id}>{camLabel(c, lang)}</option>)}
        </select>
        <select value={hours} onChange={(e) => setHours(+e.target.value)} aria-label={L("Time window", "الفترة")}>
          <option value={1}>{L("Last hour", "آخر ساعة")}</option><option value={24}>{L("Last 24 hours", "آخر 24 ساعة")}</option><option value={168}>{L("Last 7 days", "آخر 7 أيام")}</option>
        </select>
      </div>
      {plans.isLoading && <SkeletonBox height={160} label={L("Loading", "جارٍ التحميل")} />}
      {plans.data && !plan && <EmptyState title={L("No floor plan configured", "لا يوجد مخطط للمطعم")} hint={L("List your plans in public/floorplans.json: [{ \"id\", \"name\", \"image\" }].", "اكتب المخططات في public/floorplans.json بصيغة [{ \"id\", \"name\", \"image\" }].")} />}
      {q.isError && <ErrorBox title={L("Could not load the heatmap", "تعذر تحميل الخريطة")} error={q.error} onRetry={() => q.refetch()} busy={q.isFetching} />}
      {q.isError && d && <p className="muted">{L("Showing the last data received.", "نعرض آخر بيانات وصلت.")}</p>}
      {plan && q.isLoading && <SkeletonBox height={60} label={L("Loading", "جارٍ التحميل")} />}
      {overlay === "empty" && plan && q.data && <p className="muted" role="status">{L("No heatmap data for this plan in the selected period.", "لا توجد بيانات حرارة لهذا المخطط في الفترة المختارة.")}</p>}
      {warn[overlay] && <p className="warn-box" role="alert"><span>{L(...(warn[overlay] as [string, string]))}</span></p>}
      {plan && d && (
        <div className="plan-meta muted" aria-label={L("Heatmap metadata", "بيانات الخريطة")}>
          <span>{L("Period", "الفترة")}: {when(new Date(Date.now() - hours * 3600_000).toISOString())} → {when(new Date().toISOString())}</span>
          {meta?.windowS !== undefined && <span>{L("Snapshot window", "نافذة اللقطة")}: {meta.windowS} {L("s", "ث")}</span>}
          {meta?.gridCellM !== undefined && <span>{L("Cell", "الخلية")}: {meta.gridCellM} m</span>}
          <span>{L("Grid", "الشبكة")}: {d.w}×{d.h}</span>
          <span>{L("Calibration", "المعايرة")}: {meta?.calibrationVersion ?? L("missing", "غير متاحة")}</span>
          {d.cells.length > 0 && <span>{L("Hottest cell", "أعلى خلية")}: {hot}</span>}
        </div>
      )}
      {plan && (
        <div className="plan-stage" style={ratio ? { aspectRatio: String(ratio) } : undefined}>
          {imgFailed === plan.image
            ? <p className="warn-box" role="alert"><span>{L("The floor-plan image could not be loaded.", "تعذر تحميل صورة المخطط.")}</span></p>
            : <img src={plan.image} alt={plan.name} onError={() => setImgFailed(plan.image)} onLoad={(e) => setSize({ src: plan.image, ratio: e.currentTarget.naturalWidth / e.currentTarget.naturalHeight })} />}
          {overlay === "ok" && <canvas ref={canvas} role="img" aria-label={L("Heat overlay", "طبقة الحرارة")} data-cells={d?.cells.length} />}
        </div>
      )}
      {overlay === "ok" && <div className="hm-legend" aria-hidden="true"><span>{L("Less", "أقل")}</span><i style={{ background: heatGradientCss() }} /><span>{L("More", "أكثر")}</span></div>}
    </section>
  );
}
