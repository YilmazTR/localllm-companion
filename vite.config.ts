/// <reference types="vitest/config" />
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  clearScreen: false,
  server: { port: 1420, strictPort: true, host: "127.0.0.1", watch: { ignored: ["**/src-tauri/**", "**/.venv/**", "**/sidecar/**"] } },
  build: { target: "es2022", chunkSizeWarningLimit: 800 },
  test: { environment: "jsdom", globals: true, setupFiles: "./src/test/setup.ts", include: ["src/**/*.test.{ts,tsx}"] },
});
