# Windows: run these from Git Bash, or copy the commands from README.md.
ifeq ($(OS),Windows_NT)
PY := .venv/Scripts/python.exe
SYSPY ?= python
else
PY := .venv/bin/python
SYSPY ?= python3
endif

.PHONY: setup dev dev-web test e2e lint validate sidecar build feed clean

setup:            ## Install Python and Node dependencies
	$(SYSPY) -m venv .venv
	$(PY) -m pip install -e ".[dev]"
	npm ci

dev:              ## Run the desktop app
	npm run tauri dev

dev-web:          ## Run the UI in a browser with a local sidecar
	PYTHON=$(PY) bash scripts/dev_web.sh

test: validate    ## Unit tests
	$(PY) -m pytest -q
	npm test

e2e:              ## Browser and accessibility tests (npx playwright install chromium first)
	npx playwright test

lint:
	$(PY) -m ruff check .
	npm run typecheck

validate:         ## Validate the catalogs against their JSON schemas
	PYTHONPATH=sidecar $(PY) -m companion.catalog

sidecar:          ## Package the Python sidecar as one executable
	$(PY) scripts/build_sidecar.py

build: sidecar    ## Build installers for the current system
	npm run tauri build -- --config src-tauri/tauri.release.conf.json

feed:             ## Generate the update feed into public-feed/
	$(PY) -m feedgen --out public-feed

clean:
	rm -rf dist build public-feed test-results src-tauri/target src-tauri/binaries
