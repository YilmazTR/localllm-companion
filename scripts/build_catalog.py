"""Rebuild catalog/models.json from live registry metadata.

Facts (sizes, digests, layer counts, context, licences) are read from the Ollama registry and
the Hugging Face API. Editorial choices (which models, purpose tags) live in the tables below.

    python scripts/build_catalog.py
"""
from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import json
import pathlib
import re
import struct

import httpx

ROOT = pathlib.Path(__file__).resolve().parents[1]
REG = "https://registry.ollama.ai/v2/library"
ACCEPT = {"Accept": "application/vnd.docker.distribution.manifest.v2+json"}
client = httpx.Client(follow_redirects=True, timeout=60, headers={"User-Agent": "localllm-companion-catalog"})

# (library name, default tag, display name, purposes). Vision/tools come from the library page.
OLLAMA = [
    ("lfm3", "1.7b", "LFM3 1.7B", ["chat"]),
    ("llama3.2", "3b", "Llama 3.2 3B", ["chat"]),
    ("granite4", "3b", "Granite 4 3B", ["chat"]),
    ("phi4-mini", "3.8b", "Phi-4 Mini 3.8B", ["chat"]),
    ("gemma4", "e2b", "Gemma 4 E2B", ["chat"]),
    ("gemma4", "e4b", "Gemma 4 E4B", ["chat"]),
    ("gemma4", "12b", "Gemma 4 12B", ["chat", "coding"]),
    ("gemma4", "26b", "Gemma 4 26B MoE", ["chat", "coding"]),
    ("gemma4", "31b", "Gemma 4 31B", ["chat", "coding"]),
    ("bonsai-2", "4b", "Bonsai 2 4B", ["chat"]),
    ("bonsai-2", "9b", "Bonsai 2 9B", ["chat"]),
    ("bonsai-2", "27b", "Bonsai 2 27B", ["chat", "coding"]),
    ("gpt-oss", "20b", "gpt-oss 20B", ["chat", "coding"]),
    ("gpt-oss", "120b", "gpt-oss 120B", ["chat", "coding"]),
    ("devstral-small-2", "24b", "Devstral Small 2 24B", ["coding"]),
    ("inkling-2-mini", "26b-a5b-iq4_NL", "Inkling 2 Mini 26B MoE", ["chat", "coding"]),
    ("qwen3.8", "27b", "Qwen 3.8 27B", ["chat", "coding"]),
    ("muse-glimmer-1.5", "30b", "Muse Glimmer 1.5 30B", ["chat", "coding"]),
    ("qwen3-coder", "30b", "Qwen3 Coder 30B MoE", ["coding"]),
    ("flint-1.1", "40b-a2b-q4_K_M", "Flint 1.1 40B MoE", ["coding"]),
    ("qwen4", "35b-a3b-q4_K_M", "Qwen 4 35B MoE", ["chat", "coding"]),
    ("mistral-5-nano", "95b-a7b-q4_K_M", "Mistral 5 Nano 95B MoE", ["chat", "coding"]),
    ("nomic-embed-text", "v1.5", "Nomic Embed Text v1.5", ["embeddings"]),
    ("embeddinggemma", "300m", "EmbeddingGemma 300M", ["embeddings"]),
    ("bge-m3", "567m", "BGE-M3", ["embeddings"]),
    ("qwen3-embedding", "0.6b", "Qwen3 Embedding 0.6B", ["embeddings"]),
    ("embeddinggemma-2", "740m", "EmbeddingGemma 2 740M", ["embeddings"]),
]

