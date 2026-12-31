import { useState } from "react";
import { bytes, gb, tokens, when } from "../lib/format";
import { useGet } from "../lib/hooks";
import type { ModelDetail } from "../lib/types";
import { Badge, Code, CopyButton, Dialog, FIT_TONE, Loading, Notice } from "./ui";

export function TokenLimits({ m }: { m: ModelDetail }) {
  const t = m.context_table;
  const start = t.findIndex((r) => r.context >= (m.limits.configured_context ?? 8192));
  const [i, setI] = useState(start < 0 ? Math.max(0, t.length - 1) : start);
  const row = t[i];
  return (
    <section aria-labelledby="limits"><h3 id="limits" className="mb-3">Token limits</h3>
      <dl className="grid gap-4 sm:grid-cols-3">
        <div><dt className="text-sm text-soft">Maximum context</dt><dd className="font-medium">{tokens(m.context_length)}</dd></div>
        <div><dt className="text-sm text-soft">Configured context</dt><dd className="font-medium">{m.limits.configured_context ? tokens(m.limits.configured_context) : "Not known yet"}</dd><dd className="text-sm text-soft">{m.limits.configured_source}</dd></div>
        <div><dt className="text-sm text-soft">Maximum output</dt><dd className="font-medium">{m.limits.max_output ? tokens(m.limits.max_output) : "No fixed limit"}</dd><dd className="text-sm text-soft">{m.limits.max_output_note}</dd></div>
      </dl>
      {row ? (
        <div className="mt-4 rounded-xl bg-sunk p-4">
          <label htmlFor="ctx" className="flex flex-wrap items-center justify-between gap-2 font-medium"><span>Try a context of {tokens(row.context)}</span><Badge tone={FIT_TONE[row.fit]}>{row.fit_label}</Badge></label>
          <input id="ctx" type="range" className="my-3 w-full accent-[var(--accent)]" min={0} max={t.length - 1} value={i} onChange={(e) => setI(+e.target.value)} aria-valuetext={`${tokens(row.context)} tokens, about ${gb(row.total_gb)}`} />
          <p className="text-sm" aria-live="polite">About {gb(row.total_gb)} in total, of which {gb(row.kv_gb)} holds the conversation. Estimate for one conversation at a time.</p>
        </div>
      ) : <p className="mt-4 text-sm text-soft">The runtime does not report this model's layer sizes, so the memory effect of a longer context cannot be calculated.</p>}
      {m.limits.how_to_change.length > 0 && <details className="mt-4"><summary className="font-medium">How to change the context</summary><ul className="mt-3 space-y-3">{m.limits.how_to_change.map((h) => <li key={h.label}><div className="mb-1 flex items-center justify-between gap-3 text-sm"><span>{h.label}</span>{/[={/-]/.test(h.text) && <CopyButton text={h.text} />}</div><Code>{h.text}</Code></li>)}</ul></details>}
    </section>);
}

export function ModelDetailDialog({ runtimeKey, id, name, local, onClose }: { runtimeKey: string; id: string; name: string; local?: ModelDetail; onClose: () => void }) {
  const { data, error } = useGet<ModelDetail>(local ? null : `/api/models/detail?key=${encodeURIComponent(runtimeKey)}&model=${encodeURIComponent(id)}`);
  const m = local ?? data;
  const facts: [string, string | null | undefined][] = m ? [["Size", bytes(m.size_bytes)], ["Parameters", m.parameters], ["Quantization", m.quantization], ["Format", m.format?.toUpperCase()], ["Family", m.family], ["Last modified", when(m.modified_at)], ["License", m.license_id], ["Can do", m.capabilities.join(", ")], ...(m.path ? [["File", m.path] as [string, string]] : [])] : [];
  return (
    <Dialog title={name} onClose={onClose} wide>
      {error && <Notice tone="bad">{error}</Notice>}
      {!m && !error && <Loading label="Reading model details" />}
      {m && <div className="space-y-6">
        {m.problem && <Notice>{m.problem}</Notice>}
        <dl className="grid grid-cols-2 gap-4 sm:grid-cols-3">{facts.map(([k, v]) => <div key={k} className={k === "File" ? "col-span-full" : ""}><dt className="text-sm text-soft">{k}</dt><dd className="break-words font-medium">{v || "Not reported"}</dd></div>)}
          <div className="col-span-full"><dt className="text-sm text-soft">Digest</dt><dd className="font-mono text-[13px] break-all">{m.digest ?? "Not reported by this runtime"}</dd></div></dl>
        {m.fit && <section aria-labelledby="fit"><h3 id="fit" className="mb-2 flex flex-wrap items-center gap-2">On this machine<Badge tone={FIT_TONE[m.fit.fit]}>{m.fit.fit_label}</Badge></h3>
          <p>Needs about {gb(m.fit.memory.total_gb)} with a {tokens(m.fit.context)} context: {gb(m.fit.memory.weights_gb)} for the model, {m.fit.kv_known ? `${gb(m.fit.memory.kv_gb)} for the conversation` : "an unknown amount for the conversation"} and {gb(m.fit.memory.overhead_gb)} overhead.{m.fit.estimated_tps ? ` Estimated speed: ${Math.round(m.fit.estimated_tps)} tokens/s.` : ""}</p></section>}
        <TokenLimits m={m} />
        {m.parameters_text && <details><summary className="font-medium">Default parameters</summary><div className="mt-3"><Code>{m.parameters_text}</Code></div></details>}
        {m.template && <details><summary className="font-medium">Prompt template</summary><div className="mt-3 max-h-72 overflow-auto"><Code>{m.template}</Code></div></details>}
        {m.license && <details><summary className="font-medium">License text</summary><div className="mt-3 max-h-72 overflow-auto"><Code>{m.license}</Code></div></details>}
      </div>}
    </Dialog>);
}
