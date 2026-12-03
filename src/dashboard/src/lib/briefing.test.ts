import { describe, expect, it } from "vitest";
import { buildBriefing } from "./briefing";

const base = { capacity: 50, tablesTotal: 12, tablesBusy: 5, longMin: 60, longCount: 0 };

describe("buildBriefing", () => {
  it("waits for the first count instead of inventing one", () => {
    expect(buildBriefing({ ...base }).headline.key).toBe("br.waiting");
  });
  it("picks the headline from the share of capacity", () => {
    expect(buildBriefing({ ...base, inside: 5 }).headline.key).toBe("br.quiet");
    expect(buildBriefing({ ...base, inside: 20 }).headline.key).toBe("br.steady");
    expect(buildBriefing({ ...base, inside: 36 }).headline.key).toBe("br.busy");
    expect(buildBriefing({ ...base, inside: 47 }).headline.key).toBe("br.full");
  });
  it("says when nothing is free, with the wait only if one is known", () => {
    const all = { ...base, tablesBusy: 12, inside: 30 };
    expect(buildBriefing({ ...all, waitMinutes: 14 }).notes[0]).toEqual({ key: "br.noFreeWait", vars: { min: 14 } });
    expect(buildBriefing({ ...all, waitMinutes: null }).notes[0].key).toBe("br.noFree");
  });
  it("counts long stays", () => {
    const b = buildBriefing({ ...base, inside: 20, longCount: 2, longestName: "Table 4" });
    expect(b.notes[0].key).toBe("br.longN");
    expect(buildBriefing({ ...base, inside: 20, longCount: 1, longestName: "Table 4" }).notes[0].key).toBe("br.long1");
  });
  it("only mentions a peak that is clearly above now, and flags sample data", () => {
    expect(buildBriefing({ ...base, inside: 20, peak: { t: 1, people: 21, synthetic: false } }).notes[0].key).toBe("br.calm");
    expect(buildBriefing({ ...base, inside: 20, peak: { t: 1, people: 30, synthetic: true } }).notes[0].key).toBe("br.peakSample");
  });
  it("never shows more than two notes", () => {
    const b = buildBriefing({ ...base, tablesBusy: 12, inside: 30, waitMinutes: 5, longCount: 3, peak: { t: 1, people: 40, synthetic: false } });
    expect(b.notes).toHaveLength(2);
  });
});
