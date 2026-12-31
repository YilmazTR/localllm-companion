import pytest
from companion import hardware, scoring as s
from companion.catalog import Catalog

ARCH = {"layers": 32, "kv_full_elements": 32 * 8 * 128 * 2, "kv_window_elements": 0, "sliding_window": None, "moe": False, "active_parameters_b": None}
MODELS = Catalog().models["models"]
HW = {m["id"]: hardware.to_scoring(m) for m in hardware.MOCKS}


def model(size_gb=5.0, arch=ARCH, **kw):
    return {"id": "x", "name": "X", "capabilities": ["chat"], "architecture": arch, "context_length": 131072, "parameters_b": 8.0, "release_year": 2026, "license": "MIT",
            "source_url": "https://x", "runtimes": ["ollama"], "default_quantization": "Q4", "quantizations": [{"name": "Q4", "tag": "x:q4", "file_size_bytes": int(size_gb * 1e9)}], **kw}


def test_kv_cache_matches_llama3_8b_by_hand():
    # 32 layers * 8 KV heads * 128 dim * (K+V) * 2 bytes * 8192 tokens = exactly 1 GiB
    assert s.kv_cache_bytes(ARCH, 8192) == 1024 ** 3


def test_kv_scales_linearly_and_sliding_window_caps():
    assert s.kv_cache_bytes(ARCH, 16384) == 2 * s.kv_cache_bytes(ARCH, 8192)
    win = {**ARCH, "kv_full_elements": 0, "kv_window_elements": 100, "sliding_window": 1024}
    assert s.kv_cache_bytes(win, 1024) == s.kv_cache_bytes(win, 100_000)


def test_memory_total_is_sum():
    m = s.estimate_memory(5e9, ARCH, 8192)
    assert m["total_gb"] == pytest.approx(m["weights_gb"] + m["kv_gb"] + m["overhead_gb"])


@pytest.mark.parametrize("need,hw,fit", [
    (10, s.Hardware(32, 12, "cuda"), "gpu"),
    (20, s.Hardware(32, 12, "cuda"), "partial"),
    (90, s.Hardware(32, 12, "cuda"), "none"),
    (10, s.Hardware(32), "cpu"),
    (10, s.Hardware(8), "none"),
    (20, s.Hardware(32, 1, "cuda"), "cpu"),            # too little VRAM to be worth offloading
    (26, s.Hardware(36, 36, "metal", unified=True), "gpu"),
    (30, s.Hardware(36, 36, "metal", unified=True), "cpu"),
    (34, s.Hardware(36, 36, "metal", unified=True), "none"),
])
def test_fit(need, hw, fit):
    assert s.compute_fit(need, hw)[0] == fit


def test_vram_is_ignored_without_a_backend():
    assert s.Hardware(16, 8, "cpu").usable_vram == 0


def test_speed_follows_bandwidth_and_offload():
    hw = s.Hardware(64, 24, "cuda", gpu_bandwidth=1000, ram_bandwidth=50)
    full = s.estimate_tps(10e9, ARCH, 8, "gpu", 1.0, hw)
    half = s.estimate_tps(10e9, ARCH, 8, "partial", 0.5, hw)
    cpu = s.estimate_tps(10e9, ARCH, 8, "cpu", 0.0, hw)
    assert full == 65.0 and cpu == 2.8 and cpu < half < full
    assert s.estimate_tps(10e9, ARCH, 8, "none", 0, hw) is None


def test_moe_is_faster_than_dense_of_same_size():
    hw = s.Hardware(64, 24, "cuda", gpu_bandwidth=1000)
    moe = {**ARCH, "moe": True, "active_parameters_b": 3}
    assert s.estimate_tps(18e9, moe, 30, "gpu", 1, hw) > 3 * s.estimate_tps(18e9, ARCH, 30, "gpu", 1, hw)


def test_context_is_clamped_to_model_limit():
    assert s.evaluate(model(context_length=2048), HW["rtx-4090"], 32768)["context"] == 2048


def test_quant_choice_prefers_fit_then_default():
    m = model(quantizations=[{"name": "Q4", "tag": "a", "file_size_bytes": int(5e9)}, {"name": "Q8", "tag": "b", "file_size_bytes": int(9e9)}, {"name": "F16", "tag": "c", "file_size_bytes": int(16e9)}], default_quantization="Q8")
    assert s.evaluate(m, HW["rtx-4090"])["quantization"] == "Q8"
    assert s.evaluate(m, s.Hardware(32, 8, "cuda", gpu_bandwidth=300))["quantization"] == "Q4"


def test_all_results_are_labelled_estimates():
    assert all(s.evaluate(m, HW["rtx-4070"])["is_estimate"] for m in MODELS)


@pytest.mark.parametrize("pid", list(HW))
def test_every_profile_gets_ratings_with_reasons(pid):
    rows = s.capability_matrix(MODELS, HW[pid])
    assert [r["key"] for r in rows] == ["agents", "image", "video", "voice", "coding", "rag"]
    assert all(r["rating"] in ("Smooth", "Slow", "Unsupported") and r["reason"] and "\n" not in r["reason"] for r in rows)
    for p in s.PURPOSES:
        best = s.recommend(MODELS, HW[pid], p)["best"]
        assert best is None or best["fit"] != "none"


def test_profile_expectations():
    big = {r["key"]: r["rating"] for r in s.capability_matrix(MODELS, HW["rtx-4090"])}
    small = {r["key"]: r["rating"] for r in s.capability_matrix(MODELS, HW["laptop-8gb"])}
    assert big["coding"] == big["agents"] == big["image"] == "Smooth"
    assert small["image"] == small["video"] == "Unsupported"
    assert s.recommend(MODELS, HW["laptop-8gb"], "chat")["best"]["memory"]["total_gb"] <= 5
    chat = lambda p: s.recommend(MODELS, HW[p], "chat")["best"]["parameters_b"]
    assert chat("rtx-4090") > chat("laptop-8gb")


def test_runtime_ranking_respects_platform():
    rts = Catalog().runtimes["runtimes"]
    mac = {r["id"]: r for r in s.rank_runtimes(rts, HW["m3-pro-36gb"])}
    assert mac["vllm"]["badge"] == "Not supported" and mac["ollama"]["accelerated"]
    assert s.rank_runtimes(rts, HW["rtx-4090"])[0]["id"] in ("ollama", "lmstudio")
    assert {r["id"]: r for r in s.rank_runtimes(rts, HW["cpu-only"])}["vllm"]["badge"] == "Not supported"


def test_context_table_grows():
    t = s.context_table(5e9, ARCH, 131072, HW["rtx-4070"])
    assert t[-1]["context"] == 131072 and all(a["total_gb"] < b["total_gb"] for a, b in zip(t, t[1:], strict=False))
