"""LM Studio. REST reference: https://lmstudio.ai/docs/developer/rest"""
from __future__ import annotations

import asyncio
from typing import Any, AsyncIterator

from .base import Connector, ConnectorError, activity, model


def capabilities(m: dict) -> list[str]:
    c = m.get("capabilities") or {}
    if isinstance(c, list):  # v0
        return [{"tool_use": "tools"}.get(x, x) for x in c]
    out = ["embedding"] if m.get("type") == "embedding" else ["completion"]
    if c.get("vision"):
        out.append("vision")
    if c.get("trained_for_tool_use"):
        out.append("tools")
    if c.get("reasoning"):
        out.append("thinking")
    return out


class LMStudioConnector(Connector):
    can_pull = can_unload = True
    pull_hint = "LM Studio does not publish file digests, so updates cannot be checked here. Look in LM Studio's model page."

    async def detect(self) -> dict[str, Any] | None:
        for path in ("/api/v1/models", "/api/v0/models"):
            r = await self.call("GET", path, ok=(200, 400, 404), timeout=3)
            if r.status_code == 200:
                try:
                    d = r.json()
                except ValueError:
                    continue
                if isinstance(d, dict) and ("models" in d or "data" in d):
                    return {"version": None}
        return None

    async def raw(self) -> list[dict]:
        r = await self.call("GET", "/api/v1/models", ok=(200, 400, 404))
        if r.status_code == 200 and "models" in (d := r.json()):
            return d["models"]
        # Older LM Studio: translate the v0 list to the v1 shape.
        d = await self.json("GET", "/api/v0/models")
        return [{
            "key": m["id"], "display_name": m["id"], "type": "embedding" if m.get("type") == "embeddings" else "llm", "publisher": m.get("publisher"), "architecture": m.get("arch"),
            "format": m.get("compatibility_type"), "quantization": {"name": m.get("quantization")}, "max_context_length": m.get("max_context_length"), "capabilities": m.get("capabilities") or [],
            "loaded_instances": [{"id": m["id"], "config": {"context_length": m.get("loaded_context_length")}}] if m.get("state") == "loaded" else [],
        } for m in d.get("data", [])]

    async def list_models(self) -> list[dict]:
        return [model(m["key"], name=m.get("display_name") or m["key"], size_bytes=m.get("size_bytes"), parameters=m.get("params_string"), quantization=(m.get("quantization") or {}).get("name"),
                      format=m.get("format"), family=m.get("architecture"), context_length=m.get("max_context_length"), capabilities=capabilities(m), loaded=bool(m.get("loaded_instances")),
                      can_update=True, publisher=m.get("publisher")) for m in await self.raw()]

    async def model_details(self, model_id: str) -> dict[str, Any]:
        base = await super().model_details(model_id)
        raw = next(m for m in await self.raw() if m["key"] == model_id)
        inst = raw.get("loaded_instances") or []
        ctx = (inst[0].get("config") or {}).get("context_length") if inst else None
        return {**base, "variant": raw.get("selected_variant"), "limits": {
            "configured_context": ctx, "configured_source": "Read from the loaded model." if ctx else "LM Studio reports this once the model is loaded.",
            "max_output": None, "max_output_note": "Set per request with max_tokens or max_output_tokens. Otherwise output stops when the context is full.",
            "how_to_change": [{"label": "When loading from a terminal", "text": f"lms load {model_id} --context-length 16384"},
                              {"label": "In LM Studio", "text": "Open the model's load settings and change Context Length."}]}}

    async def running_models(self) -> list[dict]:
        return [{"id": m["key"], "name": m.get("display_name") or m["key"], "size_bytes": m.get("size_bytes"), "vram_bytes": None, "context": (i.get("config") or {}).get("context_length"),
                 "expires_at": None, "instance_id": i["id"]} for m in await self.raw() for i in m.get("loaded_instances") or []]

    async def pull(self, model_id: str) -> AsyncIterator[dict]:
        r = await self.call("POST", "/api/v1/models/download", ok=(200, 404), json={"model": model_id})
        if r.status_code == 404:
            raise ConnectorError("This LM Studio version cannot download through its API. Update LM Studio, or download the model inside it.", "unsupported")
        d = r.json()
        while True:
            status = d.get("status")
            total, got = d.get("total_size_bytes") or 0, d.get("downloaded_bytes") or 0
            if status in ("completed", "already_downloaded"):
                yield {"status": "Already the newest version" if status == "already_downloaded" else "success", "completed": total or 1, "total": total or 1}
                return
            if status == "failed" or not d.get("job_id"):
                raise ConnectorError(str(d.get("error") or "LM Studio could not download this model.")[:300])
            yield {"status": status, "completed": got, "total": total}
            await asyncio.sleep(1)
            d = {"job_id": d["job_id"], **await self.json("GET", f"/api/v1/models/download/status/{d['job_id']}")}

    async def unload(self, model_id: str) -> None:
        targets = [m for m in await self.running_models() if m["id"] == model_id]
        if not targets:
            raise ConnectorError("That model is not loaded.")
        for m in targets:
            await self.json("POST", "/api/v1/models/unload", json={"instance_id": m["instance_id"]}, timeout=30)

    async def activity(self) -> dict[str, Any]:
        return activity(models=[m["name"] for m in await self.running_models()], note="LM Studio does not report requests or token progress. Send requests through the counting proxy to see them.")
