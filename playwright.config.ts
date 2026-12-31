import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "e2e", timeout: 60_000, workers: 1, reporter: "list",
  use: { baseURL: "http://127.0.0.1:1420", viewport: { width: 1240, height: 840 } },
  webServer: { command: "bash scripts/dev_web.sh", url: "http://127.0.0.1:1420", reuseExistingServer: false, timeout: 60_000, env: { COMPANION_DATA_DIR: "/tmp/llmc-e2e" } },
});
