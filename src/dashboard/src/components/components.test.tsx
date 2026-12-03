import { renderToString } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";
import { I18nProvider } from "../i18n";
import { ForecastChart } from "./ForecastPage";
import { OccupancyCards } from "./OccupancyCards";
import { WaitEstimateCard, fmtWait } from "./WaitEstimateCard";
import { buildForecastRows } from "../lib/forecast";
import { strings } from "../i18n/strings";
import type { WaitEstimate } from "../types";

const t = (k: keyof typeof strings.en, v?: Record<string, string | number>) =>
  (strings.en[k] as string).replace(/\{(\w+)\}/g, (_, n: string) => String(v?.[n] ?? ""));

function wait(est: WaitEstimate | undefined) {
  const qc = new QueryClient();
  if (est) qc.setQueryData(["tables", "wait-estimate"], est);
  return renderToString(<QueryClientProvider client={qc}><I18nProvider><WaitEstimateCard /></I18nProvider></QueryClientProvider>);
}

describe("WaitEstimateCard states", () => {
  it("free table -> Available Now, no warning", () => {
    const html = wait({ allBusy: false, waitMinutes: 0, confidence: "high", sampleSize: 0 });
    expect(html).toContain("Available Now");
    expect(html).not.toContain("Low confidence");
  });
  it("all busy + low confidence -> time and a warning with the sample size", () => {
    const html = wait({ allBusy: true, waitMinutes: 14, confidence: "low", sampleSize: 3 });
    expect(html).toContain("About 14 min");
    expect(html).toContain("Low confidence");
    expect(html).toContain("only 3 past sessions");
  });
  it("all busy + no history -> says so, never a made-up number", () => {
    const html = wait({ allBusy: true, waitMinutes: null, confidence: "low", sampleSize: 0 });
    expect(html).toContain("No estimate yet");
    expect(html).not.toContain("About");
  });
  it("zero past sessions but a number -> still flagged as a rough guess", () => {
    expect(wait({ allBusy: true, waitMinutes: 20, confidence: "low", sampleSize: 0 })).toContain("no past sessions");
  });
  it("high confidence -> no warning, shows the sample size", () => {
    const html = wait({ allBusy: true, waitMinutes: 9, confidence: "high", sampleSize: 42 });
    expect(html).not.toContain("Low confidence");
    expect(html).toContain("Confidence: high");
    expect(html).toContain("42 past sessions");
  });
  it("no data yet -> a skeleton, not a wrong state", () => {
    const html = wait(undefined);
    expect(html).toContain("skel");
    expect(html).not.toContain("Available Now");
  });
  it("formats waits", () => {
    expect(fmtWait(0.4, t)).toBe("Less than a minute");
    expect(fmtWait(14.4, t)).toBe("14 min");
    expect(fmtWait(60, t)).toBe("1 h");
    expect(fmtWait(95, t)).toBe("1 h 35 min");
  });
});

function cards(room: Parameters<typeof OccupancyCards>[0]["room"]) {
  return renderToString(<I18nProvider><OccupancyCards occ={{ current: 10, entered: 20, exited: 10 }} room={room} status="live" /></I18nProvider>);
}

describe("OccupancyCards customers / staff", () => {
  it("shows both counts separately", () => {
    const html = cards({ t: Date.now(), count: 15, customers: 12, staff: 3 });
    expect(html).toContain("Customers Inside");
    expect(html).toMatch(/oc-num[^>]*>12</);
    expect(html).toMatch(/t-staff[\s\S]*?oc-num[^>]*>3</);
  });
  it("old people-only event: customers = the total, staff says it is not reported yet", () => {
    const html = cards({ t: Date.now(), count: 8 });
    expect(html).toMatch(/oc-num[^>]*>8</);
    expect(html).toContain("isn&#x27;t sending staff counts yet");
  });
  it("no data yet -> waiting message, no fake zeros", () => {
    const html = cards(undefined);
    expect(html).toContain("Waiting for the hall camera");
    expect(html).not.toMatch(/oc-num[^>]*>0</);
  });
});

describe("ForecastChart", () => {
  const NOW = Date.parse("2026-12-01T12:00:00Z");
  const render = (n: number) => {
    const pts = Array.from({ length: n }, (_, i) => ({ t: NOW + (i + 1) * 3600_000, predicted: 10 + i, lower: 7 + i, upper: 14 + i }));
    const rows = buildForecastRows([{ t: NOW - 600_000, value: 8 }, { t: NOW - 300_000, value: 9 }], pts, NOW, n);
    return renderToString(<ForecastChart rows={rows} now={NOW} hours={n} t={t} locale="en-GB" width={700} />);
  };
  it("renders for 1, 3 and 6 hours (one point must not break the band/whiskers)", () => {
    for (const n of [1, 3, 6]) {
      const html = render(n);
      expect(html).toContain("recharts-surface");
      expect(html).toContain("recharts-line");
    }
  });
});
