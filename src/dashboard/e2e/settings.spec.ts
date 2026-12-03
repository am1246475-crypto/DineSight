import { expect, test } from "@playwright/test";

test("settings validate before saving", async ({ page }) => {
  await page.goto("/#/settings");
  const cap = page.getByLabel("Capacity (people)");
  await cap.fill("0");
  await expect(page.getByRole("button", { name: "Save changes" })).toBeDisabled();
  await cap.fill("80");
  await page.getByRole("button", { name: "Save changes" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Saved" })).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Capacity (people)")).toHaveValue("80");
});

test("the installed version is visible", async ({ page }) => {
  await page.goto("/#/settings");
  await expect(page.getByText("About this installation")).toBeVisible();
});
