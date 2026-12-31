import { Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { post } from "../lib/api";
import type { Endpoint, Health } from "../lib/types";
import { Button } from "./ui";

export const RUNTIMES = [["ollama", "Ollama", 11434], ["lmstudio", "LM Studio", 1234], ["llama.cpp", "llama.cpp", 8080], ["jan", "Jan", 1337], ["koboldcpp", "KoboldCpp", 5001], ["vllm", "vLLM", 8000], ["comfyui", "ComfyUI", 8188], ["gpt4all", "GPT4All", 4891]] as const;
export const NEW_ENDPOINT: Endpoint = { runtime_id: "ollama", host: "127.0.0.1", port: 11434, model_dir: null, api_key: null };

function Row({ e, n, change, remove }: { e: Endpoint; n: number; change: (p: Partial<Endpoint>) => void; remove: () => void }) {
  const [kind, setKind] = useState<"server" | "folder">(e.model_dir != null ? "folder" : "server");
  const [result, setResult] = useState<{ ok: boolean; message: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const edit = (p: Partial<Endpoint>) => { setResult(null); change(p); };
  const test = async () => {
    setBusy(true);
    try { setResult(await post<Health>("/api/runtimes/test", e)); } catch (x) { setResult({ ok: false, message: (x as Error).message }); }
    setBusy(false);
  };
  return (
    <li className="rounded-xl border border-line p-4">
      <fieldset><legend className="sr-only">Endpoint {n}</legend>
        <div className="grid items-end gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <label className="text-sm">Runtime<select className="field mt-1" value={e.runtime_id} onChange={(x) => edit({ runtime_id: x.target.value, port: RUNTIMES.find((r) => r[0] === x.target.value)![2] })}>{RUNTIMES.map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select></label>
          <label className="text-sm">Connect to<select className="field mt-1" value={kind} onChange={(x) => { const k = x.target.value as "server" | "folder"; setKind(k); edit({ model_dir: k === "folder" ? "" : null }); }}><option value="server">A server</option><option value="folder">A model folder</option></select></label>
          {kind === "server" ? <>
            <label className="text-sm">Host<input className="field mt-1" value={e.host} onChange={(x) => edit({ host: x.target.value })} /></label>
            <label className="text-sm">Port<input type="number" className="field mt-1" min={1} max={65535} value={Number.isFinite(e.port) ? e.port : ""} onChange={(x) => edit({ port: x.target.valueAsNumber })} /></label>
            <label className="text-sm lg:col-span-2">API key (only if the server asks for one)<input type="password" autoComplete="off" className="field mt-1" value={e.api_key ?? ""} onChange={(x) => edit({ api_key: x.target.value || null })} /></label>
          </> : <label className="text-sm sm:col-span-2">Full folder path<input className="field mt-1" placeholder="/home/me/models" value={e.model_dir ?? ""} onChange={(x) => edit({ model_dir: x.target.value })} /></label>}
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-3"><Button onClick={test} busy={busy} disabled={kind === "folder" && !e.model_dir}>Test connection</Button><Button kind="danger" aria-label={`Remove endpoint ${n}`} onClick={remove}><Trash2 size={16} aria-hidden />Remove</Button>
          <span role="status" className={`min-w-0 flex-1 text-sm ${result?.ok ? "text-good" : "text-bad"}`}>{result?.message}</span></div>
      </fieldset>
    </li>);
}

export function Endpoints({ value, onChange }: { value: Endpoint[]; onChange: (e: Endpoint[]) => void }) {
  return (
    <div className="space-y-4">
      {!value.length && <p className="text-soft">None added.</p>}
      <ul className="space-y-4">{value.map((e, i) => <Row key={i} e={e} n={i + 1} change={(p) => onChange(value.map((x, j) => (j === i ? { ...x, ...p } : x)))} remove={() => onChange(value.filter((_, j) => j !== i))} />)}</ul>
      <Button onClick={() => onChange([...value, NEW_ENDPOINT])}><Plus size={15} aria-hidden />Add endpoint</Button>
    </div>);
}
/** Empty folder fields are half-finished input, not something to save. */
export const cleanEndpoints = (e: Endpoint[]) => e.filter((x) => x.model_dir !== "");
