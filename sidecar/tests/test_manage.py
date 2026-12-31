from pathlib import Path
import asyncio
import struct

import pytest

from companion import discovery, gguf, manage
from companion.connectors import ConnectorError
from companion.settings import Settings
from companion.updates import UpdateQueue


def write_gguf(path, meta, version=3):
    def s(x):
        b = x.encode()
        return struct.pack("<Q", len(b)) + b
    out = b"GGUF" + struct.pack("<IQQ", version, 0, len(meta))
    for k, v in meta.items():
        out += s(k)
        if isinstance(v, str):
            out += struct.pack("<I", 8) + s(v)
        elif isinstance(v, list):
            out += struct.pack("<IIQ", 9, 8, len(v)) + b"".join(s(x) for x in v)
        else:
            out += struct.pack("<II", 4, v)
    path.write_bytes(out + b"\0" * 1000)


def test_folder_scan(tmp_path):
    meta = {"general.architecture": "llama", "tokenizer.ggml.tokens": ["a", "b"], "general.name": "Tiny", "llama.block_count": 2, "llama.attention.head_count": 4, "llama.embedding_length": 64, "llama.context_length": 2048}
    write_gguf(tmp_path / "tiny-Q4_K_M.gguf", meta)
    write_gguf(tmp_path / "big-Q8_0-00001-of-00002.gguf", meta)
    write_gguf(tmp_path / "big-Q8_0-00002-of-00002.gguf", {})
    (tmp_path / "broken.gguf").write_bytes(b"GGUF\x03\0\0\0" + b"\xff" * 40)
    (tmp_path / "mmproj-x.gguf").write_bytes(b"x")
    (tmp_path / "notes.txt").write_text("x")
    got = {Path(m["id"]).name: m for m in gguf.scan_folder(str(tmp_path))}
    assert set(got) == {"tiny-Q4_K_M.gguf", "big-Q8_0-00001-of-00002.gguf", "broken.gguf"}
    t = got["tiny-Q4_K_M.gguf"]
    assert (t["name"], t["quantization"], t["context_length"], t["architecture"]["layers"]) == ("Tiny", "Q4_K_M", 2048, 2)
    assert got["big-Q8_0-00001-of-00002.gguf"]["size_bytes"] > t["size_bytes"]
    assert "could not be read" in got["broken.gguf"]["problem"]


def test_folder_errors(tmp_path):
    with pytest.raises(ConnectorError, match="does not exist"):
        gguf.scan_folder(str(tmp_path / "no"))
    with pytest.raises(ConnectorError, match="full path"):
        gguf.scan_folder("relative")


class FakePull:
    fail = False

    def __init__(self):
        self.gate = asyncio.Event()

    async def pull(self, m):
        yield {"status": "pulling", "completed": 1, "total": 2}
        await self.gate.wait()
        if self.fail:
            raise ConnectorError("disk full")
        yield {"status": "success", "completed": 2, "total": 2}

    async def close(self):
        pass


async def settle():
    for _ in range(12):
        await asyncio.sleep(0)


async def test_queue_runs_one_at_a_time_and_can_cancel_and_retry():
    c = FakePull()

    async def connect(_):
        return c
    q = UpdateQueue(connect)
    q.add("ollama@x:1", ["a", "b", "a"])
    assert len(q.jobs) == 2  # duplicates are ignored
    await settle()
    a, b = q.jobs
    assert (a["status"], a["completed"], b["status"]) == ("running", 1, "queued")
    q.cancel(a)
    await settle()
    assert a["status"] == "cancelled" and b["status"] == "running"
    c.fail = True
    c.gate.set()
    await settle()
    assert b["status"] == "failed" and b["error"] == "disk full"
    c.fail = False
    q.retry(b)
    await settle()
    assert b["status"] == "done"
    await q.stop()


async def test_only_known_addresses_are_contacted(client, monkeypatch):
    monkeypatch.setattr(discovery, "scan", lambda *a: asyncio.sleep(0, []))
    r = await client.get("/api/models", params={"key": "ollama@169.254.169.254:80"})
    assert r.status_code == 503
    assert (await client.get("/api/folder", params={"path": "/etc"})).status_code == 403


async def test_manual_mode_uses_only_entered_endpoints(monkeypatch):
    seen = []

    async def probe(r, host, port, key):
        seen.append((r["id"], host, port, key))
        return {"ok": False, "kind": "offline", "message": "x", "version": None}
    monkeypatch.setattr(discovery, "probe", probe)
    rts = [{"id": "ollama", "name": "Ollama", "default_port": 11434}]
    s = Settings(mode="manual", endpoints=[{"runtime_id": "ollama", "host": "10.0.0.5", "port": 9, "api_key": "k"}, {"runtime_id": "ollama", "port": 1, "model_dir": "/x"}])
    out = await discovery.scan(rts, s)
    assert seen == [("ollama", "10.0.0.5", 9, "k")] and out[0]["source"] == "manual"


def test_process_matching():
    from companion.catalog import Catalog
    r = {x["id"]: x for x in Catalog().runtimes["runtimes"]}
    m = discovery.matches
    assert m(r["ollama"], "ollama", []) and m(r["llama.cpp"], "llama", ["llama", "serve"])
    assert not m(r["llama.cpp"], "llama", ["llama", "chat"])
    assert m(r["vllm"], "python3", ["python3", "/x/bin/vllm", "serve"]) and not m(r["vllm"], "python3", ["python3", "x.py"])
    assert m(r["comfyui"], "python", ["python", "/home/me/ComfyUI/main.py"])


def test_fit_says_when_context_memory_is_unknown():
    from companion.scoring import Hardware
    f = manage.machine_fit({"size_bytes": 4_000_000_000, "context_length": 4096}, Hardware(ram_gb=16))
    assert f["kv_known"] is False and f["context"] == 4096


def test_workers_of_another_runtime_are_not_separate_runtimes():
    hits = {10: ("ollama", "o"), 12: ("llama.cpp", "worker"), 20: ("llama.cpp", "own")}
    assert discovery.top_level(hits, {10: 1, 11: 10, 12: 11, 20: 1}) == {"ollama": ["o"], "llama.cpp": ["own"]}