# repo -> (id, name, family, tags, params, runtimes, {quant: [files loaded together]}, speed class)
HF = [
    ("Comfy-Org/z_image_turbo", "z-image-turbo", "Z-Image Turbo", "z-image", ["image-gen"], None, ["comfyui"], {
        "NVFP4": ["split_files/diffusion_models/z_image_turbo_nvfp4.safetensors", "split_files/text_encoders/qwen_3_4b_fp4_mixed.safetensors", "split_files/vae/ae.safetensors"],
        "INT8": ["split_files/diffusion_models/z_image_turbo_int8_convrot.safetensors", "split_files/text_encoders/qwen_3_4b_fp8_mixed.safetensors", "split_files/vae/ae.safetensors"],
        "BF16": ["split_files/diffusion_models/z_image_turbo_bf16.safetensors", "split_files/text_encoders/qwen_3_4b.safetensors", "split_files/vae/ae.safetensors"]}),
    ("Comfy-Org/flux1-schnell", "flux1-schnell", "FLUX.1 schnell", "flux", ["image-gen"], None, ["comfyui"], {
        "FP8": ["flux1-schnell-fp8.safetensors"]}),
    ("Comfy-Org/Krea-2", "krea-2-turbo", "Krea 2 Turbo", "krea", ["image-gen"], None, ["comfyui"], {
        "NVFP4": ["diffusion_models/krea2_turbo_nvfp4.safetensors", "text_encoders/qwen3vl_4b_int8_convrot.safetensors"],
        "FP8": ["diffusion_models/krea2_turbo_fp8_scaled.safetensors", "text_encoders/qwen3vl_4b_fp8_scaled.safetensors"]}),
    ("Comfy-Org/Wan-2.2", "wan2.2-ti2v-5b", "Wan 2.2 TI2V 5B", "wan", ["video-gen"], 5.0, ["comfyui"], {
        "FP16": [r"re:diffusion_models/wan2\.2_ti2v_5B_fp16\.safetensors$", r"re:text_encoders/umt5_xxl_fp8.*\.safetensors$", r"re:vae/wan2\.2_vae\.safetensors$"]}),
    ("Lightricks/LTX-2.5", "ltx-2.5-22b-distilled", "LTX 2.5 22B Distilled", "ltx", ["video-gen"], 22.0, ["comfyui"], {
        "NVFP4": ["diffusion_models/ltx-2.5-22b-distilled-transformer-nvfp4.safetensors", "text_encoders/gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors", "vae/ltx-2.5-video-vae-bf16.safetensors", "vae/ltx-2.5-audio-vae-bf16.safetensors"]}),
    ("ggerganov/whisper.cpp", "whisper-small", "Whisper Small", "whisper", ["speech-to-text"], 0.244, ["whisper.cpp", "koboldcpp"], {"F16": ["ggml-small.bin"]}),
    ("ggerganov/whisper.cpp", "whisper-large-v3-turbo", "Whisper Large v3 Turbo", "whisper", ["speech-to-text"], 0.809, ["whisper.cpp", "koboldcpp"], {
        "Q5_0": ["ggml-large-v3-turbo-q5_0.bin"], "F16": ["ggml-large-v3-turbo.bin"]}),
    ("CohereLabs/cohere-transcribe-2.0-nano", "cohere-transcribe-2-nano", "Cohere Transcribe 2.0 Nano", "cohere-transcribe", ["speech-to-text"], None, ["transformers"], {"BF16": ["model.safetensors"]}),
    ("hexgrad/Kokoro-82M", "kokoro-82m", "Kokoro 82M", "kokoro", ["text-to-speech"], 0.082, ["python"], {"F32": ["kokoro-v1_0.pth"]}),
    ("openbmb/VoxCPM2", "voxcpm2", "VoxCPM 2", "voxcpm", ["text-to-speech"], None, ["python"], {"BF16": ["model.safetensors", "audiovae.pth"]}),
]

FT = "BHiIfB"
SCALAR = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}


class NeedMore(Exception):
    pass


class Reader:
    """Minimal GGUF metadata reader; stops at the first tokenizer key (large arrays)."""

    def __init__(self, data: bytes):
        self.d, self.p = data, 0

    def take(self, n: int) -> bytes:
        if self.p + n > len(self.d):
            raise NeedMore
        out = self.d[self.p:self.p + n]
        self.p += n
        return out

    def num(self, fmt: str):
        return struct.unpack("<" + fmt, self.take(struct.calcsize("<" + fmt)))[0]

    def string(self) -> str:
        return self.take(self.num("Q")).decode("utf8", "replace")

    def value(self, t: int):
        if t == 8:
            return self.string()
        if t == 9:
            et, n = self.num("I"), self.num("Q")
            return [self.value(et) for _ in range(n)]
        return self.num(SCALAR[t])


def gguf_meta(url: str) -> dict:
    data, size = b"", 1 << 20
    data = client.get(url, headers={"Range": f"bytes=0-{size - 1}"}).content[:size]
    r, meta = Reader(data), {}
    if r.take(4) != b"GGUF":
        return {}
    r.num("I"); r.num("Q")
    n = r.num("Q")
    try:
        for _ in range(n):
            k = r.string(); t = r.num("I")
            meta[k] = r.value(t)
    except NeedMore:
        pass
    return meta


def manifest(name: str, tag: str):
    r = client.get(f"{REG}/{name}/manifests/{tag}", headers=ACCEPT)
    r.raise_for_status()
    return r.json(), __import__("hashlib").sha256(r.content).hexdigest()


