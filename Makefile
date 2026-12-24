# zt-nms — developer commands.
SHELL := /bin/bash
.DEFAULT_GOAL := help

.PHONY: i18n-extract i18n-new lab-seed-neo4j help setup check-env test test-volume test-unit bench-snmp bench-poller profiles-check lint fmt image bundle test-install test-upgrade up down logs migrate create-admin lab-fetch lab-requirements lab-up lab-down lab-seed lab-vrp-up lab-vrp-down

help: ## List targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  %-12s %s\n", $$1, $$2}'

setup: ## Install dependencies (uv sync) and pre-commit hooks
	uv sync --all-groups
	uv run pre-commit install

test: ## Run all tests (integration tests need `make up` + `make lab-up`)
	uv run pytest

test-unit: ## Run tests that need no infrastructure
	uv run pytest -m "not integration"

bench-snmp: ## SNMP client benchmark (50 lab nodes, v2c and v3) -> docs/bench/snmp-m2.md
	uv run python scripts/bench_snmp.py --nodes 50 --cycles 20 --out docs/bench/snmp-m2.md

bench-poller: ## Poller benchmark (50 lab nodes, scratch database) -> docs/bench/poller-m6.md
	uv run python scripts/bench_poller.py --nodes 50 --interval 60 --cycles 5 --out docs/bench/poller-m6.md

profiles-check: ## Validate every vendor profile against its test recordings (no code involved)
	uv run python -m ztnms.modules.discovery.validate profiles lab/recordings --check-mib-names

lint: ## ruff (lint + format check) and mypy
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy

fmt: ## Auto-format and auto-fix
	uv run ruff format .
	uv run ruff check --fix .

# --- Application stack (compose project zt-nms) ---------------------------------------------
# When the lab is up, also attach zt-api to it (dev only, see docker-compose.labnet.yml).
LABNET := $(shell docker network inspect zt-lab-sim >/dev/null 2>&1 && echo "-f docker-compose.labnet.yml")
# Dev only: offer the LibreNMS reference MIBs as an import folder (never in git/bundle).
MIBREF := $(shell test -d lab/reference/librenms/mibs && echo "-f docker-compose.mibref.yml")
# Dev only (ADR-081, ADR-013): when the Docker network of the VM's Ollama (`ia-general_default`) exists,
# `make up` joins zt-api to it and turns the assistant's agent on, like LABNET does for the lab. The
# network is only joined, never modified. `make up OLLAMA=0` skips it (the assistant answers with rules).
OLLAMANET := $(if $(filter 0,$(OLLAMA)),,$(shell docker network inspect ia-general_default >/dev/null 2>&1 && echo "-f docker-compose.ollama.yml"))
COMPOSE := docker compose -p zt-nms -f docker-compose.yml -f docker-compose.dev.yml $(LABNET) $(MIBREF) $(OLLAMANET)
VERSION ?= $(shell sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml | head -1)

image: ## Build the product image zt-nms:$(VERSION)
	docker build --build-arg ZTNMS_VERSION=$(VERSION) -t zt-nms:$(VERSION) .

up: ## Build zt-nms:dev and start db + migrate + api + worker + backup; wait until healthy (web on :8480)
	@test -f .env || { echo "missing .env: cp .env.example .env and fill it in"; exit 1; }
	@mkdir -p backups mibs-import $(if $(MIBREF),mibs-import/librenms-reference)
	$(COMPOSE) up -d --build --wait zt-db zt-migrate zt-api zt-worker zt-poller zt-trapd zt-backup

down: ## Stop the zt-nms stack (keeps data volumes; never uses -v)
	$(COMPOSE) down

logs: ## Follow logs of the app containers
	$(COMPOSE) logs -f zt-migrate zt-api zt-worker zt-poller zt-trapd zt-backup

migrate: ## Apply migrations of the core and the active modules (from the host)
	uv run ztnms migrate

check-env: ## Compare ZTNMS_MODULES of ./.env with the factory list and print the exact line (reads only that line; never writes)
	uv run python scripts/check_env.py --env $(or $(ENV),.env)

test-volume: ## Import of 1,000 and 10,000 synthetic rows with time and memory (about 5 minutes)
	ZTNMS_TEST_VOLUME=1 uv run pytest tests/integration/test_import_volume.py -s -q

test-install: ## Clean-install test of dist/zt-nms-$(VERSION)-offline.tar.gz on an isolated server
	scripts/test_install.sh dist/zt-nms-$(VERSION)-offline.tar.gz

test-upgrade: ## Upgrade test: OLD=<old bundle> -> dist/zt-nms-$(VERSION)-offline.tar.gz
	@test -n "$(OLD)" || { echo "usage: make test-upgrade OLD=dist/zt-nms-<old>-offline.tar.gz"; exit 2; }
	scripts/test_upgrade.sh $(OLD) dist/zt-nms-$(VERSION)-offline.tar.gz

bundle: ## Build the offline bundle dist/zt-nms-$(VERSION)-offline.tar.gz
	scripts/build_bundle.sh $(VERSION)

create-admin: ## Create an admin in the dev stack if none exists (prints a one-time password)
	$(COMPOSE) run --rm --no-deps zt-migrate create-admin --if-none

# --- Simulated lab (compose project zt-lab, see docs/LAB.md) --------------------------------
LAB_COMPOSE := docker compose -p zt-lab -f lab/docker-compose.lab.yml

lab-fetch: ## Download pinned third-party lab recordings (LibreNMS, GPL, lab-only)
	lab/scripts/fetch_librenms_recordings.sh

lab-requirements: ## Export the lab group pins from uv.lock for the snmpsim image
	uv export --only-group lab --no-emit-project --no-header --no-annotate --quiet \
		-o lab/snmpsim/requirements.txt
	uv export --only-group labcli --no-emit-project --no-header --no-annotate --quiet \
		-o lab/cli-sim/requirements.txt

lab-up: lab-fetch lab-requirements ## (Re)build and (re)create the lab and wait until healthy
	$(LAB_COMPOSE) up -d --build --force-recreate --wait

lab-seed: ## Seed the DEV db with the lab SNMP credentials and bind them to the lab nodes (NODES=1 ONLY=ip,ip REDISCOVER=1 LINKS=1)
	uv run python lab/scripts/seed_lab.py $(if $(NODES),--add-nodes) $(if $(ONLY),--only $(ONLY)) $(if $(REDISCOVER),--rediscover) $(if $(LINKS),--links)

lab-seed-neo4j: ## Load the FICTITIOUS transport graph into zt-lab-neo4j (idempotent; the only writer of Neo4j)
	uv run python lab/scripts/seed_neo4j.py

lab-vrp-up: ## Bring up the Huawei VRP lab (containerlab+vrnetlab, ~16 GB RAM, needs sudo for containerlab)
	lab/scripts/vrp_lab.sh up

lab-vrp-down: ## Destroy ONLY the zt-lab-vrp lab and its management network
	lab/scripts/vrp_lab.sh down

lab-down: ## Stop and remove ONLY the zt-lab compose project
	$(LAB_COMPOSE) down

# --- interface languages (Spanish is the source language; see src/ztnms/i18n.py) ---
i18n-extract: ## extract the marked texts into src/ztnms/locale/messages.pot and merge them into every language
	uv run python scripts/i18n_extract.py
i18n-new: ## new language: make i18n-new LANG=pt  (creates src/ztnms/locale/pt/LC_MESSAGES/messages.po)
	uv run pybabel init -i src/ztnms/locale/messages.pot -d src/ztnms/locale -l $(LANG) --no-wrap
