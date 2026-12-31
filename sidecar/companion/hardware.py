"""Hardware detection. Parsers are pure so they can be tested with captured output from any OS."""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import sys
from pathlib import Path
from typing import Any

import psutil

from .scoring import Hardware
from .util import clean_env, run

GB = 1_000_000_000
DEFAULT_GPU_BW = {"nvidia": 250.0, "amd": 250.0, "intel": 60.0, "apple": 100.0}


def os_key() -> str:
    return {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")


# ---------- pure parsers ----------
def parse_nvidia_smi(text: str) -> list[dict]:
    gpus = []
    for line in text.strip().splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) < 4:
            continue
        num = lambda s: float(s) if re.fullmatch(r"[\d.]+", s) else None
        total = num(p[1])
        gpus.append({"vendor": "nvidia", "name": p[0], "vram_gb": round(total * 1048576 / GB, 1) if total else None,
                     "vram_free_gb": round(num(p[2]) * 1048576 / GB, 1) if num(p[2]) is not None else None, "driver": p[3]})
    return gpus


def parse_rocm_smi(text: str) -> list[dict]:
    try:
        data = json.loads(text[text.index("{"):])
    except ValueError:
        return []
    driver = (data.get("system") or {}).get("Driver version")
    out = []
    for key, c in data.items():
        if not key.startswith("card") or not isinstance(c, dict):
            continue
        low = {k.lower(): v for k, v in c.items()}
        name = low.get("card series") or low.get("card model") or "AMD GPU"
        try:
            total, used = float(low.get("vram total memory (b)", 0)), float(low.get("vram total used memory (b)", 0))
        except ValueError:
            total = used = 0
        out.append({"vendor": "amd", "name": name, "vram_gb": round(total / GB, 1) or None, "vram_free_gb": round((total - used) / GB, 1) if total else None, "driver": driver})
    return out


def parse_lspci(text: str) -> list[dict]:
    out = []
    for line in text.splitlines():
        m = re.search(r"(VGA compatible controller|3D controller|Display controller)[^:]*:\s*(.+)", line)
        if not m:
            continue
        desc = re.sub(r"\s*\(rev \w+\)", "", m[2])
        low = desc.lower()
        vendor = "nvidia" if "nvidia" in low else "amd" if re.search(r"\bamd\b|advanced micro|\bati\b", low) else "intel" if "intel" in low else None
        if not vendor:
            continue  # virtual display adapters are not useful for models
        name = re.findall(r"\[([^\]]+)\]", desc)
        out.append({"vendor": vendor, "name": name[-1] if name and vendor != "intel" else desc, "vram_gb": None, "vram_free_gb": None, "driver": None})
    return out


def parse_system_profiler(text: str, ram_gb: float) -> list[dict]:
    try:
        items = json.loads(text).get("SPDisplaysDataType", [])
    except ValueError:
        return []
    out = []
    for g in items:
        name = g.get("sppci_model") or g.get("_name") or "GPU"
        if name.startswith("Apple"):
            out.append({"vendor": "apple", "name": name, "vram_gb": round(ram_gb, 1), "vram_free_gb": None, "driver": g.get("spdisplays_mtlgpufamilysupport"), "unified": True})
        else:
            m = re.match(r"([\d.]+)\s*(GB|MB)", g.get("spdisplays_vram", "") or g.get("spdisplays_vram_shared", ""))
            v = float(m[1]) / (1 if m[2] == "GB" else 1024) if m else None
            out.append({"vendor": "amd" if "amd" in name.lower() or "radeon" in name.lower() else "intel", "name": name, "vram_gb": v, "vram_free_gb": None, "driver": None})
    return out


def parse_windows_gpus(text: str) -> list[dict]:
    """JSON from WINDOWS_GPU_PS. AdapterRAM is 32-bit and caps at 4 GB, so the registry value wins."""
    try:
        data = json.loads(text)
    except ValueError:
        return []
    out = []
    for g in data if isinstance(data, list) else [data]:
        name = g.get("Name") or ""
        low = name.lower()
        vendor = "nvidia" if "nvidia" in low else "amd" if "amd" in low or "radeon" in low else "intel" if "intel" in low else None
        if not vendor:
            continue
        ram = g.get("Qw") or g.get("AdapterRAM") or 0
        out.append({"vendor": vendor, "name": name, "vram_gb": round(ram / GB, 1) or None, "vram_free_gb": None, "driver": g.get("DriverVersion")})
    return out


