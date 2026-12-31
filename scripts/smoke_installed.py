"""Open an installed copy of the app, check it, save a screenshot, close it. Works on Windows, macOS and Linux.

Usage: python scripts/smoke_installed.py PATH_TO_APP OUT.png      (needs psutil and httpx; pillow for the screenshot)
"""
import subprocess
import sys
import time

import httpx
import psutil


def sidecars() -> list[psutil.Process]:
    return [p for p in psutil.process_iter(["name"]) if (p.info["name"] or "").startswith("companion-sideca")]


def connections() -> list:
    out = []
    for p in sidecars():
        try:
            out += p.net_connections(kind="tcp")
        except psutil.Error:
            pass
    return out


def wait(what: str, check, seconds: float = 90):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = check()
        if got:
            print(f"ok: {what}", flush=True)
            return got
        time.sleep(0.1)
    raise SystemExit(f"FAIL: {what}")


def main() -> None:
    exe, shot = sys.argv[1:3]
    app = subprocess.Popen([exe])
    try:
        port = wait("the background service is listening", lambda: next((c.laddr.port for c in connections() if c.status == psutil.CONN_LISTEN), None))
        wait("the window talks to the background service", lambda: any(c.status == psutil.CONN_ESTABLISHED and c.laddr.port == port for c in connections()))
        code = httpx.get(f"http://127.0.0.1:{port}/api/updates", trust_env=False).status_code
        if code != 401:
            raise SystemExit(f"FAIL: a request without the token got {code}, expected 401")
        print("ok: requests without the token are refused")
        time.sleep(15)  # let the page finish drawing
        if app.poll() is not None:
            raise SystemExit("FAIL: the app closed by itself")
        try:
            from PIL import ImageGrab
            ImageGrab.grab().save(shot)
            print(f"ok: screenshot saved to {shot}")
        except Exception as e:  # a missing screenshot should not hide the other results
            print(f"warning: no screenshot ({e})")
    finally:
        app.kill()
    wait("the background service stopped with the app", lambda: not sidecars(), 15)


main()
