import json
import xml.etree.ElementTree as ET
from datetime import UTC, datetime

import httpx
import pytest

from companion import feed as F
from feedgen import generate as G

ATOM = """<feed xmlns="http://www.w3.org/2005/Atom">
<entry><updated>2026-12-31T00:00:00Z</updated><link href="https://github.com/a/b/releases/tag/v2.0.0-rc1"/><content>rc</content></entry>
<entry><updated>2026-12-30T00:00:00Z</updated><link href="https://github.com/a/b/releases/tag/v1.9.0"/><content>&lt;p&gt;Faster &lt;b&gt;loading&lt;/b&gt; of large models &amp;amp; more&lt;/p&gt;&lt;script&gt;alert(1)&lt;/script&gt;</content></entry>
<entry><updated>2026-12-29T00:00:00Z</updated><link href="https://github.com/a/b/releases/tag/b120"/></entry>
<entry><updated>2026-12-29T00:00:00Z</updated><link href="https://github.com/a/b/releases/tag/b119"/></entry></feed>"""
RUNTIMES = [{"id": "x", "name": "X", "release_feed": {"type": "github", "repo": "a/b"}}]
MODELS = [{"name": "M", "source": "ollama", "source_url": "https://ollama.com/library/m", "quantizations": [{"tag": "m:1b"}]}]
NOW = datetime(2026, 12, 31, 12, tzinfo=UTC)


def web(manifest=b"one", tag="v1.9.0", down=()):
    def h(r):
        if any(d in str(r.url) for d in down):
            return httpx.Response(503)
        if r.url.path.endswith("/latest"):
            return httpx.Response(302, headers={"location": f"https://github.com/a/b/releases/tag/{tag}"})
        return httpx.Response(200, text=ATOM) if r.url.path.endswith(".atom") else httpx.Response(200, content=manifest)
    return httpx.MockTransport(h)


async def test_first_run_then_change_then_no_change():
    a = await G.generate(None, RUNTIMES, MODELS, web(), NOW)
    x = a["runtimes"]["x"]
    assert (x["version"], x["build"], x["published_at"]) == ("v1.9.0", 120, "2026-12-30T00:00:00Z")  # the release candidate is ignored
    assert x["summary"] == "Faster loading of large models & more"
    assert [n["kind"] for n in a["news"]] == ["runtime"]
    b = await G.generate(a, RUNTIMES, MODELS, web(b"two"), NOW)
    assert [n["title"] for n in b["news"]] == ["M updated", "X v1.9.0"]
    c = await G.generate(b, RUNTIMES, MODELS, web(b"two"), NOW)
    assert c["news"] == b["news"]
    F.Feed.model_validate(c)  # what the generator writes, the app accepts


async def test_failed_source_keeps_the_old_value_and_makes_no_news():
    a = await G.generate(None, RUNTIMES, MODELS, web(), NOW)
    b = await G.generate(a, RUNTIMES, MODELS, web(down=["github", "registry"]), NOW)
    assert b["runtimes"]["x"]["version"] == "v1.9.0" and b["runtimes"]["x"]["stale"] and b["models"]["m:1b"]["stale"]
    assert len(b["problems"]) == 2 and b["news"] == a["news"]


async def test_outputs_escape_untrusted_text():
    a = await G.generate(None, RUNTIMES, MODELS, web(), NOW)
    a["news"][0] |= {"title": "<img src=x onerror=1>", "url": "javascript:alert(1)"}
    p = G.page(a)
    assert "<img" not in p and "javascript:" not in p
    assert ET.fromstring(G.rss(a, "https://s/")).find("channel/item/title").text == "<img src=x onerror=1>"


@pytest.mark.parametrize("installed,version,build,state", [
    ("0.40.26", "v0.40.26", None, "current"), ("0.40.9", "v0.40.26", None, "available"), ("0.41.0-rc1", "v0.40.26", None, "current"), ("0.41.0-rc1", "v0.41.0", None, "available"),
    ("b13719-525dba565", "v1.3.0", 13874, "available"), ("1.2.0-dev (build 13719)", "v1.3.0", 13719, "current"), ("b13719-x", "v1.3.0", None, "unknown"), ("1.2.0-dev", "v1.3.0", 13874, "available"), (None, "v1", None, "unknown"),
])
def test_versions(installed, version, build, state):
    assert F.compare_version(installed, F.FeedRuntime(name="x", url="https://x", version=version, build=build))[0] == state


def feed(**k):
    return F.Feed(schema_version=1, generated_at="2026-12-31T00:00:00Z", runtimes={}, models={"m:latest": {"name": "M", "url": "https://x", "source": "ollama", "digest": "new"}}, **k)


def test_models():
    m = {"id": "m", "digest": "old", "modified_at": "2026-12-01T00:00:00Z"}
    assert F.compare_model(m, feed())[0] == "available"
    assert F.compare_model({**m, "digest": "new"}, feed())[0] == "current"
    assert F.compare_model({**m, "modified_at": "2026-12-31T09:00:00+01:00"}, feed())[0] == "unknown"  # newer than the feed
    assert F.compare_model({**m, "id": "other"}, feed()) is None


async def test_feed_download_validates_and_falls_back(tmp_path):
    s = F.FeedStore(tmp_path / "c.json")
    good = feed().model_dump_json()
    await s.refresh("https://f", httpx.MockTransport(lambda r: httpx.Response(200, text=good)))
    assert F.FeedStore(tmp_path / "c.json").url == "https://f"
    bad = json.loads(good)
    bad["models"]["m:latest"]["url"] = "javascript:alert(1)"
    for t in (json.dumps(bad), "<html>"):
        with pytest.raises(ValueError, match="valid update feed"):
            await s.refresh("https://f", httpx.MockTransport(lambda r, t=t: httpx.Response(200, text=t)))
    with pytest.raises(ValueError, match="status 404"):
        await s.refresh("https://f", httpx.MockTransport(lambda r: httpx.Response(404)))
    assert s.feed.generated_at == "2026-12-31T00:00:00Z"
    assert (await s.current("")) is s.bundled


def test_default_feed_address_and_opt_out():
    from companion.settings import FEED_URL, Settings
    assert Settings().feed_url == FEED_URL and FEED_URL.startswith("https://")
    assert Settings(feed_url="").feed_url == ""
