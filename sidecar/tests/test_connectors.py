"""Adapters against recorded answers from Ollama 0.40.26, LM Studio (llmster 0.1.6) and llama.cpp b13719."""
import hashlib
import json

import httpx
import pytest

from companion.catalog import Catalog
from companion.connectors import ConnectorError
from companion.connectors.llamacpp import LlamaCppConnector, parse_metrics
from companion.connectors.lmstudio import LMStudioConnector
from companion.connectors.ollama import OllamaConnector, arch_from_info, manifest_url
from companion.manage import machine_fit, params_b
from companion.scoring import Hardware

RT = {r["id"]: r for r in Catalog().runtimes["runtimes"]}


def fake(cls, rid, routes):
    """routes: {"METHOD /path": (status, body) | callable(request)}"""
    def handler(req: httpx.Request) -> httpx.Response:
        hit = routes.get(f"{req.method} {req.url.path}")
        if hit is None:
            return httpx.Response(404, json={"error": "not found"})
        if callable(hit):
            return hit(req)
        status, body = hit
        return httpx.Response(status, text=body) if isinstance(body, str) else httpx.Response(status, json=body)
    return cls(RT[rid], "127.0.0.1", 1, transport=httpx.MockTransport(handler))


TAGS = {"models": [{"name": "granite4:350m", "size": 708458314, "digest": "ab" * 32, "modified_at": "2026-12-31T17:24:24Z",
                    "details": {"format": "gguf", "family": "granite", "parameter_size": "352.38M", "quantization_level": "BF16", "context_length": 32768}, "capabilities": ["completion", "tools"]}]}
SHOW = {"licenses": ["Apache License"], "template": "{{ .Prompt }}", "parameters": 'num_predict 512\nstop "<|end|>"\nstop "x"', "capabilities": ["completion", "tools"], "serving_context_length": 4096,
        "model_info": {"general.architecture": "granite", "general.parameter_count": 352379904, "granite.block_count": 28, "granite.attention.head_count": 16, "granite.attention.head_count_kv": [4] * 28,
                       "granite.embedding_length": 1024, "granite.context_length": 32768}}


async def test_ollama_details_and_limits():
    c = fake(OllamaConnector, "ollama", {"GET /api/tags": (200, TAGS), "GET /api/ps": (200, {"models": []}), "POST /api/show": (200, SHOW), "GET /api/version": (200, {"version": "0.40.26"})})
    assert (await c.health())["version"] == "0.40.26"
    d = await c.model_details("granite4:350m")
    assert d["license"] == "Apache License" and d["limits"]["configured_context"] == 4096 and d["limits"]["max_output"] == 512
    assert d["architecture"]["kv_full_elements"] == 28 * 4 * 128
    fit = machine_fit(d, Hardware(ram_gb=16), 4096)
    assert fit["fit"] == "cpu" and fit["memory"]["kv_gb"] == pytest.approx(0.12, abs=0.01)


async def test_ollama_loaded_context_wins_over_default():
    ps = {"models": [{"name": "granite4:350m", "size": 1, "size_vram": 1, "context_length": 16384, "expires_at": "2026-12-31T18:00:00Z"}]}
    c = fake(OllamaConnector, "ollama", {"GET /api/tags": (200, TAGS), "GET /api/ps": (200, ps), "POST /api/show": (200, SHOW)})
    assert (await c.model_details("granite4:350m"))["limits"]["configured_context"] == 16384
    assert (await c.list_models())[0]["loaded"] is True


def test_manifest_urls():
    base = "https://registry.ollama.ai/v2/"
    assert manifest_url("llama3.2") == base + "library/llama3.2/manifests/latest"
    assert manifest_url("me/thing:q4") == base + "me/thing/manifests/q4"
    assert manifest_url("hf.co/org/repo:Q4_K_M") == "https://hf.co/v2/org/repo/manifests/Q4_K_M"
    for bad in ("evil.example/a/b", "../x", "a/b/c", "x y", "-flag", "a@b"):
        assert manifest_url(bad) is None


@pytest.mark.parametrize("match,state", [(True, "current"), (False, "available")])
async def test_update_check_compares_manifest_digest(match, state):
    body = b'{"schemaVersion":2}'
    c = fake(OllamaConnector, "ollama", {})
    c.registry_transport = httpx.MockTransport(lambda r: httpx.Response(200, content=body))
    digest = hashlib.sha256(body).hexdigest() if match else "0" * 64
    assert (await c.check_update({"id": "a:b", "digest": digest}))["state"] == state


