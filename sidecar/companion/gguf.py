"""Read model facts from a GGUF header without loading the weights. Also scans model folders."""
from __future__ import annotations

import os
import re
import struct
from pathlib import Path
from typing import Any, BinaryIO

from .connectors.base import ConnectorError, model
from .connectors.ollama import arch_from_info

SCALAR = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}
MAX_STRING, MAX_KEYS, MAX_ARRAY, MAX_FILES = 4_000_000, 10_000, 5_000_000, 500
QUANT = re.compile(r"(?i)(?:^|[-_.])((?:UD-)?I?Q\d(?:_[A-Z0-9]+)*|BF16|F16|F32)(?=[-_.]|$)")
SPLIT = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.I)


def _num(f: BinaryIO, fmt: str) -> Any:
    n = struct.calcsize(fmt)
    b = f.read(n)
    if len(b) != n:
        raise ValueError("truncated file")
    return struct.unpack(fmt, b)[0]


def _str(f: BinaryIO, keep: bool = True) -> str | None:
    n = _num(f, "<Q")
    if n > MAX_STRING:
        raise ValueError("unreasonable string length")
    if not keep:
        f.seek(n, 1)
        return None
    return f.read(n).decode("utf-8", "replace")


def _value(f: BinaryIO, t: int) -> Any:
    if t == 8:
        return _str(f)
    if t == 9:
        et, n = _num(f, "<I"), _num(f, "<Q")
        if n > MAX_ARRAY:
            raise ValueError("unreasonable array length")
        if et == 8:
            for _ in range(n):
                _str(f, keep=False)
            return None
        size = struct.calcsize(SCALAR[et])
        if n > 4096:  # vocabulary data; nothing we need
            f.seek(n * size, 1)
            return None
        return [_num(f, SCALAR[et]) for _ in range(n)]
    return _num(f, SCALAR[t])


def read_header(path: Path) -> dict[str, Any]:
    with path.open("rb") as f:
        if f.read(4) != b"GGUF":
            raise ValueError("not a GGUF file")
        if _num(f, "<I") not in (2, 3):
            raise ValueError("unsupported GGUF version")
        _num(f, "<Q")
        count = _num(f, "<Q")
        if count > MAX_KEYS:
            raise ValueError("unreasonable header")
        out = {}
        for _ in range(count):
            key = _str(f) or ""
            try:
                out[key] = _value(f, _num(f, "<I"))
            except KeyError as e:
                raise ValueError("unknown value type") from e
        return out


def scan_folder(folder: str) -> list[dict]:
    root = Path(folder).expanduser()
    if not root.is_absolute():
        raise ConnectorError("Enter the full path of the folder.")
    if not root.is_dir():
        raise ConnectorError("That folder does not exist.")
    try:
        os.listdir(root)
    except PermissionError:
        raise ConnectorError("This app is not allowed to read that folder. Change its permissions or choose another one.") from None
    out: list[dict] = []
    for d, dirs, files in os.walk(root):  # does not follow links, so loops are impossible
        dirs[:] = [x for x in dirs if not x.startswith(".")]
        for name in sorted(files):
            low = name.lower()
            if not low.endswith((".gguf", ".safetensors")) or low.startswith("mmproj"):
                continue
            p = Path(d) / name
            part = SPLIT.search(name)
            if part and part[1] != "00001":
                continue
            try:
                parts = [p] if not part else [p.with_name(name[:part.start()] + f"-{i:05d}-of-{part[2]}.gguf") for i in range(1, int(part[2]) + 1)]
                size = sum(x.stat().st_size for x in parts if x.exists())
                info, problem = {}, None
                if low.endswith(".gguf"):
                    try:
                        info = read_header(p)
                    except (ValueError, OSError) as e:
                        problem = f"The file header could not be read ({e})."
                a = info.get("general.architecture")
                q = QUANT.search(p.stem)
                n = info.get("general.parameter_count")
                out.append(model(str(p), name=info.get("general.name") or p.stem, size_bytes=size, format=p.suffix[1:].lower(), family=a, quantization=q[1].upper() if q else None,
                                 parameters=info.get("general.size_label") or (f"{n / 1e9:.1f}B" if n else None), context_length=info.get(f"{a}.context_length"), modified_at=p.stat().st_mtime,
                                 license=info.get("general.license"), template=info.get("tokenizer.chat_template"), architecture=arch_from_info(info), path=str(p), problem=problem))
            except OSError:
                continue
            if len(out) >= MAX_FILES:
                return out
    return out
