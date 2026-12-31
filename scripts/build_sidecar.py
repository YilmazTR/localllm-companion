"""Package the Python sidecar as one executable, named the way Tauri expects."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
rustc = shutil.which("rustc") or str(Path.home() / ".cargo/bin/rustc")
triple = next(ln.split()[1] for ln in subprocess.run([rustc, "-vV"], capture_output=True, text=True, check=True).stdout.splitlines() if ln.startswith("host:"))
ext = ".exe" if sys.platform == "win32" else ""
subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--name", "companion-sidecar", "--paths", str(ROOT / "sidecar"),
                "--add-data", f"{ROOT / 'catalog'}{os.pathsep}catalog", "--collect-submodules", "uvicorn", "--exclude-module", "tkinter",
                "--distpath", str(ROOT / "build/dist"), "--workpath", str(ROOT / "build/work"), "--specpath", str(ROOT / "build"), str(ROOT / "scripts/sidecar_entry.py")], check=True)
out = ROOT / "src-tauri/binaries" / f"companion-sidecar-{triple}{ext}"
out.parent.mkdir(parents=True, exist_ok=True)
shutil.copy2(ROOT / "build/dist" / f"companion-sidecar{ext}", out)
print(f"{out} ({out.stat().st_size / 1e6:.0f} MB)")
