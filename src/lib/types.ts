export type Fit = "gpu" | "partial" | "cpu" | "none";
export type Rating = "Smooth" | "Slow" | "Unsupported";
export interface Gpu { vendor: string; name: string; vram_gb: number | null; vram_free_gb: number | null; driver: string | null; unified?: boolean }
export interface Machine {
  id: string; label: string; is_mock: boolean; os: { key: string; version: string; arch: string };
  cpu: { name: string; physical_cores: number | null; logical_cores: number | null };
  ram: { total_gb: number; free_gb: number }; disk: { total_gb: number | null; free_gb: number | null };
  gpus: Gpu[]; backend: string; warnings: string[]; bandwidth: { gpu_gbps: number; gpu_known: boolean; ram_gbps: number };
}
export interface Evaluation {
  model_id: string; name: string; quantization: string; tag: string; file_size_gb: number; context: number | null;
  memory: { weights_gb: number; kv_gb: number; overhead_gb: number; total_gb: number }; fit: Fit; fit_label: string; gpu_share: number; estimated_tps: number | null;
}
export interface Ranked extends Evaluation { license: string; parameters_b: number | null; source_url: string; runtimes: string[] }
export interface Recommendation { purpose: string; label: string; rating: Rating; reason: string; best: Ranked | null; why?: string[]; alternatives: Ranked[] }
export interface RuntimeRank {
  id: string; name: string; summary: string; score: number; badge: string; accelerated: boolean; reasons: string[]; homepage: string; download_url: string; default_port: number;
  features: Record<"chat" | "tools" | "vision" | "embeddings" | "image" | "video" | "voice", boolean>;
}
export interface Analysis {
  hardware: Machine; scoring_hardware: { usable_vram_gb: number; usable_ram_gb: number }; runtimes: RuntimeRank[]; recommendations: Recommendation[];
  capabilities: { key: string; label: string; rating: Rating; reason: string }[]; performance: Evaluation[]; catalog: { version: string; source: string; models: number };
}
export interface InstallPlan {
  runtime_id: string; name: string; download_url: string; cli: string[]; uninstall: string[]; direct_unavailable: string | null;
  direct: { plan_id: string; steps: { display: string; note: string | null }[]; verify: string; notes: string[] } | null;
}
export interface Endpoint { runtime_id: string; host: string; port: number; model_dir: string | null; api_key: string | null }
export interface Settings {
  mode: "automatic" | "manual"; theme: "system" | "light" | "dark"; refresh_seconds: number; stall_seconds: number; prompt_stall_multiplier: number; idle_seconds: number;
  catalog_url: string; feed_url: string; endpoints: Endpoint[];
}
export interface Health { ok: boolean; kind: string; message: string; version: string | null }
export interface FoundRuntime { key: string; runtime_id: string; name: string; host: string; port: number; status: "running" | "stopped"; health: Health; version: string | null; installed_path: string | null; source: "scan" | "manual" }
export interface RuntimeScan { mode: "automatic" | "manual"; runtimes: FoundRuntime[]; folders: { path: string; runtime: string }[] }
export interface ModelFit { fit: Fit; fit_label: string; context: number; memory: { weights_gb: number; kv_gb: number; overhead_gb: number; total_gb: number }; kv_known: boolean; estimated_tps: number | null }
export interface InstalledModel {
  id: string; name: string; size_bytes: number | null; parameters: string | null; quantization: string | null; format: string | null; family: string | null; context_length: number | null;
  capabilities: string[]; modified_at: string | number | null; digest: string | null; loaded: boolean; can_update: boolean; fit: ModelFit | null; problem?: string | null; remote?: boolean;
}
export interface ModelDetail extends InstalledModel {
  license: string | null; license_id?: string | null; template: string | null; parameters_text?: string | null; path?: string;
  limits: { configured_context: number | null; configured_source: string; max_output: number | null; max_output_note: string; how_to_change: { label: string; text: string }[] };
  context_table: { context: number; kv_gb: number; total_gb: number; fit: Fit; fit_label: string }[];
}
export interface UpdateCheck { state: "current" | "available" | "unknown"; reason: string }
export interface QueueJob { id: string; key: string; model: string; kind: string; status: "queued" | "running" | "done" | "failed" | "cancelled"; detail: string; completed: number; total: number; speed: number | null; error: string | null }
export type LiveState = "off" | "idle" | "loading" | "prompt" | "generating" | "stuck" | "error";
export interface LiveRequest { id: string; model: string; phase: string; tokens: number | null; prompt_tokens: number | null; prompt_done: number | null; max_tokens: number | null }
export interface LiveRuntime {
  key: string; runtime_id: string; name: string; address: string; state: LiveState; label: string; inferred: boolean; evidence: string[]; actions: ("wait" | "unload" | "restart")[];
  elapsed: number | null; tokens: number | null; tps: number | null; queued: number | null; slots_busy: number | null; slots_total: number | null; requests: LiveRequest[]; loaded: { id: string; name: string }[];
  cpu_pct: number | null; ram_gb: number | null; note: string | null; can_unload: boolean; restart_hint: string; proxy: { port: number } | null;
}
export interface LiveSnapshot {
  updated: number; problem?: string | null; runtimes: LiveRuntime[];
  machine: { cpu_pct: number; ram_used_gb: number; ram_total_gb: number; gpus: { name: string; util: number | null; vram_used_gb: number | null; vram_total_gb: number | null }[] } | null;
  recent: { id: string; model: string; tokens: number | null; exact: boolean; tps: number | null; ttft: number | null; seconds: number; status: "done" | "stopped" | "failed" }[];
}
export interface Updates {
  generated_at: string; source: "bundled" | "downloaded"; configured: boolean; warning: string | null; problems: string[];
  runtimes: { key: string; name: string; installed: string | null; latest: string; url: string; state: UpdateCheck["state"]; reason: string }[];
  models: { key: string; runtime: string; model: string; state: UpdateCheck["state"]; reason: string }[];
  news: { id: string; kind: string; title: string; url: string; summary: string; date: string }[];
}
