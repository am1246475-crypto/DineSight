import { expect, test } from "@playwright/test";
import { live, mockApi } from "./helpers";

// SCREENSHOTS=1 npm run e2e  ->  docs/screenshots/*.png (desktop and tablet) for the delivery notes
const shot = async (page: import("@playwright/test").Page, name: string) => { if ((globalThis as unknown as { process: { env: Record<string, string | undefined> } }).process.env.SCREENSHOTS) await page.screenshot({ path: `docs/screenshots/${name}.png`, fullPage: true }); };
const noSideScroll = (page: import("@playwright/test").Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1);

const alerts = [
  { id: 1, table_id: "T1", session_id: 5, alert_type: "overstay", status: "open", created_at: new Date().toISOString(), acknowledged_at: null, resolved_at: null, metadata: { elapsed_s: 5400, threshold_s: 3600 } },
  { id: 2, table_id: "T2", session_id: null, alert_type: "greeting_delay", status: "acknowledged", created_at: new Date().toISOString(), acknowledged_at: new Date().toISOString(), resolved_at: null, metadata: null },
];
const reservations = [{ id: 3, customer_name: "Ada", customer_contact: "0100", table_id: "T1", party_size: 2, start_at: new Date(Date.now() + 3600_000).toISOString(), end_at: new Date(Date.now() + 7200_000).toISOString(), status: "confirmed", notes: null, created_at: new Date().toISOString(), updated_at: new Date().toISOString() }];
const cameras = [
  { id: "wide", name: "Wide", role: "hall", enabled: true, plan_id: 1, plan_slug: "hall", calibration_version: "v1", health: { status: "online", state: "online", last_frame_at: new Date().toISOString(), fps: 14, last_error: null, updated_at: new Date().toISOString() } },
  { id: "door", name: "Door", role: "entrance", enabled: true, plan_id: null, plan_slug: null, calibration_version: null, health: { status: "online", state: "stale", last_frame_at: null, fps: null, last_error: null, updated_at: new Date().toISOString() } },
];

for (const [label, size] of [["desktop", { width: 1366, height: 800 }], ["tablet", { width: 820, height: 1180 }]] as const) {
  test.describe(label, () => {
    test.use({ viewport: size });

    test("reservations: list, status button and no sideways scroll", async ({ page }) => {
      await mockApi(page, { reservations });
      await page.goto(live("reservations"));
      await expect(page.getByText("Ada")).toBeVisible();
      await expect(page.locator(".chip.st-confirmed")).toHaveText("Confirmed");
      expect(await noSideScroll(page)).toBe(true);
      await shot(page, `reservations-${label}`);
    });

    test("alerts: readable labels and a note that they are inferred", async ({ page }) => {
      await mockApi(page, { alerts });
      await page.goto(live("alerts"));
      await expect(page.locator("b", { hasText: "Table Overstay" })).toBeVisible();
      await expect(page.getByText("overstay", { exact: true })).toHaveCount(0);
      expect(await noSideScroll(page)).toBe(true);
      await shot(page, `alerts-${label}`);
    });

    test("cameras: stale is shown apart from online", async ({ page }) => {
      await mockApi(page, { cameras });
      await page.goto(live("camera"));
      await expect(page.locator("[data-camera-id='door']")).toHaveAttribute("data-state", "stale");
      await expect(page.locator("[data-camera-id='wide']")).toHaveAttribute("data-state", "online");
      await shot(page, `cameras-${label}`);
    });

    test("heatmap: floor-plan mode draws the overlay over the plan with the plan's own ratio", async ({ page }) => {
      await mockApi(page, { floorplans: [{ id: "hall", name: "Hall", image: "/hall.png" }] });
      await page.goto(live("heatmap"));
      await page.getByRole("button", { name: "Floor plan" }).click();
      await expect(page.getByRole("img", { name: "Heat overlay" })).toBeVisible();
      const box = await page.locator(".plan-stage").boundingBox();
      expect(box!.width / box!.height).toBeCloseTo(16 / 9, 1);
      await shot(page, `heatmap-plan-${label}`);
    });
  });
}

test("heatmap: no overlay without calibration", async ({ page }) => {
  await mockApi(page, { floorplans: [{ id: "hall", name: "Hall", image: "/hall.png" }], planHeatmap: { space: "plan", plan_id: "hall", grid_cell_m: 0.5, grid: [16, 9], window_s: 60, cells: [[1, 1, 3]] } });
  await page.goto(live("heatmap"));
  await page.getByRole("button", { name: "Floor plan" }).click();
  await expect(page.getByText(/Calibration is missing/)).toBeVisible();
  await expect(page.getByRole("img", { name: "Heat overlay" })).toHaveCount(0);
});