def quant_of(cfg: dict) -> str:
    return cfg.get("file_type") or "unknown"


def license_name(text: str) -> str:
    for pat, name in [(r"Apache License", "Apache-2.0"), (r"\bMIT License", "MIT"), (r"Gemma Terms", "Gemma Terms"),
                      (r"LLAMA 3\.2 COMMUNITY", "Llama 3.2 Community"), (r"LFM Open License", "LFM Open License")]:
        if re.search(pat, text, re.I):
            return name
    first = next((ln.strip(" #*") for ln in text.splitlines() if ln.strip()), "See model page")
    return first[:60]


YEAR = {"llama3.2": 2024, "nomic-embed-text": 2024, "bge-m3": 2024, "granite4": 2025, "phi4-mini": 2025, "gpt-oss": 2025,
        "devstral-small-2": 2025, "qwen3-coder": 2025, "embeddinggemma": 2025, "qwen3-embedding": 2025}
# Active parameters (billions) for mixture-of-experts models, from each model's own name or page.
ACTIVE = {"gemma4:26b": 4, "gpt-oss:20b": 3.6, "gpt-oss:120b": 5.1, "inkling-2-mini:26b": 5.4, "qwen3-coder:30b": 3,
          "flint-1.1:40b": 2.5, "qwen4:35b": 3, "mistral-5-nano:95b": 6.7}


def page_context(page: str) -> int | None:
    m = re.search(r"([\d.]+)([KM]) context window", page)
    return int(float(m[1]) * (1024 if m[2] == "K" else 1024 * 1024)) if m else None


