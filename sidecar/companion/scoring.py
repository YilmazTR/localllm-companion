"""Pure scoring functions. No I/O, so every rule here is unit-tested.

All speed figures are estimates: a runtime must read the active weights once per generated token,
so tokens/sec is bounded by memory bandwidth / bytes read. EFFICIENCY discounts that ceiling.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from math import log2
from typing import Any

GB = 1_000_000_000
KV_BYTES = 2                 # f16 cache, the default in llama.cpp based runtimes
OVERHEAD_FIXED = 0.5 * GB    # runtime, compute buffers
OVERHEAD_RATIO = 0.05
EFFICIENCY = {"cuda": 0.65, "metal": 0.65, "rocm": 0.55, "vulkan": 0.5, "cpu": 0.55}
OS_RESERVE_GB = 3.0          # RAM left for the operating system
APPLE_GPU_SHARE = 0.75       # share of unified memory macOS normally lets the GPU use
MAX_TPS = 250.0              # compute, not bandwidth, limits tiny models
DEFAULT_CONTEXT = 8192

BACKEND_NAME = {"cuda": "CUDA", "rocm": "ROCm", "metal": "Metal", "vulkan": "Vulkan", "cpu": "CPU"}
FITS = ("gpu", "partial", "cpu", "none")
FIT_LABEL = {"gpu": "Fits on GPU", "partial": "Partial offload", "cpu": "CPU only", "none": "Does not fit"}


@dataclass(frozen=True)
class Hardware:
    """The only facts scoring needs about a machine."""
    ram_gb: float
    vram_gb: float = 0.0
    backend: str = "cpu"             # cuda | rocm | metal | vulkan | cpu
    unified: bool = False
    gpu_bandwidth: float = 0.0       # GB/s
    ram_bandwidth: float = 45.0
    os: str = "linux"

    @property
    def usable_ram(self) -> float:
        return max(0.0, self.ram_gb - OS_RESERVE_GB)

    @property
    def usable_vram(self) -> float:
        if self.backend == "cpu":
            return 0.0
        return self.ram_gb * APPLE_GPU_SHARE if self.unified else max(0.0, self.vram_gb * 0.95)


def kv_cache_bytes(arch: dict | None, context: int, kv_bytes: float = KV_BYTES) -> float:
    if not arch:
        return 0.0
    window = arch.get("sliding_window") or context
    return kv_bytes * (arch["kv_full_elements"] * context + arch["kv_window_elements"] * min(context, window))


def estimate_memory(weights: float, arch: dict | None, context: int) -> dict[str, float]:
    kv = kv_cache_bytes(arch, context)
    overhead = OVERHEAD_FIXED + OVERHEAD_RATIO * weights
    return {"weights_gb": weights / GB, "kv_gb": kv / GB, "overhead_gb": overhead / GB, "total_gb": (weights + kv + overhead) / GB}


def compute_fit(need_gb: float, hw: Hardware) -> tuple[str, float]:
    """Return (fit, share of the model held in GPU memory)."""
    v = hw.usable_vram
    if v >= need_gb:
        return "gpu", 1.0
    if hw.unified:
        # One shared pool: spilling past the GPU limit means running on the CPU from the same RAM.
        return ("cpu", 0.0) if hw.usable_ram >= need_gb else ("none", 0.0)
    if v >= 0.15 * need_gb and v + hw.usable_ram >= need_gb:
        return "partial", v / need_gb
    return ("cpu", 0.0) if hw.usable_ram >= need_gb else ("none", 0.0)


def estimate_tps(weights: float, arch: dict | None, params_b: float | None, fit: str, gpu_share: float, hw: Hardware) -> float | None:
    if fit == "none":
        return None
    read = weights / GB
    active = (arch or {}).get("active_parameters_b")
    if (arch or {}).get("moe") and active and params_b:
        # Expert routing and scattered reads cost extra on top of the active share.
        read *= min(1.0, 1.5 * active / params_b)
    gpu_bw = hw.gpu_bandwidth * EFFICIENCY.get(hw.backend, 0.5)
    cpu_bw = hw.ram_bandwidth * EFFICIENCY["cpu"]
    if gpu_share and not gpu_bw:
        gpu_bw = cpu_bw
    seconds = (read * gpu_share / gpu_bw if gpu_share else 0) + read * (1 - gpu_share) / cpu_bw
    return round(min(MAX_TPS, 1 / seconds), 1)


def media_fit(q: dict, hw: Hardware) -> tuple[str, float]:
    """Diffusion and speech pipelines load components in turn, so the largest file sets the floor."""
    biggest = q.get("largest_file_bytes", q["file_size_bytes"]) / GB
    total = q["file_size_bytes"] / GB
    v = hw.usable_vram
    if v >= total * 1.05 + 1.5:
        return "gpu", 1.0
    pool = hw.usable_ram if hw.unified else v + hw.usable_ram
    if v >= biggest * 0.6 + 1.5 and pool >= total + 1.5:  # weights can be streamed from RAM in part
        return "partial", min(1.0, v / total)
    return ("cpu", 0.0) if hw.usable_ram >= total * 1.05 + 1.5 else ("none", 0.0)


def is_media(model: dict) -> bool:
    return model.get("architecture") is None


def catalog_minimums(model: dict, q: dict) -> tuple[float, float]:
    """(VRAM for full GPU use, total RAM for CPU use), used when generating the catalog."""
    if is_media(model):
        total = q["file_size_bytes"] / GB
        return round(q.get("largest_file_bytes", 0) / GB * 1.05 + 1.5, 1), round(total * 1.05 + 1.5 + OS_RESERVE_GB, 1)
    need = estimate_memory(q["file_size_bytes"], model["architecture"], min(DEFAULT_CONTEXT, model["context_length"]))["total_gb"]
    return round(need, 1), round(need + OS_RESERVE_GB, 1)


def evaluate(model: dict, hw: Hardware, context: int = DEFAULT_CONTEXT, quant: str | None = None) -> dict[str, Any]:
    """Evaluate one quantization of a model, or choose the best one when none is named."""
    if quant is None:
        options = [evaluate(model, hw, context, q["name"]) for q in model["quantizations"]]
        # Best fit first; among equal fits prefer the publisher's default, then the smaller file.
        return min(options, key=lambda e: (FITS.index(e["fit"]), e["quantization"] != model["default_quantization"], e["file_size_gb"]))
    q = next(q for q in model["quantizations"] if q["name"] == quant)
    base = {"model_id": model["id"], "name": model["name"], "quantization": quant, "tag": q["tag"], "file_size_gb": round(q["file_size_bytes"] / GB, 2)}
    if is_media(model):
        fit, share = media_fit(q, hw)
        mem = {"weights_gb": q["file_size_bytes"] / GB, "kv_gb": 0.0, "overhead_gb": 1.5, "total_gb": q["file_size_bytes"] / GB + 1.5}
        tps, ctx = None, None
    else:
        ctx = min(context, model["context_length"])
        mem = estimate_memory(q["file_size_bytes"], model["architecture"], ctx)
        fit, share = compute_fit(mem["total_gb"], hw)
        tps = estimate_tps(q["file_size_bytes"], model["architecture"], model["parameters_b"], fit, share, hw)
        if "embeddings" in model["capabilities"]:
            tps = None  # generation speed is meaningless for embedding models
    return {**base, "context": ctx, "memory": {k: round(v, 2) for k, v in mem.items()}, "fit": fit, "fit_label": FIT_LABEL[fit],
            "gpu_share": round(share, 2), "estimated_tps": tps, "is_estimate": True}


# purpose -> (required tag, minimum tokens/sec to feel smooth, context used, label)
PURPOSES = {
    "chat": ("chat", 15, 8192, "Everyday chat"),
    "coding": ("coding", 20, 16384, "Coding"),
    "agents": ("agents", 25, 32768, "Agentic AI"),
    "vision": ("vision", 15, 8192, "Understanding images"),
    "rag": ("embeddings", 0, 2048, "Search your documents (RAG)"),
    "image": ("image-gen", 0, 0, "Image generation"),
    "video": ("video-gen", 0, 0, "Video generation"),
    "speech_in": ("speech-to-text", 0, 0, "Speech to text"),
    "speech_out": ("text-to-speech", 0, 0, "Text to speech"),
}


MIN_PARAMS_B = {"agents": 7.0, "coding": 7.0}   # below this, tool use and code are unreliable
INSTALLABLE = {"ollama", "lmstudio", "llama.cpp", "koboldcpp", "comfyui"}


def rank_score(model: dict, e: dict, smooth: float, purpose: str = "chat") -> float:
    """Transparent heuristic, not a benchmark: bigger and newer is better, but only while it stays usable."""
    if e["fit"] == "none":
        return -1.0
    params = model["parameters_b"] or e["file_size_gb"]
    if not is_media(model) and params:
        bits = e["memory"]["weights_gb"] * 8 / params
        params *= min(1.0, bits / 4)     # very low-bit files lose quality, so count them as smaller
    size = log2(1 + params)
    score = 10 * size + 8 * (model["release_year"] - 2024)
    score *= {"gpu": 1.0, "partial": 0.75, "cpu": 0.6}[e["fit"]]
    if smooth and e["estimated_tps"] is not None:
        score *= min(1.0, e["estimated_tps"] / smooth) ** 1.5
    if (model["parameters_b"] or 99) < MIN_PARAMS_B.get(purpose, 0):
        score *= 0.5
    if not INSTALLABLE & set(model["runtimes"]):
        score *= 0.7                     # needs a manual Python setup
    if purpose.startswith("speech") and e["fit"] == "cpu" and e["memory"]["total_gb"] >= 4:
        score *= 0.5                     # large speech models lag behind real time on a CPU
    return round(score, 2)


def recommend(models: list[dict], hw: Hardware, purpose: str) -> dict[str, Any]:
    tag, smooth, ctx, label = PURPOSES[purpose]
    ranked = []
    for m in models:
        if tag not in m["capabilities"]:
            continue
        e = evaluate(m, hw, ctx or DEFAULT_CONTEXT)
        s = rank_score(m, e, smooth, purpose)
        if s >= 0:
            ranked.append((s, m, e))
    ranked.sort(key=lambda x: -x[0])
    if not ranked:
        return {"purpose": purpose, "label": label, "rating": "Unsupported", "reason": "No model in the catalog fits this machine's memory.", "best": None, "alternatives": []}
    score, m, e = ranked[0]
    rating, reason = rate(m, e, purpose, smooth, hw)
    if rating == "Unsupported":
        return {"purpose": purpose, "label": label, "rating": rating, "reason": reason, "best": None, "alternatives": []}
    pack = lambda s, m, e: {**e, "score": s, "license": m["license"], "parameters_b": m["parameters_b"], "source_url": m["source_url"], "runtimes": m["runtimes"]}
    return {"purpose": purpose, "label": label, "rating": rating, "reason": reason, "best": pack(score, m, e),
            "why": explain(m, e, hw, smooth), "alternatives": [pack(*r) for r in ranked[1:4]]}


def rate(model: dict, e: dict, purpose: str, smooth: float, hw: Hardware) -> tuple[str, str]:
    if e["fit"] == "none":
        return "Unsupported", "Needs more memory than this machine has."
    if purpose in ("image", "video"):
        if e["fit"] == "gpu" and purpose == "image":
            return "Smooth", f"{model['name']} fits entirely in GPU memory."
        if e["fit"] == "gpu":
            return "Slow", f"{model['name']} fits on the GPU, but each clip still takes minutes."
        if e["fit"] == "partial":
            return "Slow", f"{model['name']} runs by moving parts between GPU memory and RAM."
        return "Unsupported", f"{'Video' if purpose == 'video' else 'Image'} models are impractical without enough GPU memory."
    if not smooth:
        light = e["memory"]["total_gb"] < 4
        ok = e["fit"] == "gpu" or light
        return ("Smooth", f"{model['name']} is small enough to run comfortably here.") if ok else ("Slow", f"{model['name']} runs without full GPU acceleration.")
    tps = e["estimated_tps"] or 0
    where = {"gpu": "on the GPU", "partial": "split between GPU and RAM", "cpu": "on the CPU"}[e["fit"]]
    if tps >= smooth and (model["parameters_b"] or 99) < MIN_PARAMS_B.get(purpose, 0):
        return "Slow", f"Only small models run fast here ({model['name']}, about {tps:.0f} tokens/s), and they make more mistakes at this."
    if tps >= smooth:
        return "Smooth", f"{model['name']} at about {tps:.0f} tokens/s {where} (estimate)."
    return "Slow", f"About {tps:.0f} tokens/s {where} (estimate); {smooth}+ feels smooth for this."


def explain(model: dict, e: dict, hw: Hardware, smooth: float) -> list[str]:
    mem = e["memory"]
    pool = "unified memory the GPU can use" if hw.unified else "usable GPU memory"
    out = []
    if is_media(model):
        out.append(f"Its files total {mem['weights_gb']:.1f} GB.")
    else:
        out.append(f"Needs about {mem['total_gb']:.1f} GB: {mem['weights_gb']:.1f} weights, {mem['kv_gb']:.1f} for a {e['context']:,}-token context, {mem['overhead_gb']:.1f} overhead.")
    if hw.usable_vram:
        out.append(f"This machine has {hw.usable_vram:.1f} GB of {pool}, so it is rated: {e['fit_label']}.")
    else:
        out.append(f"No supported GPU was found, so it uses the {hw.usable_ram:.1f} GB of RAM left after the operating system.")
    if e["estimated_tps"] is not None:
        bw = hw.gpu_bandwidth if e["fit"] in ("gpu", "partial") else hw.ram_bandwidth
        out.append(f"Speed is estimated from about {bw:.0f} GB/s memory bandwidth.")
    out.append("Among models that fit, larger and newer ones rank higher unless they become too slow. This is a heuristic, not a benchmark.")
    return out


CAPABILITY_ROWS = [("agents", "Agentic AI"), ("image", "Image"), ("video", "Video"), ("voice", "Voice"), ("coding", "Coding"), ("rag", "RAG")]


def capability_matrix(models: list[dict], hw: Hardware) -> list[dict]:
    rows = []
    for key, label in CAPABILITY_ROWS:
        if key == "voice":
            parts = [recommend(models, hw, "speech_in"), recommend(models, hw, "speech_out")]
            order = ["Unsupported", "Slow", "Smooth"]
            worst = min(parts, key=lambda r: order.index(r["rating"]))
            names = " + ".join(p["best"]["name"] for p in parts if p["best"])
            reason = f"{names} fit comfortably." if worst["rating"] == "Smooth" else worst["reason"]
            rows.append({"key": key, "label": label, "rating": worst["rating"], "reason": reason})
        else:
            r = recommend(models, hw, key)
            rows.append({"key": key, "label": label, "rating": r["rating"], "reason": r["reason"]})
    return rows


def rank_runtimes(runtimes: list[dict], hw: Hardware) -> list[dict]:
    out = []
    for r in runtimes:
        backends = r["platforms"].get(hw.os, [])
        f = r["features"]
        if not backends:
            out.append({"id": r["id"], "score": 0, "badge": "Not supported", "accelerated": False, "reasons": [f"No native {hw.os} support listed."]})
            continue
        fast = hw.backend != "cpu" and hw.backend in backends
        reasons, score = [], 10 * r["ease"]
        if fast:
            score += 30
            reasons.append(f"Uses your GPU through {BACKEND_NAME[hw.backend]}.")
        elif "cpu" in backends:
            reasons.append("Runs on the CPU here." if hw.backend == "cpu" else "Does not list your GPU backend, so it would use the CPU.")
        else:
            out.append({"id": r["id"], "score": 5, "badge": "Not supported", "accelerated": False, "reasons": ["Needs a GPU backend this machine does not have."]})
            continue
        score += 5 * sum(bool(f[k]) for k in ("chat", "tools", "vision", "embeddings")) + 2 * sum(bool(f[k]) for k in ("image", "video", "voice"))
        if r["install"].get(hw.os):
            score += 8
            reasons.append("Can be installed from this app.")
        if r["ease"] >= 4:
            reasons.append("Easy to set up.")
        if f["tools"]:
            reasons.append("Supports tool calling for agents.")
        out.append({"id": r["id"], "score": score, "badge": "Great match" if (fast or hw.backend == "cpu") and r["ease"] >= 3 else "Compatible", "accelerated": fast, "reasons": reasons})
    return sorted(out, key=lambda x: -x["score"])


def context_table(weights: float, arch: dict | None, max_context: int, hw: Hardware, params_b: float | None = None) -> list[dict]:
    """Memory at a range of context sizes, for the token-limit view."""
    sizes = [c for c in (2048, 4096, 8192, 16384, 32768, 65536, 131072, 262144, 524288, 1048576) if c < max_context] + [max_context]
    rows = []
    for c in sizes:
        mem = estimate_memory(weights, arch, c)
        fit, _ = compute_fit(mem["total_gb"], hw)
        rows.append({"context": c, "kv_gb": round(mem["kv_gb"], 2), "total_gb": round(mem["total_gb"], 2), "fit": fit, "fit_label": FIT_LABEL[fit]})
    return rows


def hardware_dict(hw: Hardware) -> dict:
    return {**asdict(hw), "usable_vram_gb": round(hw.usable_vram, 1), "usable_ram_gb": round(hw.usable_ram, 1)}
