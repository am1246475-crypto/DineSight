import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { getSnapshotUrl } from "../api/client";
import { camLabel } from "../cameras";
import { config } from "../config";
import { useHeatmap } from "../hooks/useHeatmap";
import { useNow } from "../hooks/useNow";
import { usePersisted } from "../hooks/usePersisted";
import { useI18n, type StringKey } from "../i18n";
import { DEFAULT_GRID, SLIDER_STEP_MIN, anchorFor, heat, heatCss, heatGradientCss, pointToCell, sliderToRange } from "../lib/heatmap";
import type { HeatmapData } from "../types";
import { IconAlert, IconHeat } from "./Icons";
import { ErrorBox } from "./States";
import { fmtWait } from "./WaitEstimateCard";

const SPANS: [number, StringKey][] = [[360, "hm.s6"], [1440, "hm.s24"], [10080, "hm.s7d"]];
const defaultSel = (units: number): [number, number] => [Math.max(0, units - Math.max(4, Math.round(units / 4))), units];

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => { const id = setTimeout(() => setV(value), ms); return () => clearTimeout(id); }, [value, ms]);
  return v;
}

/** Two thumbs on one track: start and end of the period. Always left-to-right, like the time axis of every chart. */
function DualSlider({ max, value, onChange, labelA, labelB, textA, textB }: {
  max: number; value: [number, number]; onChange: (v: [number, number]) => void; labelA: string; labelB: string; textA: string; textB: string;
}) {
  const [a, b] = value;
  return (
    <div className="dual">
      <div className="dual-track"><i style={{ left: `${(a / max) * 100}%`, width: `${((b - a) / max) * 100}%` }} /></div>
      <input type="range" min={0} max={max} step={1} value={a} aria-label={labelA} aria-valuetext={textA} onChange={(e) => onChange([Math.min(+e.target.value, b - 1), b])} />
      <input type="range" min={0} max={max} step={1} value={b} aria-label={labelB} aria-valuetext={textB} onChange={(e) => onChange([a, Math.max(+e.target.value, a + 1)])} />
    </div>
  );
}

/**
 * Camera snapshot with the heat cells drawn over it on a canvas. Cells are normalized to the WHOLE picture
 * (the CV resizes the frame, it never crops), so the canvas takes the picture's own aspect ratio and the grid always lines up.
 */
