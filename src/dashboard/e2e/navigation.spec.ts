import { expect, test } from "@playwright/test";

test("a link keeps the page and the filters", async ({ page }) => {
  await page.goto("/#/analytics?range=7d");
  await expect(page.getByRole("heading", { level: 1, name: "Analytics" })).toBeVisible();
  await expect(page.getByRole("button", { name: "7 days" })).toHaveAttribute("aria-pressed", "true");
  await page.reload();
  await expect(page.getByRole("button", { name: "7 days" })).toHaveAttribute("aria-pressed", "true");
});

test("sidebar changes the address and Back returns", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Events" }).first().click();
  await expect(page).toHaveURL(/#\/events/);
  await page.goBack();
  await expect(page).not.toHaveURL(/#\/events/);
});

test("switching to Arabic flips the direction", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "العربية" }).click();
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
});

test("an unknown address falls back to the overview", async ({ page }) => {
  await page.goto("/#/does-not-exist");
  await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
});
