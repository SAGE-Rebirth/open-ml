# ============================================================================
# OpenML — convenience targets. Always run from the project root.
# ============================================================================
SHELL := /bin/bash
export OPENML_PROJECT_DIR := $(shell pwd)
# Deterministic builds: BuildKit's default provenance attestation gives every
# rebuild a NEW image ID even when fully cached → the tag moves, running
# containers are left on an untagged ID, and superseded images pile up.
export BUILDX_NO_DEFAULT_ATTESTATIONS := 1

# Every target that talks to compose should see ALL profiles where it matters
# (stop/logs/ps/down); plain `docker compose` only sees the core services.
COMPOSE     := docker compose
COMPOSE_ALL := docker compose --profile "*"
# Recommended Docker Desktop VM memory (CLAUDE.md: give the VM ~12–14 GB)
MIN_VM_GB   ?= 12

# Ensure a .env exists (copied from the example) before any compose call
ENV_FILE := .env
$(ENV_FILE):
	@cp .env.example .env && echo "Created .env from .env.example"

.PHONY: help
help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
	  | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

# --- preflight: fail fast with a useful message instead of a socket error ---
.PHONY: check
check: ## Preflight: Docker running? enough VM memory?
	@command -v docker >/dev/null 2>&1 || { echo "✘ docker CLI not found — install Docker Desktop"; exit 1; }
	@docker info >/dev/null 2>&1 || { \
	  echo "✘ Docker daemon is not reachable (Docker Desktop quit? Mac slept?)"; \
	  echo "  → run: open -a Docker   then wait ~30–60 s and retry"; exit 1; }
	@mem=$$(docker info --format '{{.MemTotal}}' 2>/dev/null); \
	  gb=$$(( mem / 1073741824 )); \
	  if [ "$$gb" -lt "$(MIN_VM_GB)" ]; then \
	    echo "⚠ Docker VM has ~$${gb} GB RAM; OpenML expects $(MIN_VM_GB)–14 GB (Docker Desktop → Settings → Resources)."; \
	    echo "  Core runs fine; run only one or two extra stacks at a time."; \
	  fi
	@# host ports held by a NON-docker process → that stack's container can't bind
	@[ -f $(ENV_FILE) ] || exit 0; command -v lsof >/dev/null 2>&1 || exit 0; \
	  for kv in $$(grep -E '^[A-Z_]+_PORT=' $(ENV_FILE) | sed 's/[[:space:]]*#.*//'); do \
	    var=$${kv%%=*}; port=$${kv#*=}; \
	    owner=$$(lsof -nP -iTCP:$$port -sTCP:LISTEN 2>/dev/null | awk 'NR>1 && $$1 !~ /^com\.docke/ {print $$1"(pid "$$2")"; exit}'); \
	    [ -n "$$owner" ] && echo "⚠ port $$port ($$var) is taken by $$owner — its stack won't start. Stop that process or set $$var=<free port> in .env"; \
	  done; true

.PHONY: up
up: $(ENV_FILE) check ## Start CORE stack (postgres, minio, redis, dashboard)
	$(COMPOSE) up -d --build
	@echo ""
	@echo "  OpenML console:  http://localhost:$${DASHBOARD_PORT:-8080}"
	@echo "  MinIO console:   http://localhost:$${MINIO_CONSOLE_PORT:-9001}"

.PHONY: down
down: check ## Stop and remove ALL OpenML containers (keeps volumes/data)
	$(COMPOSE_ALL) down

.PHONY: stop
stop: check ## Stop everything but keep containers (fast restart, frees RAM)
	$(COMPOSE_ALL) stop

.PHONY: develop
develop: $(ENV_FILE) check ## Start the develop stack (JupyterLab)
	$(COMPOSE) up -d --build jupyter
	@echo "  JupyterLab:  http://localhost:$${JUPYTER_PORT:-8888}  (token: $${JUPYTER_TOKEN:-openml})"

.PHONY: build
build: $(ENV_FILE) check ## Build local images (core: dashboard + minio, and jupyter)
	$(COMPOSE) build
	$(COMPOSE) build jupyter

# Images float on :latest / unpinned packages, but plain `up` never re-pulls a
# tag it already has — so "latest" only moves when you run this.
.PHONY: update
update: $(ENV_FILE) check ## Pull newest images, rebuild all on newest bases, migrate Postgres, restart
	@running=$$($(COMPOSE_ALL) ps --services --status running 2>/dev/null | tr '\n' ' '); \
	  echo "→ pulling newest service images…"; \
	  $(COMPOSE_ALL) pull --ignore-buildable --ignore-pull-failures --quiet; \
	  echo "→ rebuilding local images on newest base images + packages (can take a while)…"; \
	  $(COMPOSE_ALL) build --pull || exit 1; \
	  echo "→ checking Postgres major version…"; \
	  bash scripts/pg-upgrade.sh || exit 1; \
	  echo "→ restarting core + previously running services on the new images…"; \
	  $(COMPOSE) up -d && { [ -z "$$running" ] || $(COMPOSE) up -d $$running; }; \
	  echo "→ removing superseded OpenML images (old versions no container uses)…"; \
	  bash scripts/clean-images.sh --stale; \
	  echo "✔ updated — run 'make health'"

# images are matched by REPOSITORY, so old versions (e.g. grafana:11.4.0 after
# moving to :latest) are found too; other projects' images are never touched
.PHONY: clean-images
clean-images: check ## Remove superseded OpenML images (old versions no container uses)
	@bash scripts/clean-images.sh --stale

.PHONY: pg-upgrade
pg-upgrade: check ## Migrate Postgres data to the image's major version (dump → restore, keeps old copy)
	@bash scripts/pg-upgrade.sh

.PHONY: ps
ps: check ## Show status of all OpenML containers
	$(COMPOSE_ALL) ps -a

.PHONY: health
health: check ## Health sweep: every managed container's status
	@docker ps -a --filter label=openml.managed=true \
	  --format 'table {{.Names}}\t{{.Status}}' | sort
	@bad=$$(docker ps --filter label=openml.managed=true --filter health=unhealthy -q | wc -l | tr -d ' '); \
	  [ "$$bad" = "0" ] && echo "✔ no unhealthy containers" || { echo "✘ $$bad unhealthy container(s)"; exit 1; }

.PHONY: logs
logs: check ## Tail logs (usage: make logs S=jupyter)
	$(COMPOSE_ALL) logs -f --tail=200 $(S)

.PHONY: config
config: $(ENV_FILE) ## Validate & render the merged compose config
	$(COMPOSE_ALL) config

.PHONY: prune
prune: check ## Reclaim disk: dangling images, stopped junk, unused build cache
	docker builder prune -f
	docker image prune -f
	docker volume prune -f
	@echo "reclaimed — run 'docker system df' to check"

# Everything OpenML owns, and nothing else (other projects' containers, images
# and volumes are never touched):
#   1. Gitea Actions job containers (spawned by act-runner, not compose; labeled
#      openml.project=openml via cicd/runner-config.yaml) + their anon volumes
#   2. all compose containers (every profile), the network, every named volume,
#      anonymous volumes attached to them, and every image the services use
#      (locally built openml/* AND pulled ones like postgres, grafana, …)
#   3. stray volumes still labeled as project `openml` (e.g. from services that
#      were since removed from docker-compose.yml)
#   4. the BuildKit build cache (it isn't per-project; it's only cache, so other
#      projects just rebuild a bit slower next time)
# Kept: your .env and everything in the repo (notebooks/, workspace/).
.PHONY: nuke
nuke: check ## DANGER: remove ALL OpenML containers, volumes (data!), images + build cache
	@if [ "$(CONFIRM)" != "yes" ]; then \
	  read -r -p "This DELETES all OpenML data (postgres, minio, vault, ...), images and build cache. Type 'nuke' to continue: " ans; \
	  [ "$$ans" = "nuke" ] || { echo "aborted"; exit 1; }; \
	fi
	@jobs=$$(docker ps -aq --filter label=openml.project=openml); \
	  if [ -n "$$jobs" ]; then echo "removing CI job containers"; docker rm -fv $$jobs >/dev/null; fi
	$(COMPOSE_ALL) down --volumes --rmi all --remove-orphans
	@vols=$$(docker volume ls -q --filter label=com.docker.compose.project=openml); \
	  if [ -n "$$vols" ]; then echo "removing leftover volumes: $$vols"; docker volume rm $$vols >/dev/null; fi
	@echo "→ removing every OpenML image, any tag (incl. old versions + build bases)…"
	@bash scripts/clean-images.sh --all
	docker builder prune -af
	@echo "✔ OpenML wiped (kept .env + repo files). 'make up' rebuilds from scratch."
