import { Activity, Bell, Boxes, LayoutDashboard, Settings as Cog } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Button, cx, Notice } from "./components/ui";
import { useGet } from "./lib/hooks";
import type { Settings, Updates } from "./lib/types";
import { Dashboard } from "./pages/Dashboard";
import { ModelsPage } from "./pages/ModelsPage";
import { MonitorPage } from "./pages/MonitorPage";
import { SettingsPage } from "./pages/SettingsPage";
import { UpdatesPage } from "./pages/UpdatesPage";

const NAV = [{ id: "dashboard", label: "Dashboard", icon: LayoutDashboard }, { id: "models", label: "Models", icon: Boxes }, { id: "monitor", label: "Activity", icon: Activity }, { id: "updates", label: "Updates", icon: Bell }, { id: "settings", label: "Settings", icon: Cog }] as const;
type Page = (typeof NAV)[number]["id"];
const fromHash = (): Page => NAV.find((n) => `#${n.id}` === location.hash)?.id ?? "dashboard";

export default function App() {
  const [page, setPage] = useState<Page>(fromHash);
  const { data, error, reload, setData } = useGet<{ settings: Settings; warning: string | null }>("/api/settings");
  const updates = useGet<Updates>(data ? "/api/updates" : null);
  const { reload: recheck } = updates;
  const feedUrl = data?.settings.feed_url;
  useEffect(() => { recheck(); const t = setInterval(recheck, 3_600_000); return () => clearInterval(t); }, [feedUrl, recheck]);
  const news = updates.data ? [...updates.data.runtimes, ...updates.data.models].filter((x) => x.state === "available").length : 0;
  useEffect(() => { const f = () => setPage(fromHash()); addEventListener("hashchange", f); return () => removeEventListener("hashchange", f); }, []);
  const theme = data?.settings.theme ?? "system";
  useEffect(() => {
    const q = matchMedia("(prefers-color-scheme: dark)");
    const apply = () => { document.documentElement.dataset.theme = theme === "system" ? (q.matches ? "dark" : "light") : theme; };
    apply(); q.addEventListener("change", apply); return () => q.removeEventListener("change", apply);
  }, [theme]);
  const saved = useCallback((s: Settings) => setData({ settings: s, warning: null }), [setData]);
  return (
    <div className="min-h-screen md:grid md:grid-cols-[13.5rem_minmax(0,1fr)]">
      <a href="#main" onClick={(e) => { e.preventDefault(); document.getElementById("main")?.focus(); }} className="sr-only focus:not-sr-only focus:absolute focus:z-10 focus:bg-card focus:p-3">Skip to content</a>
      <aside className="border-b border-line bg-card md:sticky md:top-0 md:h-screen md:border-r md:border-b-0">
        <p className="px-5 pt-5 pb-3 font-semibold tracking-tight">LocalLLM Companion</p>
        <nav aria-label="Main" className="relative flex flex-wrap gap-1 px-3 pb-3 md:flex-col">{NAV.map((n) => (
          <a key={n.id} href={`#${n.id}`} aria-current={page === n.id ? "page" : undefined} className={cx("flex shrink-0 items-center gap-2.5 rounded-lg px-3 py-2 text-sm font-medium", page === n.id ? "bg-accent-wash text-accent" : "text-soft hover:bg-sunk hover:text-ink")}><n.icon size={17} aria-hidden />{n.label}{n.id === "updates" && news > 0 && <span className="ml-auto rounded-full bg-warn-wash px-2 text-[13px] text-warn tabular-nums"><span aria-hidden>{news}</span><span className="sr-only">{news} available</span></span>}</a>))}</nav>
      </aside>
      <main id="main" tabIndex={-1} className="mx-auto w-full max-w-6xl p-4 outline-none sm:p-8">
        {error && <div className="mb-5"><Notice tone="bad" action={<Button onClick={reload}>Reconnect</Button>}>{error}</Notice></div>}
        {data?.warning && <div className="mb-5"><Notice>{data.warning}</Notice></div>}
        {!error && page === "dashboard" && <Dashboard />}
        {!error && page === "models" && <ModelsPage settings={data?.settings ?? null} onSaved={saved} updates={updates.data} />}
        {!error && page === "monitor" && <MonitorPage settings={data?.settings ?? null} />}
        {!error && page === "updates" && <UpdatesPage data={updates.data} error={updates.error} setData={updates.setData} />}
        {page === "settings" && <SettingsPage settings={data?.settings ?? null} onSaved={saved} />}
      </main>
    </div>
  );
}
