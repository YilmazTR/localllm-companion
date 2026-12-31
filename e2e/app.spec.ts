import { expect, type Page, test } from "@playwright/test";
import { readFileSync } from "node:fs";

const axeSource = readFileSync("node_modules/axe-core/axe.min.js", "utf8");
async function audit(page: Page) {
  await page.evaluate(axeSource);
  const v = await page.evaluate(async () => (await (window as any).axe.run(document, { runOnly: ["wcag2a", "wcag2aa"] })).violations.map((x: any) => `${x.id}: ${x.nodes.slice(0, 3).map((n: any) => n.html.slice(0, 140)).join(" | ")}`));
  expect(v).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), "no sideways scrolling").toBe(true);
}
const shot = (page: Page, name: string) => page.screenshot({ path: `test-results/shots/${name}.png`, fullPage: true });

for (const scheme of ["light", "dark"] as const) {
  test(`dashboard, ${scheme}`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto("/");
    await expect(page.getByRole("heading", { name: "Your hardware" })).toBeVisible();
    await audit(page);
    await shot(page, `dashboard-${scheme}`);
    await page.getByLabel("Show results for").selectOption("rtx-4070");
    await expect(page.getByText("You are looking at an example machine")).toBeVisible();
    await page.getByText("Why this one").first().click();
    await shot(page, `dashboard-4070-${scheme}`);
  });
}
test("install dialog asks before running", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Install options" }).first().click();
  await page.getByRole("tab", { name: "Install for me" }).click();
  await expect(page.getByRole("button", { name: /^Install (Ollama|LM Studio)$/ })).toBeDisabled();
  await audit(page);
  await page.screenshot({ path: "test-results/shots/install.png" });
});
test("narrow window", async ({ page }) => {
  await page.setViewportSize({ width: 420, height: 800 });
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Your hardware" })).toBeVisible();
  await audit(page);
  await shot(page, "narrow");
});
test("settings save and validate", async ({ page }) => {
  await page.goto("/#settings");
  await page.getByLabel("Stall threshold, seconds").fill("30");
  await page.getByRole("button", { name: "Save settings" }).click();
  await expect(page.getByText("Settings saved.")).toBeVisible();
  await audit(page);
  await shot(page, "settings");
});

test("models page", async ({ page }) => {
  await page.goto("/#models");
  await expect(page.getByRole("heading", { name: "Runtimes", exact: true })).toBeVisible();
  await page.waitForTimeout(800);
  await audit(page);
  await shot(page, "models");
  await page.getByText("Manual", { exact: true }).click();
  await page.getByRole("button", { name: "Add endpoint" }).click();
  await page.getByRole("button", { name: "Test connection" }).click();
  await audit(page);
  await shot(page, "models-manual");
  await page.getByText("Automatic", { exact: true }).click();
  await expect(page.getByText("Looks at running programs")).toBeVisible();
});

test("activity page", async ({ page }) => {
  await page.goto("/#monitor");
  await expect(page.getByRole("heading", { name: "This computer" })).toBeVisible({ timeout: 15_000 });
  await audit(page);
  await shot(page, "activity");
  await page.setViewportSize({ width: 420, height: 800 });
  await audit(page);
});

test("updates page", async ({ page }) => {
  await page.goto("/#updates");
  await expect(page.getByRole("heading", { name: "What's new" })).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText("Compared on this computer with the feed from")).toBeVisible();
  await page.getByRole("button", { name: "Check now" }).click();
  await audit(page);
  await shot(page, "updates");
});
