from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from pydantic import BaseModel, Field, field_validator


FEED_URL = "https://yilmaztr.github.io/localllm-companion/feed.json"


def data_dir() -> Path:
    if env := os.environ.get("COMPANION_DATA_DIR"):
        return Path(env)
    home = Path.home()
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", home)) / "LocalLLM Companion"
    if sys.platform == "darwin":
        return home / "Library/Application Support/LocalLLM Companion"
    return Path(os.environ.get("XDG_CONFIG_HOME", home / ".config")) / "localllm-companion"


def check_host(h: str) -> str:
    import ipaddress
    import re
    h = h.strip()
    try:
        ipaddress.ip_address(h.strip("[]"))
        return h
    except ValueError:
        if not re.fullmatch(r"(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,62})(\.[A-Za-z0-9-]{1,63})*", h):
            raise ValueError("Enter a host name or IP address without http:// or a path") from None
    return h


class Endpoint(BaseModel):
    runtime_id: str = Field(max_length=40, pattern=r"^[a-z0-9.-]+$")
    host: str = "127.0.0.1"
    port: int = Field(ge=1, le=65535)
    model_dir: str | None = Field(default=None, max_length=1000)
    api_key: str | None = Field(default=None, max_length=500, pattern=r"^[\x21-\x7e]*$")

    _host = field_validator("host")(check_host)


class Settings(BaseModel):
    mode: str = Field(default="automatic", pattern="^(automatic|manual)$")
    theme: str = Field(default="system", pattern="^(system|light|dark)$")
    refresh_seconds: float = Field(default=1.5, ge=1, le=30)
    stall_seconds: float = Field(default=20, ge=3, le=600)
    prompt_stall_multiplier: float = Field(default=3, ge=1, le=20)
    idle_seconds: float = Field(default=8, ge=3, le=120)
    catalog_url: str = Field(default="", max_length=500)
    feed_url: str = Field(default=FEED_URL, max_length=500)  # empty: use the bundled copy
    endpoints: list[Endpoint] = Field(default_factory=list, max_length=20)

    @field_validator("catalog_url", "feed_url")
    @classmethod
    def https_only(cls, v: str) -> str:
        v = v.strip()
        if v and not (v.startswith("https://") or v.startswith("http://127.0.0.1") or v.startswith("http://localhost")):
            raise ValueError("Use an https:// address")
        return v


class Store:
    def __init__(self, path: Path | None = None):
        self.path = path or data_dir() / "settings.json"
        self.warning: str | None = None
        try:
            self.value = Settings.model_validate_json(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.value = Settings()
        except (OSError, ValueError):
            self.value = Settings()
            self.warning = "Saved settings could not be read, so defaults are in use."

    def save(self, s: Settings) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(s.model_dump(), indent=2), encoding="utf-8")
        tmp.chmod(0o600)  # may hold API keys for local servers
        tmp.replace(self.path)
        self.value, self.warning = s, None
