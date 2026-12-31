"""Download queue: one model at a time, with progress, cancel and retry."""
from __future__ import annotations

import asyncio
import secrets
import time
from typing import Any, Awaitable, Callable

from .connectors import Connector, ConnectorError

ACTIVE = ("queued", "running")


class UpdateQueue:
    def __init__(self, connect: Callable[[str], Awaitable[Connector]]):
        self.connect = connect
        self.jobs: list[dict[str, Any]] = []
        self.task: asyncio.Task | None = None
        self.current: asyncio.Task | None = None

    def add(self, key: str, models: list[str], kind: str = "update") -> list[dict]:
        out = []
        for m in models:
            if any(j["key"] == key and j["model"] == m and j["status"] in ACTIVE for j in self.jobs):
                continue
            job = {"id": secrets.token_urlsafe(8), "key": key, "model": m, "kind": kind, "status": "queued", "detail": "Waiting", "completed": 0, "total": 0, "speed": None, "error": None, "created": time.time()}
            self.jobs.append(job)
            out.append(job)
        finished = [j for j in self.jobs if j["status"] not in ACTIVE]
        for j in finished[:-50]:
            self.jobs.remove(j)
        self._wake()
        return out

    def get(self, jid: str) -> dict | None:
        return next((j for j in self.jobs if j["id"] == jid), None)

    def cancel(self, job: dict) -> None:
        if job["status"] == "queued":
            job.update(status="cancelled", detail="Cancelled")
        elif job["status"] == "running" and self.current:
            self.current.cancel()

    def retry(self, job: dict) -> None:
        if job["status"] in ("failed", "cancelled"):
            job.update(status="queued", detail="Waiting", error=None, completed=0, total=0, speed=None)
            self.jobs.remove(job)
            self.jobs.append(job)
            self._wake()

    def clear(self) -> None:
        self.jobs = [j for j in self.jobs if j["status"] in ACTIVE]

    def _wake(self) -> None:
        if not self.task or self.task.done():
            self.task = asyncio.create_task(self._work())

    async def _work(self) -> None:
        while job := next((j for j in self.jobs if j["status"] == "queued"), None):
            job.update(status="running", detail="Starting")
            self.current = asyncio.create_task(self._pull(job))
            try:
                await self.current
                job.update(status="done", detail="Finished", speed=None)
            except asyncio.CancelledError:
                if asyncio.current_task().cancelling():  # the app is closing
                    raise
                note = "Cancelled. LM Studio may keep downloading in the background." if job["key"].startswith("lmstudio@") else "Cancelled. Retry continues where it stopped."
                job.update(status="cancelled", detail=note, speed=None)
            except ConnectorError as e:
                job.update(status="failed", detail="Failed", error=str(e), speed=None)
            except Exception as e:  # one bad download must not stop the queue
                job.update(status="failed", detail="Failed", error=f"Unexpected problem: {type(e).__name__}", speed=None)

    async def _pull(self, job: dict) -> None:
        c = await self.connect(job["key"])
        mark = (time.monotonic(), None)
        try:
            async for x in c.pull(job["model"]):
                now, got = time.monotonic(), x["completed"]
                if mark[1] is None or got < mark[1]:
                    mark = (now, got)
                elif now - mark[0] >= 1:
                    job["speed"] = (got - mark[1]) / (now - mark[0])
                    mark = (now, got)
                job.update(detail=x["status"], completed=got, total=x["total"])
        finally:
            await c.close()

    async def stop(self) -> None:
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
