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
export interface Endpoint { runtime_id: string; host: string; port: number; model_dir: string | null }
export interface Settings {
  mode: "automatic" | "manual"; theme: "system" | "light" | "dark"; refresh_seconds: number; stall_seconds: number; prompt_stall_multiplier: number; idle_seconds: number;
  catalog_url: string; feed_url: string; endpoints: Endpoint[];
}
