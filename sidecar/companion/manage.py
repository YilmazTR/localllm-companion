"""Runtime and model management: ties discovery, connectors and the download queue to the API."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import discovery, gguf, hardware, scoring
from .connectors import Connector, ConnectorError, make
from .settings import Endpoint, check_host
from .updates import UpdateQueue

STATUS = {"offline": 503, "auth": 401, "unsupported": 409, "error": 502}
PREVIEW_CONTEXT = 8192


class ModelRef(BaseModel):
    key: str = Field(max_length=400)
    model: str = Field(min_length=1, max_length=1000)


class ModelsRef(BaseModel):
    key: str = Field(max_length=400)
    models: list[str] = Field(min_length=1, max_length=500)
    kind: str = Field(default="update", pattern="^(update|download)$")


def params_b(m: dict) -> float | None:
    if n := m.get("parameter_count"):
        return n / 1e9
    s = str(m.get("parameters") or "").upper()
    try:
        return float(s[:-1]) / (1000 if s.endswith("M") else 1) if s[-1:] in ("M", "B") else None
    except ValueError:
        return None


def machine_fit(m: dict, hw: scoring.Hardware, context: int | None = None) -> dict[str, Any] | None:
    """How one installed model fits. Without architecture data the context cache is left out, and we say so."""
    if not m.get("size_bytes") or m.get("remote"):
        return None
    ctx = min(context or PREVIEW_CONTEXT, m.get("context_length") or 10**9)
    arch = m.get("architecture")
    mem = scoring.estimate_memory(m["size_bytes"], arch, ctx)
    fit, share = scoring.compute_fit(mem["total_gb"], hw)
    embed = "embedding" in (m.get("capabilities") or [])
    return {"fit": fit, "fit_label": scoring.FIT_LABEL[fit], "context": ctx, "memory": {k: round(v, 2) for k, v in mem.items()}, "kv_known": bool(arch),
            "estimated_tps": None if embed else scoring.estimate_tps(m["size_bytes"], arch, params_b(m), fit, share, hw), "is_estimate": True}


class Manager:
    def __init__(self, state: Any):
        self.st = state
        self.seen: dict[str, tuple[str, str, int]] = {}
        self.queue = UpdateQueue(self.connect)
        self.own_ports: set[int] = set()

    async def scan(self) -> list[dict]:
        found = await discovery.scan(self.st.catalog.runtimes["runtimes"], self.st.store.value, self.own_ports)
        self.seen = {e["key"]: (e["runtime_id"], e["host"], e["port"]) for e in found}
        return found

    async def connect(self, key: str) -> Connector:
        """Only addresses found by a scan or entered by the user are ever contacted."""
        if key not in self.seen:
            await self.scan()
        if key not in self.seen:
            raise ConnectorError("That runtime is not connected any more. Scan again.", "offline")
        rid, host, port = self.seen[key]
        api_key = next((e.api_key for e in self.st.store.value.endpoints if e.runtime_id == rid and e.port == port and (e.host == host or {e.host, host} <= {"127.0.0.1", "localhost"})), None)
        return make(self.st.catalog.runtime(rid), host, port, api_key)

    def hw(self) -> scoring.Hardware:
        return hardware.to_scoring(self.st.machine())

    @staticmethod
    def local_architecture(m: dict, c: Connector) -> dict | None:
        """llama.cpp and LM Studio do not report layer sizes, but their files are on this computer."""
        if c.host not in ("127.0.0.1", "localhost", "::1"):
            return None
        paths = [Path(m["path"])] if m.get("path") else []
        if c.id == "lmstudio" and m.get("size_bytes"):
            for d in (Path.home() / ".lmstudio" / "models").glob("*/*"):
                try:
                    files = list(d.glob("*.gguf"))
                    extra = sum(p.stat().st_size for p in files if p.name.lower().startswith("mmproj"))  # vision part, counted in LM Studio's total
                    paths += [p for p in files if p.stat().st_size in (m["size_bytes"], m["size_bytes"] - extra) and not p.name.lower().startswith("mmproj")]
                except OSError:
                    continue
        for p in paths[:1]:
            try:
                return gguf.arch_from_info(gguf.read_header(p))
            except (OSError, ValueError):
                pass
        return None

    async def details(self, key: str, model_id: str) -> dict[str, Any]:
        c = await self.connect(key)
        try:
            m = await c.model_details(model_id)
            if not m.get("architecture"):
                m["architecture"] = await asyncio.to_thread(self.local_architecture, m, c)
        finally:
            await c.close()
        return self.finish(m)

    def finish(self, m: dict) -> dict[str, Any]:
        hw = self.hw()
        configured = (m.get("limits") or {}).get("configured_context")
        m["fit"] = machine_fit(m, hw, configured)
        mx = m.get("context_length")
        m["context_table"] = scoring.context_table(m["size_bytes"], m["architecture"], mx, hw) if m.get("architecture") and m.get("size_bytes") and mx else []
        return m


def add_routes(app: FastAPI, st: Any) -> None:
    mg: Manager = st.manager

    @app.exception_handler(ConnectorError)
    async def _ce(_: Request, e: ConnectorError):
        return JSONResponse({"detail": str(e), "kind": e.kind}, STATUS[e.kind])

    @app.get("/api/runtimes")
    async def runtimes() -> dict:
        s = st.store.value
        known = {r["id"]: r["name"] for r in st.catalog.runtimes["runtimes"]}
        return {"mode": s.mode, "runtimes": await mg.scan(), "folders": [{"path": e.model_dir, "runtime": known.get(e.runtime_id, e.runtime_id)} for e in s.endpoints if e.model_dir] if s.mode == "manual" else []}

    @app.get("/api/runtime-choices")
    def choices() -> list[dict]:
        return [{"id": r["id"], "name": r["name"], "port": r["default_port"]} for r in st.catalog.runtimes["runtimes"]]

    @app.post("/api/runtimes/test")
    async def test_endpoint(e: Endpoint) -> dict:
        try:
            r = st.catalog.runtime(e.runtime_id)
        except KeyError:
            raise HTTPException(404, "Unknown runtime") from None
        if e.model_dir:
            n = len(await asyncio.to_thread(gguf.scan_folder, e.model_dir))
            return {"ok": True, "message": f"Found {n} model file{'' if n == 1 else 's'}."}
        return await discovery.probe(r, check_host(e.host), e.port, e.api_key)

    @app.get("/api/models")
    async def models(key: str) -> dict:
        c = await mg.connect(key)
        try:
            items = await c.list_models()
        finally:
            await c.close()
        hw = mg.hw()
        for m in items:
            m["fit"] = machine_fit(m, hw)
        return {"models": items, "can_pull": c.can_pull, "can_unload": c.can_unload, "pull_hint": c.pull_hint}

    @app.get("/api/models/detail")
    async def detail(key: str, model: str) -> dict:
        return await mg.details(key, model)

    @app.get("/api/folder")
    async def folder(path: str) -> dict:
        if path not in [e.model_dir for e in st.store.value.endpoints]:
            raise HTTPException(403, "Add this folder in Manual mode first.")
        items = await asyncio.to_thread(gguf.scan_folder, path)
        return {"models": [mg.finish({**m, "limits": {"configured_context": None, "configured_source": "Chosen when a runtime loads this file.", "max_output": None, "max_output_note": "Chosen when a runtime loads this file.", "how_to_change": []}}) for m in items]}

    @app.post("/api/models/check")
    async def check(body: ModelsRef) -> dict:
        c = await mg.connect(body.key)
        try:
            known = {m["id"]: m for m in await c.list_models()}
            ids = [i for i in body.models if i in known]
            gate = asyncio.Semaphore(4)

            async def one(i: str) -> dict:
                async with gate:
                    return await c.check_update(known[i])
            return dict(zip(ids, await asyncio.gather(*(one(i) for i in ids)), strict=True))
        finally:
            await c.close()

    @app.post("/api/models/unload")
    async def unload(body: ModelRef) -> dict:
        c = await mg.connect(body.key)
        try:
            await c.unload(body.model)
        finally:
            await c.close()
        return {"ok": True}

    @app.get("/api/queue")
    def queue() -> list[dict]:
        return mg.queue.jobs

    @app.post("/api/queue")
    async def enqueue(body: ModelsRef) -> list[dict]:
        c = await mg.connect(body.key)
        await c.close()
        if not c.can_pull:
            raise ConnectorError(c.pull_hint, "unsupported")
        return mg.queue.add(body.key, [m.strip() for m in body.models if m.strip()], body.kind)

    @app.post("/api/queue/clear")
    def clear() -> dict:
        mg.queue.clear()
        return {"ok": True}

    @app.post("/api/queue/{jid}/{action}")
    async def act(jid: str, action: str) -> dict:
        job = mg.queue.get(jid)
        if not job or action not in ("cancel", "retry"):
            raise HTTPException(404, "Unknown download")
        getattr(mg.queue, action)(job)
        return job
