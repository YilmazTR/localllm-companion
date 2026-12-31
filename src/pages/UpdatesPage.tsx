import { RefreshCw } from "lucide-react";
import { useState } from "react";
import { Badge, Button, Card, LinkButton, Loading, Notice, PageHead } from "../components/ui";
import { post } from "../lib/api";
import { when } from "../lib/format";
import type { UpdateCheck, Updates } from "../lib/types";

const State = ({ s }: { s: UpdateCheck["state"] }) => <Badge tone={s === "available" ? "warn" : s === "current" ? "good" : "plain"}>{s === "available" ? "Update available" : s === "current" ? "Up to date" : "Can't compare"}</Badge>;

export function UpdatesPage({ data, error, setData }: { data: Updates | null; error: string | null; setData: (u: Updates) => void }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const refresh = async () => { setBusy(true); setErr(null); try { setData(await post<Updates>("/api/updates/refresh")); } catch (e) { setErr((e as Error).message); } setBusy(false); };
  return (
    <>
      <PageHead title="Updates" action={<Button busy={busy} onClick={refresh}>{!busy && <RefreshCw size={15} aria-hidden />}Check now</Button>}>{data ? `Compared on this computer with the feed from ${when(data.generated_at)}.` : undefined}</PageHead>
      <div className="space-y-5">
        {(err ?? error) && <Notice tone="bad">{err ?? error}</Notice>}
        {data?.warning && <Notice>{data.warning}</Notice>}
        {data && !data.configured && <Notice>This is the feed that came with the app, so it will not learn about newer releases. Add a feed address in <a className="font-medium underline" href="#settings">Settings</a> to keep it current.</Notice>}
        {!data && !error && <Loading label="Comparing versions" />}
        {data && <>
          <Card title="Your runtimes">{data.runtimes.length ? <ul>{data.runtimes.map((r) => (
            <li key={r.key} className="flex flex-wrap items-center justify-between gap-3 border-t border-line py-3 first:border-0 first:pt-0 last:pb-0"><div className="min-w-0 flex-1 basis-60"><p className="font-medium">{r.name}</p><p className="text-sm text-soft">{r.reason}{r.state === "unknown" && ` Latest: ${r.latest}.`}</p></div><State s={r.state} /><LinkButton url={r.url}>{r.name} releases</LinkButton></li>))}</ul> : <p className="text-soft">No runtime was found on this computer.</p>}</Card>
          <Card title="Your models">{data.models.length ? <ul>{data.models.map((m) => (
            <li key={m.key + m.model} className="flex flex-wrap items-center justify-between gap-3 border-t border-line py-3 first:border-0 first:pt-0 last:pb-0"><div className="min-w-0 flex-1 basis-60"><p className="font-medium break-all">{m.model}</p><p className="text-sm text-soft">{m.runtime}. {m.reason}</p></div><State s={m.state} />{m.state === "available" && <a className="text-sm font-medium text-accent underline" href="#models">Update in Models</a>}</li>))}</ul> : <p className="text-soft">None of your installed models are in the feed. Use Check for updates in <a className="font-medium text-accent underline" href="#models">Models</a> to ask the registry directly.</p>}</Card>
          <Card title="What's new">{data.news.length ? <ul>{data.news.map((n) => (
            <li key={n.id} className="flex flex-wrap items-start justify-between gap-3 border-t border-line py-4 first:border-0 first:pt-0 last:pb-0"><div className="min-w-0 flex-1 basis-72"><h3>{n.title}</h3><p className="text-sm text-soft">{when(n.date)}</p>{n.summary && <p className="mt-1 max-w-3xl text-sm break-words">{n.summary}</p>}</div><LinkButton url={n.url}>Read<span className="sr-only"> about {n.title}</span></LinkButton></li>))}</ul> : <p className="text-soft">Nothing new.</p>}</Card>
        </>}
      </div>
    </>);
}
