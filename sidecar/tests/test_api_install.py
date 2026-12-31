import copy
import sys

import httpx
import pytest
from companion import installer as inst
from companion.catalog import Catalog, validate


async def test_auth_and_host_guard(app, client):
    assert (await client.get("/api/ping")).status_code == 200
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as c:
        assert (await c.get("/api/ping")).status_code == 401
        assert (await c.get("/api/ping", headers={"Authorization": "Bearer wrong"})).status_code == 401
    assert (await client.get("/api/ping", headers={"Host": "evil.example"})).status_code == 400


async def test_analysis_for_every_profile(client):
    for p in (await client.get("/api/profiles")).json():
        d = (await client.get("/api/analysis", params={"profile": p["id"]})).json()
        assert len(d["recommendations"]) == 9 and len(d["capabilities"]) == 6 and d["runtimes"]
    assert (await client.get("/api/analysis", params={"profile": "nope"})).status_code == 404


async def test_settings_validation(client):
    s = (await client.get("/api/settings")).json()["settings"]
    assert (await client.put("/api/settings", json={**s, "stall_seconds": 45})).status_code == 200
    assert (await client.get("/api/settings")).json()["settings"]["stall_seconds"] == 45
    for bad in ({"refresh_seconds": 0}, {"catalog_url": "http://evil"}, {"endpoints": [{"runtime_id": "ollama", "host": "http://a/b", "port": 1}]}, {"endpoints": [{"runtime_id": "ollama", "host": "a", "port": 99999}]}):
        assert (await client.put("/api/settings", json={**s, **bad})).status_code == 422


def test_catalog_schema_rejects_bad_data():
    c = Catalog()
    bad = copy.deepcopy(c.runtimes)
    bad["runtimes"][0]["download_url"] = "http://insecure"
    with pytest.raises(Exception, match="does not match"):
        validate("runtimes", bad)
    bad = copy.deepcopy(c.models)
    bad["models"][1]["id"] = bad["models"][0]["id"]
    with pytest.raises(ValueError, match="duplicate"):
        validate("models", bad)


def fake_runtime(argv, verify=None):
    return {"id": "fake", "name": "Fake", "download_url": "https://x", "install": {"linux": {"cli": ["fake"], "steps": [{"type": "run", "argv": argv}], "verify": verify or [sys.executable, "--version"], "uninstall": ["remove fake"]}}}


async def collect(i, jid):
    return [x async for x in i.stream(jid)]


async def test_install_needs_confirmation_and_plan_is_single_use(tmp_path):
    marker = tmp_path / "ran"
    i = inst.Installer()
    plan = i.plan(fake_runtime([sys.executable, "-c", f"open({str(marker)!r},'w'); print('hello')"]), "linux")
    pid = plan["direct"]["plan_id"]
    with pytest.raises(inst.InstallError, match="Confirmation"):
        i.start(pid, False)
    assert not marker.exists()
    out = await collect(i, i.start(pid, True))
    assert marker.exists() and any(x["text"] == "hello" for x in out)
    assert out[-1]["text"] == "succeeded" and out[-1]["uninstall"] == ["remove fake"]
    with pytest.raises(inst.InstallError, match="expired"):
        i.start(pid, True)


async def test_shell_metacharacters_are_not_interpreted(tmp_path):
    marker = tmp_path / "pwned"
    i = inst.Installer()
    plan = i.plan(fake_runtime([sys.executable, "-c", "import sys; print(sys.argv[1])", f"; touch {marker}"]), "linux")
    out = await collect(i, i.start(plan["direct"]["plan_id"], True))
    assert not marker.exists() and any("touch" in x["text"] and x["kind"] == "out" for x in out)


async def test_failure_and_cancel():
    i = inst.Installer()
    p = i.plan(fake_runtime([sys.executable, "-c", "raise SystemExit(3)"]), "linux")
    out = await collect(i, i.start(p["direct"]["plan_id"], True))
    assert out[-1]["text"] == "failed" and "exit code 3" in out[-2]["text"]
    import asyncio
    p = i.plan(fake_runtime([sys.executable, "-c", "import time; time.sleep(60)"]), "linux")
    jid = i.start(p["direct"]["plan_id"], True)
    await asyncio.sleep(0.3)
    i.cancel(jid)
    out = await asyncio.wait_for(collect(i, jid), 5)
    assert out[-1]["text"] == "cancelled"


async def test_checksum_mismatch_never_runs(monkeypatch, tmp_path):
    def handler(req):
        if req.url.host == "api.github.com":
            return httpx.Response(200, json={"assets": [{"name": "install.sh", "digest": "sha256:" + "0" * 64}]})
        return httpx.Response(200, content=b"touch /tmp/should-not-run")
    real = httpx.AsyncClient
    monkeypatch.setattr(inst.httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(handler), **k))
    monkeypatch.setattr(inst, "elevation", lambda n: ([], None))
    i = inst.Installer()
    rt = copy.deepcopy(Catalog().runtime("ollama"))
    rt["install"]["linux"].pop("requires")  # keep the test independent of this machine
    p = i.plan(rt, "linux")
    out = await collect(i, i.start(p["direct"]["plan_id"], True))
    assert out[-1]["text"] == "failed" and "Nothing was run" in out[-2]["text"]


def test_missing_tool_and_missing_recipe():
    i = inst.Installer()
    assert "not installed" in i.plan(fake_runtime(["no-such-tool-xyz"]), "linux")["direct_unavailable"]
    assert i.plan({**fake_runtime(["x"]), "install": {}}, "linux")["direct"] is None


def test_missing_prerequisite_blocks_direct_install():
    from companion.installer import Installer
    rt = {"id": "x", "name": "X", "download_url": "https://x.test", "install": {"linux": {"cli": ["x"], "requires": ["surely-not-installed"], "uninstall": [], "verify": ["true"], "steps": [{"type": "run", "argv": ["true"]}]}}}
    plan = Installer().plan(rt, "linux")
    assert plan["direct"] is None and "surely-not-installed" in plan["direct_unavailable"]
    assert plan["cli"] == ["x"]
