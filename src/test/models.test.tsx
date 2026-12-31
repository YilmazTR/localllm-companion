import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";
import { TokenLimits } from "../components/ModelDetailDialog";
import type { ModelDetail, Settings } from "../lib/types";
import { ModelsPage } from "../pages/ModelsPage";

const base = { size_bytes: 1e9, parameters: "1B", quantization: "Q4", format: "gguf", family: "x", context_length: 8192, capabilities: [], modified_at: null, digest: "d", loaded: false, can_update: true, fit: null };
const key = "ollama@127.0.0.1:11434";
const settings = { mode: "automatic", endpoints: [] } as unknown as Settings;

test("update all checks digests first and queues only what changed", async () => {
  const sent: unknown[] = [];
  vi.stubGlobal("fetch", vi.fn(async (u: string, i?: RequestInit) => {
    const p = new URL(u).pathname;
    if (p === "/api/runtimes") return Response.json({ mode: "automatic", folders: [], runtimes: [{ key, runtime_id: "ollama", name: "Ollama", host: "127.0.0.1", port: 11434, status: "running", health: { ok: true, kind: "ok", message: "" }, version: "1", installed_path: null, source: "scan" }] });
    if (p === "/api/models") return Response.json({ can_pull: true, can_unload: true, pull_hint: "", models: [{ ...base, id: "same", name: "same" }, { ...base, id: "old", name: "old" }] });
    if (p === "/api/models/check") return Response.json({ same: { state: "current", reason: "" }, old: { state: "available", reason: "" } });
    if (p === "/api/queue" && i?.method === "POST") sent.push(JSON.parse(i.body as string));
    return Response.json([]);
  }));
  render(<ModelsPage settings={settings} onSaved={() => {}} />);
  await userEvent.click(await screen.findByRole("button", { name: "Update all models" }));
  await waitFor(() => expect(sent).toEqual([{ key, models: ["old"], kind: "update" }]));
  expect(screen.getByText("Update available")).toBeInTheDocument();
});

test("token limits explain when memory cannot be calculated", () => {
  render(<TokenLimits m={{ ...base, id: "a", name: "a", license: null, template: null, context_table: [], limits: { configured_context: null, configured_source: "later", max_output: null, max_output_note: "", how_to_change: [] } } as ModelDetail} />);
  expect(screen.getByText(/cannot be calculated/)).toBeInTheDocument();
});
