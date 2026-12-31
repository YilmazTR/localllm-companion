from __future__ import annotations

import os
import subprocess
import sys


def run(argv: list[str], timeout: float = 8) -> str | None:
    """Run a read-only probe with an argument list. Returns None on any failure."""
    try:
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0  # type: ignore[attr-defined]
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL, creationflags=flags, env=clean_env())
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return p.stdout if p.returncode == 0 else None


def clean_env() -> dict[str, str]:
    """Undo PyInstaller's library path so child programs load the system's own libraries.
    Also adds the usual install folders, which desktop-launched apps often lack in PATH."""
    env = dict(os.environ)
    env.pop("COMPANION_TOKEN", None)
    if getattr(sys, "frozen", False):
        for k in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
            orig = env.pop(k + "_ORIG", None)
            env.pop(k, None)
            if orig:
                env[k] = orig
    if sys.platform != "win32":
        home = os.path.expanduser("~")
        extra = ["/opt/homebrew/bin", "/usr/local/bin", "/home/linuxbrew/.linuxbrew/bin", f"{home}/.local/bin", f"{home}/.lmstudio/bin", "/opt/rocm/bin"]
        parts = env.get("PATH", "/usr/bin:/bin").split(os.pathsep)
        env["PATH"] = os.pathsep.join(parts + [p for p in extra if p not in parts])
    return env
