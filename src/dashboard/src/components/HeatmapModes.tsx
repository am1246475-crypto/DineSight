import type { ReactNode } from "react";
import { usePersisted } from "../hooks/usePersisted";
import { useI18n } from "../i18n";
import { PlanHeatmap } from "./PlanHeatmap";

/** One Heatmap page, two spaces: the camera picture (image space, the original view) or the restaurant floor plan (plan space). */
export function HeatmapModes({ image }: { image: ReactNode }) {
  const { lang } = useI18n();
  const [mode, setMode] = usePersisted<"image" | "plan">("dinesight.heatmap.mode", "image");
  const items: ["image" | "plan", string][] = [["image", lang === "ar" ? "صورة الكاميرا" : "Camera image"], ["plan", lang === "ar" ? "مخطط المطعم" : "Floor plan"]];
  return (
    <>
      <div className="chips" role="group" aria-label={lang === "ar" ? "نوع الخريطة" : "Heatmap space"}>
        {items.map(([k, l]) => <button key={k} className={`chip ${mode === k ? "on" : ""}`} aria-pressed={mode === k} onClick={() => setMode(k)}>{l}</button>)}
      </div>
      {mode === "plan" ? <PlanHeatmap /> : image}
    </>
  );
}
