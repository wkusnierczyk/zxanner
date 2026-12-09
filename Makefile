.PHONY: setup check lint fmt types structure test hooks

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

test:
	uv run pytest

hooks:
	.githooks/install
