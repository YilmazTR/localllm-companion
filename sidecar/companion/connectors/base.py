"""Common interface for every runtime adapter.

To support another runtime, subclass Connector, implement detect() and list_models(),
and register the class in connectors/__init__.py. Everything else has a safe default.
"""
from __future__ import annotations

import json
from typing import Any, AsyncIterator

import httpx


class ConnectorError(Exception):
    """A failure the user can be told about. `kind` is one of: offline, auth, unsupported, error."""

    def __init__(self, message: str, kind: str = "error"):
        super().__init__(message)
        self.kind = kind


def model(id: str, **kw: Any) -> dict[str, Any]:
    """The model shape shared by all adapters. Unknown values stay None rather than being guessed."""
    base: dict[str, Any] = {
        "id": id, "name": id, "size_bytes": None, "parameters": None, "quantization": None, "format": None, "family": None,
        "context_length": None, "capabilities": [], "modified_at": None, "digest": None, "loaded": False, "can_update": False,
    }
    return {**base, **kw}


def activity(**kw: Any) -> dict[str, Any]:
    """One raw observation for the monitor. See monitor.py for how it is interpreted."""
    base: dict[str, Any] = {
        "models": [],           # loaded model names
        "loading": [],          # models being loaded
        "requests": [],         # [{id, model, phase, tokens, prompt_tokens, prompt_done, max_tokens}]
        "queued": None, "slots_total": None, "slots_busy": None, "server_tps": None,
        "sees_requests": False,  # does this API reveal whether a request is running?
        "sees_tokens": False,    # does it reveal per-token progress?
        "note": None,
    }
    return {**base, **kw}


class Connector:
    can_pull = False
    can_unload = False
    pull_hint = "This runtime manages its own files, so models are updated inside it."

    def __init__(self, runtime: dict, host: str, port: int, api_key: str | None = None, transport: httpx.AsyncBaseTransport | None = None):
        self.runtime, self.host, self.port = runtime, host, port
        self.id = runtime["id"]
        h = f"[{host}]" if ":" in host and not host.startswith("[") else host
        self.base_url = f"http://{h}:{port}"
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        # trust_env=False: a system proxy must never see or break calls to a local server.
        self.http = httpx.AsyncClient(base_url=self.base_url, headers=headers, timeout=httpx.Timeout(10, connect=1.5), trust_env=False, transport=transport)

    async def close(self) -> None:
        await self.http.aclose()

    async def call(self, method: str, path: str, ok: tuple[int, ...] = (200,), **kw: Any) -> httpx.Response:
        try:
            r = await self.http.request(method, path, **kw)
        except httpx.TimeoutException as e:
            raise ConnectorError(f"{self.runtime['name']} did not answer in time.", "offline") from e
        except httpx.HTTPError as e:
            raise ConnectorError(f"{self.runtime['name']} is not reachable at {self.host}:{self.port}.", "offline") from e
        if r.status_code in (401, 403):
            raise ConnectorError(f"{self.runtime['name']} needs an API key. Add it in Settings under manual endpoints.", "auth")
        if r.status_code not in ok:
            raise ConnectorError(self.message(r), "error")
        return r

    @staticmethod
    def message(r: httpx.Response) -> str:
        try:
            e = r.json().get("error")
            text = e.get("message") if isinstance(e, dict) else e
        except (ValueError, AttributeError):
            text = None
        return str(text)[:300] if text else f"The server answered with status {r.status_code}."

    async def json(self, method: str, path: str, **kw: Any) -> Any:
        r = await self.call(method, path, **kw)
        try:
            return r.json()
        except ValueError as e:
            raise ConnectorError("The server sent an answer that is not valid JSON.") from e

    async def lines(self, method: str, path: str, body: dict) -> AsyncIterator[dict]:
        """Yield objects from a newline-delimited JSON stream."""
        try:
            async with self.http.stream(method, path, json=body, timeout=httpx.Timeout(120, connect=3)) as r:
                if r.status_code != 200:
                    await r.aread()
                    raise ConnectorError(self.message(r))
                async for ln in r.aiter_lines():
                    if ln.strip():
                        try:
                            yield json.loads(ln)
                        except ValueError as e:
                            raise ConnectorError("The download stream was damaged.") from e
        except httpx.HTTPError as e:
            raise ConnectorError(f"The connection to {self.runtime['name']} was lost.", "offline") from e

    # -- interface ---------------------------------------------------------
    async def detect(self) -> dict[str, Any] | None:
        """Return {"version": str | None} when this port really is this runtime, else None."""
        raise NotImplementedError

    async def health(self) -> dict[str, Any]:
        try:
            found = await self.detect()
        except ConnectorError as e:
            return {"ok": False, "kind": e.kind, "message": str(e), "version": None}
        if not found:
            return {"ok": False, "kind": "offline", "message": f"Nothing that looks like {self.runtime['name']} answered at {self.host}:{self.port}.", "version": None}
        return {"ok": True, "kind": "ok", "message": found.get("message") or "Running", "version": found.get("version")}

    async def list_models(self) -> list[dict]:
        raise NotImplementedError

    async def model_details(self, model_id: str) -> dict[str, Any]:
        for m in await self.list_models():
            if m["id"] == model_id:
                return {**m, "license": None, "template": None, "parameters_text": None, "limits": {}, "architecture": None}
        raise ConnectorError("That model is no longer available in this runtime.")

    async def running_models(self) -> list[dict]:
        return []

    async def pull(self, model_id: str) -> AsyncIterator[dict]:
        """Yield {"status", "completed", "total"} until done; raise ConnectorError on failure."""
        raise ConnectorError(self.pull_hint, "unsupported")
        yield {}  # pragma: no cover  (makes this an async generator)

    async def check_update(self, m: dict) -> dict[str, Any]:
        """Return {"state": "current" | "available" | "unknown", "reason": str}."""
        return {"state": "unknown", "reason": self.pull_hint}

    async def unload(self, model_id: str) -> None:
        raise ConnectorError(f"{self.runtime['name']} cannot unload a model from outside. Stop it from its own window.", "unsupported")

    async def activity(self) -> dict[str, Any]:
        return activity(models=[m["name"] for m in await self.running_models()], note="This runtime does not report what it is working on.")