async def test_update_check_offline_and_local_only():
    def boom(r):
        raise httpx.ConnectError("no internet")
    c = fake(OllamaConnector, "ollama", {})
    c.registry_transport = httpx.MockTransport(boom)
    r = await c.check_update({"id": "a:b", "digest": "0"})
    assert r["state"] == "unknown" and "internet" in r["reason"]
    c.registry_transport = httpx.MockTransport(lambda r: httpx.Response(404))
    assert "yourself" in (await c.check_update({"id": "mine", "digest": "0"}))["reason"]


async def test_ollama_pull_sums_layers_and_reports_errors():
    def ok(req):
        rows = [{"status": "pulling manifest"}, {"status": "pulling a", "digest": "a", "total": 100, "completed": 40}, {"status": "pulling b", "digest": "b", "total": 50, "completed": 50}, {"status": "success"}]
        return httpx.Response(200, text="\n".join(map(json.dumps, rows)))
    c = fake(OllamaConnector, "ollama", {"POST /api/pull": ok})
    rows = [x async for x in c.pull("a:b")]
    assert (rows[2]["completed"], rows[2]["total"]) == (90, 150)
    c = fake(OllamaConnector, "ollama", {"POST /api/pull": lambda r: httpx.Response(200, text='{"error":"file does not exist"}')})
    with pytest.raises(ConnectorError, match="does not exist"):
        [x async for x in c.pull("a:b")]
    c = fake(OllamaConnector, "ollama", {"POST /api/pull": lambda r: httpx.Response(200, text='{"status":"pulling manifest"}')})
    with pytest.raises(ConnectorError, match="before it was complete"):
        [x async for x in c.pull("a:b")]
    with pytest.raises(ConnectorError, match="valid model name"):
        [x async for x in c.pull("--bad name")]


LMS = {"models": [{"type": "llm", "publisher": "ggml-org", "key": "smol", "display_name": "Smol", "quantization": {"name": "Q8_0"}, "size_bytes": 365086144, "params_string": "256M", "format": "gguf", "max_context_length": 8192,
                   "loaded_instances": [{"id": "smol:2", "config": {"context_length": 2048}}], "capabilities": {"vision": True, "trained_for_tool_use": False}}]}


async def test_lmstudio_v1_and_v0_fallback():
    unloaded = []
    c = fake(LMStudioConnector, "lmstudio", {"GET /api/v1/models": (200, LMS), "POST /api/v1/models/unload": lambda r: (unloaded.append(json.loads(r.content)), httpx.Response(200, json={}))[1]})
    d = await c.model_details("smol")
    assert d["limits"]["configured_context"] == 2048 and "vision" in d["capabilities"] and d["loaded"]
    await c.unload("smol")
    assert unloaded == [{"instance_id": "smol:2"}]
    v0 = {"data": [{"id": "old", "type": "llm", "arch": "llama", "compatibility_type": "gguf", "quantization": "Q4_K_M", "state": "loaded", "max_context_length": 4096, "loaded_context_length": 1024}]}
    c = fake(LMStudioConnector, "lmstudio", {"GET /api/v0/models": (200, v0)})
    assert (await c.running_models())[0]["context"] == 1024 and (await c.list_models())[0]["quantization"] == "Q4_K_M"


async def test_lmstudio_download_progress(monkeypatch):
    async def no_sleep(_):
        pass
    monkeypatch.setattr("companion.connectors.lmstudio.asyncio.sleep", no_sleep)
    c = fake(LMStudioConnector, "lmstudio", {
        "POST /api/v1/models/download": (200, {"job_id": "j", "status": "downloading", "total_size_bytes": 10}),
        "GET /api/v1/models/download/status/j": (200, {"status": "completed", "total_size_bytes": 10, "downloaded_bytes": 10})})
    assert [x["completed"] async for x in c.pull("smol")] == [0, 10]


SLOTS = [{"id": 0, "id_task": 7, "is_processing": True, "n_prompt_tokens": 52, "n_prompt_tokens_processed": 37, "params": {"n_predict": 300}, "next_token": [{"n_decoded": 15}]}, {"id": 1, "is_processing": False}]
METRICS = "# TYPE llamacpp:requests_deferred gauge\nllamacpp:requests_deferred 2\nllamacpp:requests_processing 1\nllamacpp:prompt_cache_disk_skips_total{reason=\"lora\"} 0\nllamacpp:predicted_tokens_seconds 0\n"