WINDOWS_GPU_PS = r"""
$reg = Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}\0*' -ErrorAction SilentlyContinue
$out = Get-CimInstance Win32_VideoController | ForEach-Object {
  $n = $_.Name; $r = $reg | Where-Object { $_.DriverDesc -eq $n } | Select-Object -First 1
  $q = 0; if ($r -and $r.'HardwareInformation.qwMemorySize') { $q = [int64]$r.'HardwareInformation.qwMemorySize' }
  [pscustomobject]@{ Name = $n; AdapterRAM = $_.AdapterRAM; Qw = $q; DriverVersion = $_.DriverVersion }
}
ConvertTo-Json -Compress -InputObject @($out)
"""


def choose_backend(gpu: dict | None, os_name: str, has_rocm: bool, has_vulkan: bool) -> str:
    if not gpu:
        return "cpu"
    if gpu["vendor"] == "apple" or (os_name == "macos" and gpu["vendor"] == "amd"):
        return "metal"
    if gpu["vendor"] == "nvidia" and gpu.get("driver"):
        return "cuda"
    if gpu["vendor"] == "amd" and has_rocm:
        return "rocm"
    return "vulkan" if has_vulkan and gpu["vendor"] in ("nvidia", "amd") else "cpu"


def gpu_bandwidth(name: str, vendor: str, table: list[dict]) -> tuple[float, bool]:
    """Return (GB/s, known). Falls back to a cautious vendor default."""
    norm = re.sub(r"[^a-z0-9]+", " ", name.lower())
    for row in table:
        if all(w in norm.split() for w in re.sub(r"[^a-z0-9]+", " ", row["match"].lower()).split()):
            return float(row["bandwidth_gbps"]), True
    return DEFAULT_GPU_BW.get(vendor, 100.0), False


# ---------- live detection ----------
def cpu_name() -> str:
    if sys.platform == "linux":
        try:
            m = re.search(r"model name\s*:\s*(.+)", Path("/proc/cpuinfo").read_text())
            if m:
                return m[1].strip()
        except OSError:
            pass
    if sys.platform == "darwin":
        out = run(["sysctl", "-n", "machdep.cpu.brand_string"])
        if out:
            return out.strip()
    if sys.platform == "win32":
        out = run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor | Select-Object -First 1).Name"])
        if out:
            return out.strip()
    return platform.processor() or platform.machine()


def os_version() -> str:
    if sys.platform == "darwin":
        return f"macOS {platform.mac_ver()[0]}"
    if sys.platform == "win32":
        build = int(platform.version().split(".")[-1] or 0)
        return f"Windows {'11' if build >= 22000 else platform.release()} (build {build})"
    try:
        return platform.freedesktop_os_release().get("PRETTY_NAME", "Linux")
    except OSError:
        return f"Linux {platform.release()}"


def detect_gpus(ram_gb: float, warnings: list[str]) -> list[dict]:
    found: list[dict] = []
    smi = run(["nvidia-smi", "--query-gpu=name,memory.total,memory.free,driver_version", "--format=csv,noheader,nounits"])
    if smi:
        found += parse_nvidia_smi(smi)
    if sys.platform == "darwin":
        out = run(["system_profiler", "SPDisplaysDataType", "-json"], 15)
        if out:
            found += parse_system_profiler(out, ram_gb)
    elif sys.platform == "win32":
        out = run(["powershell", "-NoProfile", "-Command", WINDOWS_GPU_PS], 20)
        if out:
            found += [g for g in parse_windows_gpus(out) if g["vendor"] != "nvidia" or not smi]
    else:
        rocm = run(["rocm-smi", "--showproductname", "--showmeminfo", "vram", "--showdriverversion", "--json"])
        if rocm:
            found += parse_rocm_smi(rocm)
        pci = run(["lspci"])
        have = {g["vendor"] for g in found}
        if pci:
            extra = [g for g in parse_lspci(pci) if g["vendor"] not in have]
            for g in extra:
                if g["vendor"] == "amd":
                    g["vram_gb"] = amd_sysfs_vram()
                if g["vendor"] == "nvidia":
                    warnings.append("An NVIDIA GPU is present but nvidia-smi did not respond. Install or repair the NVIDIA driver to use it.")
            found += extra
        elif not found:
            warnings.append("lspci is not available, so an unlisted GPU could have been missed.")
    return found


def amd_sysfs_vram() -> float | None:
    best = 0
    for f in Path("/sys/class/drm").glob("card*/device/mem_info_vram_total"):
        try:
            best = max(best, int(f.read_text()))
        except (OSError, ValueError):
            pass
    return round(best / GB, 1) or None


