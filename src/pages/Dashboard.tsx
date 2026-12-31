import { RefreshCw } from "lucide-react";
import { useState } from "react";
import { InstallDialog } from "../components/InstallDialog";
import { Badge, Button, Card, cx, FIT_TONE, LinkButton, Loading, Meter, Notice, PageHead, RATING_TONE } from "../components/ui";
import { BACKENDS, gb, tokens } from "../lib/format";
import { useGet } from "../lib/hooks";
import type { Analysis, Machine, Recommendation } from "../lib/types";

export function Dashboard() {
  const [profile, setProfile] = useState("this-machine");
  const [rescan, setRescan] = useState(0);
  const profiles = useGet<{ id: string; label: string }[]>("/api/profiles");
  const { data, error, loading, reload } = useGet<Analysis>(`/api/analysis?profile=${profile}${rescan ? `&refresh=true&n=${rescan}` : ""}`);
  const [install, setInstall] = useState<{ id: string; name: string } | null>(null);
  return (
    <>
      <PageHead title="What this machine can run" action={
        <div className="flex flex-wrap items-center gap-2">
          <label className="text-sm text-soft" htmlFor="profile">Show results for</label>
          <select id="profile" className="field !w-auto" value={profile} onChange={(e) => setProfile(e.target.value)}>{(profiles.data ?? [{ id: "this-machine", label: "This machine" }]).map((p) => <option key={p.id} value={p.id}>{p.id === "this-machine" ? p.label : `Example: ${p.label}`}</option>)}</select>
          <Button onClick={() => setRescan((n) => n + 1)} busy={loading && !!data}>{!loading && <RefreshCw size={15} aria-hidden />}Scan again</Button>
        </div>}>Models, runtimes and tasks matched to your hardware. Speeds are estimates.</PageHead>
      {error && <Notice tone="bad" action={<Button onClick={reload}>Try again</Button>}>{error}</Notice>}
      {!data ? !error && <Loading label="Checking your hardware" /> : (
        <div className={cx("space-y-5 transition-opacity", loading && "opacity-60")}>
          {data.hardware.is_mock && <Notice>You are looking at an example machine, not this computer.</Notice>}
          <HardwareCard m={data.hardware} usable={data.scoring_hardware} />
          <Card title="What it handles">
            <ul className="grid gap-x-8 sm:grid-cols-2">{data.capabilities.map((c) => <li key={c.key} className="flex items-start justify-between gap-4 border-b border-line py-3"><div className="min-w-0"><h3 className="text-[15px]">{c.label}</h3><p className="text-sm text-soft">{c.reason}</p></div><Badge tone={RATING_TONE[c.rating]}>{c.rating}</Badge></li>)}</ul>
          </Card>
          <Card title="Best model for each purpose"><ul className="divide-y divide-line">{data.recommendations.map((r) => <Pick key={r.purpose} r={r} />)}</ul></Card>
          <Card title="Runtimes, best match first">
            <ol className="divide-y divide-line">{data.runtimes.map((r) => (
              <li key={r.id} className="flex flex-wrap items-center justify-between gap-3 py-4 first:pt-0 last:pb-0">
                <div className="min-w-0 flex-1 basis-72"><div className="flex flex-wrap items-center gap-2"><h3 className="text-base">{r.name}</h3><Badge tone={r.badge === "Great match" ? "good" : r.badge === "Compatible" ? "accent" : "bad"}>{r.badge}</Badge></div>
                  <p className="text-sm">{r.summary}</p><p className="text-sm text-soft">{r.reasons.join(" ")}</p>
                  <p className="mt-1 text-[13px] text-soft">Handles {Object.entries(r.features).filter(([, v]) => v).map(([k]) => ({ tools: "tool calling", image: "image generation", video: "video generation", vision: "image input" })[k] ?? k).join(", ")}. Port {r.default_port}.</p></div>
                {r.badge === "Not supported" ? <LinkButton url={r.homepage}>Website</LinkButton> : <Button kind={r === data.runtimes[0] ? "primary" : "secondary"} onClick={() => setInstall(r)}>Install options</Button>}
              </li>))}</ol>
          </Card>
          <Performance rows={data.performance} />
          <p className="text-sm text-soft">Model catalog {data.catalog.version}, {data.catalog.models} models, {data.catalog.source}.</p>
        </div>)}
      {install && <InstallDialog runtimeId={install.id} name={install.name} onClose={() => setInstall(null)} />}
    </>
  );
}

