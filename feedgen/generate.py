"""Check runtime releases and model registries, and write feed.json, feed.xml (RSS) and index.html.

    python -m feedgen --out public-feed [--previous URL_OR_FILE] [--site-url https://example.org/feed]

A source that fails keeps its previous value and is listed under "problems". Nothing is guessed.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import html
import json
import re
import sys
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
ATOM = "{http://www.w3.org/2005/Atom}"
MANIFEST = {"Accept": "application/vnd.docker.distribution.manifest.v2+json"}
KEEP_NEWS_DAYS, KEEP_NEWS = 120, 200


class SourceError(Exception):
    pass


def plain(markup: str, limit: int = 280) -> str:
    """Release notes are untrusted HTML, so only their text is kept."""
    t = re.sub(r"<(script|style)\b.*?</\1>", " ", markup, flags=re.S | re.I)
    t = re.sub(r"</?(p|li|ul|ol|h\d|br|div|tr)\b[^>]*>", " \n", t, flags=re.I)
    t = html.unescape(re.sub(r"<[^>]+>", "", t))
    lines = [" ".join(x.split()) for x in t.splitlines()]
    lines = [x for x in lines if len(x) > 25] or [x for x in lines if x]
    out = " ".join(lines)
    return out if len(out) <= limit else out[:limit].rsplit(" ", 1)[0] + "…"


def parse_github(latest_url: str, atom: str, repo: str) -> dict[str, Any]:
    m = re.search(r"/releases/tag/([^/?#]+)$", latest_url)
    if not m:
        raise SourceError("no published release")
    tag = m[1]
    out: dict[str, Any] = {"version": tag, "url": f"https://github.com/{repo}/releases/tag/{tag}", "published_at": None, "summary": "", "build": None}
    builds = []
    for e in ET.fromstring(atom).iter(f"{ATOM}entry"):
        link = e.find(f"{ATOM}link")
        t = link.get("href", "").rsplit("/", 1)[-1] if link is not None else ""
        if b := re.fullmatch(r"b(\d+)", t):
            builds.append(int(b[1]))
        if t == tag:
            out["published_at"] = e.findtext(f"{ATOM}updated")
            out["summary"] = plain(e.findtext(f"{ATOM}content") or "")
    if builds:
        out["build"] = max(builds)  # llama.cpp also numbers every build
    return out


async def runtime_release(c: httpx.AsyncClient, src: dict) -> dict[str, Any]:
    if src["type"] == "github":
        base = f"https://github.com/{src['repo']}/releases"
        head = await c.get(f"{base}/latest", follow_redirects=False)
        atom = await c.get(f"{base}.atom")
        atom.raise_for_status()
        return parse_github(head.headers.get("location", ""), atom.text, src["repo"])
    if src["type"] == "homebrew_cask":
        r = await c.get(f"https://formulae.brew.sh/api/cask/{src['name']}.json")
        r.raise_for_status()
        d = r.json()
        # Homebrew writes "0.4.32,1" for version and build. It lists the macOS build, which shares its number with the others.
        return {"version": d["version"].split(",")[0], "url": d["homepage"], "published_at": None, "summary": "", "build": None}
    raise SourceError(f"unknown source type {src['type']}")


async def ollama_digest(c: httpx.AsyncClient, tag: str) -> str:
    name, _, ver = tag.partition(":")
    path = name if "/" in name else f"library/{name}"
    r = await c.get(f"https://registry.ollama.ai/v2/{path}/manifests/{ver or 'latest'}", headers=MANIFEST)
    r.raise_for_status()
    return hashlib.sha256(r.content).hexdigest()


async def hf_revision(c: httpx.AsyncClient, repo: str) -> str:
    r = await c.get(f"https://huggingface.co/api/models/{repo}")
    r.raise_for_status()
    return r.json()["sha"]


def model_targets(models: list[dict]) -> list[dict]:
    out, seen = [], set()
    for m in models:
        for q in m["quantizations"]:
            if q["tag"] in seen:
                continue
            seen.add(q["tag"])
            out.append({"tag": q["tag"], "name": m["name"], "source": m["source"], "url": m["source_url"]})
    return out


def news_for(old: dict | None, runtimes: dict, models: dict, now: str) -> list[dict]:
    """One item per real change. The first run has nothing to compare, so it lists current releases only."""
    items = []
    for rid, r in runtimes.items():
        before = (old or {}).get("runtimes", {}).get(rid)
        if not before or before["version"] != r["version"]:
            items.append({"id": f"runtime:{rid}:{r['version']}", "kind": "runtime", "title": f"{r['name']} {r['version']}", "url": r["url"], "summary": r["summary"] or ("" if r["published_at"] else "The source gives no release date. The date shown is when this version was first seen."), "date": r["published_at"] or now})
    if old:
        changed: dict[str, dict] = {}
        for tag, m in models.items():
            before = old.get("models", {}).get(tag)
            if before and before["digest"] != m["digest"]:
                g = changed.setdefault(m["name"], {"m": m, "tags": [], "new": False})
                g["tags"].append(tag)
            elif not before:
                g = changed.setdefault(m["name"], {"m": m, "tags": [], "new": True})
                g["tags"].append(tag)
        for name, g in changed.items():
            stamp = hashlib.sha256("".join(models[t]["digest"] for t in g["tags"]).encode()).hexdigest()[:12]
            what = "Added to the catalog" if g["new"] else "New files were published"
            items.append({"id": f"model:{g['tags'][0]}:{stamp}", "kind": "model", "title": f"{name} {'added' if g['new'] else 'updated'}", "url": g["m"]["url"], "summary": f"{what} for {', '.join(g['tags'])}.", "date": now})
    return items


async def generate(old: dict | None, runtimes: list[dict], models: list[dict], transport: httpx.AsyncBaseTransport | None = None, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    problems: list[str] = []
    gate = asyncio.Semaphore(6)
    async with httpx.AsyncClient(timeout=30, follow_redirects=True, transport=transport or httpx.AsyncHTTPTransport(retries=2), headers={"User-Agent": "localllm-companion-feed"}) as c:
        async def attempt(label: str, previous: dict | None, make) -> dict | None:
            async with gate:
                try:
                    return await make()
                except (httpx.HTTPError, SourceError, KeyError, ValueError, ET.ParseError) as e:
                    why = f"status {e.response.status_code}" if isinstance(e, httpx.HTTPStatusError) else type(e).__name__
                    problems.append(f"{label} could not be checked ({why})." + (" The previous value is shown." if previous else ""))
                    return {**previous, "stale": True} if previous else None

        async def one_runtime(r: dict):
            async def make():
                return {"name": r["name"], **await runtime_release(c, r["release_feed"]), "stale": False}
            return r["id"], await attempt(r["name"], (old or {}).get("runtimes", {}).get(r["id"]), make)

        async def one_model(t: dict):
            async def make():
                digest = await (ollama_digest(c, t["tag"]) if t["source"] == "ollama" else hf_revision(c, t["tag"]))
                return {"name": t["name"], "source": t["source"], "url": t["url"], "digest": digest, "stale": False}
            return t["tag"], await attempt(t["tag"], (old or {}).get("models", {}).get(t["tag"]), make)

        rs = {k: v for k, v in await asyncio.gather(*(one_runtime(r) for r in runtimes if r.get("release_feed"))) if v}
        ms = {k: v for k, v in await asyncio.gather(*(one_model(t) for t in model_targets(models))) if v}
    fresh = news_for(old, rs, ms, stamp)
    ids = {i["id"] for i in fresh}
    cutoff = (now - timedelta(days=KEEP_NEWS_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    kept = [i for i in (old or {}).get("news", []) if i["id"] not in ids and i["date"] >= cutoff]
    news = sorted(fresh + kept, key=lambda i: i["date"], reverse=True)[:KEEP_NEWS]
    return {"schema_version": 1, "generated_at": stamp, "runtimes": rs, "models": dict(sorted(ms.items())), "news": news, "problems": sorted(problems)}


def rss(feed: dict, site: str) -> str:
    root = ET.Element("rss", version="2.0")
    ch = ET.SubElement(root, "channel")
    gen = datetime.fromisoformat(feed["generated_at"])
    for k, v in (("title", "Weekly LLM Updates"), ("link", site), ("description", "New releases of local LLM runtimes and models."), ("lastBuildDate", format_datetime(gen))):
        ET.SubElement(ch, k).text = v
    for i in feed["news"]:
        it = ET.SubElement(ch, "item")
        for k, v in (("title", i["title"]), ("link", i["url"]), ("description", i["summary"]), ("pubDate", format_datetime(datetime.fromisoformat(i["date"])))):
            ET.SubElement(it, k).text = v
        ET.SubElement(it, "guid", isPermaLink="false").text = i["id"]
    ET.indent(root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Weekly LLM Updates</title><link rel="alternate" type="application/rss+xml" title="Weekly LLM Updates" href="feed.xml">
<style>
:root{{color-scheme:light dark;--bg:#f4f6f5;--card:#fff;--ink:#15201e;--soft:#51605d;--line:#dbe1df;--accent:#0f6a62}}
@media(prefers-color-scheme:dark){{:root{{--bg:#101615;--card:#182120;--ink:#e9f0ee;--soft:#a3b3af;--line:#2d3a37;--accent:#5fd0bd}}}}
body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 system-ui,sans-serif}}main{{max-width:46rem;margin:auto;padding:2.5rem 1.25rem}}
h1{{margin:0;font-size:1.9rem}}h2{{margin:2.5rem 0 1rem;font-size:1.25rem}}h3{{margin:0;font-size:1.05rem}}a{{color:var(--accent)}}p{{margin:.35rem 0}}.soft{{color:var(--soft)}}
article{{border-top:1px solid var(--line);padding:1.1rem 0;overflow-wrap:anywhere}}.wrap{{overflow-x:auto;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:.4rem 1rem}}
table{{border-collapse:collapse;width:100%}}th,td{{text-align:left;padding:.55rem 1rem .55rem 0}}tr+tr td{{border-top:1px solid var(--line)}}
</style></head><body><main>
<h1>Weekly LLM Updates</h1><p class="soft">New releases of local LLM runtimes and models. Checked {day}. <a href="feed.xml">RSS</a>, <a href="feed.json">JSON</a></p>
<h2>Latest runtime versions</h2><div class="wrap" tabindex="0" role="region" aria-label="Latest runtime versions"><table><thead><tr><th scope="col">Runtime</th><th scope="col">Version</th><th scope="col">Released</th></tr></thead><tbody>{rows}</tbody></table></div>
<h2>What changed</h2>{news}{problems}
</main></body></html>
"""


