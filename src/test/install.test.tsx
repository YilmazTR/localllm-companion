import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { InstallDialog } from "../components/InstallDialog";

const calls: [string, string][] = [];
const plan = { runtime_id: "ollama", name: "Ollama", download_url: "https://ollama.com/download", cli: ["curl x"], uninstall: ["rm x"], direct_unavailable: null,
  direct: { plan_id: "p1", steps: [{ display: "sh install.sh", note: "checked" }], verify: "ollama --version", notes: [] } };
const lines = [{ kind: "cmd", text: "sh install.sh" }, { kind: "out", text: "installing" }, { kind: "end", text: "succeeded" }];

beforeEach(() => {
  calls.length = 0;
  vi.stubGlobal("fetch", vi.fn(async (u: string, i?: RequestInit) => {
    const path = new URL(u).pathname; calls.push([i?.method ?? "GET", path]);
    if (path.endsWith("/stream")) return new Response(lines.map((l) => JSON.stringify(l) + "\n").join(""));
    return Response.json(path.endsWith("/run") ? { job_id: "j1" } : plan);
  }));
});

test("direct install shows the command and needs consent before anything is sent", async () => {
  const user = userEvent.setup();
  render(<InstallDialog runtimeId="ollama" name="Ollama" onClose={() => {}} />);
  await user.click(await screen.findByRole("tab", { name: "Install for me" }));
  expect(screen.getByText("sh install.sh")).toBeVisible();
  const go = screen.getByRole("button", { name: "Install Ollama" });
  expect(go).toBeDisabled();
  await user.click(go);
  expect(calls.some(([m]) => m === "POST")).toBe(false);
  await user.click(screen.getByRole("checkbox"));
  await user.click(go);
  expect(await screen.findByText("installing")).toBeInTheDocument();
  expect(await screen.findByText(/installed and was verified/)).toBeInTheDocument();
});

test("all three options and uninstall steps are offered", async () => {
  render(<InstallDialog runtimeId="ollama" name="Ollama" onClose={() => {}} />);
  expect(await screen.findAllByRole("tab")).toHaveLength(3);
  expect(screen.getByText("curl x")).toBeInTheDocument();
  expect(screen.getByText("rm x")).toBeInTheDocument();
});
