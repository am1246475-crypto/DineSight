import { describe, expect, it } from "vitest";
import { normalizeHeatmap } from "./heatmap";

const snap = (plan_id: string) => ({ space: "plan", plan_id, grid: [4, 2], cells: [[0, 0, 1]] });

describe("heatmap metadata", () => {
  it("old answers stay image-space", () => expect(normalizeHeatmap({ grid: [4, 2], cells: [] })!.meta).toBeUndefined());
  it("sums snapshots of one plan", () => expect(normalizeHeatmap([snap("a"), snap("a")])!.total).toBe(2));
  it("refuses to merge two plans", () => expect(normalizeHeatmap([snap("a"), snap("b")])).toBeNull());
  it("refuses plan space without plan_id", () => expect(normalizeHeatmap(snap(""))).toBeNull());
});
