from __future__ import annotations

import json
import secrets
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import __version__, hardware, scoring
from .catalog import Catalog
from .installer import Installer, InstallError
from .manage import Manager
from .manage import add_routes as add_manage_routes
from .feed import FeedStore
from .feed import add_routes as add_feed_routes
from .monitor import Monitor
from .monitor import add_routes as add_monitor_routes
from .settings import Settings, Store, data_dir

ORIGINS = ["tauri://localhost", "http://tauri.localhost", "https://tauri.localhost", "http://localhost:1420", "http://127.0.0.1:1420"]


class RunInstall(BaseModel):
    plan_id: str = Field(max_length=64)
    confirmed: bool


def ndjson(gen: AsyncIterator[dict]) -> StreamingResponse:
    async def body():
        async for x in gen:
            yield json.dumps(x) + "\n"
    return StreamingResponse(body(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})


class State:
    """Everything mutable, so tests can build isolated apps."""

    def __init__(self) -> None:
        self.store = Store()
        self.catalog = Catalog(data_dir() / "models-cache.json")
        self.installer = Installer()
        self._hw: dict | None = None
        self.manager = Manager(self)
        self.monitor = Monitor(self)
        self.feed = FeedStore(data_dir() / "feed-cache.json")

    def machine(self, profile: str | None = None, refresh: bool = False) -> dict:
        if profile and profile != "this-machine":
            m = next((m for m in hardware.MOCKS if m["id"] == profile), None)
            if not m:
                raise HTTPException(404, "Unknown example machine")
            return m
        if self._hw is None or refresh:
            self._hw = hardware.detect(self.catalog.gpus)
        return self._hw


def create_app(token: str) -> FastAPI:
    st = State()

    async def auth(request: Request) -> None:
        given = request.headers.get("authorization", "").removeprefix("Bearer ")
        if not secrets.compare_digest(given.encode(), token.encode()):
            raise HTTPException(401, "Missing or invalid token")

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        await st.monitor.close()
        await st.manager.queue.stop()

    app = FastAPI(lifespan=lifespan, title="LocalLLM Companion sidecar", version=__version__, dependencies=[Depends(auth)], docs_url=None, redoc_url=None, openapi_url=None)
    app.state.companion = st

    @app.middleware("http")
    async def host_guard(request: Request, call_next):
        # Blocks DNS rebinding: only loopback names may reach the sidecar.
        if (request.headers.get("host") or "").rsplit(":", 1)[0] not in ("127.0.0.1", "localhost"):
            return JSONResponse({"detail": "Invalid host"}, 400)
        return await call_next(request)

    app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_methods=["GET", "POST", "PUT"], allow_headers=["Authorization", "Content-Type"])

    @app.exception_handler(InstallError)
    async def _ie(_: Request, e: InstallError):
        return JSONResponse({"detail": str(e)}, 409)

    @app.get("/api/ping")
    def ping() -> dict:
        return {"ok": True, "version": __version__}

    @app.get("/api/hardware")
    def get_hardware(profile: str | None = None, refresh: bool = False) -> dict:
        return st.machine(profile, refresh)

    @app.get("/api/profiles")
    def profiles() -> list[dict]:
        return [{"id": "this-machine", "label": "This machine"}] + [{"id": m["id"], "label": m["label"]} for m in hardware.MOCKS]

    @app.get("/api/analysis")
    def analysis(profile: str | None = None, refresh: bool = False) -> dict[str, Any]:
        info = st.machine(profile, refresh)
        hw = hardware.to_scoring(info)
        models = st.catalog.models["models"]
        ranks = scoring.rank_runtimes(st.catalog.runtimes["runtimes"], hw)
        rt = {r["id"]: r for r in st.catalog.runtimes["runtimes"]}
        chart = []
        for m in models:
            if m["architecture"] and "embeddings" not in m["capabilities"]:
                e = scoring.evaluate(m, hw)
                if e["estimated_tps"]:
                    chart.append(e)
        return {
            "hardware": info, "scoring_hardware": scoring.hardware_dict(hw),
            "runtimes": [{**r, **{k: rt[r["id"]][k] for k in ("name", "summary", "homepage", "download_url", "default_port", "features")}} for r in ranks],
            "recommendations": [scoring.recommend(models, hw, p) for p in scoring.PURPOSES],
            "capabilities": scoring.capability_matrix(models, hw),
            "performance": sorted(chart, key=lambda e: -e["estimated_tps"]),
            "catalog": {"version": st.catalog.models["catalog_version"], "source": st.catalog.source, "models": len(models)},
        }

    @app.get("/api/install/{runtime_id}")
    def install_plan(runtime_id: str) -> dict:
        try:
            r = st.catalog.runtime(runtime_id)
        except KeyError:
            raise HTTPException(404, "Unknown runtime") from None
        return st.installer.plan(r, hardware.os_key())

    @app.post("/api/install/run")
    async def install_run(body: RunInstall) -> dict:
        return {"job_id": st.installer.start(body.plan_id, body.confirmed)}

    @app.get("/api/install/jobs/{jid}/stream")
    async def install_stream(jid: str):
        if jid not in st.installer.jobs:
            raise HTTPException(404, "Unknown job")
        return ndjson(st.installer.stream(jid))

    @app.post("/api/install/jobs/{jid}/cancel")
    async def install_cancel(jid: str) -> dict:
        if jid not in st.installer.jobs:
            raise HTTPException(404, "Unknown job")
        st.installer.cancel(jid)
        return {"ok": True}

    @app.get("/api/settings")
    def get_settings() -> dict:
        return {"settings": st.store.value.model_dump(), "warning": st.store.warning}

    @app.put("/api/settings")
    def put_settings(s: Settings) -> dict:
        try:
            st.store.save(s)
        except OSError as e:
            raise HTTPException(500, f"Settings could not be saved: {e.strerror}") from e
        return {"settings": s.model_dump(), "warning": None}

    @app.post("/api/catalog/refresh")
    async def refresh_catalog() -> dict:
        url = st.store.value.catalog_url
        if not url:
            raise HTTPException(400, "Set a catalog address in Settings first.")
        try:
            return {"version": await st.catalog.refresh(url)}
        except Exception as e:
            raise HTTPException(502, f"The catalog could not be updated, so the current one stays in use. {str(e).splitlines()[0] if str(e) else type(e).__name__}") from e

    add_manage_routes(app, st)
    add_monitor_routes(app, st)
    add_feed_routes(app, st)
    return app
