import { expect, test } from "@playwright/test";
import { live, mockApi, requests } from "./helpers";

test("heatmap: canvas is drawn and /heatmap is called with camera_id, from and to", async ({ page }) => {
  await mockApi(page);
  await page.goto(live("heatmap"));
  await expect(page.locator("canvas")).toBeVisible();
  await expect.poll(() => requests.some((r) => /^\/heatmap\?/.test(r) && r.includes("camera_id=wide") && r.includes("from=") && r.includes("to="))).toBe(true);
  await expect.poll(() => requests.some((r) => r === "/cameras/wide/snapshot")).toBe(true);
});

test("heatmap: cells are really painted on the canvas", async ({ page }) => {
  // snapshot 404 -> plain background, so the canvas is not "tainted" by a cross-origin picture and its pixels can be read
  await mockApi(page, { snapshot: 404, heatmap: { camera_id: "wide", grid_w: 32, grid_h: 18, cells: [[10, 8, 20]], snapshots_count: 1 } });
  await page.goto(live("heatmap"));
  await expect(page.locator("canvas")).toBeVisible();
  await expect.poll(() => page.locator("canvas").evaluate((c: HTMLCanvasElement) => {
    const d = c.getContext("2d")!.getImageData(0, 0, c.width, c.height).data;
    for (let i = 0; i < d.length; i += 4) if (d[i] > 150 && d[i + 1] < 110 && d[i + 2] < 110) return true; // the hottest cell is red; the background is dark grey
    return false;
  })).toBe(true);
});

test("heatmap: canvas keeps the picture's aspect ratio (grid aligned with the camera image)", async ({ page }) => {
  await mockApi(page);
  await page.goto(live("heatmap"));
  const box = await page.locator(".hm-stage").boundingBox();
  expect(box).not.toBeNull();
  expect(box!.width / box!.height).toBeCloseTo(16 / 9, 1); // the stage takes the snapshot's own ratio, so the grid covers the whole picture and cells are not stretched
});

test("heatmap: choosing another camera requests that camera", async ({ page }) => {
  await mockApi(page);
  await page.goto(live("heatmap"));
  await page.getByLabel("Camera").selectOption("entrance");
  await expect.poll(() => requests.some((r) => /^\/heatmap\?/.test(r) && r.includes("camera_id=entrance"))).toBe(true);
  await expect.poll(() => requests.some((r) => r === "/cameras/entrance/snapshot")).toBe(true);
});

test("heatmap: changing the period requests a new range", async ({ page }) => {
  await mockApi(page);
  await page.goto(live("heatmap"));
  await expect.poll(() => requests.filter((r) => /^\/heatmap\?/.test(r)).length).toBeGreaterThan(0);
  const before = new Set(requests.filter((r) => /^\/heatmap\?/.test(r)));
  await page.getByRole("button", { name: "7 days" }).click();
  await expect.poll(() => requests.filter((r) => /^\/heatmap\?/.test(r) && !before.has(r)).length).toBeGreaterThan(0);
});

test("heatmap: empty period (backend 0x0 grid) shows the empty state, not an error", async ({ page }) => {
  await mockApi(page, { heatmap: { camera_id: "wide", grid_w: 0, grid_h: 0, cells: [], snapshots_count: 0 } });
  await page.goto(live("heatmap"));
  await expect(page.getByText("No movement recorded for this camera")).toBeVisible();
  await expect(page.getByText("Couldn't load the heatmap")).toHaveCount(0);
});

test("heatmap: server error shows an error box", async ({ page }) => {
  await mockApi(page, { heatmap: 500 });
  await page.goto(live("heatmap"));
  await expect(page.getByText("Couldn't load the heatmap")).toBeVisible();
});

test("heatmap: missing snapshot is explained and the grid still draws", async ({ page }) => {
  await mockApi(page, { snapshot: 404 });
  await page.goto(live("heatmap"));
  await expect(page.getByText("The camera snapshot isn't available")).toBeVisible();
  await expect(page.locator("canvas")).toBeVisible();
});

test("heatmap: no horizontal scroll on a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockApi(page);
  await page.goto(live("heatmap"));
  await expect(page.locator("canvas")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
});
