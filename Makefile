.PHONY: setup check lint fmt types test hooks

setup: ## install the workspace and the git hooks
	uv sync
	.githooks/install

check: lint types test ## everything CI runs

lint:
	uv run ruff check .
	uv run ruff format --check .

fmt:
	uv run ruff check --fix .
	uv run ruff format .

types:
	uv run mypy

test:
	uv run pytest

hooks:
	.githooks/install