def kv_shape(a, meta, arch, name, base) -> dict:
    """Collapse per-layer attention metadata into two numbers: KV elements per token for
    full-attention layers and for sliding-window layers. Hybrid layers without attention count 0."""
    layers = a("block_count") or 0
    heads = a("attention.head_count") or 0
    hlist = heads if isinstance(heads, list) else [heads] * layers
    hmax = max(hlist or [0])
    kv = a("attention.head_count_kv", heads)
    kvl = kv if isinstance(kv, list) else [kv] * layers
    dim = a("embedding_length") or 0
    k = a("attention.key_length") or (dim // hmax if hmax else 0)
    v = a("attention.value_length") or k
    ks, vs = a("attention.key_length_swa") or k, a("attention.value_length_swa") or v
    win, pat = a("attention.sliding_window"), a("attention.sliding_window_pattern")
    every = a("full_attention_interval")
    own = layers - (a("attention.shared_kv_layers") or 0)
    full = swa = 0
    for i in range(layers):
        h = kvl[i] or 0
        if i >= own or (every and (i + 1) % every != 0):
            continue
        if win and isinstance(pat, list) and pat[i]:
            swa += h * (ks + vs)
        else:
            full += h * (k + v)
    return {"layers": layers, "kv_full_elements": full, "kv_window_elements": swa, "sliding_window": win if swa else None,
            "moe": bool(a("expert_count")), "active_parameters_b": ACTIVE.get(f"{name}:{base}")}


def build_ollama(entry):
    name, tag, display, purposes = entry
    m, digest = manifest(name, tag)
    cfg = client.get(f"{REG}/{name}/blobs/{m['config']['digest']}").json()
    size = sum(x["size"] for x in m["layers"])
    ml = next(x for x in m["layers"] if x["mediaType"].endswith("image.model"))
    meta = gguf_meta(f"{REG}/{name}/blobs/{ml['digest']}")
    arch = meta.get("general.architecture", cfg.get("model_family", name))
    a = lambda k, d=None: meta.get(f"{arch}.{k}", d)
    page = client.get(f"https://ollama.com/library/{name}").text
    badges = set(re.findall(r"text-indigo-600[^>]*>(\w+)<", page))
    lic = next((x for x in m["layers"] if x["mediaType"].endswith("image.license")), None)
    licence = license_name(client.get(f"{REG}/{name}/blobs/{lic['digest']}").text) if lic else "See model page"
    caps = list(purposes)
    if "vision" in badges and "embeddings" not in caps:
        caps.append("vision")
    if "tools" in badges and "embeddings" not in caps:
        caps.append("agents")
    tags_html = client.get(f"https://ollama.com/library/{name}/tags").text
    all_tags = sorted(set(re.findall(rf"/library/{re.escape(name)}:([^\"]+)\"", tags_html)))
    base = tag.split("-")[0]
    quants = {quant_of(cfg): {"tag": f"{name}:{tag}", "file_size_bytes": size}}
    for t in all_tags:
        q = re.search(r"(q8_0|q4_K_M|fp16|gguf-bf16|it-bf16)$", t)
        if not (t.startswith(base + "-") and q) or re.search(r"mtp|coding|base|text", t):
            continue
        label = {"q8_0": "Q8_0", "q4_K_M": "Q4_K_M", "fp16": "F16"}.get(q[1], "BF16")
        if label in quants:
            continue
        try:
            mm, _ = manifest(name, t)
            quants[label] = {"tag": f"{name}:{t}", "file_size_bytes": sum(x["size"] for x in mm["layers"])}
        except Exception:
            pass
    params = meta.get("general.parameter_count")
    if not params:
        s = cfg.get("model_type", "")
        mm = re.match(r"([\d.]+)([BM])", s)
        params = float(mm[1]) * (1e9 if mm[2] == "B" else 1e6) if mm else None
    return {
        "id": f"{name}-{base}".replace(":", "-"), "name": display, "family": arch, "source": "ollama",
        "source_url": f"https://ollama.com/library/{name}", "runtimes": ["ollama"],
        "parameters_b": round(params / 1e9, 3) if params else None,
        "context_length": a("context_length") or page_context(page) or 2048, "license": licence, "capabilities": caps,
        "architecture": kv_shape(a, meta, arch, name, base),
        "release_year": YEAR.get(name, 2026),
        "_raw": {k: v for k, v in meta.items() if not isinstance(v, list) and not k.startswith("tokenizer") and len(str(v)) < 60},
        "digest": digest,
        "quantizations": [{"name": k, **v} for k, v in sorted(quants.items(), key=lambda kv: kv[1]["file_size_bytes"])],
        "default_quantization": quant_of(cfg),
    }


def build_hf(e):
    repo, mid, name, family, tags, params, runtimes, quants = e
    d = client.get(f"https://huggingface.co/api/models/{repo}?blobs=true").json()
    sizes = {s["rfilename"]: s.get("size") or 0 for s in d["siblings"]}
    out = []
    for q, files in quants.items():
        total, picked = 0, []
        for f in files:
            hit = f if f in sizes else next((k for k in sizes if f.startswith("re:") and re.search(f[3:], k)), None)
            if not hit:
                raise SystemExit(f"{repo}: no file for {f}")
            total += sizes[hit]; picked.append(hit)
        out.append({"name": q, "tag": repo, "file_size_bytes": total, "largest_file_bytes": max(sizes[p] for p in picked), "files": picked})
    card = d.get("cardData") or {}
    lic = card.get("license_name") or next((t[8:] for t in d["tags"] if t.startswith("license:")), "See model page")
    st = (d.get("safetensors") or {}).get("total")
    return {"id": mid, "name": name, "family": family, "source": "huggingface", "source_url": f"https://huggingface.co/{repo}",
            "runtimes": runtimes, "parameters_b": params or (round(st / 1e9, 3) if st else None), "context_length": None,
            "license": lic, "capabilities": tags, "architecture": None, "release_year": int(d["createdAt"][:4]), "digest": d["sha"],
            "quantizations": out, "default_quantization": out[0]["name"]}


def main():
    with cf.ThreadPoolExecutor(6) as ex:
        def safe(f, e):
            try:
                return f(e)
            except Exception as err:
                print("SKIPPED", e[0], e[1], repr(err)[:160]); return None
        models = [m for m in ex.map(lambda e: safe(build_ollama, e), OLLAMA) if m] + [m for m in ex.map(lambda e: safe(build_hf, e), HF) if m]
    raw = {m["id"]: m.pop("_raw", None) for m in models}
    pathlib.Path("/tmp/raw_meta.json").write_text(json.dumps(raw, indent=1))
    finalize(models)
    out = {"$schema": "./schema/models.schema.json", "schema_version": 1, "catalog_version": dt.date.today().strftime("%Y.%m.%d"),
           "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "models": models}
    (ROOT / "catalog/models.json").write_text(json.dumps(out, indent=2) + "\n")


def finalize(models):
    """Derive minimum memory with the app's own scoring formula so the two never disagree."""
    import sys
    sys.path.insert(0, str(ROOT / "sidecar"))
    from companion import scoring
    for m in models:
        for q in m["quantizations"]:
            q["min_vram_gb"], q["min_ram_gb"] = scoring.catalog_minimums(m, q)


if __name__ == "__main__":
    main()
