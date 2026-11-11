# zt-nms — developer commands. See CLAUDE.md.
SHELL := /bin/bash
.DEFAULT_GOAL := help

.PHONY: help setup test test-unit lint fmt

help: ## List targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  %-12s %s\n", $$1, $$2}'

setup: ## Install dependencies (uv sync) and pre-commit hooks
	uv sync --all-groups
	uv run pre-commit install

test: ## Run all tests (integration tests need `make up` + `make lab-up`)
	uv run pytest

test-unit: ## Run tests that need no infrastructure
	uv run pytest -m "not integration"

lint: ## ruff (lint + format check) and mypy
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy

fmt: ## Auto-format and auto-fix
	uv run ruff format .
	uv run ruff check --fix .
