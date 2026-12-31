// Needs a running Ollama with granite4:350m. Run with: LIVE=1 npx playwright test live
import { expect, test } from "@playwright/test";
test.skip(!process.env.LIVE, "needs a real runtime");
const M = "granite4:350m";
test("details, digest check, update and token limits against real Ollama", async ({ page }) => {
  await page.goto("/#models");
  await page.getByRole("button", { name: `Details for ${M}` }).click();
  await expect(page.getByRole("heading", { name: "Token limits" })).toBeVisible();
  await page.getByRole("slider").press("End");
  await expect(page.getByText("Try a context of 32K")).toBeVisible();
  await page.screenshot({ path: "test-results/shots/detail.png" });
  await page.getByRole("button", { name: "Close" }).click();
  await page.getByRole("button", { name: "Check for updates" }).click();
  await expect(page.getByText("Up to date")).toBeVisible({ timeout: 20_000 });
  await page.getByRole("button", { name: "Update all models" }).click();
  await expect(page.getByText("Every model is up to date.")).toBeVisible({ timeout: 20_000 });
  await page.getByRole("button", { name: `Update model ${M}` }).click();
  await expect(page.getByText("Done", { exact: true })).toBeVisible({ timeout: 60_000 });
  await page.getByLabel("Download another model").fill("no-such-model-xyz");
  await page.getByRole("button", { name: "Download", exact: true }).click();
  await expect(page.getByRole("button", { name: "Retry no-such-model-xyz" })).toBeVisible({ timeout: 30_000 });
  await page.getByLabel("Download another model").fill("llama3.2:1b");
  await page.getByRole("button", { name: "Download", exact: true }).click();
  await expect(page.getByText(/MB\/s/)).toBeVisible({ timeout: 30_000 });
  await page.screenshot({ path: "test-results/shots/queue.png", fullPage: true });
  await page.getByRole("button", { name: "Cancel llama3.2:1b" }).click();
  await expect(page.getByText("Retry continues where it stopped")).toBeVisible();
});
