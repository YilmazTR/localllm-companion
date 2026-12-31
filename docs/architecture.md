# Architecture

    Tauri window (React)  --HTTP + token-->  Python sidecar (127.0.0.1, random port)
                                                |-- hardware tools (nvidia-smi, rocm-smi, system_profiler, WMI, lspci)
                                                |-- runtimes (Ollama, LM Studio, llama.cpp, ...)
                                                |-- registries and feeds (only when needed)
    Your chat app  --optional-->  counting proxy (127.0.0.1)  -->  runtime

## Processes

The Rust shell creates a random token, starts the sidecar with the token in its environment, and reads the chosen port from its first output line. The sidecar stops when its input closes, so it cannot outlive the window, even after a crash.

## Sidecar modules

| Module | Role |
| --- | --- |
| `hardware.py` | Detection, one parser per tool, example machines |
| `scoring.py` | Pure functions: memory, fit, speed, ratings, recommendations |
| `catalog.py` | Loads and validates catalogs |
| `installer.py` | Install plans, consent, live output, verification |
| `discovery.py` | Finds runtimes by process, port and install path |
| `connectors/` | One class per runtime, shared interface in `base.py` |
| `manage.py`, `updates.py` | Model details, digest checks, download queue |
| `stall.py` | Pure state machine and stall rules |
| `monitor.py`, `usage.py` | Sampling loop, CPU/GPU/RAM readings |
| `proxy.py` | Optional token counting |
| `feed.py` | Compares installed versions with the feed |

## Estimates

- Memory = file size + context cache + 0.5 GB + 5% of file size.
- Context cache = 2 bytes x cached values per token (from the model's own layer data) x context length. Sliding-window layers stop growing at their window.
- Speed = memory bandwidth x efficiency / bytes read per token. Efficiency is 0.65 for CUDA and Metal, 0.55 for ROCm and CPU, 0.5 for Vulkan. Mixture-of-experts models read only their active share. Results are capped at 250 tokens/s.
- 3 GB of RAM is kept for the system. macOS is assumed to give the GPU 75% of unified memory.

## Activity states

Idle, Loading model, Processing prompt, Generating, Possibly stuck, Error. With the default settings, "Possibly stuck" appears when:

1. A request is active and its token count has not moved for 20 seconds, or 60 seconds before the first token.
2. A request is active, nothing has progressed, and CPU and GPU have been quiet for 8 seconds. This is skipped if a GPU exists but cannot be read.
3. Requests are waiting while every slot has been busy for 20 seconds. If tokens still arrive, the message says it is probably a backlog.

A runtime whose port is open but which does not answer within 4 seconds is shown as Error, not as stopped. Each runtime is sampled separately, so a frozen one does not delay the others. Sampling stops a minute after the Activity page was last open.

| Runtime | Source of live data |
| --- | --- |
| llama.cpp | `/slots` for tokens, `/metrics` for queue length (needs `--metrics`) |
| Ollama | `/api/ps` for loaded models; requests through the proxy, or inferred |
| LM Studio | `/api/v1/models` for loaded models; requests through the proxy, or inferred |

## Security

- The sidecar listens on 127.0.0.1, requires the token on every call, and checks the Host header.
- Commands are argument lists and never pass through a shell. They come only from the bundled `runtimes.json`; downloaded catalogs can replace model data only.
- An install plan shows the exact commands, needs explicit confirmation, works once, and expires after 10 minutes. Downloaded installers are checked against a published SHA-256 where the project provides one.
- The app contacts only runtime addresses found by a scan or entered by the user.
- The proxy listens on 127.0.0.1, checks Host, passes Origin on so the runtime's own protection still applies, and stores no prompts or replies.
- API keys for manual endpoints are kept in plain text in the settings file, which only your user account can read on macOS and Linux.
- Feed text is untrusted: it is stripped to plain text, escaped, and limited to https links.

## Network use

The update feed (by default on yilmaztr.github.io, read on launch and at most every 12 hours; clear the address in Settings to stop it), the catalog address you configure, model registries (registry.ollama.ai, hf.co) when you check for updates, and installer downloads you approve. Requests carry no machine data. As with any download, the server sees your IP address and which file you asked for.