async def test_llamacpp_activity_classic():
    c = fake(LlamaCppConnector, "llama.cpp", {"GET /health": (200, {"status": "ok"}), "GET /v1/models": (200, {"data": [{"id": "/models/a.gguf", "meta": {}}]}), "GET /slots": (200, SLOTS), "GET /metrics": (200, METRICS)})
    a = await c.activity()
    assert a["models"] == ["a.gguf"] and a["queued"] == 2 and (a["slots_busy"], a["slots_total"]) == (1, 2)
    assert a["requests"][0] == {"id": "0-7", "model": "a.gguf", "phase": "generating", "tokens": 15, "prompt_tokens": 52, "prompt_done": 37, "max_tokens": 300}


async def test_llamacpp_router_passes_model_and_leaves_sleeping_models_alone():
    asked = []

    def need_model(body):
        def f(r):
            asked.append(r.url.params.get("model"))
            return httpx.Response(200, json=body) if r.url.params.get("model") else httpx.Response(400, json={"error": {"message": "model name is missing"}})
        return f
    data = {"data": [{"id": "a", "status": {"value": "loaded"}}, {"id": "b", "status": {"value": "sleeping"}}, {"id": "c", "status": {"value": "loading"}}]}
    c = fake(LlamaCppConnector, "llama.cpp", {"GET /health": (200, {"status": "ok"}), "GET /v1/models": (200, data), "GET /slots": need_model(SLOTS), "GET /metrics": (501, {"error": {"message": "off"}})})
    a = await c.activity()
    assert asked == ["a"] and a["loading"] == ["c"] and a["slots_busy"] == 1


async def test_llamacpp_without_metrics_or_slots():
    base = {"GET /health": (200, {"status": "ok"}), "GET /v1/models": (200, {"data": [{"id": "m"}]})}
    off = (501, {"error": {"code": 501, "message": "This server does not support metrics endpoint. Start it with `--metrics`", "type": "not_supported_error"}})
    a = await fake(LlamaCppConnector, "llama.cpp", {**base, "GET /slots": (200, SLOTS), "GET /metrics": off}).activity()
    assert a["queued"] is None and a["sees_tokens"] and "--metrics" in a["note"]
    a = await fake(LlamaCppConnector, "llama.cpp", {**base, "GET /slots": off, "GET /metrics": off}).activity()
    assert not a["sees_requests"] and not a["sees_tokens"]


async def test_llamacpp_loading_and_impostor():
    c = fake(LlamaCppConnector, "llama.cpp", {"GET /health": (503, {"error": {"message": "Loading model"}})})
    assert (await c.health())["message"] == "Loading model" and (await c.activity())["loading"]
    c = fake(LlamaCppConnector, "llama.cpp", {"GET /health": (200, {"ok": True}), "GET /props": (404, {})})
    assert not (await c.health())["ok"]


async def test_auth_and_offline_are_explained():
    h = await fake(LMStudioConnector, "lmstudio", {"GET /api/v1/models": (401, {})}).health()
    assert h["kind"] == "auth" and "API key" in h["message"]

    def boom(r):
        raise httpx.ConnectError("refused")
    h = await fake(OllamaConnector, "ollama", {"GET /api/version": boom}).health()
    assert h["kind"] == "offline" and "not reachable" in h["message"]


def test_metrics_parser_and_params():
    assert parse_metrics(METRICS)["requests_deferred"] == 2
    assert parse_metrics("garbage") == {}
    assert params_b({"parameters": "352M"}) == pytest.approx(0.352) and params_b({"parameters": "7B"}) == 7 and params_b({"parameters": "8x7B"}) is None


def test_sliding_window_layers_are_separated():
    a = arch_from_info({"general.architecture": "g", "g.block_count": 2, "g.attention.head_count": 1, "g.attention.key_length": 8, "g.attention.value_length": 8, "g.attention.sliding_window": 512, "g.attention.sliding_window_pattern": [True, False]})
    assert (a["kv_full_elements"], a["kv_window_elements"], a["sliding_window"]) == (16, 16, 512)
    assert arch_from_info({}) is None
