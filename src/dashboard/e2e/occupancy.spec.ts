import { expect, test } from "@playwright/test";
import { live, mockApi } from "./helpers";

test("occupancy: customers and staff are separate cards from room_count data", async ({ page }) => {
  await mockApi(page); // history's last sample: customer_count 7, staff_count 2
  await page.goto(live(""));
  const customers = page.locator(".oc", { hasText: "Customers Inside" });
  const staff = page.locator(".oc", { hasText: "Staff" }).first();
  await expect(customers.locator(".oc-num")).toHaveText("7");
  await expect(staff.locator(".oc-num")).toHaveText("2");
});

test("occupancy: an old people-only sample still works and says staff is not reported", async ({ page }) => {
  await mockApi(page, { roomHistory: [{ camera_id: "wide", timestamp: new Date().toISOString(), people: 5 }] });
  await page.goto(live(""));
  await expect(page.locator(".oc", { hasText: "Customers Inside" }).locator(".oc-num")).toHaveText("5");
  await expect(page.getByText("isn't sending staff counts yet")).toBeVisible();
});

test("dashboard: existing sections still render in live mode", async ({ page }) => {
  await mockApi(page);
  await page.goto(live(""));
  await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
  await expect(page.getByText("Entry Counter").first()).toBeVisible();
});
