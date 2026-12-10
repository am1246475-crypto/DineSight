// @vitest-environment jsdom
// Task 8: camera filter on the occupancy widgets. Per-camera views are never summed into restaurant-wide numbers.
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { useRoomHistory } from "../hooks/useRoomHistory";
import { mockApi, renderApp, setup } from "../test/utils";
import { RecentFeed } from "./RecentFeed";
import { RoomCountChart } from "./RoomCountChart";

setup();
globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} }; // jsdom has none; recharts needs it

function Chart() { return <RoomCountChart query={useRoomHistory()} />; }

describe("Camera filter (occupancy)", () => {
  it("room-count chart asks the backend for one camera and says it is not restaurant-wide", async () => {
    const t = Date.now();
    const calls = mockApi([["/room-count/history", (r) => (r.url.searchParams.get("camera_id") ? [{ timestamp: new Date(t - 60_000).toISOString(), count: 3 }] : [{ timestamp: new Date(t - 60_000).toISOString(), count: 9 }])]]);
    renderApp(<Chart />);
    await waitFor(() => expect(calls.some((c) => !c.url.searchParams.get("camera_id"))).toBe(true));
    fireEvent.change(screen.getByLabelText("Camera"), { target: { value: "wide" } });
    await waitFor(() => expect(calls.some((c) => c.url.searchParams.get("camera_id") === "wide")).toBe(true));
    expect((await screen.findByRole("note")).textContent).toMatch(/not the whole restaurant/i);
  });

  it("recent events filter by camera without a new request or any summing", () => {
    const calls = mockApi([]);
    const now = new Date().toISOString();
    renderApp(<RecentFeed events={[
      { id: 1, event_type: "enter", camera_id: "entrance", track_id: 1, timestamp: now },
      { id: 2, event_type: "exit", camera_id: "exit", track_id: 2, timestamp: now },
    ] as never} />);
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    fireEvent.change(screen.getByLabelText("Camera"), { target: { value: "exit" } });
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
    expect(screen.getByText(/exit #2/i)).toBeTruthy();
    expect(calls).toHaveLength(0);
  });
});

describe("Table map photo", () => {
  it("shows the configured restaurant photo under the table map", async () => {
    const { config } = await import("../config");
    const { FloorBackdrop } = await import("./FloorBackdrop");
    const saved = { img: config.floorImage, mock: config.useMock };
    config.useMock = false; config.floorImage = "/restaurant.jpg";
    const { container } = renderApp(<FloorBackdrop onUnavailable={() => {}} />);
    expect(container.querySelector("img.tmap-bg")?.getAttribute("src")).toBe("/restaurant.jpg");
    config.floorImage = saved.img; config.useMock = saved.mock;
  });
});