def day(s: str | None) -> str:
    if not s:
        return "Not stated"
    d = datetime.fromisoformat(s)
    return f"{d:%B} {d.day}, {d.year}"


def link(url: str, text: str) -> str:
    e = html.escape
    return f'<a href="{e(url, quote=True)}">{e(text)}</a>' if url.startswith("https://") else e(text)


def page(feed: dict) -> str:
    e = html.escape
    rows = "".join(f"<tr><td>{e(r['name'])}</td><td>{link(r['url'], r['version'])}{' (not rechecked)' if r['stale'] else ''}</td><td>{day(r['published_at'])}</td></tr>" for r in feed["runtimes"].values())
    news = "".join("<article><h3>" + link(i["url"], i["title"]) + '</h3><p class="soft">' + day(i["date"]) + "</p>" + (f"<p>{e(i['summary'])}</p>" if i["summary"] else "") + "</article>" for i in feed["news"]) or "<p>Nothing new yet.</p>"
    problems = "<h2>Could not be checked</h2><ul>" + "".join(f"<li>{e(p)}</li>" for p in feed["problems"]) + "</ul>" if feed["problems"] else ""
    return PAGE.format(day=day(feed["generated_at"]), rows=rows, news=news, problems=problems)


def load_previous(where: str | None) -> dict | None:
    """A missing file means a first run. Any other failure stops the job, so history is never lost by accident."""
    if not where:
        return None
    if where.startswith("https://"):
        r = httpx.get(where, timeout=30, follow_redirects=True)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()
    p = Path(where)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="feedgen", description="Generate the weekly update feed.")
    ap.add_argument("--out", default="public-feed", help="output folder")
    ap.add_argument("--previous", help="previous feed.json, as a file or https address (default: the one in --out)")
    ap.add_argument("--site-url", default="https://example.org/", help="public address of the feed page, used in the RSS file")
    a = ap.parse_args(argv)
    out = Path(a.out)
    old = load_previous(a.previous or str(out / "feed.json"))
    catalog = {k: json.loads((ROOT / "catalog" / f"{k}.json").read_text(encoding="utf-8"))[k] for k in ("runtimes", "models")}
    feed = asyncio.run(generate(old, catalog["runtimes"], catalog["models"]))
    if not feed["runtimes"] and not feed["models"]:
        print("Every source failed, so nothing was written.", file=sys.stderr)
        return 1
    out.mkdir(parents=True, exist_ok=True)
    (out / "feed.json").write_text(json.dumps(feed, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "feed.xml").write_text(rss(feed, a.site_url), encoding="utf-8")
    (out / "index.html").write_text(page(feed), encoding="utf-8")
    print(f"{len(feed['runtimes'])} runtimes, {len(feed['models'])} model tags, {len(feed['news'])} news items, {len(feed['problems'])} problems")
    for p in feed["problems"]:
        print(" -", p)
    return 0
