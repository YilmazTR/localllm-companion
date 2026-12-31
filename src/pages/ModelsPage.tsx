import { Download, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { cleanEndpoints, Endpoints } from "../components/Endpoints";
import { ModelDetailDialog } from "../components/ModelDetailDialog";
import { Badge, Button, Card, cx, FIT_TONE, Loading, Meter, Notice, PageHead } from "../components/ui";
import { get, post, put } from "../lib/api";
import { bytes, tokens } from "../lib/format";
import { useGet } from "../lib/hooks";
import type { FoundRuntime, InstalledModel, ModelDetail, QueueJob, RuntimeScan, Settings, UpdateCheck, Updates } from "../lib/types";

const isActive = (j: QueueJob) => j.status === "queued" || j.status === "running";

export function Queue({ jobs, refresh }: { jobs: QueueJob[]; refresh: () => void }) {
  const [error, setError] = useState("");
  if (!jobs.length) return null;
  const act = (path: string) => post(path).then(() => { setError(""); refresh(); }, (e) => setError(e.message));
  return (
    <Card title="Downloads" action={jobs.some((j) => !isActive(j)) && <Button kind="ghost" onClick={() => act("/api/queue/clear")}>Clear finished</Button>}>
      {error && <Notice tone="bad">{error}</Notice>}
      <ul className="space-y-4">{jobs.map((j) => (
        <li key={j.id}>
          <div className="mb-2 flex flex-wrap items-center justify-between gap-3"><div className="min-w-0"><p className="font-medium break-all">{j.model}</p>
            <p className={cx("text-sm", j.error ? "text-bad" : "text-soft")}>{j.error ?? (j.status === "running" && j.total ? `${bytes(j.completed)} of ${bytes(j.total)}${j.speed ? `, ${(j.speed / 1e6).toFixed(1)} MB/s` : ""}` : j.detail)}</p></div>
            {isActive(j) ? <Button onClick={() => act(`/api/queue/${j.id}/cancel`)} aria-label={`Cancel ${j.model}`}>Cancel</Button> : j.status !== "done" ? <Button onClick={() => act(`/api/queue/${j.id}/retry`)} aria-label={`Retry ${j.model}`}>Retry</Button> : <Badge tone="good">Done</Badge>}</div>
          {j.status === "running" && <Meter label={`Download progress for ${j.model}`} value={j.completed} max={j.total} />}
        </li>))}</ul>
    </Card>);
}

function ModelRow({ m, check, children }: { m: InstalledModel; check?: UpdateCheck; children: React.ReactNode }) {
  const facts = [m.remote ? "Runs in the cloud" : bytes(m.size_bytes), m.parameters, m.quantization, m.context_length && `${tokens(m.context_length)} context`].filter(Boolean);
  return (
    <li className="flex flex-wrap items-center justify-between gap-3 border-t border-line py-4 first:border-0 first:pt-0 last:pb-0">
      <div className="min-w-0 flex-1 basis-64"><p className="font-medium break-all">{m.name}</p><p className="text-sm text-soft">{facts.join(", ")}</p>
        <div className="mt-1.5 flex flex-wrap gap-1.5 empty:hidden">{m.loaded && <Badge tone="accent">Loaded</Badge>}{m.fit && <Badge tone={FIT_TONE[m.fit.fit]}>{m.fit.fit_label}</Badge>}{check && <Badge tone={check.state === "available" ? "warn" : check.state === "current" ? "good" : "plain"}>{check.state === "available" ? "Update available" : check.state === "current" ? "Up to date" : "Can't check"}</Badge>}</div>
        {check?.state === "unknown" && <p className="mt-1 text-sm text-soft">{check.reason}</p>}</div>
      <div className="flex flex-wrap gap-2">{children}</div>
    </li>);
}

function RuntimeModels({ rt, jobs, refreshQueue, updates }: { updates?: Updates | null; rt: FoundRuntime; jobs: QueueJob[]; refreshQueue: () => void }) {
  const q = encodeURIComponent(rt.key);
  const { data, error, reload } = useGet<{ models: InstalledModel[]; can_pull: boolean; can_unload: boolean; pull_hint: string }>(`/api/models?key=${q}`);
  const [checks, setChecks] = useState<Record<string, UpdateCheck>>({});
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState<{ tone: "good" | "bad"; text: string } | null>(null);
  const [open, setOpen] = useState<InstalledModel | null>(null);
  const [name, setName] = useState("");
  // The feed flags updates up front. A live check, or a finished download, replaces that.
  const [useFeed, setUseFeed] = useState(true);
  const hint = (id: string): UpdateCheck | undefined => useFeed ? updates?.models.find((x) => x.key === rt.key && x.model === id && x.state === "available") : undefined;
  const mine = jobs.filter((j) => j.key === rt.key);
  const finished = mine.filter((j) => j.status === "done").length;
  const last = useRef(finished);
  useEffect(() => { if (finished > last.current) { reload(); setChecks({}); setUseFeed(false); } last.current = finished; }, [finished, reload]);
  const guard = async (what: string, f: () => Promise<void>) => { setBusy(what); setMsg(null); try { await f(); } catch (e) { setMsg({ tone: "bad", text: (e as Error).message }); } setBusy(""); };
  const updatable = (data?.models ?? []).filter((m) => m.can_update);
  const check = async () => { const r = await post<Record<string, UpdateCheck>>("/api/models/check", { key: rt.key, models: updatable.map((m) => m.id) }); setChecks(r); return r; };
  const enqueue = async (models: string[], kind = "update") => { await post("/api/queue", { key: rt.key, models, kind }); refreshQueue(); };
  const updateAll = () => guard("all", async () => {
    const r = await check();
    // A digest that matches needs no download. Models that cannot be checked are pulled to be safe.
    const todo = updatable.filter((m) => r[m.id]?.state !== "current").map((m) => m.id);
    if (!todo.length) return setMsg({ tone: "good", text: "Every model is up to date." });
    await enqueue(todo);
  });
  return (
    <Card title={`Models in ${rt.name}`} action={updatable.length > 0 && data?.can_pull && <div className="flex flex-wrap gap-2"><Button busy={busy === "check"} disabled={!!busy} onClick={() => guard("check", async () => { await check(); })}>Check for updates</Button><Button kind="primary" busy={busy === "all"} disabled={!!busy} onClick={updateAll}>Update all models</Button></div>}>
      <div className="space-y-4">
        {error && <Notice tone="bad" action={<Button onClick={reload}>Try again</Button>}>{error}</Notice>}
        {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}
        {!data && !error && <Loading label="Reading models" />}
        {data && !data.models.length && <p className="text-soft">No models installed yet.</p>}
        {data && <ul>{data.models.map((m) => (
          <ModelRow key={m.id} m={m} check={checks[m.id] ?? hint(m.id)}>
            <Button aria-label={`Details for ${m.name}`} onClick={() => setOpen(m)}>Details</Button>
            {m.loaded && data.can_unload && <Button aria-label={`Unload ${m.name}`} busy={busy === `u${m.id}`} disabled={!!busy} onClick={() => guard(`u${m.id}`, async () => { await post("/api/models/unload", { key: rt.key, model: m.id }); reload(); })}>Unload</Button>}
            {m.can_update && data.can_pull && <Button aria-label={`Update model ${m.name}`} disabled={!!busy || mine.some((j) => j.model === m.id && isActive(j))} onClick={() => guard(`p${m.id}`, () => enqueue([m.id]))}>Update model</Button>}
          </ModelRow>))}</ul>}
        {data?.can_pull ? (
          <form className="flex flex-wrap items-end gap-2 border-t border-line pt-4" onSubmit={(e) => { e.preventDefault(); guard("pull", async () => { await enqueue([name], "download"); setName(""); }); }}>
            <label className="min-w-0 flex-1 basis-64 text-sm">Download another model<input className="field mt-1" placeholder={rt.runtime_id === "ollama" ? "llama3.2:3b" : "publisher/model"} value={name} onChange={(e) => setName(e.target.value)} /></label>
            <Button type="submit" disabled={!name.trim() || !!busy}><Download size={15} aria-hidden />Download</Button></form>
        ) : data && <p className="text-sm text-soft">{data.pull_hint}</p>}
      </div>
      {open && <ModelDetailDialog runtimeKey={rt.key} id={open.id} name={open.name} onClose={() => setOpen(null)} />}
    </Card>);
}

function Folder({ path }: { path: string }) {
  const { data, error } = useGet<{ models: ModelDetail[] }>(`/api/folder?path=${encodeURIComponent(path)}`);
  const [open, setOpen] = useState<ModelDetail | null>(null);
  return (
    <Card title={`Files in ${path}`}>
      {error && <Notice tone="bad">{error}</Notice>}{!data && !error && <Loading label="Reading folder" />}
      {data && (data.models.length ? <ul>{data.models.map((m) => <ModelRow key={m.id} m={m}><Button aria-label={`Details for ${m.name}`} onClick={() => setOpen(m)}>Details</Button></ModelRow>)}</ul> : <p className="text-soft">No GGUF or safetensors files found.</p>)}
      {open && <ModelDetailDialog runtimeKey="" id={open.id} name={open.name} local={open} onClose={() => setOpen(null)} />}
    </Card>);
}

export function ModelsPage({ settings, onSaved, updates }: { updates?: Updates | null; settings: Settings | null; onSaved: (s: Settings) => void }) {
  const { data, error, loading, reload } = useGet<RuntimeScan>("/api/runtimes");
  const [picked, setPicked] = useState<string | null>(null);
  const [jobs, setJobs] = useState<QueueJob[]>([]);
  const [draft, setDraft] = useState(settings?.endpoints ?? []);
  const [saveError, setSaveError] = useState("");
  useEffect(() => { if (settings) setDraft(settings.endpoints); }, [settings]);
  const refreshQueue = useCallback(() => { get<QueueJob[]>("/api/queue").then(setJobs, () => {}); }, []);
  const active = jobs.some(isActive);
  useEffect(() => { refreshQueue(); if (!active) return; const t = setInterval(refreshQueue, 1000); return () => clearInterval(t); }, [active, refreshQueue]);
  const save = async (p: Partial<Settings>) => {
    if (!settings) return;
    try { const r = await put<{ settings: Settings }>("/api/settings", { ...settings, ...p }); setSaveError(""); onSaved(r.settings); reload(); }
    catch (e) { setSaveError((e as Error).message); }
  };
  const mode = settings?.mode ?? "automatic";
  const running = data?.runtimes.filter((r) => r.status === "running") ?? [];
  const current = running.find((r) => r.key === picked) ?? running[0];
  return (
    <>
      <PageHead title="Runtimes and models" action={<Button onClick={reload} busy={loading}>{!loading && <RefreshCw size={15} aria-hidden />}Scan again</Button>}>See what is installed, update models and check token limits.</PageHead>
      <div className="space-y-5">
        {saveError && <Notice tone="bad">{saveError}</Notice>}
        <fieldset className="flex flex-wrap items-center gap-x-4 gap-y-2"><legend className="sr-only">How runtimes are found</legend>
          <div className="flex rounded-xl bg-sunk p-1">{(["automatic", "manual"] as const).map((m) => <label key={m} className={cx("cursor-pointer rounded-lg px-4 py-2 text-sm font-medium has-focus-visible:outline-2 has-focus-visible:outline-accent", mode === m ? "bg-card shadow-sm" : "text-soft")}><input type="radio" name="mode" className="sr-only" checked={mode === m} onChange={() => save({ mode: m })} />{m === "automatic" ? "Automatic" : "Manual"}</label>)}</div>
          <p className="text-sm text-soft">{mode === "automatic" ? "Looks at running programs and their usual ports on this computer." : "Uses only the servers and folders you enter."}</p></fieldset>
        {mode === "manual" && <Card title="Your endpoints" action={<Button kind="primary" onClick={() => save({ endpoints: cleanEndpoints(draft) })}>Save endpoints</Button>}><Endpoints value={draft} onChange={setDraft} /></Card>}
        {error && <Notice tone="bad" action={<Button onClick={reload}>Try again</Button>}>{error}</Notice>}
        {!data && !error && <Loading label="Looking for runtimes" />}
        {data && <Card title="Runtimes">
          {!data.runtimes.length && !data.folders.length ? (mode === "manual" ? <p className="text-soft">Add an endpoint and save it to connect.</p> : <p className="text-soft">No runtime was found. <a className="font-medium text-accent underline" href="#dashboard">Choose one to install on the Dashboard</a>, or switch to Manual.</p>) : (
            <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">{data.runtimes.map((r) => {
              const body = <><span className="flex w-full items-center justify-between gap-2 font-medium">{r.name}<Badge tone={r.status === "running" ? "good" : r.health.kind === "auth" ? "warn" : "plain"}>{r.status === "running" ? "Running" : r.health.kind === "auth" ? "Needs key" : "Not running"}</Badge></span><span className="mt-1 block text-sm break-words text-soft">{r.status === "running" ? `${r.host}:${r.port}${r.version ? `, version ${r.version}` : ""}` : r.health.message}</span>{updates?.runtimes.some((u) => u.key === r.key && u.state === "available") && <span className="mt-2 block"><Badge tone="warn">Update available</Badge></span>}</>;
              return <li key={r.key}>{r.status === "running" ? <button type="button" aria-pressed={current?.key === r.key} onClick={() => setPicked(r.key)} className={cx("flex h-full w-full flex-col justify-start rounded-xl border p-4 text-left", current?.key === r.key ? "border-accent ring-1 ring-accent" : "border-line hover:bg-sunk")}>{body}</button> : <div className="h-full rounded-xl border border-line p-4">{body}</div>}</li>;
            })}</ul>)}
        </Card>}
        <Queue jobs={jobs} refresh={refreshQueue} />
        {current && <RuntimeModels key={current.key} rt={current} updates={updates} jobs={jobs} refreshQueue={refreshQueue} />}
        {data?.folders.map((f) => <Folder key={f.path} path={f.path} />)}
      </div>
    </>);
}
