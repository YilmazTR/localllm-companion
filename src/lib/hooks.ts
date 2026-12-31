import { useCallback, useEffect, useRef, useState } from "react";
import { get } from "./api";

export function useGet<T>(path: string | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [n, setN] = useState(0);
  useEffect(() => {
    if (!path) return;
    const ac = new AbortController();
    setLoading(true);
    get<T>(path, ac.signal).then((d) => { setData(d); setError(null); }, (e) => { if (!ac.signal.aborted) setError(e.message); })
      .finally(() => { if (!ac.signal.aborted) setLoading(false); });
    return () => ac.abort();
  }, [path, n]);
  return { data, error, loading, reload: useCallback(() => setN((x) => x + 1), []), setData };
}

/** Polls without overlapping requests and pauses while the window is hidden. */
export function usePoll<T>(path: string, seconds: number) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    const ac = new AbortController();
    let t: ReturnType<typeof setTimeout>;
    const tick = async () => {
      if (!document.hidden) {
        try { const d = await get<T>(path, ac.signal); if (alive.current) { setData(d); setError(null); } }
        catch (e) { if (alive.current && !ac.signal.aborted) setError((e as Error).message); }
      }
      if (alive.current && !ac.signal.aborted) t = setTimeout(tick, seconds * 1000);
    };
    tick();
    return () => { alive.current = false; ac.abort(); clearTimeout(t); };
  }, [path, seconds]);
  return { data, error };
}
