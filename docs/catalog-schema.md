# Catalog reference

The JSON schemas in `catalog/schema/` are the authority. Check changes with `make validate`.

## runtimes.json

| Field | Meaning |
| --- | --- |
| `id`, `name`, `summary` | Identity. `id` is lowercase and permanent |
| `homepage`, `download_url`, `docs_url` | Official pages, https only |
| `default_port` | Port of the local API |
| `adapter` | Connector class: `ollama`, `lmstudio`, `llamacpp`, `openai` or `comfyui` |
| `process_names`, `binary` | How a running or installed copy is recognized, in lower case |
| `release_feed` | `{"type": "github", "repo": "owner/name"}` or `{"type": "homebrew_cask", "name": "..."}` |
| `platforms` | Supported acceleration per system: `cuda`, `rocm`, `metal`, `vulkan`, `cpu` |
| `features` | True or false for `chat`, `tools`, `vision`, `embeddings`, `image`, `video`, `voice` |
| `ease` | 1 to 5, a small factor in the ranking |
| `install` | One recipe per system |

An install recipe has:

| Field | Meaning |
| --- | --- |
| `cli` | Text for the user to copy |
| `steps` | What the app may run after consent. Leave it out to offer only the copy and download options |
| `requires` | Programs that must already be installed, such as `curl` or `zstd` |
| `verify` | Argument list that must succeed after the install |
| `uninstall` | Text for the user to copy |

A step is one of:

- `{"type": "run", "argv": [...], "needs_root": true}`. `needs_root` is optional. `{download}` in `argv` becomes the path of the downloaded file.
- `{"type": "download", "url": "...", "filename": "...", "verify": {"type": "github_release", "repo": "owner/name", "asset": "file"}}`. `verify` compares the file with the SHA-256 that GitHub publishes for that release file.

See the `ollama` entry for a full example.

### Add a runtime

1. Add an entry to `catalog/runtimes.json`. If its server follows the OpenAI API, use `"adapter": "openai"` and you are done.
2. Otherwise, add a class in `sidecar/companion/connectors/` that extends `Connector`. Only `detect()` and `list_models()` are required. Register it in `connectors/__init__.py` and add its name to the schema.
3. Add it to the `RUNTIMES` list in `src/components/Endpoints.tsx` so it appears in Manual mode.
4. Run `make test`.

## models.json

| Field | Meaning |
| --- | --- |
| `id`, `name`, `family`, `license`, `release_year` | Identity |
| `source`, `source_url` | `ollama` or `huggingface`, and the model page |
| `runtimes` | Runtime ids that can use it |
| `parameters_b` | Billions of parameters, or null |
| `context_length` | Maximum tokens, or null when it does not apply |
| `capabilities` | Purpose tags such as `chat`, `coding`, `agents`, `vision`, `image-gen`, `video-gen`, `speech-to-text`, `text-to-speech`, `embeddings` |
| `architecture` | Layer data for the context cache, or null |
| `digest` | Registry digest (Ollama) or repository revision (Hugging Face) |
| `quantizations` | `name`, `tag`, `file_size_bytes`, `min_vram_gb`, `min_ram_gb`, and for some models `files` and `largest_file_bytes` |
| `default_quantization` | Must match one of the names above |

`python scripts/build_catalog.py` rebuilds this file from live registries. Its tables decide which models are included.

## gpus.json

Memory bandwidth by GPU name, used for speed estimates. Entered by hand.

## feed.json

Written by `python -m feedgen`; do not edit it. It holds `schema_version`, `generated_at`, `runtimes` (latest version, link, date, build), `models` (digest per tag), `news` and `problems`. An entry with `stale: true` could not be rechecked and keeps its previous value.
