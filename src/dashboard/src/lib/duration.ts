import type { TFn } from "../i18n";

/** 40 s -> "Less than a minute", 12 min -> "12 min", 65 min -> "1 h 5 min" (in the current language). */
export function fmtDur(ms: number, t: TFn): string {
  const m = Math.floor(Math.max(0, ms) / 60_000);
  if (m < 1) return t("t.lt1");
  const h = Math.floor(m / 60), r = m % 60;
  return h === 0 ? t("t.min", { n: m }) : r === 0 ? t("t.h", { h }) : t("t.hm", { h, m: r });
}

export const peopleText = (n: number, t: TFn) => (n === 1 ? t("fl.p1") : t("fl.pn", { n }));

/** "just now", "12 s ago", "5 min ago", "2 h ago" in the current language. */
export function agoText(ms: number, t: TFn): string {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 5) return t("sys.ago.now");
  if (s < 60) return t("sys.ago.s", { n: s });
  if (s < 3600) return t("sys.ago.m", { n: Math.floor(s / 60) });
  return t("sys.ago.h", { n: Math.floor(s / 3600) });
}
