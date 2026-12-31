# LocalLLM Companion

A desktop app that checks what your computer can run, installs local LLM runtimes with your consent, manages their models, and shows whether they are working or stuck. Everything runs locally, with no telemetry.

| Page | What it does |
| --- | --- |
| Dashboard | Hardware, runtime ranking, best model per purpose, capability matrix, estimated speed, install assistant |
| Models | Finds runtimes (Automatic) or uses your addresses and folders (Manual), model details, token limits, updates |
| Activity | Live state, tokens, speed, queue, CPU/GPU/RAM, stall warnings with evidence, token counting proxy |
| Updates | Compares installed versions and model digests with an update feed, on your computer |
| Settings | Refresh and stall timing, catalog and feed addresses, manual endpoints, theme |

## Setup

You need Python 3.11+, Node 20+, Rust, and the [Tauri system packages](https://tauri.app/start/prerequisites/).

    make setup      # Python virtual environment and npm packages
    make dev        # run the desktop app
    make dev-web    # or run it in a browser, without Rust

Windows without `make`: 

    python -m venv .venv
    .venv\Scripts\python -m pip install -e ".[dev]"
    npm ci
    npm run tauri dev

## Test

    make test       # catalog validation, pytest, vitest
    make lint       # ruff and TypeScript
    npx playwright install chromium && make e2e     # browser and accessibility tests
    LIVE=1 npx playwright test                      # also uses a real Ollama with granite4:350m

The live test freezes Ollama's worker process for a few seconds to prove that stall detection works.

## Build installers

    make build      # packages the Python service, then builds for the current system

Installers land in `src-tauri/target/release/bundle/`. They are not code-signed, so macOS and Windows will warn before opening them. Each system must build its own installer.

`.github/workflows/installers.yml` builds the Windows and macOS installers on GitHub, then installs and opens each one as a check. Start it from the Actions tab, or push a tag such as `v0.1.1`. Downloads are at the bottom of the run page.

## Update feed

    make feed       # writes feed.json, feed.xml and index.html to public-feed/

`.github/workflows/weekly-feed.yml` runs this every Monday and publishes [Weekly LLM Updates](https://yilmaztr.github.io/localllm-companion/) with GitHub Pages, also as [RSS](https://yilmaztr.github.io/localllm-companion/feed.xml) and [JSON](https://yilmaztr.github.io/localllm-companion/feed.json). The app reads that JSON file by default. Change the address in Settings, or clear it to use the snapshot that came with the app and make no request.

To publish your own copy from a fork, turn on Pages with "GitHub Actions" as the source and change `FEED_URL` in `sidecar/companion/settings.py`. Pages needs a public repository or a paid GitHub plan.

## Project structure

    catalog/            runtimes.json, models.json, gpus.json, feed.json and JSON schemas
    sidecar/companion/  Python service: detection, scoring, installs, connectors, monitor, proxy
    sidecar/tests/      pytest
    src/                React interface and vitest tests
    src-tauri/          Desktop shell (Rust)
    feedgen/            Update feed generator
    scripts/            Catalog builder, packaging, development helpers
    e2e/                Playwright tests
    docs/               architecture.md, catalog-schema.md

## Platform status

| | Linux x64 | macOS | Windows |
| --- | --- | --- | --- |
| App window and packaged build | Tested (Ubuntu 26.04) | Installs and opens (macOS 15 virtual machines, Apple Silicon and Intel) | Installs and opens (Windows virtual machine) |
| CPU, RAM, disk detection | Tested | Shown on the dashboard, not checked against another tool | Shown on the dashboard, not checked against another tool |
| GPU detection and live use | Sample output only | Sample output only | Sample output only |
| Ollama install through the app | Tested | Untested | Untested |
| Other install recipes | Untested | Untested | Untested |

"Sample output only" means the code reads recorded or made-up tool output correctly in tests, but has never met a real GPU.

Tested against real servers: Ollama 0.40.26, llama.cpp build 13719, LM Studio (headless). Jan, KoboldCpp, vLLM, GPT4All and ComfyUI use generic adapters that have not been tried with the real programs. `.github/workflows/ci.yml` runs the unit tests on Linux, macOS and Windows. It does not open the app window or use a GPU.

## What is estimated

- All speed figures, and all memory figures before a model is loaded. The formulas are in [docs/architecture.md](docs/architecture.md).
- GPU memory bandwidth in `catalog/gpus.json` was entered by hand and not checked against vendor pages. Treat speed estimates as rough.
- "Best model" rankings follow a simple rule (fit, speed, size, age), not benchmark scores.
- Without the counting proxy, Ollama and LM Studio activity is inferred from processor use and labelled "inferred".

## Known limitations

- Live GPU use is read for NVIDIA, for AMD on Linux, and for Apple Silicon. On other systems the GPU is "unknown", and idle-based stall detection stays off rather than guessing.
- The proxy counts only requests sent to its address, and counts one text chunk as one token until the runtime reports the exact total.
- A long prompt with no progress reporting can look like a stall. Raise "Extra patience while reading a prompt" if that happens.
- LM Studio publishes no file digests or version number through its API, so updates cannot be compared.
- The feed covers only models in the catalog. For any other Ollama model, "Check for updates" asks its registry directly.
- Restarting a runtime is suggested, not done for you.

## License

[MIT](LICENSE). The runtimes and models the app installs or lists have their own licenses.
