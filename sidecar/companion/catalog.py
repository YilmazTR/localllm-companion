"""Catalog loading and validation. Remote catalogs may only replace model data, never install commands."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import httpx
import jsonschema


def catalog_dir() -> Path:
    if env := os.environ.get("COMPANION_CATALOG_DIR"):
        return Path(env)
    base = Path(getattr(sys, "_MEIPASS", "")) if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[2]
    return base / "catalog"


def _read(p: Path) -> Any:
    return json.loads(p.read_text(encoding="utf-8"))


def validate(kind: str, data: Any) -> None:
    schema = _read(catalog_dir() / "schema" / f"{kind}.schema.json")
    jsonschema.Draft202012Validator(schema).validate(data)
    items = data[kind]
    ids = [i["id"] for i in items]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{kind}: duplicate ids")
    if kind == "models":
        for m in items:
            if m["default_quantization"] not in [q["name"] for q in m["quantizations"]]:
                raise ValueError(f"{m['id']}: default_quantization is not in quantizations")


class Catalog:
    def __init__(self, cache: Path | None = None):
        d = catalog_dir()
        self.runtimes = _read(d / "runtimes.json")
        self.models = _read(d / "models.json")
        self.gpus = _read(d / "gpus.json")["gpus"]
        validate("runtimes", self.runtimes)
        validate("models", self.models)
        self.source = "bundled"
        self.cache = cache
        if cache and cache.exists():
            try:
                data = _read(cache)
                validate("models", data)
                if data["catalog_version"] > self.models["catalog_version"]:
                    self.models, self.source = data, "downloaded"
            except Exception:  # a damaged cache must never stop the app
                pass

    def runtime(self, rid: str) -> dict:
        return next((r for r in self.runtimes["runtimes"] if r["id"] == rid), None) or _missing(rid)

    async def refresh(self, url: str) -> str:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True) as c:
            r = await c.get(url)
            r.raise_for_status()
            if len(r.content) > 5_000_000:
                raise ValueError("Catalog file is too large")
            data = r.json()
        validate("models", data)
        self.models, self.source = data, "downloaded"
        if self.cache:
            self.cache.parent.mkdir(parents=True, exist_ok=True)
            self.cache.write_text(json.dumps(data), encoding="utf-8")
        return data["catalog_version"]


def _missing(rid: str) -> dict:
    raise KeyError(rid)


def main() -> int:
    ok = True
    for kind in ("runtimes", "models"):
        try:
            data = _read(catalog_dir() / f"{kind}.json")
            validate(kind, data)
            print(f"{kind}.json: valid ({len(data[kind])} entries, version {data['catalog_version']})")
        except Exception as e:
            ok = False
            print(f"{kind}.json: INVALID: {getattr(e, 'message', e)}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
