export class ApiError extends Error {
  constructor(message: string, public status: number) { super(message); }
}
type Conn = { url: string; token: string };
let conn: Promise<Conn> | null = null;

const inTauri = () => "__TAURI_INTERNALS__" in window;

async function connect(): Promise<Conn> {
  if (inTauri()) {
    const { invoke } = await import("@tauri-apps/api/core");
    return invoke<Conn>("connection");
  }
  // Browser development: `make dev-web` supplies these.
  return { url: import.meta.env.VITE_SIDECAR_URL ?? "http://127.0.0.1:8765", token: import.meta.env.VITE_SIDECAR_TOKEN ?? "dev-token" };
}

async function request(path: string, init: RequestInit = {}): Promise<Response> {
  for (let attempt = 0; ; attempt++) {
    conn ??= connect();
    let c: Conn;
    try { c = await conn; } catch (e) { conn = null; throw new ApiError(String(e), 0); }
    let r: Response;
    try {
      r = await fetch(c.url + path, { ...init, headers: { Authorization: `Bearer ${c.token}`, ...(init.body ? { "Content-Type": "application/json" } : {}) } });
    } catch (e) {
      if (init.signal?.aborted) throw e;
      conn = null; // asking again restarts a crashed sidecar
      if (attempt === 0 && (init.method ?? "GET") === "GET") continue;
      throw new ApiError("The background service is not responding.", 0);
    }
    if (!r.ok) {
      const d = await r.json().then((x) => x.detail).catch(() => null);
      const msg = Array.isArray(d) ? d.map((x) => String(x.msg).replace(/^Value error, /, "")).join(". ") : d;
      throw new ApiError(msg || `Request failed (${r.status})`, r.status);
    }
    return r;
  }
}

export const get = <T,>(path: string, signal?: AbortSignal): Promise<T> => request(path, { signal }).then((r) => r.json());
export const post = <T,>(path: string, body: unknown = {}): Promise<T> => request(path, { method: "POST", body: JSON.stringify(body) }).then((r) => r.json());
export const put = <T,>(path: string, body: unknown): Promise<T> => request(path, { method: "PUT", body: JSON.stringify(body) }).then((r) => r.json());

export async function* stream<T>(path: string, signal?: AbortSignal): AsyncGenerator<T> {
  const r = await request(path, { signal });
  const reader = r.body!.pipeThrough(new TextDecoderStream() as unknown as ReadableWritablePair<string, Uint8Array>).getReader();
  let buf = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    buf += value;
    const lines = buf.split("\n");
    buf = lines.pop()!;
    for (const l of lines) if (l) yield JSON.parse(l) as T;
  }
}

export async function openUrl(url: string) {
  if (!url.startsWith("https://")) return;
  if (inTauri()) return (await import("@tauri-apps/plugin-opener")).openUrl(url);
  window.open(url, "_blank", "noopener");
}
