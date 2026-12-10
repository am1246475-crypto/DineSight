import { describe, expect, it } from "vitest";
import { validateReservation } from "./reservationForm";
import { alertLabel } from "./serviceAlerts";

const ok = { name: "Ali", partySize: 2, start: "2026-12-11T18:00", end: "2026-12-11T19:00", tableCapacity: 4 };

describe("reservation form", () => {
  it("accepts a valid draft", () => expect(validateReservation(ok)).toEqual([]));
  it("reports every broken rule", () =>
    expect(validateReservation({ ...ok, name: " ", partySize: 0, end: ok.start })).toEqual(["name", "partySize", "time"]));
  it("checks capacity", () => expect(validateReservation({ ...ok, partySize: 5 })).toEqual(["capacity"]));
});
describe("alert labels", () => {
  it("hides raw names", () => expect(alertLabel("new_type", "en")).toBe("Service Alert"));
});
