PYTHON ?= python3
NPM ?= npm
NPM_CACHE ?= $(HOME)/.npm
HOST ?= 127.0.0.1
PORT ?= 8000

.PHONY: install test lint typecheck run export clean

install:
	$(PYTHON) -m venv .venv
	.venv/bin/python -m pip install --upgrade pip
	.venv/bin/python -m pip install -e ".[dev]"
	cd web && $(NPM) install --no-audit --no-fund --cache $(NPM_CACHE)

test:
	$(PYTHON) -m pytest -q
	cd web && npx vitest run

lint:
	$(PYTHON) -m ruff check .
	cd web && npx tsc --noEmit

typecheck:
	cd web && npx tsc --noEmit

run:
	$(PYTHON) -m uvicorn server.app:create_app --factory --host $(HOST) --port $(PORT)

export:
	$(PYTHON) cli.py export . --output analysis.json

clean:
	rm -rf .pytest_cache .ruff_cache web/dist
	find . -name '__pycache__' -type d -prune -exec rm -rf {} +