function HeatCanvas({ data, src, showGrid, opacity, alt, overlay, dim }: {
  data?: HeatmapData; src: string; showGrid: boolean; opacity: number; alt: string; overlay?: ReactNode; dim?: boolean;
}) {
  const { t } = useI18n();
  const wrap = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [img, setImg] = useState<HTMLImageElement | null>(null);
  const [imgFailed, setImgFailed] = useState(false);
  const [px, setPx] = useState(0);
  const [hover, setHover] = useState<[number, number] | null>(null);
  const w = data?.w ?? DEFAULT_GRID.w, h = data?.h ?? DEFAULT_GRID.h;
  const aspect = img && img.naturalHeight ? img.naturalWidth / img.naturalHeight : config.frame.w / config.frame.h;
  const byCell = useMemo(() => new Map((data?.cells ?? []).map(([x, y, v]) => [y * w + x, v])), [data, w]);

  useEffect(() => {
    setImg(null); setImgFailed(false);
    if (!src) { setImgFailed(true); return; }
    const im = new Image();
    im.onload = () => setImg(im);
    im.onerror = () => setImgFailed(true);
    im.src = src;
    return () => { im.onload = im.onerror = null; };
  }, [src]);

  useEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setPx(el.clientWidth));
    ro.observe(el); setPx(el.clientWidth);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    const c = canvas.current, ctx = c?.getContext("2d");
    if (!c || !ctx || px <= 0) return;
    const dpr = window.devicePixelRatio || 1;
    const cw = Math.round(px * dpr), ch = Math.round((px / aspect) * dpr);
    c.width = cw; c.height = ch;
    if (img) ctx.drawImage(img, 0, 0, cw, ch);
    else { const g = ctx.createLinearGradient(0, 0, 0, ch); g.addColorStop(0, "#2b3036"); g.addColorStop(1, "#1b1f24"); ctx.fillStyle = g; ctx.fillRect(0, 0, cw, ch); }
    const sx = cw / w, sy = ch / h;
    if (data) for (const [x, y, v] of data.cells) {
      const k = heat(v, data.max);
      ctx.fillStyle = heatCss(k, (0.18 + 0.72 * k) * opacity);
      ctx.fillRect(x * sx, y * sy, sx + 0.5, sy + 0.5);
    }
    if (showGrid) {
      ctx.strokeStyle = "rgba(255,255,255,.16)"; ctx.lineWidth = 1;
      ctx.beginPath();
      for (let x = 0; x <= w; x++) { ctx.moveTo(Math.round(x * sx) + 0.5, 0); ctx.lineTo(Math.round(x * sx) + 0.5, ch); }
      for (let y = 0; y <= h; y++) { ctx.moveTo(0, Math.round(y * sy) + 0.5); ctx.lineTo(cw, Math.round(y * sy) + 0.5); }
      ctx.stroke();
    }
    if (hover) { ctx.strokeStyle = "#fff"; ctx.lineWidth = 2 * dpr; ctx.strokeRect(hover[0] * sx, hover[1] * sy, sx, sy); }
  }, [img, data, px, aspect, w, h, showGrid, opacity, hover]);

  const move = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    setHover(pointToCell(e.clientX - r.left, e.clientY - r.top, r.width, r.height, w, h));
  };
  const hv = hover ? byCell.get(hover[1] * w + hover[0]) ?? 0 : null;

  return (
    <div>
      {imgFailed && <p className="warn-box" role="note"><IconAlert /><span>{t("hm.noSnap")}</span></p>}
      <div className={`hm-stage ${dim ? "dim" : ""}`} ref={wrap} style={{ aspectRatio: String(aspect) }}>
        <canvas ref={canvas} role="img" aria-label={alt} onPointerMove={move} onPointerLeave={() => setHover(null)} />
        {overlay && <div className="hm-overlay">{overlay}</div>}
      </div>
      <p className="muted hm-readout" aria-live="polite">{hover && hv !== null ? t("hm.cell", { x: hover[0], y: hover[1], v: hv }) : t("hm.hint")}</p>
    </div>
  );
}

