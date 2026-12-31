import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";
import type { LiveRuntime } from "../lib/types";
import { Runtime } from "../pages/MonitorPage";

const r: LiveRuntime = { key: "k", runtime_id: "ollama", name: "Ollama", address: "127.0.0.1:11434", state: "stuck", label: "Possibly stuck", inferred: false, evidence: ["Token count has stayed at 42 for 20 seconds."], actions: ["wait", "unload", "restart"], elapsed: 65, tokens: 42, tps: 0, queued: null, slots_busy: null, slots_total: null, requests: [], loaded: [{ id: "m", name: "m" }], cpu_pct: 0, ram_gb: 1, note: null, can_unload: true, restart_hint: "Quit and reopen it.", proxy: null };

test("a stall shows evidence and every suggested action", () => {
  render(<ul><Runtime r={r} /></ul>);
  for (const t of [/stayed at 42/, /^Wait\./, /^Unload the model\./, /Quit and reopen/, "1m 5s"]) expect(screen.getByText(t)).toBeInTheDocument();
  expect(screen.getByText("Hidden")).toBeInTheDocument(); // queue length is not invented
});
test("unload is not suggested when the runtime cannot do it", () => {
  render(<ul><Runtime r={{ ...r, can_unload: false }} /></ul>);
  expect(screen.queryByText(/Unload/)).toBeNull();
});
