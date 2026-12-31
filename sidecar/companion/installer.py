"""Install assistant. Nothing runs until the user confirms a specific, unexpired plan.

Commands come only from the bundled catalog, as argument lists; no shell is involved.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, AsyncIterator

import httpx

from .util import clean_env

PLAN_TTL = 600
MAX_SCRIPT = 5_000_000


class InstallError(Exception):
    pass


def elevation(needs_root: bool) -> tuple[list[str], str | None]:
    """Decide how a root-requiring step can get permission without a terminal."""
    if not needs_root or sys.platform == "win32" or os.geteuid() == 0:
        return [], None
    path = clean_env().get("PATH")
    if shutil.which("sudo", path=path):
        try:
            if subprocess.run(["sudo", "-n", "true"], capture_output=True, timeout=5).returncode == 0:
                return [], "The installer will use sudo, which needs no password on this machine."
        except (OSError, subprocess.SubprocessError):
            pass
    if shutil.which("pkexec", path=path) and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return ["pkexec"], "Your system will ask for an administrator password."
    raise InstallError("This installer needs administrator rights, and no graphical password prompt is available. Use the CLI steps in a terminal instead.")


def show(argv: list[str]) -> str:
    return subprocess.list2cmdline(argv) if sys.platform == "win32" else shlex.join(argv)


class Installer:
    def __init__(self) -> None:
        self.plans: dict[str, dict] = {}
        self.jobs: dict[str, dict] = {}

    def plan(self, runtime: dict, os_key: str) -> dict[str, Any]:
        recipe = runtime["install"].get(os_key)
        out: dict[str, Any] = {"runtime_id": runtime["id"], "name": runtime["name"], "download_url": runtime["download_url"], "cli": [], "uninstall": [], "direct": None, "direct_unavailable": None}
        if not recipe:
            out["direct_unavailable"] = f"There is no scripted install for {runtime['name']} on this system. Use the official download page."
            return out
        out["cli"], out["uninstall"] = recipe["cli"], recipe["uninstall"]
        try:
            steps, notes = [], []
            missing = [r for r in recipe.get("requires", []) if not shutil.which(r, path=clean_env().get("PATH"))]
            if missing:
                raise InstallError(f"{runtime['name']} needs {' and '.join(missing)} first. Install it with your system's package manager (for example: sudo apt-get install {' '.join(missing)}), then reopen this window.")
            for s in recipe["steps"]:
                if s["type"] == "download":
                    v = s.get("verify")
                    check = "SHA-256 is checked against the publisher's GitHub release" if v and v["type"] == "github_release" else "SHA-256 is checked against the catalog" if v else "the publisher offers no checksum, so only HTTPS protects this file"
                    steps.append({**s, "display": f"Download {s['url']}", "note": check})
                else:
                    if not shutil.which(s["argv"][0], path=clean_env().get("PATH")):
                        raise InstallError(f"This needs {s['argv'][0]}, which is not installed. Use the official download page instead.")
                    prefix, note = elevation(s.get("needs_root", False))
                    argv = [*prefix, *s["argv"]]
                    if note:
                        notes.append(note)
                    shown = [("<downloaded " + self._fname(recipe) + ">") if a == "{download}" else a for a in argv]
                    steps.append({**s, "argv": argv, "display": " ".join(shown) if "{download}" in argv else show(argv), "note": None})
        except InstallError as e:
            out["direct_unavailable"] = str(e)
            return out
        pid = secrets.token_urlsafe(16)
        now = time.time()
        self.plans = {k: p for k, p in self.plans.items() if p["expires"] > now}
        self.plans[pid] = {"steps": steps, "verify": recipe["verify"], "expires": now + PLAN_TTL, "uninstall": recipe["uninstall"], "name": runtime["name"], "runtime_id": runtime["id"]}
        out["direct"] = {"plan_id": pid, "steps": [{"display": s["display"], "note": s["note"]} for s in steps], "verify": show(recipe["verify"]), "notes": notes, "expires_in": PLAN_TTL}
        return out

    @staticmethod
    def _fname(recipe: dict) -> str:
        return next(s["filename"] for s in recipe["steps"] if s["type"] == "download")

    def start(self, plan_id: str, confirmed: bool) -> str:
        if confirmed is not True:
            raise InstallError("Confirmation is required before anything is installed.")
        if any(j["status"] == "running" for j in self.jobs.values()):
            raise InstallError("Another installation is still running.")
        plan = self.plans.pop(plan_id, None)  # single use
        if not plan or plan["expires"] < time.time():
            raise InstallError("This install plan has expired. Review the command again.")
        jid = secrets.token_urlsafe(12)
        job = {"id": jid, "status": "running", "lines": [], "event": asyncio.Event(), "proc": None, "uninstall": plan["uninstall"], "name": plan["name"]}
        self.jobs[jid] = job
        job["task"] = asyncio.create_task(self._run(job, plan))
        return jid

    def _log(self, job: dict, text: str, kind: str = "out") -> None:
        job["lines"].append({"kind": kind, "text": text[:2000]})
        job["event"].set()

    async def _run(self, job: dict, plan: dict) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="llmc-"))  # mode 0700
        try:
            download = None
            for s in plan["steps"]:
                self._log(job, s["display"], "cmd")
                if s["type"] == "download":
                    download = await self._download(job, s, tmp)
                else:
                    argv = [str(download) if a == "{download}" else a for a in s["argv"]]
                    code = await self._exec(job, argv)
                    if code != 0:
                        raise InstallError(f"The command stopped with exit code {code}.")
            self._log(job, "Checking the installation: " + show(plan["verify"]), "cmd")
            if await self._exec(job, plan["verify"]) != 0:
                raise InstallError("The installer finished, but the program could not be verified. You may need to restart your session.")
            job["status"] = "succeeded"
            self._log(job, f"{plan['name']} is installed.", "ok")
        except asyncio.CancelledError:
            job["status"] = "cancelled"
            self._log(job, "Cancelled. Files already installed were not removed; see the uninstall steps.", "error")
        except (InstallError, httpx.HTTPError, OSError) as e:
            job["status"] = "failed"
            self._log(job, str(e) or type(e).__name__, "error")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
            job["event"].set()

    async def _download(self, job: dict, step: dict, tmp: Path) -> Path:
        async with httpx.AsyncClient(follow_redirects=True, timeout=60) as c:
            r = await c.get(step["url"])
            r.raise_for_status()
            if r.url.scheme != "https" or len(r.content) > MAX_SCRIPT:
                raise InstallError("The download was redirected to an insecure address or is unexpectedly large.")
            digest = hashlib.sha256(r.content).hexdigest()
            self._log(job, f"SHA-256 {digest}")
            v = step.get("verify")
            if v:
                want = v.get("sha256")
                if v["type"] == "github_release":
                    rel = await c.get(f"https://api.github.com/repos/{v['repo']}/releases/latest")
                    rel.raise_for_status()
                    want = next((a.get("digest", "") for a in rel.json()["assets"] if a["name"] == v["asset"]), "").removeprefix("sha256:")
                if not want or want != digest:
                    raise InstallError("The downloaded file does not match the published checksum. Nothing was run.")
                self._log(job, "Checksum matches the published release.", "ok")
        p = tmp / step["filename"]
        p.write_bytes(r.content)
        return p

    async def _exec(self, job: dict, argv: list[str]) -> int:
        env = clean_env()
        exe = shutil.which(argv[0], path=env.get("PATH"))
        if not exe:
            raise InstallError(f"{argv[0]} was not found.")
        kw: dict[str, Any] = {"start_new_session": True} if sys.platform != "win32" else {"creationflags": subprocess.CREATE_NO_WINDOW}  # type: ignore[attr-defined]
        p = await asyncio.create_subprocess_exec(exe, *argv[1:], stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env=env, **kw)
        try:
            assert p.stdout
            buf = b""
            while chunk := await p.stdout.read(4096):
                buf += chunk.replace(b"\r", b"\n")
                *lines, buf = buf.split(b"\n")
                for ln in lines:
                    if ln.strip():
                        self._log(job, ln.decode("utf8", "replace").rstrip())
            if buf.strip():
                self._log(job, buf.decode("utf8", "replace"))
            code = await p.wait()
            await asyncio.sleep(0)  # let the transport close
            return code
        except asyncio.CancelledError:
            self._kill(p)
            raise

    @staticmethod
    def _kill(p: asyncio.subprocess.Process) -> None:
        try:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
            else:
                os.killpg(p.pid, signal.SIGTERM)
        except (OSError, ProcessLookupError):
            pass

    def cancel(self, jid: str) -> None:
        if self.jobs[jid]["status"] == "running":
            self.jobs[jid]["task"].cancel()

    async def stream(self, jid: str) -> AsyncIterator[dict]:
        job, i = self.jobs[jid], 0
        while True:
            job["event"].clear()
            while i < len(job["lines"]):
                yield job["lines"][i]
                i += 1
            if job["status"] != "running":
                yield {"kind": "end", "text": job["status"], "uninstall": job["uninstall"]}
                return
            await job["event"].wait()
