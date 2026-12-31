"""Fallback adapters: any OpenAI-compatible server, and ComfyUI."""
from __future__ import annotations

from typing import Any

from .base import Connector, ConnectorError, activity, model


class OpenAIConnector(Connector):
    async def detect(self) -> dict[str, Any] | None:
        r = await self.call("GET", "/v1/models", ok=(200, 400, 404), timeout=2)
        try:
            d = r.json() if r.status_code == 200 else None
        except ValueError:
            return None
        return {"version": None} if isinstance(d, dict) and isinstance(d.get("data"), list) else None

    async def list_models(self) -> list[dict]:
        d = await self.json("GET", "/v1/models")
        return [model(m["id"], context_length=m.get("max_model_len"), family=m.get("owned_by"), loaded=self.id == "vllm") for m in d.get("data") or []]

    async def running_models(self) -> list[dict]:
        if self.id != "vllm":  # others list installed models, which says nothing about what is loaded
            return []
        return [{"id": m["id"], "name": m["name"], "size_bytes": None, "vram_bytes": None, "context": m["context_length"], "expires_at": None, "instance_id": None} for m in await self.list_models()]


class ComfyUIConnector(Connector):
    async def detect(self) -> dict[str, Any] | None:
        d = await self.json("GET", "/system_stats", timeout=2)
        return {"version": d["system"].get("comfyui_version")} if isinstance(d, dict) and "system" in d else None

    async def list_models(self) -> list[dict]:
        out = []
        for folder in ("checkpoints", "diffusion_models"):
            try:
                out += [model(f"{folder}/{f}", name=f, format=f.rsplit(".", 1)[-1], capabilities=["image"]) for f in await self.json("GET", f"/models/{folder}")]
            except ConnectorError:
                continue
        return out

    async def activity(self) -> dict[str, Any]:
        q = await self.json("GET", "/queue", timeout=5)
        run = q.get("queue_running") or []
        return activity(sees_requests=True, queued=len(q.get("queue_pending") or []), slots_total=1, slots_busy=min(1, len(run)),
                        requests=[{"id": str(r[1]), "model": "workflow", "phase": "generating", "tokens": None, "prompt_tokens": None, "prompt_done": None, "max_tokens": None} for r in run],
                        note="ComfyUI makes images and video, so there are no tokens to count.")