function HardwareCard({ m, usable }: { m: Machine; usable: Analysis["scoring_hardware"] }) {
  const g = m.gpus[0];
  const facts: [string, string, string][] = [
    ["System", m.os.version, m.os.arch],
    ["Processor", m.cpu.name, `${m.cpu.physical_cores ?? "?"} cores, ${m.cpu.logical_cores ?? "?"} threads`],
    ["Graphics", g?.name ?? "No supported GPU found", g ? `${g.unified ? "Shares system memory" : g.vram_gb ? `${gb(g.vram_gb)} video memory` : "Video memory unknown"}${g.driver && !m.is_mock ? `, driver ${g.driver}` : ""}` : "Models run on the CPU"],
    ["Acceleration", BACKENDS[m.backend] ?? m.backend, usable.usable_vram_gb ? `${gb(usable.usable_vram_gb)} usable by models` : `${gb(usable.usable_ram_gb)} of RAM usable by models`],
  ];
  return (
    <Card title={m.is_mock ? m.label : "Your hardware"}>
      <dl className="grid gap-x-8 gap-y-5 sm:grid-cols-2 xl:grid-cols-4">{facts.map(([k, v, s]) => <div key={k} className="min-w-0"><dt className="text-sm text-soft">{k}</dt><dd className="break-words font-medium">{v}</dd><dd className="text-sm text-soft">{s}</dd></div>)}</dl>
      <div className="mt-5 grid gap-6 sm:grid-cols-2">
        <Usage label="Memory" total={m.ram.total_gb} free={m.ram.free_gb} />
        {m.disk.total_gb != null && <Usage label="Disk" total={m.disk.total_gb} free={m.disk.free_gb!} />}
      </div>
      {m.gpus.length > 1 && <p className="mt-4 text-sm text-soft">Also found: {m.gpus.slice(1).map((x) => x.name).join(", ")}. Estimates use one GPU.</p>}
      {m.warnings.length > 0 && <div className="mt-5 space-y-2">{m.warnings.map((w) => <Notice key={w}>{w}</Notice>)}</div>}
    </Card>
  );
}
const Usage = ({ label, total, free }: { label: string; total: number; free: number }) => <div><div className="mb-1.5 flex justify-between text-sm"><span>{label}</span><span className="tabular-nums text-soft">{gb(free)} free of {gb(total)}</span></div><Meter label={`${label} used`} value={total - free} max={total} /></div>;

function Pick({ r }: { r: Recommendation }) {
  const b = r.best;
  return (
    <li className="py-4 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-1">
        <div className="min-w-0 flex-1 basis-64"><p className="text-sm text-soft">{r.label}</p><h3 className="text-base">{b ? b.name : "Nothing suitable"}</h3><p className="text-sm">{r.reason}</p></div>
        <div className="flex flex-wrap gap-2">{b && <Badge tone={FIT_TONE[b.fit]}>{b.fit_label}</Badge>}<Badge tone={RATING_TONE[r.rating]}>{r.rating}</Badge></div>
      </div>
      {b && <details className="mt-2 text-sm"><summary className="text-accent">Why this one</summary>
        <div className="mt-2 max-w-3xl space-y-2"><ul className="list-disc space-y-1 pl-5">{r.why?.map((w) => <li key={w}>{w}</li>)}</ul>
          <p className="text-soft">{b.quantization}, {gb(b.file_size_gb)} download, {b.license} license. Runs with {b.runtimes.join(", ")}.</p>
          {r.alternatives.length > 0 && <p className="text-soft">Next choices: {r.alternatives.map((a) => a.name).join(", ")}.</p>}
          <LinkButton url={b.source_url}>Model page</LinkButton></div></details>}
    </li>
  );
}

function Performance({ rows }: { rows: Analysis["performance"] }) {
  const [all, setAll] = useState(false);
  if (!rows.length) return <Card title="Estimated speed"><p className="text-soft">No text model in the catalog fits this machine.</p></Card>;
  const max = rows[0].estimated_tps!;
  const shown = all ? rows : rows.slice(0, 10);
  return (
    <Card title="Estimated speed" action={rows.length > 10 && <Button kind="ghost" onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${rows.length}`}</Button>}>
      <p className="mb-4 max-w-2xl text-sm text-soft">Tokens per second with a {tokens(8192)} context, worked out from memory bandwidth and model size. Not measured. Reading speed is roughly 5 to 10.</p>
      <ul className="space-y-2.5">{shown.map((e) => (
        <li key={e.model_id} className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1 sm:grid-cols-[13rem_minmax(0,1fr)_9rem]">
          <span className="truncate text-sm" title={e.name}>{e.name}</span>
          <div className="order-last col-span-2 sm:order-none sm:col-span-1"><Meter label={`${e.name}, estimated ${e.estimated_tps} tokens per second`} value={e.estimated_tps!} max={max} tone={e.fit === "gpu" ? "accent" : "warn"} /></div>
          <span className="text-right text-sm tabular-nums">~{Math.round(e.estimated_tps!)} t/s <span className="text-soft">{{ gpu: "GPU", partial: "GPU+RAM", cpu: "CPU", none: "" }[e.fit]}</span></span>
        </li>))}</ul>
    </Card>
  );
}
