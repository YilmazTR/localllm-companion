// Freezes a real Ollama worker on purpose. Linux or macOS. Run with: LIVE=1 npx playwright test monitor
import { expect, test } from "@playwright/test";
import { execSync } from "node:child_process";
test.skip(!process.env.LIVE, "needs a real runtime");
const signal = (s: string) => execSync(`for p in $(pgrep -x ollama); do pkill -${s} -P $p || true; done`);
test("counts tokens through the proxy and flags a frozen worker", async ({ page, request }) => {
  await page.goto("/#settings");
  await page.getByLabel("Stall threshold, seconds").fill("5");
  await page.getByLabel("Idle threshold, seconds").fill("3");
  await page.getByRole("button", { name: "Save settings" }).click();
  await expect(page.getByText("Settings saved.")).toBeVisible();
  await page.goto("/#monitor");
  await page.getByRole("button", { name: "Start proxy for Ollama" }).click();
  await expect(page.getByText("http://127.0.0.1:11435")).toBeVisible();
  const run = request.post("http://127.0.0.1:11435/api/generate", { data: { model: "granite4:350m", prompt: "Tell a very long story.", options: { num_predict: 700 } }, timeout: 90_000 }).catch(() => null);
  const card = page.getByRole("listitem").filter({ has: page.getByRole("heading", { name: "Ollama", level: 2 }) });
  await expect(card.getByText("Generating")).toBeVisible({ timeout: 20_000 });
  await page.waitForTimeout(3000);
  await page.screenshot({ path: "test-results/shots/monitor.png", fullPage: true });
  signal("STOP");
  try {
    await expect(card.getByText("Possibly stuck")).toBeVisible({ timeout: 20_000 });
    await page.screenshot({ path: "test-results/shots/monitor-stuck.png", fullPage: true });
  } finally { signal("CONT"); }
  await expect(card.getByText(/Generating|Idle/)).toBeVisible({ timeout: 15_000 });
  await run;
  await expect(page.getByRole("heading", { name: "Recent requests through the proxy" })).toBeVisible({ timeout: 15_000 });
  await page.getByRole("button", { name: "Stop proxy for Ollama" }).click();
  await expect(page.getByRole("button", { name: "Start proxy for Ollama" })).toBeVisible({ timeout: 10_000 });
});
