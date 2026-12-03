import { describe, expect, it } from "vitest";
import { buildHash, DEFAULT_ROUTE, parseHash } from "./route";

describe("route", () => {
  it("falls back to the overview for empty or unknown hashes", () => {
    expect(parseHash("")).toEqual(DEFAULT_ROUTE);
    expect(parseHash("#/nope")).toEqual(DEFAULT_ROUTE);
  });
  it("reads page, range and camera", () => {
    expect(parseHash("#/analytics?range=7d&cam=entrance")).toEqual({ page: "analytics", focus: null, range: "7d", cam: "entrance" });
  });
  it("ignores an invalid range", () => {
    expect(parseHash("#/events?range=forever").range).toBe("all");
  });
  it("reads the open camera only on the camera page", () => {
    expect(parseHash("#/camera/exit").focus).toBe("exit");
    expect(parseHash("#/events/exit").focus).toBeNull();
  });
  it("survives a malformed escape", () => {
    expect(parseHash("#/camera/%E0%A4%A").focus).toBeNull();
  });
  it("round-trips", () => {
    for (const r of [DEFAULT_ROUTE, { page: "events", focus: null, range: "24h", cam: "wide" }, { page: "camera", focus: "hall 1", range: "all", cam: "" }] as const) {
      expect(parseHash(buildHash(r))).toEqual(r);
    }
  });
  it("knows the settings page", () => {
    expect(parseHash("#/settings").page).toBe("settings");
  });
  it("keeps the hash short when everything is default", () => {
    expect(buildHash(DEFAULT_ROUTE)).toBe("#/overview");
  });
});
