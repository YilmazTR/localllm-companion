import asyncio
import json

import httpx
import pytest

from companion import usage
from companion.connectors.base import activity
from companion.monitor import Monitor
from companion.proxy import CountingProxy, ProxyError


class Chunks(httpx.AsyncByteStream):
    def __init__(self, parts, gate=None):
        self.parts, self.gate = parts, gate

    async def __aiter__(self):
        for i, p in enumerate(self.parts):
            if self.gate and i == len(self.parts) - 1:
                await self.gate.wait()
            yield p


def setup(parts, ctype, seen=None, gate=None, status=200):
    def h(r):
        if seen is not None:
            seen.append(r)
        return httpx.Response(status, headers={"content-type": ctype}, stream=Chunks(parts, gate))
    p = CountingProxy("http://127.0.0.1:1", 9, "Fake", httpx.MockTransport(h))
    return p, httpx.AsyncClient(transport=httpx.ASGITransport(app=p.app), base_url="http://127.0.0.1:9")


OLLAMA = [json.dumps({"response": x, "done": False}).encode() + b"\n" for x in "abc"] + [json.dumps({"response": "", "done": True, "eval_count": 5, "eval_duration": 5 * 10**8, "prompt_eval_count": 7}).encode() + b"\n"]


async def test_counts_ollama_stream_and_leaves_bytes_unchanged():
    whole = b"".join(OLLAMA)
    parts = [whole[i:i + 11] for i in range(0, len(whole), 11)]  # chunks that split lines
    seen = []
    p, c = setup(parts, "application/x-ndjson", seen)
    r = await c.post("/api/generate", json={"model": "m", "prompt": "secret words"}, headers={"origin": "http://evil.test", "accept-encoding": "gzip"})
    assert r.content == whole
    j = p.recent[0]
    assert (j["tokens"], j["exact"], j["tps"], j["prompt_tokens"], j["status"]) == (5, True, 10.0, 7, "done")
    assert "secret" not in json.dumps(j)
    assert seen[0].headers["origin"] == "http://evil.test" and seen[0].headers["accept-encoding"] == "identity"
    assert not p.active


async def test_live_count_while_streaming():
    gate = asyncio.Event()
    p, c = setup(OLLAMA, "application/x-ndjson", gate=gate)
    t = asyncio.create_task(c.post("/api/generate", json={"model": "m"}))
    for _ in range(100):
        await asyncio.sleep(0.01)
        if p.requests() and p.requests()[0]["tokens"] == 3:
            break
    assert p.requests()[0]["phase"] == "generating"
    gate.set()
    await t
    assert not p.requests()


async def test_openai_sse_with_reasoning():
    ev = [{"choices": [{"delta": {"role": "assistant"}}]}, {"choices": [{"delta": {"reasoning_content": "hm"}}]}, {"choices": [{"delta": {"content": "hi"}}]}]
    p, c = setup([b"data: " + json.dumps(e).encode() + b"\n\n" for e in ev] + [b"data: [DONE]\n\n"], "text/event-stream")
    await c.post("/v1/chat/completions", json={"model": "m", "stream": True})
    assert p.recent[0]["tokens"] == 2 and not p.recent[0]["exact"]


async def test_non_streaming_unload_and_errors():
    p, c = setup([b'{"response":"abc","eval_count":3}'], "application/json")
    await c.post("/api/generate", json={"model": "m", "stream": False})
    assert p.recent[0]["tokens"] == 3
    await c.post("/api/generate", json={"model": "m", "keep_alive": 0})
    await c.get("/api/tags")
    assert len(p.recent) == 1
    p, c = setup([b'{"error":"no"}'], "application/json", status=404)
    assert (await c.post("/api/chat", json={"model": "m"})).status_code == 404
    assert p.recent[0]["status"] == "failed"


async def test_foreign_host_is_refused():
    seen = []
    p, c = setup([b"x"], "text/plain", seen)
    assert (await c.get("/api/tags", headers={"host": "evil.test"})).status_code == 400
    assert not seen


async def test_busy_port():
    a = CountingProxy("http://127.0.0.1:1", 18999, "x")
    await a.start()
    b = CountingProxy("http://127.0.0.1:1", 18999, "x")
    with pytest.raises(ProxyError, match="already in use"):
        await b.start()
    await a.stop()


def test_merge_reports_a_model_that_is_still_loading():
    p = CountingProxy("http://127.0.0.1:1", 9, "x")
    p.active["1"] = {"id": "1", "model": "big", "first_token": None, "tokens": 0, "prompt_tokens": None, "max_tokens": -1, "started": 0}
    assert Monitor.merge(activity(models=[]), p, "ollama")["loading"] == ["big"]
    assert Monitor.merge(activity(models=["big:latest"]), p, "ollama")["loading"] == []


def test_gpu_parsers(tmp_path):
    g = usage.parse_nvidia("NVIDIA GeForce RTX 4090, 37, 12000, 24564\nTesla, [N/A], 1, 2\n")
    assert (g[0]["util"], g[0]["vram_total_gb"], g[1]["util"]) == (37, 25.76, None)
    assert usage.parse_ioreg('{"PerformanceStatistics" = {"Device Utilization %"=23,"x"=1}}')[0]["util"] == 23
    d = tmp_path / "card0/device"
    d.mkdir(parents=True)
    (d / "gpu_busy_percent").write_text("55\n")
    assert usage.amd_sysfs(tmp_path)[0]["util"] == 55
