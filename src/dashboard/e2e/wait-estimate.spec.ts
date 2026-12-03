import { expect, test } from "@playwright/test";
import { live, mockApi } from "./helpers";

const card = (page: import("@playwright/test").Page) => page.getByRole("region", { name: "Wait estimate" });

test("wait estimate: a free table shows 'Available Now'", async ({ page }) => {
  await mockApi(page, { waitEstimate: { all_busy: false, wait_minutes: 0, confidence: "high", sample_size: 0 } });
  await page.goto(live(""));
  await expect(card(page).getByText("Available Now")).toBeVisible();
});

test("wait estimate: all busy shows the time, high confidence has no warning", async ({ page }) => {
  await mockApi(page, { waitEstimate: { all_busy: true, wait_minutes: 14, confidence: "high", sample_size: 9 } });
  await page.goto(live(""));
  await expect(card(page).getByText("About 14 min")).toBeVisible();
  await expect(card(page).getByText("Low confidence")).toHaveCount(0);
});

test("wait estimate: low confidence shows a warning next to the time", async ({ page }) => {
  await mockApi(page, { waitEstimate: { all_busy: true, wait_minutes: 20, confidence: "low", sample_size: 2 } });
  await page.goto(live(""));
  await expect(card(page).getByText("About 20 min")).toBeVisible();
  await expect(card(page).getByText("Low confidence")).toBeVisible();
});

test("wait estimate: all busy with no estimate (null) is handled, no invented number", async ({ page }) => {
  await mockApi(page, { waitEstimate: { all_busy: true, wait_minutes: null, confidence: "low", sample_size: 0 } });
  await page.goto(live(""));
  await expect(card(page).getByText("No estimate yet")).toBeVisible();
  await expect(card(page).getByText(/About \d/)).toHaveCount(0);
});

test("wait estimate: server error shows an error box", async ({ page }) => {
  await mockApi(page, { waitEstimate: 500 });
  await page.goto(live(""));
  await expect(card(page).getByText("Couldn't load the wait estimate")).toBeVisible();
});
