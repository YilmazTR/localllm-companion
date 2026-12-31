"""Find runtimes on this computer: running processes, listening ports and installed programs."""
from __future__ import annotations

import asyncio
import os
import shutil
import sys
from pathlib import Path
from typing import Any

import psutil

from .connectors import ConnectorError, make
from .settings import Settings
from .util import clean_env

APP_PATHS = {
    "lmstudio": {"darwin": ["/Applications/LM Studio.app"], "win32": [r"%LOCALAPPDATA%\Programs\LM Studio\LM Studio.exe"], "linux": ["~/.lmstudio/bin/lms"]},
    "ollama": {"darwin": ["/Applications/Ollama.app"], "win32": [r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe"]},
    "jan": {"darwin": ["/Applications/Jan.app"], "win32": [r"%LOCALAPPDATA%\Programs\jan\Jan.exe"]},
    "gpt4all": {"darwin": ["/Applications/gpt4all"], "linux": ["~/gpt4all/bin/chat"]},
    "comfyui": {"darwin": ["/Applications/ComfyUI.app"], "win32": [r"%LOCALAPPDATA%\Programs\@comfyorgcomfyui-electron\ComfyUI.exe"]},
}


def matches(runtime: dict, name: str, cmd: list[str]) -> bool:
    name = name.lower()
    if name == "llama" and runtime["id"] == "llama.cpp":
        return "serve" in cmd or "serve-child" in cmd  # the multi-purpose `llama` program
    if name in runtime["process_names"]:
        return True
    if runtime["id"] == "vllm":
        return name.startswith("python") and any(c.endswith("/vllm") or c.startswith("vllm.entrypoints") for c in cmd)
    if runtime["id"] == "comfyui":
        return name.startswith("python") and any("comfyui" in c.lower() and c.endswith("main.py") for c in cmd)
    return False


def processes(runtimes: list[dict]) -> dict[str, list[psutil.Process]]:
    hits: dict[int, tuple[str, psutil.Process]] = {}
    parents: dict[int, int] = {}
    for p in psutil.process_iter(["name", "cmdline", "ppid"]):
        parents[p.pid] = p.info["ppid"] or 0
        name, cmd = p.info["name"] or "", p.info["cmdline"] or []
        for r in runtimes:
            if matches(r, name, cmd):
                hits[p.pid] = (r["id"], p)
                break
    return top_level(hits, parents)


def top_level(hits: dict[int, tuple[str, Any]], parents: dict[int, int]) -> dict[str, list[Any]]:
    """Drop workers started by another runtime: Ollama runs its own llama-server, which is not a separate llama.cpp."""
    found: dict[str, list[Any]] = {}
    for pid, (rid, p) in hits.items():
        up, seen = parents.get(pid, 0), {pid}
        while up and up not in hits and up not in seen:
            seen.add(up)
            up = parents.get(up, 0)
        if up not in hits:
            found.setdefault(rid, []).append(p)
    return found


def listening_ports(procs: list[psutil.Process]) -> list[int]:
    ports = set()
    for p in procs:
        try:
            if "serve-child" in p.cmdline():  # llama.cpp router workers are reached through the router
                continue
            for c in p.net_connections(kind="tcp"):
                if c.status == psutil.CONN_LISTEN:
                    ports.add(c.laddr.port)
        except (psutil.Error, OSError):  # often needs more rights on macOS
            continue
    return sorted(ports)


def installed_path(runtime: dict) -> str | None:
    if runtime.get("binary") and (p := shutil.which(runtime["binary"], path=clean_env().get("PATH"))):
        return p
    if runtime["id"] == "llama.cpp" and sys.platform != "win32" and (p := shutil.which("llama", path=clean_env().get("PATH"))):
        return p
    for raw in APP_PATHS.get(runtime["id"], {}).get(sys.platform, []):
        path = Path(os.path.expandvars(raw)).expanduser()
        if path.exists():
            return str(path)
    return None


def key_of(rid: str, host: str, port: int) -> str:
    return f"{rid}@{host}:{port}"


async def probe(runtime: dict, host: str, port: int, api_key: str | None) -> dict[str, Any]:
    c = make(runtime, host, port, api_key)
    try:
        return await c.health()
    except (ConnectorError, KeyError, TypeError, ValueError, AttributeError):
        return {"ok": False, "kind": "error", "message": "The server gave an answer this app does not understand.", "version": None}
    finally:
        await c.close()


def entry(r: dict, host: str, port: int, h: dict, **kw: Any) -> dict[str, Any]:
    return {"key": key_of(r["id"], host, port), "runtime_id": r["id"], "name": r["name"], "host": host, "port": port, "status": "running" if h["ok"] else "stopped", "health": h, "version": h.get("version"),
            "installed_path": None, "pids": [], "source": "scan", **kw}


async def scan(runtimes: list[dict], settings: Settings, own_ports: set[int] = frozenset()) -> list[dict]:
    """Return one entry per runtime found. Manual mode uses only what the user entered."""
    known = {r["id"]: r for r in runtimes}
    if settings.mode == "manual":
        eps = [e for e in settings.endpoints if e.runtime_id in known and not e.model_dir]
        hs = await asyncio.gather(*(probe(known[e.runtime_id], e.host, e.port, e.api_key) for e in eps))
        return [entry(known[e.runtime_id], e.host, e.port, h, source="manual") for e, h in zip(eps, hs, strict=True)]
    procs = await asyncio.to_thread(processes, runtimes)
    keys = {(e.runtime_id, e.port): e.api_key for e in settings.endpoints if e.host in ("127.0.0.1", "localhost")}
    targets: list[tuple[dict, int]] = []
    for r in runtimes:
        ports = [r["default_port"], *await asyncio.to_thread(listening_ports, procs.get(r["id"], []))]
        targets += [(r, p) for p in dict.fromkeys(ports) if p not in own_ports]
    results = await asyncio.gather(*(probe(r, "127.0.0.1", p, keys.get((r["id"], p))) for r, p in targets))
    out: list[dict] = []
    claimed: set[int] = set()
    # Specific adapters claim a port before the generic OpenAI one can mistake it for something else.
    order = sorted(zip(targets, results, strict=True), key=lambda x: x[0][0]["adapter"] == "openai")
    for (r, port), h in order:
        if h["ok"] or h["kind"] == "auth":
            if port in claimed:
                continue
            claimed.add(port)
            path = installed_path(r)
            out.append(entry(r, "127.0.0.1", port, h, installed_path=path, pids=[p.pid for p in procs.get(r["id"], [])]))
    seen = {e["runtime_id"] for e in out}
    for r in runtimes:
        if r["id"] in seen:
            continue
        path, ps = installed_path(r), procs.get(r["id"], [])
        if path or ps:
            msg = "The program is open, but its local server is off or uses an unknown port." if ps else "Installed, but not running."
            out.append(entry(r, "127.0.0.1", r["default_port"], {"ok": False, "kind": "offline", "message": msg, "version": None}, installed_path=path, pids=[p.pid for p in ps]))
    rank = {r["id"]: i for i, r in enumerate(runtimes)}
    return sorted(out, key=lambda e: (e["status"] != "running", rank[e["runtime_id"]]))
