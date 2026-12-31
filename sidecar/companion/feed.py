"""Update notices. Reads a published feed and compares it with what is installed, on this computer only."""
from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, field_validator

from .catalog import catalog_dir
from .connectors import ConnectorError

MAX_BYTES = 5_000_000
REFRESH_HOURS = 12
RETRY_SECONDS = 600


def _iso(v: str | None) -> str | None:
    if v is not None:
        datetime.fromisoformat(v)
    return v


class _Linked(BaseModel):
    url: str = Field(max_length=1000, pattern="^https://")


class FeedRuntime(_Linked):
    name: str = Field(max_length=100)
    version: str = Field(max_length=100)
    published_at: str | None = None
    summary: str = Field(default="", max_length=1000)
    build: int | None = None
    stale: bool = False
    _d = field_validator("published_at")(_iso)


class FeedModel(_Linked):
    name: str = Field(max_length=200)
    source: str = Field(max_length=40)
    digest: str = Field(max_length=200)
    stale: bool = False


class News(_Linked):
    id: str = Field(max_length=400)
    kind: str = Field(max_length=20)
    title: str = Field(max_length=300)
    summary: str = Field(default="", max_length=3000)
    date: str
    _d = field_validator("date")(_iso)


class Feed(BaseModel):
    schema_version: int = Field(ge=1, le=1)
    generated_at: str
    runtimes: dict[str, FeedRuntime]
    models: dict[str, FeedModel]
    news: list[News] = Field(default_factory=list, max_length=1000)
    problems: list[str] = Field(default_factory=list, max_length=1000)
    _d = field_validator("generated_at")(_iso)


def numbers(v: str) -> tuple[int, ...] | None:
    m = re.match(r"v?(\d+(?:\.\d+)+)", v.strip())
    return tuple(int(x) for x in m[1].split(".")) if m else None


def build_number(v: str) -> int | None:
    m = re.search(r"\bbuild[ :]*(\d+)", v) or re.match(r"b(\d+)", v.strip())
    return int(m[1]) if m else None


def compare_version(installed: str | None, latest: FeedRuntime) -> tuple[str, str]:
    if not installed:
        return "unknown", "This runtime does not report its version, so compare it by hand."
    b = build_number(installed)
    if b is not None and latest.build is not None:  # llama.cpp: builds are the finer measure
        return ("available", f"You have build {b}. Build {latest.build} is out.") if b < latest.build else ("current", "You have the newest build in the feed.")
    a, z = numbers(installed), numbers(latest.version)
    if a is None or z is None:
        return "unknown", "The installed version uses a format that cannot be compared."
    n = max(len(a), len(z))
    pad = lambda t: t + (0,) * (n - len(t))
    pre = re.search(r"-(rc|beta|alpha)", installed)
    if pad(a) < pad(z) or (pad(a) == pad(z) and pre):
        return "available", f"You have {installed}. {latest.version} is out."
    return "current", "You have the newest version in the feed."


def compare_model(m: dict, feed: Feed) -> tuple[str, str] | None:
    """None when the feed says nothing about this model."""
    tag = m["id"] if ":" in m["id"].rsplit("/", 1)[-1] else m["id"] + ":latest"
    f = feed.models.get(tag) or feed.models.get(tag.removesuffix(":latest"))
    if not f or f.source != "ollama" or not m.get("digest"):
        return None
    if f.digest == m["digest"].removeprefix("sha256:"):
        return "current", "Matches the feed."
    try:
        local = datetime.fromisoformat(str(m["modified_at"]))
        if local > datetime.fromisoformat(feed.generated_at):
            return "unknown", "You downloaded this after the feed was made. Use Check for updates to ask the registry."
    except (ValueError, TypeError):
        pass
    return "available", "The registry has a newer copy of this tag."


class FeedStore:
    def __init__(self, cache: Path):
        self.cache = cache
        self.bundled = Feed.model_validate_json((catalog_dir() / "feed.json").read_text(encoding="utf-8"))
        self.feed, self.url, self.fetched = self.bundled, "", 0.0
        self.tried = 0.0
        self.warning: str | None = None
        try:
            d = json.loads(cache.read_text(encoding="utf-8"))
            self.feed, self.url, self.fetched = Feed.model_validate(d["feed"]), str(d["url"]), float(d["fetched"])
        except (OSError, ValueError, KeyError, TypeError):
            pass

    async def current(self, url: str) -> Feed:
        if not url:
            self.warning = None
            return self.bundled
        same = self.url == url
        if (not same or time.time() - self.fetched > REFRESH_HOURS * 3600) and time.time() - self.tried > RETRY_SECONDS:
            try:
                await self.refresh(url)
            except ValueError as e:
                self.warning = f"{e} Showing the last copy."
        return self.feed if self.url == url else self.bundled

    async def refresh(self, url: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.tried = time.time()
        try:
            async with httpx.AsyncClient(timeout=20, follow_redirects=True, transport=transport) as c, c.stream("GET", url) as r:
                r.raise_for_status()
                body = bytearray()
                async for chunk in r.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise ValueError("The update feed is too large.")
        except httpx.HTTPStatusError as e:
            raise ValueError(f"The update feed answered with status {e.response.status_code}.") from None
        except httpx.HTTPError:
            raise ValueError("The update feed could not be reached.") from None
        try:
            feed = Feed.model_validate_json(bytes(body))
        except ValueError:
            raise ValueError("That address does not contain a valid update feed.") from None
        self.feed, self.url, self.fetched, self.warning = feed, url, time.time(), None
        self.cache.parent.mkdir(parents=True, exist_ok=True)
        self.cache.write_text(json.dumps({"url": url, "fetched": self.fetched, "feed": feed.model_dump()}), encoding="utf-8")


async def notices(st: Any) -> dict[str, Any]:
    url = st.store.value.feed_url
    feed = await st.feed.current(url)
    found = await st.manager.scan()
    runtimes = []
    for e in found:
        f = feed.runtimes.get(e["runtime_id"])
        if not f:
            continue
        state, reason = compare_version(e["version"], f)
        if e["status"] != "running" and not e["version"]:
            reason = "Start it to compare versions."
        runtimes.append({"key": e["key"], "name": e["name"], "installed": e["version"], "latest": f.version, "url": f.url, "state": state, "reason": reason})

    async def models_of(e: dict) -> list[dict]:
        try:
            c = await st.manager.connect(e["key"])
            try:
                items = await c.list_models()
            finally:
                await c.close()
        except ConnectorError:
            return []
        out = []
        for m in items:
            if r := compare_model(m, feed):
                out.append({"key": e["key"], "runtime": e["name"], "model": m["id"], "state": r[0], "reason": r[1]})
        return out
    lists = await asyncio.gather(*(models_of(e) for e in found if e["status"] == "running" and e["runtime_id"] == "ollama"))
    return {"generated_at": feed.generated_at, "source": "downloaded" if url and st.feed.url == url else "bundled", "configured": bool(url), "warning": st.feed.warning, "runtimes": runtimes,
            "models": [m for x in lists for m in x], "news": [n.model_dump() for n in feed.news[:50]], "problems": feed.problems}


def add_routes(app: FastAPI, st: Any) -> None:
    @app.get("/api/updates")
    async def updates() -> dict:
        return await notices(st)

    @app.post("/api/updates/refresh")
    async def refresh() -> dict:
        url = st.store.value.feed_url
        if url:
            try:
                await st.feed.refresh(url)
            except ValueError as e:
                raise HTTPException(502, str(e)) from None
        return await notices(st)
