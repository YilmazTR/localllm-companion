"""Starts the real sidecar process, as the desktop shell does."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx


def test_first_request_works_and_parent_exit_stops_it(tmp_path):
    env = {**os.environ, "COMPANION_TOKEN": "t" * 32, "COMPANION_WATCH_STDIN": "1", "COMPANION_DATA_DIR": str(tmp_path), "PYTHONPATH": str(Path(__file__).parents[1])}
    env.pop("COMPANION_PORT", None)
    p = subprocess.Popen([sys.executable, "-m", "companion"], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        port = json.loads(p.stdout.readline())["port"]
        # No retry on purpose: the port must accept connections as soon as it is announced.
        r = httpx.get(f"http://127.0.0.1:{port}/api/ping", headers={"Authorization": "Bearer " + "t" * 32}, trust_env=False)
        assert r.status_code == 200
        assert httpx.get(f"http://127.0.0.1:{port}/api/ping", trust_env=False).status_code == 401
        p.stdin.close()
        start = time.time()
        p.wait(5)
        assert time.time() - start < 5
    finally:
        if p.poll() is None:
            p.kill()
