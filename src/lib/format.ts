export const gb = (n: number | null | undefined) => (n == null ? "Unknown" : n >= 100 ? `${Math.round(n)} GB` : n < 1 ? `${Math.round(n * 1000)} MB` : `${n.toFixed(1)} GB`);
export const tokens = (n: number | null | undefined) => (n == null ? "Unknown" : n >= 1048576 && n % 1048576 === 0 ? `${n / 1048576}M` : n >= 1024 ? `${Math.round(n / 1024)}K` : String(n));
export const BACKENDS: Record<string, string> = { cuda: "CUDA", rocm: "ROCm", metal: "Metal", vulkan: "Vulkan", cpu: "CPU only" };
export const duration = (s: number | null | undefined) => (s == null ? "" : s < 60 ? `${Math.round(s)}s` : `${Math.floor(s / 60)}m ${Math.round(s % 60)}s`);
export const bytes = (n: number | null | undefined) => (n == null ? "Unknown" : gb(n / 1e9));
export const when = (v: string | number | null | undefined) => { if (v == null) return "Unknown"; const d = new Date(typeof v === "number" ? v * 1000 : v); return Number.isNaN(+d) ? "Unknown" : d.toLocaleDateString(undefined, { dateStyle: "medium" }); };
