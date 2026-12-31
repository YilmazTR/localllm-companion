"""Live monitoring: samples every running runtime and feeds the state machine."""
from __future__ import annotations

import asyncio
import sys
import time
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .connectors import Connector, ConnectorError
from .connectors.base import activity
from .proxy import CountingProxy, ProxyError
from .stall import Config, Tracker, error
from .usage import Usage

RESCAN_SECONDS = 10
ANSWER_SECONDS = 4  # a runtime slower than this is reported as not answering
ROW_SECONDS = 0.8   # after this, show the previous reading instead of delaying the other runtimes
SLEEP_AFTER = 60   # stop sampling when nobody has looked for this long
RESTART = {
    "ollama": {"linux": "sudo systemctl restart ollama", "darwin": "Quit Ollama from the menu bar, then open it again.", "win32": "Quit Ollama from the system tray, then open it again."},
    "lmstudio": {"*": "lms server stop && lms server start"},
}


def restart_hint(rid: str) -> str:
    h = RESTART.get(rid, {})
    key = "linux" if sys.platform.startswith("linux") else sys.platform
    return h.get(key) or h.get("*") or "Close the program or its terminal window, then start it again the way you normally do."


async def accepts(host: str, port: int) -> bool:
    try:
        _, w = await asyncio.wait_for(asyncio.open_connection(host, port), 1)
        w.close()
        return True
    except (OSError, TimeoutError):
        return False


class ProxyStart(BaseModel):
    key: str = Field(max_length=400)
    port: int = Field(ge=1024, le=65535)


class ProxyStop(BaseModel):
    key: str = Field(max_length=400)


