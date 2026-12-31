"""Ollama. API reference: https://docs.ollama.com/api"""
from __future__ import annotations

import hashlib
import re
from typing import Any, AsyncIterator

import httpx

from .base import Connector, ConnectorError, activity, model

ACCEPT = {"Accept": "application/vnd.docker.distribution.manifest.v2+json"}
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,180}(:[A-Za-z0-9._-]{1,100})?$")


def manifest_url(name: str) -> str | None:
    """Registry address for a model name, or None for registries we do not contact."""
    if not NAME.match(name) or ".." in name:
        return None
    path, _, tag = name.partition(":")
    parts = path.split("/")
    host = "registry.ollama.ai"
    if len(parts) > 2:  # a plain name such as llama3.2 also contains a dot
        host = parts.pop(0).lower()
        if host in ("hf.co", "huggingface.co"):
            host = "hf.co"
        elif host != "registry.ollama.ai":
            return None
    if host == "registry.ollama.ai" and len(parts) == 1:
        parts.insert(0, "library")
    if len(parts) != 2:
        return None
    return f"https://{host}/v2/{parts[0]}/{parts[1]}/manifests/{tag or 'latest'}"


def arch_from_info(info: dict) -> dict | None:
    """KV cache size per token, from GGUF metadata. Hybrid models may be overestimated."""
    a = info.get("general.architecture")
    if not a:
        return None
    layers, heads = info.get(f"{a}.block_count"), info.get(f"{a}.attention.head_count")
    if not isinstance(layers, int) or not heads:
        return None
    if isinstance(heads, list):
        heads = max(heads)
    kv_heads = info.get(f"{a}.attention.head_count_kv", heads)
    per_layer = kv_heads if isinstance(kv_heads, list) else [kv_heads] * layers
    head_dim = (info.get(f"{a}.embedding_length") or 0) // heads if heads else 0
    k = info.get(f"{a}.attention.key_length") or head_dim
    v = info.get(f"{a}.attention.value_length") or k
    window = info.get(f"{a}.attention.sliding_window")
    pattern = info.get(f"{a}.attention.sliding_window_pattern")
    full = windowed = 0
    for i, h in enumerate(per_layer):
        slides = bool(window) and isinstance(pattern, list) and i < len(pattern) and bool(pattern[i])
        if slides:
            windowed += h * (k + v)
        else:
            full += h * (k + v)
    experts = info.get(f"{a}.expert_count") or 0
    return {"layers": layers, "kv_full_elements": full, "kv_window_elements": windowed, "sliding_window": window if windowed else None, "moe": experts > 1, "active_parameters_b": None}


