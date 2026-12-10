.PHONY: setup check lint fmt types structure test version openapi ui check-ui e2e bench hooks

setup: ## install the workspace and the git hooks
	uv sync --all-packages
	.githooks/install

check: lint types structure test ## everything CI runs

lint:
	uv run ruff check .
	uv run ruff format --check .

fmt:
	uv run ruff check --fix .
	uv run ruff format .

types:
	uv run mypy

structure: ## the rules of the design that code can check
	uv run python -m zxanner_device.quirks check .
	uv run python tools/checks/structure.py .
	uv run python tools/version.py check
	uv run python -m zxanner_service.schema docs --check

test:
	uv run pytest

version: ## print the version
	@uv run python tools/version.py

openapi: ## write the committed contract from the code
	uv run python -m zxanner_service.schema docs
	cd ui && npm run api
	uv run python tools/ui_devices.py

ui/node_modules: ui/package-lock.json
	cd ui && npm ci --no-audit --no-fund && touch node_modules

ui: ui/node_modules ## build the web UI into the service's package
	cd ui && npm run build

check-ui: ui/node_modules ## what CI runs on the UI
	cd ui && npm run lint && npm run types && npm test

e2e: ui ## the UI and the service together, in a browser, against fake scanners
	cd ui && npx playwright install chromium && npm run e2e

bench: ## measure the pipeline on the reference set, and write bench/results/
	uv run python -m bench.measure --check

hooks:
	.githooks/install
