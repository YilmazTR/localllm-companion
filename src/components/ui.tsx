import { AlertTriangle, Check, Copy, ExternalLink, LoaderCircle, X } from "lucide-react";
import { type ButtonHTMLAttributes, type ReactNode, useEffect, useId, useRef, useState } from "react";
import { openUrl } from "../lib/api";
import type { Fit, Rating } from "../lib/types";

export const cx = (...a: (string | false | null | undefined)[]) => a.filter(Boolean).join(" ");

export function Card({ title, action, children, className }: { title?: ReactNode; action?: ReactNode; children: ReactNode; className?: string }) {
  const id = useId();
  return (
    <section aria-labelledby={title ? id : undefined} className={cx("min-w-0 rounded-2xl border border-line bg-card p-5", className)}>
      {title && <div className="mb-4 flex flex-wrap items-center justify-between gap-3"><h2 id={id} className="text-lg">{title}</h2>{action}</div>}
      {children}
    </section>
  );
}

type Tone = "good" | "warn" | "bad" | "accent" | "plain";
const TONES: Record<Tone, string> = { good: "bg-good-wash text-good", warn: "bg-warn-wash text-warn", bad: "bg-bad-wash text-bad", accent: "bg-accent-wash text-accent", plain: "bg-sunk text-soft" };
export const Badge = ({ tone = "plain", children }: { tone?: Tone; children: ReactNode }) => <span className={cx("inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-0.5 text-[13px] font-medium", TONES[tone])}>{children}</span>;
export const RATING_TONE: Record<Rating, Tone> = { Smooth: "good", Slow: "warn", Unsupported: "bad" };
export const FIT_TONE: Record<Fit, Tone> = { gpu: "good", partial: "warn", cpu: "warn", none: "bad" };

export function Button({ kind = "secondary", busy, children, className, ...p }: ButtonHTMLAttributes<HTMLButtonElement> & { kind?: "primary" | "secondary" | "danger" | "ghost"; busy?: boolean }) {
  const k = {
    primary: "bg-accent text-accent-ink hover:opacity-90", secondary: "border border-line bg-card hover:bg-sunk",
    danger: "border border-line bg-card text-bad hover:bg-bad-wash", ghost: "text-accent hover:bg-accent-wash",
  }[kind];
  return <button type="button" {...p} disabled={p.disabled || busy} className={cx("inline-flex min-h-9 items-center justify-center gap-2 rounded-lg px-3 py-1.5 text-sm font-medium transition-colors disabled:opacity-50", k, className)}>{busy && <LoaderCircle size={16} className="animate-spin" aria-hidden />}{children}</button>;
}

export const LinkButton = ({ url, children }: { url: string; children: ReactNode }) => <Button onClick={() => openUrl(url)}>{children}<ExternalLink size={15} aria-hidden /></Button>;

export function Notice({ tone = "warn", children, action }: { tone?: "warn" | "bad" | "good"; children: ReactNode; action?: ReactNode }) {
  return (
    <div role={tone === "bad" ? "alert" : "status"} className={cx("flex flex-wrap items-start gap-3 rounded-xl px-4 py-3 text-sm", TONES[tone])}>
      {tone === "good" ? <Check size={18} className="mt-0.5 shrink-0" aria-hidden /> : <AlertTriangle size={18} className="mt-0.5 shrink-0" aria-hidden />}
      <div className="min-w-0 flex-1 break-words">{children}</div>{action}
    </div>
  );
}

export const Loading = ({ label = "Loading" }: { label?: string }) => <p role="status" className="flex items-center gap-2 py-8 text-soft"><LoaderCircle size={18} className="animate-spin" aria-hidden />{label}</p>;

export function CopyButton({ text, label = "Copy" }: { text: string; label?: string }) {
  const [state, set] = useState<"" | "Copied" | "Copy failed">("");
  return <Button onClick={() => navigator.clipboard.writeText(text).then(() => set("Copied"), () => set("Copy failed")).finally(() => setTimeout(() => set(""), 2000))}>{state === "Copied" ? <Check size={15} aria-hidden /> : <Copy size={15} aria-hidden />}<span aria-live="polite">{state || label}</span></Button>;
}

export const Code = ({ children }: { children: ReactNode }) => <pre tabIndex={0} className="overflow-x-auto rounded-lg bg-sunk p-3 font-mono text-[13px] leading-relaxed">{children}</pre>;

export function Dialog({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => { const d = ref.current; if (d && !d.open) d.showModal?.(); }, []);
  return (
    <dialog ref={ref} aria-labelledby={id} onCancel={(e) => { e.preventDefault(); onClose(); }} className={cx("m-auto max-h-[88vh] w-[calc(100%-2rem)] overflow-y-auto rounded-2xl border border-line bg-card p-6 text-ink backdrop:bg-black/50", wide ? "max-w-3xl" : "max-w-xl")}>
      <div className="mb-4 flex items-start justify-between gap-4"><h2 id={id} className="min-w-0 break-words text-xl">{title}</h2><Button kind="ghost" aria-label="Close" onClick={onClose}><X size={18} aria-hidden /></Button></div>
      {children}
    </dialog>
  );
}

export function Meter({ value, max, label, tone = "accent" }: { value: number; max: number; label: string; tone?: "accent" | "warn" | "good" | "bad" }) {
  const pct = max > 0 ? Math.min(100, (value / max) * 100) : 0;
  const c = { accent: "bg-accent", warn: "bg-warn", good: "bg-good", bad: "bg-bad" }[tone];
  return <div role="meter" aria-label={label} aria-valuenow={Math.round(pct)} aria-valuemin={0} aria-valuemax={100} className="h-2 overflow-hidden rounded-full bg-sunk"><div className={cx("h-full rounded-full transition-[width]", c)} style={{ width: `${pct}%` }} /></div>;
}

export const PageHead = ({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) => (
  <header className="mb-6 flex flex-wrap items-end justify-between gap-4"><div className="min-w-0"><h1 className="text-2xl">{title}</h1>{children && <p className="mt-1 max-w-2xl text-soft">{children}</p>}</div>{action}</header>
);