def parse_parameters(text: str | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for ln in (text or "").splitlines():
        k, _, v = ln.strip().partition(" ")
        if k and k not in out:
            out[k] = v.strip().strip('"')
    return out


class OllamaConnector(Connector):
    can_pull = can_unload = True

    async def detect(self) -> dict[str, Any] | None:
        d = await self.json("GET", "/api/version", timeout=2)
        return {"version": d["version"]} if isinstance(d, dict) and "version" in d else None

    async def list_models(self) -> list[dict]:
        data = await self.json("GET", "/api/tags")
        loaded = {m["id"] for m in await self.running_models()}
        out = []
        for m in data.get("models") or []:
            d = m.get("details") or {}
            name = m.get("name") or m["model"]
            remote = bool(m.get("remote_host"))
            out.append(model(name, size_bytes=m.get("size"), parameters=d.get("parameter_size") or None, quantization=d.get("quantization_level") or None, format=d.get("format") or None,
                             family=d.get("family") or None, context_length=d.get("context_length"), capabilities=m.get("capabilities") or [], modified_at=m.get("modified_at"),
                             digest=(m.get("digest") or "").removeprefix("sha256:") or None, loaded=name in loaded, can_update=not remote and manifest_url(name) is not None, remote=remote))
        return out

    async def model_details(self, model_id: str) -> dict[str, Any]:
        base = await super().model_details(model_id)
        s = await self.json("POST", "/api/show", json={"model": model_id})
        info, params = s.get("model_info") or {}, parse_parameters(s.get("parameters"))
        a = info.get("general.architecture")
        running = next((m for m in await self.running_models() if m["id"] == model_id), None)
        lic = s.get("licenses") or ([s["license"]] if s.get("license") else [])
        configured, source = None, "Not reported by this Ollama version until the model is loaded."
        if running and running.get("context"):
            configured, source = running["context"], "Read from the loaded model."
        elif s.get("serving_context_length"):
            configured, source = s["serving_context_length"], "What Ollama will use when it loads this model."
        elif params.get("num_ctx", "").isdigit():
            configured, source = int(params["num_ctx"]), "Set by num_ctx in the model's own settings."
        np = params.get("num_predict", "")
        max_out = int(np) if np.isdigit() else None
        return {
            **base, "context_length": base["context_length"] or info.get(f"{a}.context_length"), "capabilities": s.get("capabilities") or base["capabilities"],
            "license": "\n\n".join(x.strip() for x in lic) or info.get("general.license"), "license_id": info.get("general.license"),
            "template": s.get("template"), "parameters_text": s.get("parameters"), "architecture": arch_from_info(info),
            "parameter_count": info.get("general.parameter_count"),
            "limits": {
                "configured_context": configured, "configured_source": source, "max_output": max_out,
                "max_output_note": "Set by num_predict." if max_out else "Output stops when the model finishes or the context is full.",
                "how_to_change": [
                    {"label": "For one conversation", "text": "/set parameter num_ctx 16384"},
                    {"label": "For one API request", "text": '"options": {"num_ctx": 16384, "num_predict": 1024}'},
                    {"label": "For the whole server", "text": "OLLAMA_CONTEXT_LENGTH=16384 ollama serve"},
                ]},
        }

    async def running_models(self) -> list[dict]:
        d = await self.json("GET", "/api/ps")
        return [{"id": m.get("name") or m["model"], "name": m.get("name") or m["model"], "size_bytes": m.get("size"), "vram_bytes": m.get("size_vram"),
                 "context": m.get("context_length"), "expires_at": m.get("expires_at"), "instance_id": None} for m in d.get("models") or []]

    async def pull(self, model_id: str) -> AsyncIterator[dict]:
        if not NAME.match(model_id) or ".." in model_id:
            raise ConnectorError("That is not a valid model name. Use a form such as llama3.2:3b.")
        layers: dict[str, tuple[int, int]] = {}
        done = False
        async for x in self.lines("POST", "/api/pull", {"model": model_id, "stream": True}):
            if x.get("error"):
                raise ConnectorError(str(x["error"])[:300])
            if x.get("digest") and x.get("total"):
                layers[x["digest"]] = (x.get("completed") or 0, x["total"])
            done = x.get("status") == "success"
            yield {"status": x.get("status", ""), "completed": sum(c for c, _ in layers.values()), "total": sum(t for _, t in layers.values())}
        if not done:
            raise ConnectorError("The download ended before it was complete. Try again to continue where it stopped.")

    async def check_update(self, m: dict) -> dict[str, Any]:
        """Ollama's local digest is the SHA-256 of the registry manifest, so one small request is enough."""
        url = manifest_url(m["id"]) if m.get("digest") and not m.get("remote") else None
        if not url:
            return {"state": "unknown", "reason": "This model does not come from a registry that can be checked."}
        try:
            async with httpx.AsyncClient(timeout=15, follow_redirects=True, transport=getattr(self, "registry_transport", None)) as c:
                r = await c.get(url, headers=ACCEPT)
        except httpx.HTTPError:
            return {"state": "unknown", "reason": "The registry could not be reached. Check your internet connection."}
        if r.status_code == 404:
            return {"state": "unknown", "reason": "The registry does not have this model. It may be one you created yourself."}
        if r.status_code != 200:
            return {"state": "unknown", "reason": f"The registry answered with status {r.status_code}."}
        remote = hashlib.sha256(r.content).hexdigest()
        if remote == m["digest"]:
            return {"state": "current", "reason": "The local digest matches the registry.", "remote_digest": remote}
        return {"state": "available", "reason": "The registry has a different version of this tag.", "remote_digest": remote}

    async def unload(self, model_id: str) -> None:
        await self.json("POST", "/api/generate", json={"model": model_id, "keep_alive": 0}, timeout=30)

    async def activity(self) -> dict[str, Any]:
        return activity(models=[m["name"] for m in await self.running_models()], note="Ollama does not report requests or token progress. Send requests through the counting proxy to see them.")