def detect(gpu_table: list[dict]) -> dict[str, Any]:
    warnings: list[str] = []
    mem = psutil.virtual_memory()
    ram = mem.total / GB
    try:
        disk = shutil.disk_usage(Path.home())
        disk_d = {"total_gb": round(disk.total / GB, 1), "free_gb": round(disk.free / GB, 1)}
    except OSError:
        disk_d = {"total_gb": None, "free_gb": None}
        warnings.append("Free disk space could not be read.")
    gpus = detect_gpus(ram, warnings)
    # Primary GPU: the one most useful for inference.
    order = {"apple": 3, "nvidia": 2, "amd": 1, "intel": 0}
    gpus.sort(key=lambda g: (order[g["vendor"]], g["vram_gb"] or 0), reverse=True)
    path = clean_env().get("PATH")
    has_rocm = bool(shutil.which("rocm-smi", path=path) or shutil.which("rocminfo", path=path) or os.environ.get("HIP_PATH"))
    has_vulkan = bool(shutil.which("vulkaninfo", path=path)) or sys.platform == "win32" or any(Path("/usr/share/vulkan/icd.d").glob("*.json")) if sys.platform != "darwin" else False
    primary = gpus[0] if gpus else None
    backend = choose_backend(primary, os_key(), has_rocm, has_vulkan)
    if not gpus:
        warnings.append("No supported GPU was found. Models will run on the CPU, which is slower.")
    elif backend == "cpu":
        warnings.append(f"{primary['name']} was found, but no usable acceleration driver was detected, so estimates use the CPU.")
    bw, known = gpu_bandwidth(primary["name"], primary["vendor"], gpu_table) if primary else (0.0, True)
    if primary and not known:
        warnings.append(f"Memory bandwidth for {primary['name']} is not in the catalog, so speed estimates use a cautious default.")
    return {
        "id": "this-machine", "label": "This machine", "is_mock": False,
        "os": {"key": os_key(), "version": os_version(), "arch": platform.machine()},
        "cpu": {"name": cpu_name(), "physical_cores": psutil.cpu_count(logical=False), "logical_cores": psutil.cpu_count()},
        "ram": {"total_gb": round(ram, 1), "free_gb": round(mem.available / GB, 1)},
        "disk": disk_d, "gpus": gpus, "backend": backend,
        "bandwidth": {"gpu_gbps": bw, "gpu_known": known, "ram_gbps": 45.0},
        "warnings": warnings,
    }


def to_scoring(info: dict) -> Hardware:
    g = info["gpus"][0] if info["gpus"] else {}
    return Hardware(ram_gb=info["ram"]["total_gb"], vram_gb=g.get("vram_gb") or 0.0, backend=info["backend"], unified=bool(g.get("unified")),
                    gpu_bandwidth=info["bandwidth"]["gpu_gbps"], ram_bandwidth=info["bandwidth"]["ram_gbps"], os=info["os"]["key"])


# ---------- example machines ----------
def _mock(id: str, label: str, os_k: str, os_v: str, cpu: str, cores: int, ram: float, backend: str, gpu: dict | None, bw: float, ram_bw: float) -> dict:
    return {"id": id, "label": label, "is_mock": True, "os": {"key": os_k, "version": os_v, "arch": "arm64" if os_k == "macos" else "x86_64"},
            "cpu": {"name": cpu, "physical_cores": cores, "logical_cores": cores * (1 if os_k == "macos" else 2)}, "ram": {"total_gb": ram, "free_gb": round(ram * 0.6, 1)},
            "disk": {"total_gb": 1000.0, "free_gb": 400.0}, "gpus": [gpu] if gpu else [], "backend": backend,
            "bandwidth": {"gpu_gbps": bw, "gpu_known": True, "ram_gbps": ram_bw}, "warnings": []}


def _g(vendor: str, name: str, vram: float, unified: bool = False) -> dict:
    return {"vendor": vendor, "name": name, "vram_gb": vram, "vram_free_gb": None, "driver": "example", "unified": unified}


MOCKS = [
    _mock("laptop-8gb", "8 GB laptop", "windows", "Windows 11", "Intel Core i5-1135G7", 4, 8.0, "cpu", _g("intel", "Intel Iris Xe Graphics", 0.1), 0, 40),
    _mock("rtx-4070", "RTX 4070 12 GB", "windows", "Windows 11", "AMD Ryzen 7 7700", 8, 32.0, "cuda", _g("nvidia", "NVIDIA GeForce RTX 4070", 12.0), 504, 60),
    _mock("m3-pro-36gb", "Mac M3 Pro 36 GB", "macos", "macOS 15", "Apple M3 Pro", 12, 36.0, "metal", _g("apple", "Apple M3 Pro", 36.0, True), 150, 150),
    _mock("rtx-4090", "RTX 4090 24 GB", "linux", "Ubuntu 24.04", "AMD Ryzen 9 7950X", 16, 64.0, "cuda", _g("nvidia", "NVIDIA GeForce RTX 4090", 24.0), 1008, 65),
    _mock("cpu-only", "CPU only, 32 GB", "linux", "Ubuntu 24.04", "Intel Core i7-12700", 12, 32.0, "cpu", None, 0, 50),
]
