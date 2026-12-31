import { useEffect, useRef, useState } from "react";
import { get, post, stream } from "../lib/api";
import type { InstallPlan } from "../lib/types";
import { Button, Code, CopyButton, cx, Dialog, LinkButton, Loading, Notice } from "./ui";

type Line = { kind: "cmd" | "out" | "ok" | "error" | "end"; text: string };
const TABS = [["cli", "Copy commands"], ["download", "Download page"], ["direct", "Install for me"]] as const;

export function InstallDialog({ runtimeId, name, onClose, onInstalled }: { runtimeId: string; name: string; onClose: () => void; onInstalled?: () => void }) {
  const [plan, setPlan] = useState<InstallPlan | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<(typeof TABS)[number][0]>("cli");
  const [ok, setOk] = useState(false);
  const [job, setJob] = useState<string | null>(null);
  const [lines, setLines] = useState<Line[]>([]);
  const [status, setStatus] = useState<string | null>(null);
  const end = useRef<HTMLDivElement>(null);
  const load = () => get<InstallPlan>(`/api/install/${runtimeId}`).then((p) => { setPlan(p); setError(null); setOk(false); }, (e) => setError(e.message));
  useEffect(() => { load(); }, [runtimeId]);
  useEffect(() => { end.current?.scrollIntoView?.({ block: "nearest" }); }, [lines]);

  async function run() {
    if (!plan?.direct) return;
    setLines([]); setStatus("running"); setError(null);
    try {
      const { job_id } = await post<{ job_id: string }>("/api/install/run", { plan_id: plan.direct.plan_id, confirmed: true });
      setJob(job_id);
      for await (const l of stream<Line>(`/api/install/jobs/${job_id}/stream`)) {
        if (l.kind === "end") { setStatus(l.text); if (l.text === "succeeded") onInstalled?.(); } else setLines((x) => [...x.slice(-800), l]);
      }
    } catch (e) { setError((e as Error).message); setStatus("failed"); }
  }
  const running = status === "running";
  return (
    <Dialog title={`Install ${name}`} onClose={() => { if (!running) onClose(); }} wide>
      {error && <div className="mb-4"><Notice tone="bad">{error}</Notice></div>}
      {!plan ? !error && <Loading label="Preparing install options" /> : <>
        <div role="tablist" aria-label="Install options" className="mb-4 grid grid-cols-3 gap-1 rounded-xl bg-sunk p-1">
          {TABS.map(([k, l]) => <button key={k} role="tab" type="button" id={`tab-${k}`} aria-controls="install-panel" aria-selected={tab === k} disabled={running} onClick={() => setTab(k)} className={cx("rounded-lg px-2 py-2 text-sm font-medium", tab === k ? "bg-card shadow-sm" : "text-soft")}>{l}</button>)}
        </div>
        <div role="tabpanel" id="install-panel" aria-labelledby={`tab-${tab}`} className="space-y-4">
          {tab === "cli" && (plan.cli.length ? <><p>Run these in your terminal, one at a time.</p><Code>{plan.cli.join("\n")}</Code><CopyButton text={plan.cli.join("\n")} label="Copy commands" /></> : <p>There are no command-line steps for this system. Use the download page.</p>)}
          {tab === "download" && <><p>Opens the official page in your browser.</p><p className="break-all font-mono text-[13px] text-soft">{plan.download_url}</p><LinkButton url={plan.download_url}>Open download page</LinkButton></>}
          {tab === "direct" && (plan.direct ? <>
            {!status && <>
              <p>These steps will run on this computer, exactly as shown:</p>
              <ol className="space-y-2">{plan.direct.steps.map((s, i) => <li key={i}><Code>{s.display}</Code>{s.note && <p className="mt-1 text-sm text-soft">Safety check: {s.note}.</p>}</li>)}</ol>
              <p className="text-sm text-soft">Afterwards it checks the result with <code className="font-mono">{plan.direct.verify}</code>.</p>
              {plan.direct.notes.map((n) => <Notice key={n}>{n}</Notice>)}
              <label className="flex items-start gap-3"><input type="checkbox" checked={ok} onChange={(e) => setOk(e.target.checked)} className="mt-1 size-4 accent-[var(--accent)]" /><span>I have read these commands and want to run them.</span></label>
              <Button kind="primary" disabled={!ok} onClick={run}>Install {name}</Button>
            </>}
            {status && <>
              <div role="log" aria-label="Install output" tabIndex={0} className="h-64 overflow-auto rounded-lg bg-sunk p-3 font-mono text-[13px] leading-relaxed">
                {lines.map((l, i) => <div key={i} className={cx("whitespace-pre-wrap break-all", l.kind === "cmd" && "font-semibold", l.kind === "ok" && "text-good", l.kind === "error" && "text-bad")}>{l.kind === "cmd" ? "$ " : ""}{l.text}</div>)}<div ref={end} />
              </div>
              {running && <Button kind="danger" onClick={() => job && post(`/api/install/jobs/${job}/cancel`)}>Cancel installation</Button>}
              {status === "succeeded" && <Notice tone="good">{name} is installed and was verified.</Notice>}
              {(status === "failed" || status === "cancelled") && <Notice tone="bad" action={<Button onClick={() => { setStatus(null); load(); }}>Review and retry</Button>}>{status === "failed" ? "The installation did not finish. The last lines above explain why." : "Installation cancelled."}</Notice>}
            </>}
          </> : <Notice>{plan.direct_unavailable}</Notice>)}
        </div>
        {plan.uninstall.length > 0 && <details className="mt-5 border-t border-line pt-4"><summary className="font-medium">How to undo or uninstall</summary><div className="mt-3 space-y-3"><Code>{plan.uninstall.join("\n")}</Code><CopyButton text={plan.uninstall.join("\n")} /></div></details>}
      </>}
    </Dialog>
  );
}