/** Page for GET /heatmap + the camera snapshot: coloured cells over the picture, a period slider and a camera picker. */
export function HeatmapPage() {
  const { t, lang, locale } = useI18n();
  const cams = config.cameras;
  const preferred = cams.find((c) => c.id === "wide" || c.id === "hall") ?? cams[0];
  const [saved, setSaved] = usePersisted("dinesight.heatmap.camera", preferred?.id ?? "");
  const camId = cams.some((c) => c.id === saved) ? saved : preferred?.id ?? "";
  const cam = cams.find((c) => c.id === camId);
  const [spanMin, setSpanMin] = useState(1440);
  const units = spanMin / SLIDER_STEP_MIN;
  const [sel, setSel] = useState<[number, number]>(defaultSel(1440 / SLIDER_STEP_MIN));
  const [showGrid, setShowGrid] = useState(false);
  const [opacity, setOpacity] = useState(0.85);
  const now = useNow(60_000);
  const anchor = anchorFor(now);

  const shown = useMemo(() => sliderToRange(anchor, spanMin, sel[0], sel[1]), [anchor, spanMin, sel]);
  const settled = useDebounced(sel, 300); // the request waits until the slider stops moving
  const range = useMemo(() => sliderToRange(anchor, spanMin, settled[0], settled[1]), [anchor, spanMin, settled]);
  const q = useHeatmap({ ...range, cameraId: camId });
  const data = q.data;

  const stamp = (iso: string) => new Date(iso).toLocaleString(locale, { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
  const minutes = Math.round((Date.parse(shown.to) - Date.parse(shown.from)) / 60_000);
  const hot = useMemo(() => (data?.cells ?? []).reduce<[number, number, number] | null>((a, c) => (!a || c[2] > a[2] ? c : a), null), [data]);
  const pickSpan = (m: number) => { setSpanMin(m); setSel(defaultSel(m / SLIDER_STEP_MIN)); };

  const overlay = q.isError && !data ? <ErrorBox title={t("hm.error")} error={q.error} onRetry={() => q.refetch()} busy={q.isFetching} />
    : q.isLoading ? <span className="hm-msg" role="status">{t("hm.loading")}</span>
    : data?.meta?.space === "plan" ? <span className="hm-msg" role="status">{t("hm.planUnsupported")}</span>
    : data && !data.cells.length ? <span className="hm-msg" role="status">{t("hm.empty")}</span>
    : undefined;

  return (
    <section className="card" aria-label={t("nav.heatmap")}>
      <div className="sec-head">
        <h2><IconHeat /> {t("hm.title")}</h2>
        <select value={camId} onChange={(e) => setSaved(e.target.value)} aria-label={t("cam.label")}>
          {cams.map((c, i) => <option key={c.id} value={c.id}>{i + 1}. {camLabel(c, lang)}</option>)}
        </select>
      </div>

      <div className="hm-controls">
        <div className="hm-period">
          <span className="hm-lab">{t("hm.period")}</span>
          <b>{stamp(shown.from)} → {stamp(shown.to)}</b>
          <small className="muted">({fmtWait(minutes, t)})</small>
        </div>
        <div className="chips" role="group" aria-label={t("hm.span")}>
          {SPANS.map(([m, k]) => <button key={m} className={`chip ${spanMin === m ? "on" : ""}`} aria-pressed={spanMin === m} onClick={() => pickSpan(m)}>{t(k)}</button>)}
        </div>
      </div>
      <DualSlider max={units} value={sel} onChange={setSel} labelA={t("hm.from")} labelB={t("hm.to")} textA={stamp(shown.from)} textB={stamp(shown.to)} />

      <div className="hm-opts">
        <label><input type="checkbox" checked={showGrid} onChange={(e) => setShowGrid(e.target.checked)} /> {t("hm.grid")}</label>
        <label>{t("hm.opacity")} <input type="range" min={0.2} max={1} step={0.05} value={opacity} onChange={(e) => setOpacity(+e.target.value)} /></label>
      </div>

      {q.isError && data && <p className="warn-box" role="alert"><span>{t("hm.stale")}</span><button className="ghost" onClick={() => q.refetch()}>↻</button></p>}
      {!!data?.dropped && <p className="muted">{t("hm.dropped", { n: data.dropped })}</p>}

      <HeatCanvas data={data?.meta?.space === "plan" ? undefined : data} src={camId ? getSnapshotUrl(camId) : ""} showGrid={showGrid} opacity={opacity} overlay={overlay}
                  dim={q.isPlaceholderData} alt={t("hm.alt", { name: cam ? camLabel(cam, lang) : camId })} />

      <div className="hm-legend" aria-hidden="true">
        <span>{t("hm.less")}</span><i style={{ background: heatGradientCss() }} /><span>{t("hm.more")}</span>
      </div>

      {data && data.cells.length > 0 && (
        <div className="rc-stats">
          <div><span>{t("hm.total")}</span><b>{Math.round(data.total).toLocaleString(locale)}</b></div>
          {hot && <div><span>{t("hm.hot")}</span><b>{hot[2]}</b><small>({hot[0]}, {hot[1]})</small></div>}
          {data.windows > 0 && <div><span>{t("hm.covered")}</span><b>{fmtWait(data.windows, t)}</b></div>}
        </div>
      )}
    </section>
  );
}
