import { expect, test } from "@playwright/test";
import { forecastBody, live, mockApi, requests } from "./helpers";

test("forecast: range buttons call the API with hours=1/3/6 and labels say it is a forecast", async ({ page }) => {
  await mockApi(page);
  await page.goto(live("forecast"));
  await expect(page.getByRole("heading", { level: 2, name: /Occupancy forecast/ })).toBeVisible();
  await expect(page.getByText("Predicted (forecast)")).toBeVisible();
  await expect(page.getByText("Actual (measured)")).toBeVisible();
  await expect(page.getByText("Likely range")).toBeVisible();
  await expect.poll(() => requests.some((r) => r === "/forecast/occupancy?hours=3")).toBe(true);
  for (const [label, h] of [["1 hour", 1], ["6 hours", 6]] as const) {
    await page.getByRole("button", { name: label }).click();
    await expect(page.getByRole("button", { name: label })).toHaveAttribute("aria-pressed", "true");
    await expect.poll(() => requests.some((r) => r === `/forecast/occupancy?hours=${h}`)).toBe(true);
  }
});

test("forecast: error state with retry", async ({ page }) => {
  await mockApi(page, { forecast: 500 });
  await page.goto(live("forecast"));
  await expect(page.getByRole("alert").filter({ hasText: "Couldn't load the forecast" })).toBeVisible();
  await expect(page.getByRole("button", { name: /retry/i })).toBeVisible();
});

test("forecast: empty state when the model has no predictions", async ({ page }) => {
  await mockApi(page, { forecast: [] });
  await page.goto(live("forecast"));
  await expect(page.getByText("No forecast yet")).toBeVisible();
});

test("forecast: no horizontal scroll on a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockApi(page, { forecast: forecastBody(6) });
  await page.goto(live("forecast"));
  await expect(page.getByText("Predicted (forecast)")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
});
