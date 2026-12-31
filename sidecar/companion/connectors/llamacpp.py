"""llama.cpp server. Reference: https://github.com/ggml-org/llama.cpp/tree/master/tools/server

Handles both classic single-model servers and the newer router mode, where /props, /slots and
/metrics need a ?model= argument.
"""
from __future__ import annotations

import asyncio
import re
from typing import Any

from .base import Connector, ConnectorError, activity, model

METRIC = re.compile(r"^llamacpp:(\w+)(?:\{[^}]*\})? ([-+0-9.eE]+|nan)$", re.M)


def parse_metrics(text: str) -> dict[str, float]:
    return {k: float(v) for k, v in METRIC.findall(text) if v != "nan"}


def short(name: str) -> str:
    """Show a file name rather than a long path."""
    return re.split(r"[\\/]", name)[-1]


def human(n: int | None) -> str | None:
    return None if not n else f"{n / 1e9:.1f}B" if n >= 1e9 else f"{n / 1e6:.0f}M"


def slot_to_request(s: dict, name: str) -> dict:
    nt = s.get("next_token") or {}
    nt = (nt[0] if nt else {}) if isinstance(nt, list) else nt
    tokens = nt.get("n_decoded") or 0
    limit = (s.get("params") or {}).get("n_predict")
    # Some builds report -1 or a huge number for "no limit".
    return {"id": f"{s.get('id')}-{s.get('id_task')}", "model": name, "phase": "generating" if tokens > 0 else "prompt", "tokens": tokens, "prompt_tokens": s.get("n_prompt_tokens"),
            "prompt_done": s.get("n_prompt_tokens_processed"), "max_tokens": limit if isinstance(limit, int) and 0 < limit < 10**7 else None}


