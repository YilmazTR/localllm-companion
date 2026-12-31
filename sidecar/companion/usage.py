"""Live CPU, memory and GPU readings."""
from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path
from typing import Any

import psutil

from .util import clean_env, run


def parse_nvidia(text: str) -> list[dict]:
    out = []
    for ln in text.strip().splitlines():
        p = [x.strip() for x in ln.split(",")]
        if len(p) != 4:
            continue

        def num(s: str) -> float | None:
            try:
                return float(s)
            except ValueError:  # "[N/A]" on some cards
                return None
        used, total = num(p[2]), num(p[3])
        out.append({"name": p[0], "util": num(p[1]), "vram_used_gb": used and round(used * 1.048576 / 1000, 2), "vram_total_gb": total and round(total * 1.048576 / 1000, 2)})
    return out


def parse_ioreg(text: str) -> list[dict]:
    m = re.search(r'"Device Utilization %"=(\d+)', text)
    return [{"name": "Apple GPU", "util": float(m[1]), "vram_used_gb": None, "vram_total_gb": None}] if m else []


def amd_sysfs(root: Path = Path("/sys/class/drm")) -> list[dict]:
    out = []
    for f in sorted(root.glob("card*/device/gpu_busy_percent")):
        try:
            d = f.parent
            used, total = (int((d / n).read_text()) / 1e9 if (d / n).exists() else None for n in ("mem_info_vram_used", "mem_info_vram_total"))
            out.append({"name": "AMD GPU", "util": float(f.read_text()), "vram_used_gb": used and round(used, 2), "vram_total_gb": total and round(total, 2)})
        except (OSError, ValueError):
            continue
    return out


def gpus() -> list[dict]:
    if shutil.which("nvidia-smi", path=clean_env().get("PATH")):
        t = run(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total", "--format=csv,noheader,nounits"], timeout=3)
        if t and (g := parse_nvidia(t)):
            return g
    if sys.platform == "darwin":
        return parse_ioreg(run(["ioreg", "-r", "-d", "1", "-w", "0", "-c", "IOAccelerator"], timeout=3) or "")
    return amd_sysfs() if sys.platform.startswith("linux") else []


class Usage:
    """Keeps process handles between readings, because CPU use is measured since the last call."""

    def __init__(self) -> None:
        self.procs: dict[int, psutil.Process] = {}

    def machine(self) -> dict[str, Any]:
        m = psutil.virtual_memory()
        return {"cpu_pct": psutil.cpu_percent(None), "ram_used_gb": round((m.total - m.available) / 1e9, 2), "ram_total_gb": round(m.total / 1e9, 2), "gpus": gpus()}

    def processes(self, pids: list[int]) -> dict[str, float | None]:
        """CPU as a share of the whole machine, and resident memory, for programs and their children."""
        todo, seen = list(pids), set()
        cpu, ram, known = 0.0, 0, False
        while todo:
            pid = todo.pop()
            if pid in seen:
                continue
            seen.add(pid)
            try:
                p = self.procs.get(pid)
                if not p or not p.is_running():
                    p = self.procs[pid] = psutil.Process(pid)
                    p.cpu_percent(None)  # the first reading is always 0
                else:
                    cpu += p.cpu_percent(None)
                    known = True
                ram += p.memory_info().rss
                todo += [c.pid for c in p.children()]
            except (psutil.Error, OSError):
                self.procs.pop(pid, None)
        return {"cpu_pct": round(cpu / (psutil.cpu_count() or 1), 1) if known else None, "ram_gb": round(ram / 1e9, 2) if seen and ram else None}
