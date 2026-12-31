"""Optional local pass-through that counts streamed tokens.

Listens on 127.0.0.1 only. It never stores prompts or replies: each chunk is counted and forwarded.
The Origin header is passed on, so the runtime's own cross-site protection still applies.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import secrets
import socket
import sys
import time
from collections import deque
from typing import Any, AsyncIterator

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "transfer-encoding", "upgrade", "host", "content-length"}
WORK = ("/api/generate", "/api/chat", "/v1/chat/completions", "/v1/completions", "/v1/responses", "/v1/messages", "/api/v0/chat/completions", "/api/v0/completions", "/api/v1/chat", "/completion", "/chat/completions")
MAX_BODY = 200_000_000


class ProxyError(Exception):
    pass


class Counter:
    """Reads one reply, streamed or not. One text chunk is counted as one token until the runtime reports totals."""

    def __init__(self, job: dict, sse: bool):
        self.job, self.sse, self.buf = job, sse, b""

    def feed(self, chunk: bytes) -> None:
        self.buf += chunk
        if not self.job["stream"]:
            if len(self.buf) > MAX_BODY:
                self.buf = b""
            return
        *lines, self.buf = self.buf.split(b"\n")
        for ln in lines:
            self.line(ln)

    def finish(self) -> None:
        if self.buf.strip():
            self.line(self.buf if not self.sse else self.buf.strip())
        self.buf = b""

    def line(self, ln: bytes) -> None:
        ln = ln.strip()
        if ln.startswith(b"data:"):
            ln = ln[5:].strip()
        elif self.sse:
            return
        if not ln or ln == b"[DONE]":
            return
        try:
            d = json.loads(ln)
        except ValueError:
            return
        if isinstance(d, dict):
            self.obj(d)

    def obj(self, d: dict) -> None:
        j, now = self.job, time.time()
        if d.get("error"):
            j["error"] = True
        if self.has_text(d):
            j["tokens"] = (j["tokens"] or 0) + 1
            j["first_token"] = j["first_token"] or now
        # Exact totals, in each runtime's own format.
        usage = d.get("usage") or (d.get("response") or {} if isinstance(d.get("response"), dict) else {}).get("usage") or {}
        t, stats = d.get("timings") or {}, d.get("stats") or {}
        n = d.get("eval_count") or t.get("predicted_n") or usage.get("completion_tokens") or usage.get("output_tokens") or stats.get("total_output_tokens")
        if n:
            j["tokens"], j["exact"] = n, True
        j["prompt_tokens"] = d.get("prompt_eval_count") or usage.get("prompt_tokens") or usage.get("input_tokens") or t.get("prompt_n") or j["prompt_tokens"]
        if d.get("eval_count") and d.get("eval_duration"):
            j["tps"] = d["eval_count"] / (d["eval_duration"] / 1e9)
        elif t.get("predicted_per_second") or stats.get("tokens_per_second"):
            j["tps"] = t.get("predicted_per_second") or stats.get("tokens_per_second")
        if s := stats.get("time_to_first_token") or stats.get("time_to_first_token_seconds"):
            j["ttft"] = s

    @staticmethod
    def has_text(d: dict) -> bool:
        if isinstance(d.get("response"), str) and d["response"]:
            return True
        if d.get("thinking") or (isinstance(d.get("content"), str) and d["content"]):
            return True
        m = d.get("message")
        if isinstance(m, dict) and (m.get("content") or m.get("thinking") or m.get("tool_calls")):
            return True
        if isinstance(d.get("delta"), str) and d["delta"]:
            return True
        if isinstance(d.get("delta"), dict) and (d["delta"].get("text") or d["delta"].get("thinking") or d["delta"].get("partial_json")):
            return True
        for c in d.get("choices") or []:
            x = c.get("delta") or {}
            if x.get("content") or x.get("reasoning_content") or x.get("reasoning") or x.get("tool_calls") or c.get("text"):
                return True
        return False


class _Server(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self):  # the main server owns the process signals
        yield


class CountingProxy:
    def __init__(self, target: str, port: int, api_name: str, transport: httpx.AsyncBaseTransport | None = None):
        self.target, self.port, self.name = target, port, api_name
        self.active: dict[str, dict] = {}
        self.recent: deque[dict] = deque(maxlen=20)
        self.http = httpx.AsyncClient(base_url=target, timeout=httpx.Timeout(None, connect=5), trust_env=False, transport=transport)
        self.app = Starlette(routes=[Route("/{path:path}", self.handle, methods=["GET", "POST", "PUT", "DELETE", "HEAD", "OPTIONS", "PATCH"])])
        self.server: _Server | None = None
        self.task: asyncio.Task | None = None

    async def start(self) -> None:
        s = socket.socket()
        if sys.platform != "win32":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", self.port))
        except OSError:
            s.close()
            raise ProxyError(f"Port {self.port} is already in use. Choose another one.") from None
        s.listen(128)
        self.server = _Server(uvicorn.Config(self.app, log_level="error", access_log=False, timeout_graceful_shutdown=1, lifespan="off"))
        self.task = asyncio.create_task(self.server.serve(sockets=[s]))

    async def stop(self) -> None:
        if self.server and self.task:
            self.server.should_exit = True
            await asyncio.gather(self.task, return_exceptions=True)
        await self.http.aclose()

    def _done(self, job: dict, ok: bool) -> None:
        if self.active.pop(job["id"], None) is None:
            return
        end = time.time()
        gen = end - job["first_token"] if job["first_token"] else None
        tps = job["tps"] or (job["tokens"] / gen if job["tokens"] and gen and gen > 0.2 else None)
        self.recent.appendleft({"id": job["id"], "model": job["model"], "tokens": job["tokens"], "exact": job["exact"], "prompt_tokens": job["prompt_tokens"], "seconds": round(end - job["started"], 1),
                                "ttft": round(job["ttft"] or job["first_token"] - job["started"], 2) if job["ttft"] or job["first_token"] else None, "tps": round(tps, 1) if tps else None, "finished": end,
                                "status": "failed" if job["error"] else "done" if ok else "stopped"})

    async def handle(self, req: Request) -> Response:
        host = (req.headers.get("host") or "").rsplit(":", 1)[0]
        if host not in ("127.0.0.1", "localhost"):
            return JSONResponse({"error": "Invalid host"}, 400)
        body = bytearray()
        try:
            async for chunk in req.stream():
                body += chunk
                if len(body) > MAX_BODY:
                    return JSONResponse({"error": "Request too large"}, 413)
        except ClientDisconnect:
            return Response(status_code=499)
        path = req.url.path
        job = None
        if req.method == "POST" and path in WORK:
            try:
                d = json.loads(bytes(body))
            except ValueError:
                d = {}
            if isinstance(d, dict) and d.get("keep_alive") != 0:  # keep_alive 0 is an unload, not work
                native = path in ("/api/generate", "/api/chat")
                job = {"id": secrets.token_hex(6), "model": str(d.get("model") or ""), "stream": bool(d.get("stream", native)), "started": time.time(), "tokens": 0 if d.get("stream", native) else None, "first_token": None, "exact": False,
                       "prompt_tokens": None, "tps": None, "ttft": None, "error": False, "max_tokens": d.get("max_tokens") or (d.get("options") or {}).get("num_predict")}
                self.active[job["id"]] = job
        headers = [(k, v) for k, v in req.headers.raw if k.decode().lower() not in HOP and not (job and k.lower() == b"accept-encoding")]
        if job:
            headers.append((b"accept-encoding", b"identity"))  # compressed replies cannot be counted
        out = self.http.build_request(req.method, httpx.URL(path=path, query=req.url.query.encode()), headers=headers, content=bytes(body))
        send = asyncio.create_task(self.http.send(out, stream=True))
        gone = asyncio.create_task(self._disconnected(req))
        try:
            await asyncio.wait({send, gone}, return_when=asyncio.FIRST_COMPLETED)
            if not send.done():  # the client gave up, so stop the runtime's work as well
                send.cancel()
                await asyncio.gather(send, return_exceptions=True)
                if job:
                    self._done(job, False)
                return Response(status_code=499)
            up = send.result()
        except httpx.HTTPError:
            if job:
                job["error"] = True
                self._done(job, False)
            return JSONResponse({"error": f"{self.name} is not reachable through the proxy."}, 502)
        finally:
            gone.cancel()
        if job and up.status_code >= 400:
            job["error"] = True
        counter = Counter(job, "event-stream" in up.headers.get("content-type", "")) if job else None

        async def relay() -> AsyncIterator[bytes]:
            ok = False
            try:
                async for chunk in up.aiter_raw():
                    if counter:
                        counter.feed(chunk)
                    yield chunk
                ok = True
            except httpx.HTTPError:
                if job:
                    job["error"] = True
            finally:
                if counter:
                    counter.finish()
                    self._done(job, ok)
                with contextlib.suppress(Exception):
                    await asyncio.shield(up.aclose())
        r = StreamingResponse(relay(), up.status_code)
        r.raw_headers = [(k.lower(), v) for k, v in up.headers.raw if k.decode().lower() not in HOP or k.lower() == b"content-length"]
        return r

    @staticmethod
    async def _disconnected(req: Request) -> None:
        while (await req.receive())["type"] != "http.disconnect":
            pass

    def requests(self) -> list[dict[str, Any]]:
        return [{"id": f"proxy-{j['id']}", "model": j["model"], "phase": "generating" if j["first_token"] else "prompt", "tokens": j["tokens"], "prompt_tokens": j["prompt_tokens"], "prompt_done": None,
                 "max_tokens": j["max_tokens"] if isinstance(j["max_tokens"], int) and j["max_tokens"] > 0 else None, "started": j["started"]} for j in self.active.values()]
