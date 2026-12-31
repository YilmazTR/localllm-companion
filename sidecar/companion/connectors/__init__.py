from .base import Connector, ConnectorError
from .generic import ComfyUIConnector, OpenAIConnector
from .llamacpp import LlamaCppConnector
from .lmstudio import LMStudioConnector
from .ollama import OllamaConnector

ADAPTERS: dict[str, type[Connector]] = {
    "ollama": OllamaConnector, "lmstudio": LMStudioConnector, "llamacpp": LlamaCppConnector,
    "openai": OpenAIConnector, "comfyui": ComfyUIConnector,
}


def make(runtime: dict, host: str, port: int, api_key: str | None = None) -> Connector:
    return ADAPTERS[runtime["adapter"]](runtime, host, port, api_key)


__all__ = ["ADAPTERS", "Connector", "ConnectorError", "make"]
