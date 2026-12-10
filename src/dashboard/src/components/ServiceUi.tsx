import type { ReactNode } from "react";

/** Small shared pieces for the service pages (alerts, reservations): icons and human-readable durations. */
export const Svg = ({ children, size = 16 }: { children: ReactNode; size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{children}</svg>
);
export const IPlus = () => <Svg><path d="M12 5v14M5 12h14" /></Svg>;
export const ISearch = () => <Svg><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></Svg>;
export const IUsers = () => <Svg><circle cx="9" cy="8" r="3.2" /><path d="M3 20c0-3.3 2.7-6 6-6s6 2.7 6 6" /><path d="M16 5.2a3.2 3.2 0 0 1 0 5.6M21 20c0-2.5-1.5-4.6-3.6-5.5" /></Svg>;
export const IMore = () => <Svg><circle cx="5" cy="12" r="1" /><circle cx="12" cy="12" r="1" /><circle cx="19" cy="12" r="1" /></Svg>;
export const IPrev = () => <Svg><path d="m15 6-6 6 6 6" /></Svg>;
export const INext = () => <Svg><path d="m9 6 6 6-6 6" /></Svg>;
export const IClose = () => <Svg><path d="M6 6l12 12M18 6 6 18" /></Svg>;
export const ICheck = () => <Svg><path d="m5 12.5 4.5 4.5L19 7.5" /></Svg>;
export const IBellRing = () => <Svg size={20}><path d="M6 9a6 6 0 0 1 12 0c0 6 2.5 7.5 2.5 7.5h-17S6 15 6 9z" /><path d="M10 20a2 2 0 0 0 4 0" /></Svg>;
export const IEyeOff = () => <Svg size={20}><path d="M3 3l18 18" /><path d="M10.6 6.2A9.8 9.8 0 0 1 12 6c5 0 8.5 4 9.5 6-.4.8-1.2 2-2.4 3.1M6.5 7.6C4.4 9 3 11 2.5 12c1 2 4.5 6 9.5 6 1.3 0 2.5-.3 3.6-.8" /><path d="M9.9 10a3 3 0 0 0 4.1 4.1" /></Svg>;
export const IHourglass = () => <Svg size={20}><path d="M6 3h12M6 21h12" /><path d="M7 3c0 5 5 6 5 9s-5 4-5 9M17 3c0 5-5 6-5 9s5 4 5 9" /></Svg>;
export const IAlertTri = () => <Svg size={20}><path d="M12 3l10 18H2L12 3z" /><path d="M12 10v4.5M12 17.5h.01" /></Svg>;
export const IClock = () => <Svg size={14}><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></Svg>;
export const ITable = () => <Svg size={14}><rect x="4" y="9" width="16" height="4" rx="1" /><path d="M7 13v7M17 13v7" /></Svg>;
export const IInbox = () => <Svg size={20}><path d="M3 13l3-8h12l3 8" /><path d="M3 13v6h18v-6h-5l-1 2h-6l-1-2z" /></Svg>;

type Lang = "en" | "ar";

/** "just now", "12 min ago", "3 h ago", "2 d ago" */
export function ago(ms: number, lang: Lang): string {
  const m = Math.max(0, Math.round(ms / 60_000));
  if (m < 1) return lang === "ar" ? "الآن" : "just now";
  if (m < 60) return lang === "ar" ? `منذ ${m} د` : `${m} min ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return lang === "ar" ? `منذ ${h} س` : `${h} h ago`;
  const d = Math.floor(h / 24);
  return lang === "ar" ? `منذ ${d} يوم` : `${d} d ago`;
}

/** a length of time without "ago": "14 min", "2 h 5 min" */
export function spanOf(ms: number, lang: Lang): string {
  const m = Math.max(0, Math.round(ms / 60_000));
  const min = lang === "ar" ? "د" : "min", hr = lang === "ar" ? "س" : "h";
  if (m < 60) return `${m} ${min}`;
  const h = Math.floor(m / 60), r = m % 60;
  return r ? `${h} ${hr} ${r} ${min}` : `${h} ${hr}`;
}
