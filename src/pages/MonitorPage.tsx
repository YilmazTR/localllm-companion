import { useState } from "react";
import { Badge, Button, Card, Code, cx, Loading, Meter, Notice, PageHead } from "../components/ui";
import { post } from "../lib/api";
import { duration, gb } from "../lib/format";
import { usePoll } from "../lib/hooks";
import type { LiveRuntime, LiveSnapshot, LiveState, Settings } from "../lib/types";

const TONE: Record<LiveState, "plain" | "accent" | "good" | "warn" | "bad"> = { off: "plain", idle: "plain", loading: "accent", prompt: "accent", generating: "good", stuck: "warn", error: "bad" };
const DOT = { plain: "bg-soft", accent: "bg-accent", good: "bg-good", warn: "bg-warn", bad: "bg-bad" };
const ACTIVE: LiveState[] = ["loading", "prompt", "generating"];

const Stat = ({ label, value }: { label: string; value: string }) => <div><dt className="text-sm text-soft">{label}</dt><dd className="mt-0.5 text-lg font-medium tabular-nums">{value}</dd></div>;

export function Runtime({ r }: { r: LiveRuntime }) {
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const tone = TONE[r.state];
  const unload = async (model: string) => {
    setBusy(true); setMsg(null);
    try { await post("/api/models/unload", { key: r.key, model }); setMsg(`${model} was unloaded.`); } catch (e) { setMsg((e as Error).message); }
    setBusy(false);
  };
  const trouble = r.state === "stuck" || r.state === "error";
  const names = r.loaded.map((m) => m.name).join(", ");
  return (
    <li className="rounded-2xl border border-line bg-card p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0"><h2 className="text-lg">{r.name}</h2><p className="text-sm break-words text-soft">{names || (r.state === "off" ? r.evidence[0] : "No model loaded")}</p></div>
        <Badge tone={tone}><span className={cx("size-2 rounded-full", DOT[tone], ACTIVE.includes(r.state) && "animate-pulse")} aria-hidden />{r.label}{r.inferred && " (inferred)"}</Badge>
      </div>
      {r.state !== "off" && r.state !== "error" && <dl className="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-6">
        <Stat label="Tokens" value={r.tokens == null ? (r.state === "idle" ? "–" : "Hidden") : r.tokens.toLocaleString()} />
        <Stat label="Tokens/s" value={r.tps == null ? "–" : r.tps.toFixed(1)} />
        <Stat label="Elapsed" value={r.elapsed == null ? "–" : duration(r.elapsed)} />
        <Stat label="Waiting" value={r.queued == null ? "Hidden" : String(r.queued)} />
        <Stat label="CPU" value={r.cpu_pct == null ? "Unknown" : `${Math.round(r.cpu_pct)}%`} />
        <Stat label="Memory" value={gb(r.ram_gb)} />
      </dl>}
      {trouble && <div className="mt-4"><Notice tone={r.state === "error" ? "bad" : "warn"}>
        <ul className="space-y-1">{r.evidence.map((e) => <li key={e}>{e}</li>)}</ul>
        <p className="mt-3 font-medium">What you can do</p>
        <ul className="mt-1 list-disc space-y-1 pl-5">
          {r.actions.includes("wait") && <li>Wait. Long prompts and large models can take several minutes.</li>}
          {r.actions.includes("unload") && r.can_unload && <li>Unload the model. This ends the current reply and frees its memory.</li>}
          {r.actions.includes("restart") && <li>Restart the runtime: {r.restart_hint}</li>}
        </ul></Notice></div>}
      {!trouble && r.inferred && <p className="mt-3 text-sm text-soft">{r.evidence[0]}</p>}
      {r.requests.length > 0 && <ul className="mt-4 divide-y divide-line border-t border-line text-sm">{r.requests.map((q, i) => (
        <li key={q.id} className="flex flex-wrap justify-between gap-2 py-2"><span>Request {i + 1}{q.model && `, ${q.model}`}</span><span className="tabular-nums text-soft">{q.tokens ? `${q.tokens.toLocaleString()} tokens written` : q.prompt_tokens ? `Reading prompt, ${(q.prompt_done ?? 0).toLocaleString()} of ${q.prompt_tokens.toLocaleString()} tokens` : q.tokens == null ? "Token count hidden" : "Waiting for the first token"}{q.max_tokens ? `, limit ${q.max_tokens.toLocaleString()}` : ""}</span></li>))}</ul>}
      {r.can_unload && r.loaded.length > 0 && <div className="mt-4 flex flex-wrap gap-2">{r.loaded.map((m) => <Button key={m.id} busy={busy} className="max-w-full min-w-0" onClick={() => unload(m.id)}><span className="truncate">Unload {m.name}</span></Button>)}</div>}
      {msg && <p role="status" className="mt-3 text-sm">{msg}</p>}
      {r.state !== "off" && r.note && !r.proxy && <p className="mt-3 text-sm text-soft">{r.note}</p>}
    </li>);
}

