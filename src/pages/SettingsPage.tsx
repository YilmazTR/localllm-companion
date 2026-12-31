import { Plus, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { Button, Card, Loading, Notice, PageHead } from "../components/ui";
import { post, put } from "../lib/api";
import type { Endpoint, Settings } from "../lib/types";

const RUNTIMES = [["ollama", "Ollama", 11434], ["lmstudio", "LM Studio", 1234], ["llama.cpp", "llama.cpp", 8080], ["jan", "Jan", 1337], ["koboldcpp", "KoboldCpp", 5001], ["vllm", "vLLM", 8000], ["comfyui", "ComfyUI", 8188], ["gpt4all", "GPT4All", 4891]] as const;

export function SettingsPage({ settings, onSaved }: { settings: Settings | null; onSaved: (s: Settings) => void }) {
  const [s, setS] = useState<Settings | null>(settings);
  const [msg, setMsg] = useState<{ tone: "good" | "bad"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { setS((x) => x ?? settings); }, [settings]);
  if (!s) return <Loading label="Loading settings" />;
  const set = <K extends keyof Settings>(k: K, v: Settings[K]) => { setS({ ...s, [k]: v }); setMsg(null); };
  const save = async () => {
    setBusy(true);
    try { const r = await put<{ settings: Settings }>("/api/settings", s); setS(r.settings); onSaved(r.settings); setMsg({ tone: "good", text: "Settings saved." }); }
    catch (e) { setMsg({ tone: "bad", text: (e as Error).message }); }
    setBusy(false);
  };
  const refreshCatalog = async () => {
    setBusy(true);
    try { const r = await post<{ version: string }>("/api/catalog/refresh"); setMsg({ tone: "good", text: `Model catalog updated to ${r.version}.` }); }
    catch (e) { setMsg({ tone: "bad", text: (e as Error).message }); }
    setBusy(false);
  };
  const num = (k: "refresh_seconds" | "stall_seconds" | "idle_seconds" | "prompt_stall_multiplier", label: string, help: string, min: number, max: number, step = 1) => (
    <div><label htmlFor={k} className="font-medium">{label}</label><p id={`${k}-h`} className="mb-2 text-sm text-soft">{help}</p><input id={k} aria-describedby={`${k}-h`} className="field !w-32 tabular-nums" type="number" min={min} max={max} step={step} value={Number.isFinite(s[k]) ? s[k] : ""} onChange={(e) => set(k, e.target.valueAsNumber)} /></div>);
  const setEp = (i: number, p: Partial<Endpoint>) => set("endpoints", s.endpoints.map((e, j) => (j === i ? { ...e, ...p } : e)));
  return (
    <form onSubmit={(e) => { e.preventDefault(); save(); }}>
      <PageHead title="Settings" action={<Button kind="primary" type="submit" busy={busy}>Save settings</Button>} />
      <div className="space-y-5">
        {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}
        <Card title="Appearance"><label htmlFor="theme" className="mb-2 block font-medium">Theme</label><select id="theme" className="field !w-48" value={s.theme} onChange={(e) => set("theme", e.target.value as Settings["theme"])}><option value="system">Match system</option><option value="light">Light</option><option value="dark">Dark</option></select></Card>
        <Card title="Monitoring"><div className="grid gap-6 sm:grid-cols-2">
          {num("refresh_seconds", "Refresh interval, seconds", "How often live status is checked.", 1, 30, 0.5)}
          {num("stall_seconds", "Stall threshold, seconds", "Flag a reply that adds no tokens for this long.", 3, 600)}
          {num("prompt_stall_multiplier", "Extra patience while reading a prompt", "Multiplies the stall threshold before the first token, while the processor is busy.", 1, 20, 0.5)}
          {num("idle_seconds", "Idle threshold, seconds", "Flag an active request sooner when the CPU and GPU go quiet for this long.", 3, 120)}
        </div></Card>
        <Card title="Manual endpoints" action={<Button onClick={() => set("endpoints", [...s.endpoints, { runtime_id: "ollama", host: "127.0.0.1", port: 11434, model_dir: null }])}><Plus size={15} aria-hidden />Add endpoint</Button>}>
          <p className="mb-4 text-sm text-soft">Used in Manual mode, for runtimes on another port or computer. A model folder lets the app list GGUF files without a server.</p>
          {!s.endpoints.length && <p className="text-soft">None added.</p>}
          <ul className="space-y-4">{s.endpoints.map((e, i) => (
            <li key={i} className="grid items-end gap-3 sm:grid-cols-[10rem_1fr_6rem_1fr_auto]">
              <label className="text-sm">Runtime<select className="field mt-1" value={e.runtime_id} onChange={(x) => setEp(i, { runtime_id: x.target.value, port: RUNTIMES.find((r) => r[0] === x.target.value)![2] })}>{RUNTIMES.map(([id, n]) => <option key={id} value={id}>{n}</option>)}</select></label>
              <label className="text-sm">Host<input className="field mt-1" value={e.host} onChange={(x) => setEp(i, { host: x.target.value })} /></label>
              <label className="text-sm">Port<input type="number" className="field mt-1" min={1} max={65535} value={Number.isFinite(e.port) ? e.port : ""} onChange={(x) => setEp(i, { port: x.target.valueAsNumber })} /></label>
              <label className="text-sm">Model folder (optional)<input className="field mt-1" value={e.model_dir ?? ""} onChange={(x) => setEp(i, { model_dir: x.target.value || null })} /></label>
              <Button kind="danger" aria-label={`Remove endpoint ${i + 1}`} onClick={() => set("endpoints", s.endpoints.filter((_, j) => j !== i))}><Trash2 size={16} aria-hidden /></Button>
            </li>))}</ul>
        </Card>
        <Card title="Update sources"><div className="space-y-5">
          <label className="block font-medium">Model catalog address<span className="block text-sm font-normal text-soft">Optional. Only model data is accepted from here; install commands always come from the app itself.</span><div className="mt-2 flex flex-wrap gap-2"><input className="field max-w-xl font-normal" type="url" placeholder="https://" value={s.catalog_url} onChange={(e) => set("catalog_url", e.target.value)} /><Button onClick={refreshCatalog} disabled={busy || !settings?.catalog_url || settings.catalog_url !== s.catalog_url}>Update catalog now</Button></div></label>
          <label className="block font-medium">Update feed address<span className="block text-sm font-normal text-soft">Address of a published feed.json. Leave empty to use the copy that came with the app.</span><input className="field mt-2 max-w-xl font-normal" type="url" placeholder="https://" value={s.feed_url} onChange={(e) => set("feed_url", e.target.value)} /></label>
        </div></Card>
        <Card title="Privacy"><p className="max-w-2xl text-soft">Everything runs on this computer. The app never sends details about your machine or models anywhere. It goes online only to fetch catalogs, update feeds, model versions and installers you approve.</p></Card>
      </div>
    </form>
  );
}
