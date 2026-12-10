// @vitest-environment jsdom
import { act, fireEvent, renderHook, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import { useLive } from "../hooks/useLive";
import { mergeAlert } from "../lib/service";
import { json, mockApi, renderApp, setup } from "../test/utils";
import type { ServiceAlert } from "../types";
import { AlertsPage } from "./AlertsPage";
import { CameraHealth } from "./CameraHealth";
import { HeatmapModes } from "./HeatmapModes";
import { PlanHeatmap } from "./PlanHeatmap";
import { ReservationsPage } from "./ReservationsPage";
import { StaffVisits } from "./StaffVisits";

setup();
HTMLCanvasElement.prototype.getContext = (() => null) as never; // jsdom has no canvas; the overlay code skips drawing
const chip = (id: number) => document.querySelector(`[data-reservation-id='${id}'] .chip`)!.textContent;
const cards = () => document.querySelectorAll("[data-alert-id]");

const alert = (o: Record<string, unknown> = {}) => ({ id: 1, table_id: "T1", session_id: 5, alert_type: "overstay", status: "open", created_at: "2026-12-10T08:00:00Z", acknowledged_at: null, resolved_at: null, metadata: null, ...o });
const res = (o: Record<string, unknown> = {}) => ({ id: 3, customer_name: "Ada", customer_contact: "0100", table_id: "T1", party_size: 2, start_at: "2026-12-10T18:00:00Z", end_at: "2026-12-10T19:00:00Z", status: "confirmed", notes: "window", created_at: "2026-12-09T10:00:00Z", updated_at: "2026-12-09T10:00:00Z", ...o });
const tablesRoute: [string, () => unknown] = ["/tables", () => [{ table_id: "T1", name: "T1", polygon: [[0, 0], [1, 0], [1, 1]] }, { table_id: "T2", name: "T2", polygon: [[0, 0], [1, 0], [1, 1]] }]];

describe("Reservations page", () => {
  it("lists reservations with a readable status (6, 12)", async () => {
    mockApi([["/reservations", () => [res(), res({ id: 4, customer_name: "Bob", status: "no_show" })]], tablesRoute]);
    renderApp(<ReservationsPage />);
    expect(await screen.findByText("Ada")).toBeTruthy();
    expect(chip(3)).toBe("Confirmed");
    expect(chip(4)).toBe("No-show");
  });
  it("sends the status and date filters to the backend, and searches by name (7)", async () => {
    const calls = mockApi([["/reservations", () => [res(), res({ id: 4, customer_name: "Bob" })]], tablesRoute]);
    renderApp(<ReservationsPage />);
    await screen.findByText("Ada");
    await userEvent.type(screen.getByLabelText("Search"), "bob");
    expect(screen.queryByText("Ada")).toBeNull();
    expect(screen.getByText("Bob")).toBeTruthy();
    await userEvent.click(within(screen.getByRole("group", { name: "Status" })).getByRole("button", { name: "Seated" }));
    fireEvent.change(screen.getByLabelText("Date"), { target: { value: "2026-12-10" } });
    await waitFor(() => {
      const u = calls.filter((c) => c.url.pathname === "/reservations").slice(-1)[0].url.searchParams;
      expect(u.get("status")).toBe("seated");
      expect(u.get("from")).toBeTruthy();
      expect(u.get("to")).toBeTruthy();
    });
  });
  it("does not send an invalid form and says what is wrong (8)", async () => {
    const calls = mockApi([["/reservations", () => []], tablesRoute]);
    renderApp(<ReservationsPage />);
    await userEvent.click(screen.getByText("New reservation"));
    fireEvent.change(screen.getByLabelText("End"), { target: { value: "2000-01-01T10:00" } });
    await userEvent.click(screen.getByText("Create reservation"));
    const box = await screen.findByRole("alert");
    expect(box.textContent).toContain("Customer name is required");
    expect(box.textContent).toContain("End time must be after the start time");
    expect(box.textContent).toContain("Choose a table");
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });
  it("rejects a party larger than the table (8)", async () => {
    mockApi([["/reservations/availability", () => ({ available: true, capacity: 2 })], ["/reservations", () => []], tablesRoute]);
    renderApp(<ReservationsPage />);
    await userEvent.click(screen.getByText("New reservation"));
    await userEvent.type(screen.getByLabelText("Customer name"), "Ada");
    fireEvent.change(screen.getByLabelText("Party size"), { target: { value: "5" } });
    await userEvent.selectOptions(screen.getByLabelText("Table"), "T1");
    fireEvent.change(screen.getByLabelText("Start"), { target: { value: "2026-12-10T18:00" } });
    fireEvent.change(screen.getByLabelText("End"), { target: { value: "2026-12-10T19:00" } });
    await screen.findByText(/Table capacity/);
    await userEvent.click(screen.getByText("Create reservation"));
    expect((await screen.findByRole("alert")).textContent).toContain("seats 2");
  });
  it("creates a reservation with the right payload (1)", async () => {
    const calls = mockApi([["/reservations/availability", () => ({ available: true, capacity: 4 })], ["/reservations", (r) => (r.method === "POST" ? res() : [])], tablesRoute]);
    renderApp(<ReservationsPage />);
    await userEvent.click(screen.getByText("New reservation"));
    await userEvent.type(screen.getByLabelText("Customer name"), "  Ada ");
    await userEvent.type(screen.getByLabelText("Contact"), "0100");
    await userEvent.selectOptions(screen.getByLabelText("Table"), "T1");
    fireEvent.change(screen.getByLabelText("Start"), { target: { value: "2026-12-10T18:00" } });
    fireEvent.change(screen.getByLabelText("End"), { target: { value: "2026-12-10T19:30" } });
    await screen.findByText(/Table capacity/);
    await userEvent.click(screen.getByText("Create reservation"));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    const post = calls.find((c) => c.method === "POST")!;
    expect(post.body).toMatchObject({ customer_name: "Ada", customer_contact: "0100", party_size: 2, table_id: "T1" });
    expect(Date.parse(post.body!.end_at as string) - Date.parse(post.body!.start_at as string)).toBe(90 * 60_000);
  });
  it("shows the backend's conflict message (11)", async () => {
    mockApi([["/reservations/availability", () => ({ available: true, capacity: 4 })], ["/reservations", (r) => (r.method === "POST" ? json({ detail: "Table T1 already has a reservation at this time" }, 409) : [])], tablesRoute]);
    renderApp(<ReservationsPage />);
    await userEvent.click(screen.getByText("New reservation"));
    await userEvent.type(screen.getByLabelText("Customer name"), "Ada");
    await userEvent.selectOptions(screen.getByLabelText("Table"), "T1");
    fireEvent.change(screen.getByLabelText("Start"), { target: { value: "2026-12-10T18:00" } });
    fireEvent.change(screen.getByLabelText("End"), { target: { value: "2026-12-10T19:00" } });
    await screen.findByText(/Table capacity/);
    await userEvent.click(screen.getByText("Create reservation"));
    expect((await screen.findByRole("alert")).textContent).toContain("already has a reservation");
  });
  it("edits a reservation with PATCH (9)", async () => {
    const calls = mockApi([["/reservations/availability", () => ({ available: true, capacity: 4 })], ["/reservations/3", () => res({ party_size: 3 })], ["/reservations", () => [res()]], tablesRoute]);
    renderApp(<ReservationsPage />);
    await screen.findByText("Ada");
    await userEvent.click(screen.getByText("Edit"));
    fireEvent.change(screen.getByLabelText("Party size"), { target: { value: "3" } });
    await screen.findByText(/Table capacity/);
    await userEvent.click(screen.getByText("Save changes"));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    const patch = calls.find((c) => c.method === "PATCH")!;
    expect(patch.url.pathname).toBe("/reservations/3");
    expect(patch.body).toMatchObject({ party_size: 3, table_id: "T1" });
    // while editing, the reservation does not conflict with itself
    expect(calls.find((c) => c.url.pathname === "/reservations/availability")!.url.searchParams.get("exclude_reservation_id")).toBe("3");
  });
  it("marks a customer as arrived and the status changes on screen (12)", async () => {
    let status = "confirmed";
    const calls = mockApi([["/reservations/3", (r) => { status = String(r.body!.status); return res({ status }); }], ["/reservations", () => [res({ status })]], tablesRoute]);
    renderApp(<ReservationsPage />);
    await screen.findByText("Ada");
    const row = document.querySelector("[data-reservation-id='3']") as HTMLElement;
    await userEvent.click(within(row).getByRole("button", { name: "Arrived" }));
    await waitFor(() => expect(row.getAttribute("data-status")).toBe("arrived"));
    expect(calls.find((c) => c.method === "PATCH")!.body).toEqual({ status: "arrived" });
    // from "arrived" the next steps are shown, "Arrived" itself is gone
    expect(within(row).queryByRole("button", { name: "Arrived" })).toBeNull();
    expect(within(row).getByRole("button", { name: "Seated" })).toBeTruthy();
  });
  it("cancelling updates the UI (10)", async () => {
    let status = "confirmed";
    vi.stubGlobal("confirm", () => true);
    window.confirm = () => true;
    const calls = mockApi([["/reservations/3/cancel", () => { status = "cancelled"; return res({ status }); }], ["/reservations", () => [res({ status })]], tablesRoute]);
    renderApp(<ReservationsPage />);
    await screen.findByText("Ada");
    await userEvent.click(screen.getByText("Cancel reservation"));
    await waitFor(() => expect(chip(3)).toBe("Cancelled"));
    expect(calls.some((c) => c.method === "POST" && c.url.pathname === "/reservations/3/cancel")).toBe(true);
    expect(screen.queryByText("Cancel reservation")).toBeNull();
  });
  it("opens the booking form in a side panel with a default duration, and Escape closes it", async () => {
    mockApi([["/reservations", () => []], tablesRoute]);
    renderApp(<ReservationsPage />);
    await userEvent.click(screen.getByText("New reservation"));
    const dialog = screen.getByRole("dialog");
    const start = (screen.getByLabelText("Start") as HTMLInputElement).value, end = (screen.getByLabelText("End") as HTMLInputElement).value;
    expect(Date.parse(end) - Date.parse(start)).toBe(90 * 60_000);
    await userEvent.click(within(dialog).getByRole("button", { name: "2 h" }));
    expect(Date.parse((screen.getByLabelText("End") as HTMLInputElement).value) - Date.parse(start)).toBe(120 * 60_000);
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
  });
  it("groups reservations by day and shows a summary", async () => {
    mockApi([["/reservations", () => [res(), res({ id: 4, customer_name: "Bob", start_at: "2026-12-12T18:00:00Z", end_at: "2026-12-12T19:00:00Z", party_size: 4 })]], tablesRoute]);
    renderApp(<ReservationsPage />);
    await screen.findByText("Ada");
    expect(document.querySelectorAll(".rv-day")).toHaveLength(2);
    expect(screen.getByLabelText("Summary of the list below").textContent).toContain("6"); // 2 + 4 guests
  });
  it("opens the details of a reservation", async () => {
    mockApi([["/reservations", () => [res()]], tablesRoute]);
    renderApp(<ReservationsPage />);
    await screen.findByText("Ada");
    await userEvent.click(screen.getByText("Details"));
    expect(screen.getByLabelText("Reservation details").textContent).toContain("window");
  });
  it("shows a clear error with retry when loading fails, and an empty state for none", async () => {
    mockApi([["/reservations", () => json({ detail: "db down" }, 500)], tablesRoute]);
    const { unmount } = renderApp(<ReservationsPage />);
    expect(await screen.findByText("Could not load reservations")).toBeTruthy();
    expect(screen.getByRole("button", { name: /retry|try again/i })).toBeTruthy();
    unmount();
    mockApi([["/reservations", () => []], tablesRoute]);
    renderApp(<ReservationsPage />);
    expect(await screen.findByText("No reservations")).toBeTruthy();
  });
});

describe("Alerts page", () => {
  it("shows active alerts with readable labels, not raw names (13)", async () => {
    mockApi([["/alerts", () => [alert(), alert({ id: 2, table_id: "T9", status: "resolved" }), alert({ id: 3, table_id: "T3", alert_type: "greeting_delay" })]]]);
    renderApp(<AlertsPage />);
    await screen.findByText(/Table T1/);
    expect(cards()).toHaveLength(2);
    const text = Array.from(cards()).map((c) => c.textContent).join(" ");
    expect(text).toContain("Table Overstay");
    expect(text).toContain("Greeting Delay");
    expect(text).not.toContain("greeting_delay");
    expect(screen.queryByText(/T9/)).toBeNull();
  });
  it("acknowledging updates the card (14)", async () => {
    const calls = mockApi([["/alerts/1/acknowledge", () => alert({ status: "acknowledged", acknowledged_at: "2026-12-10T08:05:00Z" })], ["/alerts", () => [alert()]]]);
    renderApp(<AlertsPage />);
    await userEvent.click(await screen.findByText("Acknowledge"));
    await waitFor(() => expect(document.querySelector("[data-alert-id='1']")!.getAttribute("data-status")).toBe("acknowledged"));
    expect(screen.queryByText("Acknowledge")).toBeNull();
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(1);
  });
  it("resolving takes the alert out of the active list, and it shows under Resolved (15)", async () => {
    mockApi([["/alerts/1/resolve", () => alert({ status: "resolved", resolved_at: "2026-12-10T09:00:00Z" })], ["/alerts", () => [alert()]]]);
    renderApp(<AlertsPage />);
    await userEvent.click(await screen.findByText("Resolve"));
    await waitFor(() => expect(cards()).toHaveLength(0));
    await userEvent.click(within(screen.getByRole("group", { name: "Status" })).getByRole("button", { name: /^Resolved/ }));
    expect(cards()).toHaveLength(1);
  });
  it("shows a useful message when an action fails", async () => {
    mockApi([["/alerts/1/resolve", () => json({ detail: "Alert already resolved" }, 409)], ["/alerts", () => [alert()]]]);
    renderApp(<AlertsPage />);
    await userEvent.click(await screen.findByText("Resolve"));
    expect((await screen.findByRole("alert")).textContent).toContain("Alert already resolved");
  });
  it("filters by type and by status (17)", async () => {
    mockApi([["/alerts", () => [alert(), alert({ id: 2, table_id: "T2", alert_type: "greeting_delay" }), alert({ id: 3, table_id: "T3", status: "acknowledged" })]]]);
    renderApp(<AlertsPage />);
    await screen.findByText(/Table T2/);
    await userEvent.selectOptions(screen.getByLabelText("Alert type"), "greeting_delay");
    expect(document.querySelectorAll("[data-alert-id]")).toHaveLength(1);
    await userEvent.selectOptions(screen.getByLabelText("Alert type"), "");
    await userEvent.click(within(screen.getByRole("group", { name: "Status" })).getByRole("button", { name: /^Acknowledged/ }));
    expect(document.querySelectorAll("[data-alert-id]")).toHaveLength(1);
    expect(screen.getByText(/Table T3/)).toBeTruthy();
  });
  it("an alert received twice is one card (16)", async () => {
    mockApi([["/alerts", () => [alert()]]]);
    const { qc } = renderApp(<AlertsPage />);
    await screen.findByText(/Table T1/);
    const dup = { ...alert(), acknowledged_at: null, resolved_at: null, metadata: null } as unknown as ServiceAlert;
    act(() => { qc.setQueryData<ServiceAlert[]>(["alerts"], (p) => mergeAlert(mergeAlert(p ?? [], dup), dup)); });
    expect(document.querySelectorAll("[data-alert-id='1']")).toHaveLength(1);
  });
  it("shows an error box when loading fails", async () => {
    mockApi([["/alerts", () => json({ detail: "x" }, 500)]]);
    renderApp(<AlertsPage />);
    expect(await screen.findByText("Could not load alerts")).toBeTruthy();
  });
});

describe("Camera health", () => {
  const cam = (id: string, state: string, o: Record<string, unknown> = {}) => ({ id, name: id.toUpperCase(), role: "hall", enabled: true, plan_id: null, plan_slug: null, calibration_version: null, health: { status: state, state, last_frame_at: "2026-12-10T08:00:00Z", fps: 12, last_error: null, updated_at: new Date().toISOString() }, ...o });
  it("renders every state and keeps cameras separate (22)", async () => {
    mockApi([["/cameras", () => [cam("a", "online"), cam("b", "offline", { health: { status: "offline", state: "offline", last_frame_at: null, fps: null, last_error: "cannot open rtsp://u:pw@1.2.3.4/x", updated_at: new Date().toISOString() } }), cam("c", "degraded"), cam("d", "online", { enabled: false })]]]);
    renderApp(<CameraHealth />);
    await waitFor(() => expect(document.querySelectorAll("[data-camera-id]")).toHaveLength(4));
    const state = (id: string) => document.querySelector(`[data-camera-id='${id}']`)!.getAttribute("data-state");
    expect([state("a"), state("b"), state("c"), state("d")]).toEqual(["online", "offline", "unhealthy", "disabled"]);
    expect(document.body.textContent).not.toContain("pw@");
    expect(document.body.textContent).toContain("FPS 12");
  });
  it("stale data is not shown as offline (23)", async () => {
    mockApi([["/cameras", () => [cam("a", "stale")]]]);
    renderApp(<CameraHealth />);
    await screen.findByText("Stale data");
    expect(screen.queryByText("Offline")).toBeNull();
    expect(screen.getByText(/not a confirmed offline status/)).toBeTruthy();
  });
  it("filters to one camera and shows an error with retry", async () => {
    mockApi([["/cameras", () => [cam("a", "online"), cam("b", "online")]]]);
    const { unmount } = renderApp(<CameraHealth />);
    await waitFor(() => expect(document.querySelectorAll("[data-camera-id]")).toHaveLength(2));
    await userEvent.selectOptions(screen.getByLabelText("Camera"), "b");
    expect(document.querySelectorAll("[data-camera-id]")).toHaveLength(1);
    unmount();
    mockApi([["/cameras", () => json({ detail: "x" }, 500)]]);
    renderApp(<CameraHealth />);
    expect(await screen.findByText("Could not load camera health")).toBeTruthy();
  });
});

describe("Staff visits", () => {
  it("lists detected visits, labelled as detections only", async () => {
    const ev = { id: 9, camera_id: "wide", track_id: 4, event_type: "staff_table_visit", timestamp: "2026-12-10T08:00:00Z", meta: { table_id: "T2", staff_track_id: 4, started_at: "2026-12-10T08:00:00Z", ended_at: "2026-12-10T08:01:00Z", dwell_s: 60, confidence: 0.9 } };
    mockApi([["/events", () => [ev, { ...ev, id: 10, event_type: "enter" }]]]);
    renderApp(<StaffVisits />);
    await waitFor(() => expect(document.querySelectorAll("[data-visit-id]")).toHaveLength(1));
    const row = document.querySelector("[data-visit-id]")!;
    expect(row.textContent).toContain("T2");
    expect(row.textContent).toContain("wide");
    expect(document.body.textContent).toContain("90%");
  });
});

const plan = { id: "hall", name: "Hall", image: "/hall.png" };
const planData = (o: Record<string, unknown> = {}) => ({ space: "plan", plan_id: "hall", grid_cell_m: 0.5, calibration_version: "v2", grid: [16, 9], window_s: 60, snapshots_count: 3, cells: [[1, 1, 3], [2, 2, 5]], ...o });
const loadImage = async (ratio: number) => {
  const img = (await screen.findByAltText("Hall")) as HTMLImageElement;
  Object.defineProperty(img, "naturalWidth", { value: ratio * 100 });
  Object.defineProperty(img, "naturalHeight", { value: 100 });
  fireEvent.load(img);
};

describe("Floor-plan heatmap", () => {
  it("overlays an aligned plan-space heatmap and shows its metadata (19)", async () => {
    const calls = mockApi([["/floorplans.json", () => [plan]], ["/heatmap", () => planData()]]);
    renderApp(<PlanHeatmap />);
    await loadImage(16 / 9);
    expect(await screen.findByRole("img", { name: "Heat overlay" })).toBeTruthy();
    const meta = screen.getByLabelText("Heatmap metadata").textContent!;
    expect(meta).toContain("v2");
    expect(meta).toContain("16×9");
    expect(meta).toContain("60 s");
    expect(meta).toContain("0.5 m");
    const q = calls.find((c) => c.url.pathname === "/heatmap")!.url.searchParams;
    expect([q.get("space"), q.get("plan_id")]).toEqual(["plan", "hall"]);
    // the picture keeps its own proportions
    expect((document.querySelector(".plan-stage") as HTMLElement).style.aspectRatio).toBe(String(16 / 9));
  });
  it("sends the chosen camera and window to the backend and never merges cameras itself", async () => {
    const calls = mockApi([["/floorplans.json", () => [plan]], ["/heatmap", () => planData()]]);
    renderApp(<PlanHeatmap />);
    await loadImage(16 / 9);
    await userEvent.selectOptions(screen.getByLabelText("Camera"), screen.getAllByRole("option").find((o) => (o as HTMLOptionElement).value && (o as HTMLOptionElement).value !== "hall" && o.closest("select")?.getAttribute("aria-label") === "Camera")!.getAttribute("value")!);
    await userEvent.selectOptions(screen.getByLabelText("Time window"), "1");
    await waitFor(() => {
      const q = calls.filter((c) => c.url.pathname === "/heatmap").slice(-1)[0].url.searchParams;
      expect(q.get("camera_id")).toBeTruthy();
      expect(Date.parse(q.get("to")!) - Date.parse(q.get("from")!)).toBeCloseTo(3600_000, -4);
    });
  });
  it("shows a warning and no overlay when calibration is missing (20)", async () => {
    mockApi([["/floorplans.json", () => [plan]], ["/heatmap", () => planData({ calibration_version: undefined })]]);
    renderApp(<PlanHeatmap />);
    await loadImage(16 / 9);
    expect((await screen.findByRole("alert")).textContent).toContain("Calibration is missing");
    expect(screen.queryByRole("img", { name: "Heat overlay" })).toBeNull();
  });
  it("refuses an overlay whose grid does not fit the image (19)", async () => {
    mockApi([["/floorplans.json", () => [plan]], ["/heatmap", () => planData()]]);
    renderApp(<PlanHeatmap />);
    await loadImage(4 / 3);
    expect((await screen.findByRole("alert")).textContent).toContain("proportions");
    expect(screen.queryByRole("img", { name: "Heat overlay" })).toBeNull();
  });
  it("shows an error for invalid metadata instead of a blank screen (20)", async () => {
    mockApi([["/floorplans.json", () => [plan]], ["/heatmap", () => planData({ plan_id: undefined })]]);
    renderApp(<PlanHeatmap />);
    expect(await screen.findByText("Could not load the heatmap")).toBeTruthy();
  });
  it("shows an empty state when there is no data (21)", async () => {
    mockApi([["/floorplans.json", () => [plan]], ["/heatmap", () => ({ grid_w: 0, grid_h: 0, cells: [], snapshots_count: 0 })]]);
    renderApp(<PlanHeatmap />);
    expect((await screen.findByText(/No heatmap data for this plan/))).toBeTruthy();
  });
  it("explains what to configure when there is no floor plan", async () => {
    mockApi([["/floorplans.json", () => []]]);
    renderApp(<PlanHeatmap />);
    expect(await screen.findByText("No floor plan configured")).toBeTruthy();
  });
  it("keeps the image-space heatmap as the default mode (18)", () => {
    mockApi([]);
    renderApp(<HeatmapModes image={<p>image heatmap</p>} />);
    expect(screen.getByText("image heatmap")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Camera image" }).getAttribute("aria-pressed")).toBe("true");
  });
});

// ------------------------------------------------------------------ WebSocket (useLive)
class FakeSocket {
  static all: FakeSocket[] = [];
  onopen: (() => void) | null = null; onmessage: ((e: { data: string }) => void) | null = null; onclose: (() => void) | null = null; onerror: (() => void) | null = null;
  constructor(public url: string) { FakeSocket.all.push(this); }
  close() { this.onclose?.(); }
  open() { this.onopen?.(); }
  send(m: unknown) { return m; }
  emit(m: unknown) { this.onmessage?.({ data: JSON.stringify(m) }); }
}
function liveHook() {
  FakeSocket.all = [];
  vi.stubGlobal("WebSocket", FakeSocket);
  mockApi([["/occupancy/current", () => ({ current: 1, entered: 2, exited: 1 })], ["/alerts", () => [alert()]]]);
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
  const hook = renderHook(() => useLive(), { wrapper });
  return { qc, ...hook, sock: () => FakeSocket.all.slice(-1)[0] };
}

describe("WebSocket integration", () => {
  it("applies occupancy updates (24)", async () => {
    const { result, sock } = liveHook();
    await act(async () => { sock().open(); });
    act(() => sock().emit({ type: "occupancy", current: 7, entered: 10, exited: 3 }));
    expect(result.current.occupancy?.current).toBe(7);
    expect(result.current.status).toBe("live");
  });
  it("a new alert appears in real time, once (25, 27)", async () => {
    const { qc, sock } = liveHook();
    qc.setQueryData(["alerts"], []);
    await act(async () => { sock().open(); });
    const msg = { type: "alert", ...alert({ id: 42, table_id: "T7" }) };
    act(() => { sock().emit(msg); sock().emit(msg); });
    const list = qc.getQueryData<ServiceAlert[]>(["alerts"])!;
    expect(list.map((a) => a.id)).toEqual([42]);
    // the same alert later arrives as acknowledged: the card updates, still one card
    act(() => sock().emit({ type: "alert", ...alert({ id: 42, table_id: "T7", status: "acknowledged" }) }));
    expect(qc.getQueryData<ServiceAlert[]>(["alerts"])).toHaveLength(1);
    expect(qc.getQueryData<ServiceAlert[]>(["alerts"])![0].status).toBe("acknowledged");
    // a stale message cannot undo it
    act(() => sock().emit(msg));
    expect(qc.getQueryData<ServiceAlert[]>(["alerts"])![0].status).toBe("acknowledged");
  });
  it("ignores malformed messages", async () => {
    const { qc, sock } = liveHook();
    qc.setQueryData(["alerts"], []);
    await act(async () => { sock().open(); });
    act(() => { sock().emit({ type: "alert" }); sock().onmessage?.({ data: "not json" }); sock().emit({ type: "mystery" }); });
    expect(qc.getQueryData(["alerts"])).toEqual([]);
  });
  it("merges a staff visit into today's list without duplicates (27)", async () => {
    const { qc, sock } = liveHook();
    const day = new Date().toLocaleDateString("en-CA");
    qc.setQueryData(["staff-visits", day, ""], []);
    await act(async () => { sock().open(); });
    const m = { type: "table_service", event_type: "staff_table_visit", table_id: "T2", status: null, visit: { staff_track_id: 4, started_at: new Date().toISOString(), ended_at: null, dwell_s: null, confidence: 0.8, staff_source: null } };
    act(() => { sock().emit(m); sock().emit(m); });
    expect(qc.getQueryData<unknown[]>(["staff-visits", day, ""])).toHaveLength(1);
  });
  it("shows the disconnected state and reconnects with a new socket (26)", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { result, sock } = liveHook();
    await act(async () => { sock().open(); });
    expect(result.current.status).toBe("live");
    act(() => sock().close());
    expect(result.current.status).toBe("offline");
    expect(result.current.retry?.attempt).toBe(1);
    const before = FakeSocket.all.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(2_000); });
    expect(FakeSocket.all.length).toBe(before + 1);
    expect(result.current.status).toBe("connecting");
    await act(async () => { sock().open(); });
    expect(result.current.status).toBe("live");
    expect(result.current.retry).toBeUndefined();
  });
  it("refetches what could have been missed after a reconnect (26)", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { qc, sock } = liveHook();
    qc.setQueryData(["alerts"], []);
    await act(async () => { sock().open(); });
    act(() => sock().close());
    await act(async () => { await vi.advanceTimersByTimeAsync(2_000); });
    const spy = vi.spyOn(qc, "invalidateQueries");
    await act(async () => { sock().open(); });
    expect(spy.mock.calls.some(([f]) => JSON.stringify(f?.queryKey) === '["alerts"]')).toBe(true);
  });
  it("closes the socket when the page unmounts", async () => {
    const { unmount, sock } = liveHook();
    const s = sock();
    await act(async () => { s.open(); });
    unmount();
    const n = FakeSocket.all.length;
    await new Promise((r) => setTimeout(r, 20));
    expect(FakeSocket.all.length).toBe(n);
    expect(s.onmessage).toBeNull();
  });
});