function Proxy({ r }: { r: LiveRuntime }) {
  const [port, setPort] = useState(Number(r.address.split(":").pop()) + 1);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const act = async (stop: boolean) => {
    setBusy(true); setErr(null);
    try { await post(`/api/monitor/proxy${stop ? "/stop" : ""}`, stop ? { key: r.key } : { key: r.key, port }); } catch (e) { setErr((e as Error).message); }
    setBusy(false);
  };
  return (
    <li className="space-y-3 border-t border-line py-4 first:border-t-0 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div><h3>{r.name}</h3><p className="text-sm text-soft">{r.proxy ? "Counting. Point your chat app at this address:" : "Off"}</p></div>
        {r.proxy ? <Button busy={busy} onClick={() => act(true)}>Stop proxy for {r.name}</Button> : <div className="flex flex-wrap items-end gap-2"><label className="text-sm"><span className="mr-2">Port</span><input type="number" min={1024} max={65535} className="field mt-1 !w-28" value={Number.isFinite(port) ? port : ""} onChange={(e) => setPort(e.target.valueAsNumber)} /></label><Button kind="primary" busy={busy} disabled={!Number.isFinite(port)} onClick={() => act(false)}>Start proxy for {r.name}</Button></div>}
      </div>
      {r.proxy && <Code>{`http://127.0.0.1:${r.proxy.port}`}</Code>}
      {err && <Notice tone="bad">{err}</Notice>}
    </li>);
}

export function MonitorPage({ settings }: { settings: Settings | null }) {
  const { data, error } = usePoll<LiveSnapshot>("/api/monitor", settings?.refresh_seconds ?? 1.5);
  if (!data) return <><PageHead title="Live activity" />{error ? <Notice tone="bad">{error}</Notice> : <Loading label="Looking for running models" />}</>;
  const on = data.runtimes.filter((r) => r.state !== "off");
  const off = data.runtimes.filter((r) => r.state === "off");
  const hidden = on.filter((r) => ["ollama", "lmstudio"].includes(r.runtime_id));
  const m = data.machine;
  const stuck = on.filter((r) => r.state === "stuck" || r.state === "error");
  return (
    <>
      <PageHead title="Live activity">See which model is running, how fast it is, and whether it has stalled.</PageHead>
      <p className="sr-only" role="status">{stuck.map((r) => `${r.name}: ${r.label}`).join(". ")}</p>
      <div className="space-y-5">
        {error && <Notice tone="bad">Live updates stopped. {error}</Notice>}
        {data.problem && <Notice>{data.problem}</Notice>}
        {on.length ? <ul className="space-y-4">{on.map((r) => <Runtime key={r.key} r={r} />)}</ul> : <Card><p className="text-soft">No runtime is running. Start one and it will appear here within a few seconds.</p></Card>}
        {m && <Card title="This computer"><div className="grid gap-5 sm:grid-cols-2">
          <Use label="CPU" text={`${Math.round(m.cpu_pct)}%`} value={m.cpu_pct} max={100} />
          <Use label="Memory" text={`${gb(m.ram_used_gb)} of ${gb(m.ram_total_gb)}`} value={m.ram_used_gb} max={m.ram_total_gb} />
          {m.gpus.map((g, i) => [g.util != null && <Use key={`${i}u`} label={g.name} text={`${Math.round(g.util)}%`} value={g.util} max={100} />, g.vram_used_gb != null && g.vram_total_gb != null && <Use key={`${i}v`} label={`${g.name} memory`} text={`${gb(g.vram_used_gb)} of ${gb(g.vram_total_gb)}`} value={g.vram_used_gb} max={g.vram_total_gb} />])}
        </div>{!m.gpus.length && <p className="mt-4 text-sm text-soft">No GPU reading is available on this computer.</p>}</Card>}
        {hidden.length > 0 && <Card title="Token counting proxy">
          <p className="mb-5 max-w-3xl text-sm text-soft">Ollama and LM Studio do not show live token progress to other apps. This optional proxy passes requests through and counts tokens as they stream. It works only on this computer, keeps no prompts or replies, and stops when you close the app. Only requests sent to its address are counted.</p>
          <ul>{hidden.map((r) => <Proxy key={r.key} r={r} />)}</ul>
        </Card>}
        {data.recent.length > 0 && <Card title="Recent requests through the proxy"><div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Recent requests"><table className="w-full text-left text-sm"><thead className="text-soft"><tr>{["Model", "Tokens", "Tokens/s", "First token", "Total time", "Result"].map((h) => <th key={h} scope="col" className="py-2 pr-4 font-medium">{h}</th>)}</tr></thead>
          <tbody className="tabular-nums">{data.recent.map((q) => <tr key={q.id} className="border-t border-line"><td className="py-2 pr-4">{q.model || "Not named"}</td><td className="pr-4">{q.tokens == null ? "Hidden" : `${q.exact ? "" : "about "}${q.tokens.toLocaleString()}`}</td><td className="pr-4">{q.tps ?? "–"}</td><td className="pr-4">{q.ttft == null ? "–" : `${q.ttft}s`}</td><td className="pr-4">{duration(q.seconds)}</td><td>{{ done: "Finished", stopped: "Stopped early", failed: "Failed" }[q.status]}</td></tr>)}</tbody></table></div></Card>}
        {off.length > 0 && <p className="text-sm text-soft">Installed but not running: {off.map((r) => r.name).join(", ")}</p>}
      </div>
    </>);
}

const Use = ({ label, text, value, max }: { label: string; text: string; value: number; max: number }) => <div><p className="mb-2 flex justify-between gap-3 text-sm"><span>{label}</span><span className="tabular-nums text-soft">{text}</span></p><Meter label={label} value={value} max={max} tone={value / max > 0.92 ? "warn" : "accent"} /></div>;
