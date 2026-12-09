.PHONY: setup check lint fmt types quirks test hooks

setup: ## install the workspace and the git hooks
	uv sync
	.githooks/install

check: lint types quirks test ## everything CI runs

lint:
	uv run ruff check .
	uv run ruff format --check .

fmt:
	uv run ruff check --fix .
	uv run ruff format .

types:
	uv run mypy

quirks: ## every quirk loads, and points to evidence that exists
	uv run python -m zxanner_device.quirks check .

test:
	uv run pytest

hooks:
	.githooks/install