class Monitor:
    def __init__(self, st: Any):
        self.st, self.mg = st, st.manager
        self.usage = Usage()
        self.trackers: dict[str, Tracker] = {}
        self.proxies: dict[str, CountingProxy] = {}
        self.clients: dict[str, Connector] = {}
        self.found: list[dict] = []
        self.scanned = self.asked = 0.0
        self.task: asyncio.Task | None = None
        self.scan_task: asyncio.Task | None = None
        self.last_models: dict[str, list[str]] = {}
        self.row_tasks: dict[str, asyncio.Task] = {}
        self.rows: dict[str, dict] = {}
        self.latest: dict[str, Any] | None = None
        self.lock = asyncio.Lock()

    async def snapshot(self) -> dict[str, Any]:
        self.asked = time.monotonic()
        if not self.task or self.task.done():
            self.trackers, self.latest = {}, None  # old timers would be misleading after a pause
            self.task = asyncio.create_task(self._loop())
        for _ in range(100):
            if self.latest or self.task.done():
                break
            await asyncio.sleep(0.05)
        return self.latest or {"updated": time.time(), "machine": None, "runtimes": [], "recent": []}

    async def _loop(self) -> None:
        while time.monotonic() - self.asked < SLEEP_AFTER:
            start = time.monotonic()
            try:
                self.latest = await self.tick()
            except Exception as e:  # keep monitoring after an unexpected answer
                if self.latest:
                    self.latest = {**self.latest, "problem": f"The last check failed ({type(e).__name__})."}
            await asyncio.sleep(max(0.2, self.st.store.value.refresh_seconds - (time.monotonic() - start)))

    async def _client(self, key: str) -> Connector:
        """Connections are reused, but rebuilt after settings change."""
        c = self.clients.get(key)
        if c is None:
            c = self.clients[key] = await self.mg.connect(key)
        return c

    async def _drop_clients(self) -> None:
        for k in [k for k in self.clients if k not in self.row_tasks]:  # keep the ones in use
            await self.clients.pop(k).close()

    async def _refresh_runtimes(self) -> None:
        """Scan in the background, because one frozen runtime would otherwise delay every reading."""
        if self.scan_task and self.scan_task.done():
            task, self.scan_task = self.scan_task, None
            self.scanned = time.monotonic()
            found = task.result()
            for old in self.found:
                match = next((e for e in found if e["key"] == old["key"]), None)
                if old["status"] == "running" and (not match or match["status"] != "running") and await accepts(old["host"], old["port"]):
                    # The port is still open but nothing answers: frozen, not stopped.
                    found = [e for e in found if e["key"] != old["key"] and not (e["runtime_id"] == old["runtime_id"] and e["status"] != "running")] + [old]
                    self.mg.seen[old["key"]] = (old["runtime_id"], old["host"], old["port"])
            self.found = found
            await self._drop_clients()
        if not self.scan_task and (not self.scanned or time.monotonic() - self.scanned >= RESCAN_SECONDS):
            self.scan_task = asyncio.create_task(self.mg.scan())
            if not self.scanned:
                await asyncio.wait({self.scan_task})
                await self._refresh_runtimes()

    async def tick(self) -> dict[str, Any]:
        async with self.lock:
            await self._refresh_runtimes()
            machine = await asyncio.to_thread(self.usage.machine)
            for e in self.found:
                if e["key"] not in self.row_tasks:
                    self.row_tasks[e["key"]] = asyncio.create_task(self._row(e, machine))
            waiting = set(self.row_tasks.values())
            if waiting:
                await asyncio.wait(waiting, timeout=ROW_SECONDS if self.rows else ANSWER_SECONDS + 1)
            for k in [k for k, t in self.row_tasks.items() if t.done()]:
                self.rows[k] = self.row_tasks.pop(k).result()
            rows = [self.rows[e["key"]] for e in self.found if e["key"] in self.rows]
            recent = sorted((r for p in self.proxies.values() for r in p.recent), key=lambda r: -r["finished"])[:20]
            return {"updated": time.time(), "machine": machine, "runtimes": rows, "recent": recent, "problem": None}

    async def _row(self, e: dict, machine: dict) -> dict[str, Any]:
        key = e["key"]
        s = self.st.store.value
        silent: str | None = None
        proxy = self.proxies.get(key)
        use = self.usage.processes(e["pids"]) if e["pids"] else {"cpu_pct": None, "ram_gb": None}
        row = {"key": key, "runtime_id": e["runtime_id"], "name": e["name"], "address": f"{e['host']}:{e['port']}", "loaded": [], "queued": None, "slots_busy": None, "slots_total": None, "requests": [], "note": None,
               "can_unload": False, "restart_hint": restart_hint(e["runtime_id"]), "proxy": {"port": proxy.port} if proxy else None, **use}
        if e["status"] != "running":
            return {**row, "state": "off", "label": "Needs a key" if e["health"]["kind"] == "auth" else "Not running", "inferred": False, "evidence": [e["health"]["message"]], "actions": [], "elapsed": None, "tokens": None, "tps": None}
        try:
            c = await self._client(key)
            act, row["loaded"] = await asyncio.wait_for(self._read(c), ANSWER_SECONDS)
            self.last_models[key] = act["models"]
            row["can_unload"] = c.can_unload or getattr(c, "router", False)  # a plain llama-server cannot
        except (ConnectorError, TimeoutError) as ex:
            text = str(ex) if isinstance(ex, ConnectorError) else f"{e['name']} did not answer within {ANSWER_SECONDS} seconds."
            if not (proxy and proxy.active):
                self.trackers.pop(key, None)
                return {**row, **error(text, use["ram_gb"] is not None)}
            # Requests are still waiting on it, so keep timing them.
            act, silent = activity(models=self.last_models.get(key, [])), text
        except (KeyError, TypeError, ValueError, AttributeError):
            return {**row, **error("The runtime gave an answer this app does not understand.", False)}
        if proxy:
            act = self.merge(act, proxy, e["runtime_id"])
        self.trackers.setdefault(key, Tracker())
        gpu_vals = [g["util"] for g in machine["gpus"] if g["util"] is not None]
        has_gpu = self.st.machine()["backend"] != "cpu"
        local = e["host"] in ("127.0.0.1", "localhost", "::1")
        cfg = Config(s.stall_seconds, s.prompt_stall_multiplier, s.idle_seconds)
        res = self.trackers[key].update(time.time(), act, use["cpu_pct"] if local else None, max(gpu_vals) if gpu_vals and local else None, has_gpu, cfg)
        if silent:
            res["evidence"].append(silent)
        if act["note"] and not (proxy and act["sees_tokens"]):
            row["note"] = act["note"]
        return {**row, **res, "queued": act["queued"], "slots_busy": act["slots_busy"], "slots_total": act["slots_total"], "requests": [{k: v for k, v in r.items() if k != "started"} for r in act["requests"]]}

    @staticmethod
    async def _read(c: Connector) -> tuple[dict, list[dict]]:
        act = await c.activity()
        return act, await c.running_models() if not act["loading"] else []

    @staticmethod
    def merge(act: dict, proxy: CountingProxy, rid: str) -> dict:
        """llama.cpp already reports its own requests, so the proxy only adds what a runtime hides."""
        if act["sees_tokens"]:
            return act
        reqs = proxy.requests()
        merged = activity(**{**act, "requests": reqs})
        merged["sees_tokens"] = True
        if rid == "ollama" and not act["loading"]:
            names = {n.removesuffix(":latest") for n in act["models"]}
            waiting = {r["model"].removesuffix(":latest") for r in reqs if r["phase"] == "prompt" and not r["tokens"]}
            merged["loading"] = sorted(waiting - names)
        return merged

    async def start_proxy(self, key: str, port: int) -> None:
        if key in self.proxies:
            raise ProxyError("The counting proxy is already running for this runtime.")
        c = await self.mg.connect(key)
        base, name = c.base_url, c.runtime["name"]
        await c.close()
        p = CountingProxy(base, port, name)
        await p.start()
        self.proxies[key] = p
        self.mg.own_ports.add(port)

    async def stop_proxy(self, key: str) -> None:
        if p := self.proxies.pop(key, None):
            await p.stop()
            self.mg.own_ports.discard(p.port)

    async def close(self) -> None:
        for t in (self.task, self.scan_task, *self.row_tasks.values()):
            if t:
                t.cancel()
                await asyncio.gather(t, return_exceptions=True)
        self.row_tasks = {}
        for k in list(self.proxies):
            await self.stop_proxy(k)
        await self._drop_clients()


def add_routes(app: FastAPI, st: Any) -> None:
    mon: Monitor = st.monitor

    @app.exception_handler(ProxyError)
    async def _pe(_, e: ProxyError):
        return JSONResponse({"detail": str(e)}, 409)

    @app.get("/api/monitor")
    async def snapshot() -> dict:
        return await mon.snapshot()

    @app.post("/api/monitor/proxy")
    async def start(body: ProxyStart) -> dict:
        await mon.start_proxy(body.key, body.port)
        return {"ok": True}

    @app.post("/api/monitor/proxy/stop")
    async def stop(body: ProxyStop) -> dict:
        await mon.stop_proxy(body.key)
        return {"ok": True}
