"""Activity state machine and stall detection. No I/O and no clock, so it is fully testable.

Feed one observation per tick to Tracker.update(); it returns a state plus plain-language evidence.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

IDLE, LOADING, PROMPT, GENERATING, STUCK, ERROR = "idle", "loading", "prompt", "generating", "stuck", "error"
LABEL = {IDLE: "Idle", LOADING: "Loading model", PROMPT: "Processing prompt", GENERATING: "Generating", STUCK: "Possibly stuck", ERROR: "Error"}
BUSY_CPU, BUSY_GPU = 6.0, 6.0   # percent of the whole machine; below this counts as quiet
RATE_WINDOW = 5.0               # seconds used for live tokens/sec


@dataclass(frozen=True)
class Config:
    stall_seconds: float = 20
    prompt_multiplier: float = 3
    idle_seconds: float = 8


@dataclass
class Request:
    first_seen: float
    progress_at: float
    tokens: int | None = None
    prompt_done: int | None = None
    samples: deque = field(default_factory=lambda: deque(maxlen=60))

    def observe(self, now: float, r: dict) -> None:
        if (r["tokens"], r["prompt_done"]) != (self.tokens, self.prompt_done):
            self.progress_at = now
        self.tokens, self.prompt_done = r["tokens"], r["prompt_done"]
        if r["tokens"] is not None:
            self.samples.append((now, r["tokens"]))

    def rate(self, now: float) -> float | None:
        s = [x for x in self.samples if now - x[0] <= RATE_WINDOW]
        if len(s) < 2 or s[-1][0] <= s[0][0]:
            return None
        return max(0.0, (s[-1][1] - s[0][1]) / (s[-1][0] - s[0][0]))


def secs(x: float) -> str:
    return f"{round(x)} seconds" if x < 90 else f"{round(x / 60)} minutes"


class Tracker:
    def __init__(self) -> None:
        self.requests: dict[str, Request] = {}
        self.quiet_since: float | None = None
        self.full_since: float | None = None
        self.loading_since: float | None = None
        self.busy_since: float | None = None

    def update(self, now: float, act: dict, cpu: float | None, gpu: float | None, gpu_expected: bool, cfg: Config) -> dict[str, Any]:
        """cpu: this runtime's share of the machine. gpu: whole-GPU use. None means unknown."""
        busy = (cpu is not None and cpu >= BUSY_CPU) or (gpu is not None and gpu >= BUSY_GPU)
        # With a GPU whose load cannot be read, a quiet CPU proves nothing.
        quiet_known = cpu is not None and (gpu is not None or not gpu_expected)
        self.quiet_since = (self.quiet_since if self.quiet_since is not None else now) if quiet_known and not busy else None
        quiet = now - self.quiet_since if self.quiet_since is not None else 0.0

        live = {r["id"]: r for r in act["requests"]}
        self.requests = {k: v for k, v in self.requests.items() if k in live}
        for k, r in live.items():
            self.requests.setdefault(k, Request(r.get("started", now), now)).observe(now, r)

        evidence: list[str] = []
        actions: list[str] = []
        state, inferred = IDLE, False
        elapsed = max((now - q.first_seen for q in self.requests.values()), default=None)

        self.loading_since = (self.loading_since if self.loading_since is not None else now) if act["loading"] else None
        if act["loading"]:
            state = LOADING
            elapsed = max(elapsed or 0, now - self.loading_since)
            evidence.append(f"{', '.join(act['loading'])} is being loaded into memory.")
            if now - self.loading_since >= cfg.stall_seconds * cfg.prompt_multiplier and quiet >= cfg.stall_seconds:
                state = STUCK
                evidence.append(f"It has been loading for {secs(now - self.loading_since)}, and the processor has been quiet for {secs(quiet)}.")
                actions += ["wait", "restart"]
        elif live:
            state = GENERATING if any(r["phase"] == "generating" for r in live.values()) else PROMPT
            for k, r in live.items():
                q = self.requests[k]
                still, waiting = now - q.progress_at, r["phase"] == "prompt"
                limit = cfg.stall_seconds * (cfg.prompt_multiplier if waiting else 1)
                counts = r["tokens"] is not None
                who = f"A request to {r['model']}" if r.get("model") else "A request"
                if counts and still >= limit:
                    state = STUCK
                    what = "no first token has arrived" if waiting else f"its token count has stayed at {r['tokens']}"
                    evidence.append(f"{who} is active, but {what} for {secs(still)}.")
                elif quiet >= cfg.idle_seconds and still >= cfg.idle_seconds:
                    state = STUCK
                    evidence.append(f"{who} is active, but this runtime's processor use has been near zero for {secs(quiet)}.")
                    if counts:
                        evidence.append(f"No new tokens arrived in the last {secs(still)}.")
            if state == STUCK:
                actions += ["wait", "unload", "restart"]
                if quiet and not any("near zero" in e for e in evidence):
                    evidence.append(f"Processor use has also been near zero for {secs(quiet)}.")
                elif busy:
                    evidence.append("The processor is still busy, so it may be working through something slow.")
        elif act["models"] and not act["sees_requests"] and busy:
            self.busy_since = self.busy_since if self.busy_since is not None else now
            state, inferred, elapsed = GENERATING, True, now - self.busy_since
            evidence.append("Inferred from processor use while a model is loaded. This runtime does not report its requests.")
        if not inferred:
            self.busy_since = None

        full = bool(act["queued"]) and bool(act["slots_total"]) and act["slots_busy"] >= act["slots_total"]
        self.full_since = (self.full_since if self.full_since is not None else now) if full else None
        if full and now - self.full_since >= cfg.stall_seconds:
            moving = any(now - q.progress_at < cfg.stall_seconds for q in self.requests.values())
            state = STUCK
            evidence.append(f"{act['queued']} request{'s are' if act['queued'] > 1 else ' is'} waiting, and all {act['slots_total']} slots have been busy for {secs(now - self.full_since)}.")
            if moving:
                evidence.append("Tokens are still arriving, so this is probably a backlog rather than a freeze.")
            actions += ["wait"] if moving else ["wait", "unload", "restart"]

        rates = [x for x in (q.rate(now) for q in self.requests.values()) if x is not None]
        counted = [q.tokens for q in self.requests.values() if q.tokens is not None]
        if state == IDLE:
            evidence.append("A model is loaded and ready." if act["models"] else "No model is loaded.")
        return {"state": state, "label": LABEL[state], "inferred": inferred, "evidence": evidence, "actions": list(dict.fromkeys(actions)), "elapsed": elapsed,
                "tokens": sum(counted) if counted else None, "tps": round(sum(rates), 1) if rates else None}


def error(message: str, processes_alive: bool) -> dict[str, Any]:
    ev = [message]
    if processes_alive:
        ev.append("Its program is still open, so it may be frozen or restarting.")
    return {"state": ERROR, "label": LABEL[ERROR], "inferred": False, "evidence": ev, "actions": ["wait", "restart"], "elapsed": None, "tokens": None, "tps": None}