class LlamaCppConnector(Connector):
    pull_hint = "llama.cpp uses model files that you manage. Download a newer file to replace this one."

    async def _props(self, model_id: str | None = None) -> dict:
        return await self.json("GET", "/props", params={"model": model_id} if model_id else None, timeout=5)

    async def detect(self) -> dict[str, Any] | None:
        r = await self.call("GET", "/health", ok=(200, 503, 404), timeout=2)
        if r.status_code == 404:
            return None
        if r.status_code == 503:  # still loading; /props is unavailable until it finishes
            return {"version": None, "message": "Loading model"} if "oading" in r.text else None
        try:
            p = await self._props()
        except ConnectorError as e:
            if e.kind == "auth":
                raise
            return None
        if not isinstance(p, dict) or not ("build_info" in p or "total_slots" in p):
            return None
        return {"version": p.get("build_info"), "router": p.get("role") == "router"}

    async def _models(self) -> tuple[bool, list[dict]]:
        """(router mode?, raw entries of /v1/models)"""
        data = (await self.json("GET", "/v1/models")).get("data") or []
        return any("status" in m for m in data), data

    async def list_models(self) -> list[dict]:
        router, data = await self._models()
        out = []
        for m in data:
            meta = m.get("meta") or {}
            state = (m.get("status") or {}).get("value", "loaded")
            inputs = (m.get("architecture") or {}).get("input_modalities") or []
            out.append(model(m["id"], name=short(m["id"]), size_bytes=meta.get("size"), parameters=human(meta.get("n_params")), quantization=meta.get("ftype"), format="gguf",
                             context_length=meta.get("n_ctx_train"), capabilities=["completion"] + (["vision"] if "image" in inputs else []), loaded=state in ("loaded", "sleeping"), state=state, router=router))
        return out

    async def model_details(self, model_id: str) -> dict[str, Any]:
        base = await super().model_details(model_id)
        limits: dict[str, Any] = {"configured_context": None, "configured_source": "Shown once the model is loaded.", "max_output": None, "max_output_note": "",
                                  "how_to_change": [{"label": "When starting the server", "text": "llama-server -m model.gguf -c 16384 -n 1024"}]}
        extra: dict[str, Any] = {}
        if base["loaded"]:
            p = await self._props(model_id if base.get("router") else None)
            g = p.get("default_generation_settings") or {}
            n = (g.get("params") or {}).get("n_predict")
            slots = p.get("total_slots")
            limits.update(configured_context=g.get("n_ctx"), configured_source=f"Per request. The server has {slots} slots." if slots else "Read from the server.", max_output=n if isinstance(n, int) and n > 0 else None)
            limits["max_output_note"] = "Set with -n when the server started." if limits["max_output"] else "Set max_tokens per request."
            caps = list(base["capabilities"])
            if (p.get("chat_template_caps") or {}).get("supports_tools"):
                caps.append("tools")
            extra = {"template": p.get("chat_template"), "path": p.get("model_path"), "capabilities": caps}
        return {**base, **extra, "limits": limits}

    async def running_models(self) -> list[dict]:
        router, data = await self._models()
        out = []
        for m in data:
            if (m.get("status") or {}).get("value", "loaded") in ("loaded", "sleeping"):
                meta = m.get("meta") or {}
                out.append({"id": m["id"], "name": short(m["id"]), "size_bytes": meta.get("size"), "vram_bytes": None, "context": meta.get("n_ctx") or m.get("context_length"), "expires_at": None, "instance_id": None, "router": router})
        return out

    async def unload(self, model_id: str) -> None:
        router, _ = await self._models()
        if not router:
            raise ConnectorError("This llama.cpp server holds one model for its whole life. Stop the server to free the memory.", "unsupported")
        await self.json("POST", "/models/unload", json={"model": model_id}, timeout=30)

    async def metrics(self, model_id: str | None) -> dict[str, float] | None:
        """None when the server was started without --metrics (it answers 501)."""
        r = await self.call("GET", "/metrics", ok=(200, 400, 404, 501), params={"model": model_id} if model_id else None, timeout=5)
        return parse_metrics(r.text) if r.status_code == 200 else None

    async def activity(self) -> dict[str, Any]:
        self.router = False
        h = await self.call("GET", "/health", ok=(200, 503), timeout=5)
        if h.status_code == 503:
            return activity(loading=["the model"], sees_requests=True, sees_tokens=True)
        router, data = await self._models()
        self.router = router
        loading = [short(m["id"]) for m in data if (m.get("status") or {}).get("value") == "loading"]
        # A sleeping model is skipped: asking about it would wake it up.
        live = [m["id"] for m in data if (m.get("status") or {}).get("value", "loaded") == "loaded"]
        out = activity(models=[short(m) for m in live], loading=loading, sees_requests=True, sees_tokens=True, slots_total=0, slots_busy=0)
        notes: list[str] = []

        async def one(mid: str):
            q = mid if router else None
            slots, met = await asyncio.gather(self.call("GET", "/slots", ok=(200, 400, 404, 501), params={"model": q} if q else None, timeout=5), self.metrics(q))
            return mid, slots, met
        for mid, r, met in await asyncio.gather(*(one(m) for m in live)):
            if r.status_code == 200:
                slots = r.json()
                busy = [s for s in slots if s.get("is_processing")]
                out["slots_total"] += len(slots)
                out["slots_busy"] += len(busy)
                out["requests"] += [slot_to_request(s, short(mid)) for s in busy]
            else:
                out["sees_tokens"] = False
                notes.append("This server was started with --no-slots, so token progress is hidden.")
                if met and met.get("requests_processing"):
                    out["requests"].append({"id": f"{mid}-metrics", "model": short(mid), "phase": "prompt", "tokens": None, "prompt_tokens": None, "prompt_done": None, "max_tokens": None})
            if met is None:
                notes.append("Queue length is hidden because the server was started without --metrics.")
            else:
                out["queued"] = (out["queued"] or 0) + int(met.get("requests_deferred", 0))
        if live and not out["sees_tokens"] and out["queued"] is None:
            out["sees_requests"] = False
        out["note"] = " ".join(dict.fromkeys(notes)) or None
        return out
