# CLAUDE.md — OpenML

Guidance for working in this repo. **Read this fully before making changes** — it
is the onboarding doc for a fresh session.

## What this is

**OpenML** is a personal, local-first MLOps platform — "SageMaker/Vertex-at-home"
— that runs the full ML lifecycle on a single **Apple M4 / 24 GB** machine via
**Docker Compose**, with a **custom control-dashboard** ("the console") to turn
each stack on/off. Long-term goal: polish into an open-source project.

## Status — you are here (2026-08-12)

**Phases 0–5 complete, verified running. Phase 6 (vision) is the only one left.**

| Phase | Stack | What it added | Done |
|---|---|---|---|
| 0 | core + develop | console, Postgres, MinIO, Redis, JupyterLab | ✅ |
| 1 | track + monitor | MLflow+Aim, Prometheus/Grafana/cAdvisor/node-exporter/pushgateway, telemetry helper | ✅ |
| 2 | label | Label Studio + DVC→MinIO | ✅ |
| 3 | pipeline | ZenML (native arm64), example pipeline | ✅ |
| 4 | cicd | Gitea + Actions, train-on-push | ✅ |
| 5 | serve | BentoML inference + Gradio playground, from MLflow registry | ✅ |
| 6 | vision | host camera-bridge (MJPEG/RTSP+Redis) + container consumer | ⏳ **next** |

Plus (not phases): **Secrets Vault** (multi-vault, project-scoped, in the console),
a **Setup-jobs** strip in the console, and a full SRE audit pass (mem-caps on all
containers, all volumes compose-managed, disk pruned). Full plan:
`~/.claude/plans/bright-cooking-seahorse.md`.

## First steps in a NEW session

1. **Check Docker Desktop is running** — it has quit mid-session before (Mac
   sleep). If `docker ps` errors with a missing socket: `open -a Docker`, wait
   ~30–60 s for the daemon.
2. **Containers do NOT auto-start after Docker Desktop restarts** (they're
   `restart: unless-stopped`, but a full Desktop quit leaves them `Exited`).
   Bring them back: `make up` (core), then start the stacks you need, e.g.
   `docker compose up -d jupyter mlflow aim prometheus grafana cadvisor node-exporter pushgateway`.
   **Data always survives** — everything is in named volumes.
3. **Health sweep before trusting anything:**
   `docker ps --filter label=openml.managed=true` — want all `healthy`, 0 restarts.
4. Open the console at **http://localhost:8080** and toggle stacks from there.

## Hard platform constraints (design is shaped around these — don't fight them)

Docker Desktop on macOS runs Linux in a VM. Two non-negotiable limits:

1. **No USB / camera passthrough into containers.** The Mac camera is bridged
   from the host (Phase 6), never `--device` into a container.
2. **No Apple GPU (MPS/Metal) inside containers.** GPU-heavy training runs
   **natively on the host** against the same MLflow/MinIO endpoints; containers
   do orchestration, tracking, serving, and CPU work. `torch` in a container is
   CPU-only.

Consequence: **RAM is the budget.** Give the Docker VM ~12–14 GB and use Compose
**profiles** so only the stacks you're using run. That's why the console exists.

## Golden rules

1. **Everything lives in `docker-compose.yml`.** No independent `docker build`,
   `docker run`, or `docker volume create`. Any image the platform needs → a
   compose service with a `build:` context (even build-only helpers that run
   `command: ["true"]`, e.g. `ci-runner`). Any volume → declared in the compose
   `volumes:` block. Verify: `docker volume inspect <v>` must show
   `com.docker.compose.project=openml`. (The one unavoidable exception is Gitea
   Actions **job containers**, spawned per-job by the runner — labeled
   `openml.project=openml`/`openml.stack=cicd-job` via `cicd/runner-config.yaml`.)
2. **Verify against the running system, SRE-style.** Measure before changing
   (e.g. `pip install --dry-run` before adding deps), then prove each change
   end-to-end with real values — not "looks right". Every phase ended with a
   health sweep (all healthy, 0 restarts, data intact).
3. **Localhost-only.** Host ports bind to `127.0.0.1` via `${BIND_HOST}`. No auth
   by design; never expose ports without adding auth + changing default creds.
4. **Memory limits on every container** (`mem_limit`) so a runaway kills only
   itself, not the VM.
5. **Keep docs in sync.** When you finish a phase/feature, update the Status
   table above, the relevant `docs/*.md`, README, and the memory files.

## Running it

Always use `make` from the repo root (it exports `OPENML_PROJECT_DIR=$(pwd)`,
which the console needs to run `docker compose` from inside its container).

```
make up        # start CORE (postgres, minio, redis, control-dashboard) + build
make develop   # start JupyterLab
make ps        # status of everything (all profiles)
make health    # health sweep of all managed containers (non-zero if unhealthy)
make check     # preflight: daemon reachable + VM memory warning (auto-runs first)
make logs S=jupyter
make stop      # stop containers of ALL profiles, keep data
make down      # remove containers, keep volumes
make prune     # reclaim disk (build cache, dangling images, unused volumes)
make nuke      # DANGER: containers+CI jobs, volumes (DATA), images, build cache (prompts; CONFIRM=yes)
make config    # validate merged compose config
make update    # pull newest images + rebuild all + pg-upgrade + restart (versions float)
make pg-upgrade # migrate postgres data after a major bump (dump→restore, keeps old)
make clean-images # drop superseded OpenML images (by repository; --dry-run via script)
```

The console starts a stack with `docker compose up -d --build <services>` and
stops it with `docker compose stop <services>` (per `control-dashboard/app/docker_ctl.py`).
First run: `cp .env.example .env` (the Makefile does this automatically).

## Services, ports, and default credentials

All ports bind to `127.0.0.1`; values live in `.env` (`.env.example` is the map).

| Service | Port | Login (change for non-local!) |
|---|---|---|
| console (control-dashboard) | 8080 | none |
| jupyter | 8888 | token `openml` |
| mlflow | 5000 | none |
| aim | 43800 (server 53800) | none |
| grafana | 3000 | `admin` / `admin` (+ anon viewer) |
| prometheus / cadvisor / node-exporter / pushgateway | 9090 / 8082 / 9100 / 9091 | none |
| label-studio | 8081 | `admin@openml.local` / `openml-admin` |
| zenml | 8237 | `NO_AUTH` (client uses `ZENML_STORE_URL`) |
| gitea | 3001 | `openml` / `openml-admin` |
| minio | 9000 (api) / 9001 (console) | `minioadmin` / `minioadmin123` |
| inference (BentoML) | 8000 | none |
| playground (Gradio) | 7860 | none |

Postgres: `openml`/`openml`, db `openml` + per-service dbs. Vault: **you set** a
passphrase per vault (nothing pre-provisioned).

## The console (`control-dashboard/`)

FastAPI + docker-py + a single vanilla-JS/CSS page (`static/index.html`, no
framework, no CDN).
- **Design system** (2026-12-05 redesign): tokens at the top of
  `static/index.html`. Dark "ink navy" + light "porcelain" themes follow the
  OS (`prefers-color-scheme`); native macOS type (SF Pro Rounded display, SF
  Pro text, 15 px base). Status colours are only for status; each stack has an
  identity hue (`--s-<key>`) used in exactly two places — its segment in the
  header **memory meter (split by stack)** and its card swatch. Inline SVG
  icons (no emoji/CDN), CSS `.spinner` (rotates itself only).
  **Layout** (2026-12-05): stacks render in lifecycle sections from
  `GROUPS` in `app/stacks.py` — Platform (core, monitor) · Build (label,
  develop, pipeline) · Track & ship (track, cicd, serve); left→right order is
  `ORDER`. Groups hold similar-sized stacks so a row's cards match. Fixed
  3-column grid (2 ≤1180 px, 1 ≤720 px); each card is a 4-row CSS **subgrid**
  (head/status/services/footer) so those line up across a row — hence no
  `row-gap` on `.grid` (it would open inside cards; spacing = card margin).
  Stacks with >5 services are `.wide` (span 2 columns, list split in two);
  where they can't span they fold to 4 rows and a hidden error auto-expands.
  **New stack → give it a `group` and a place in `ORDER`.**
  Start grace window (10 s after a successful op) prevents a false
  "Needs attention" flash while the docker snapshot catches up.
- **One background poller** refreshes a cached snapshot; all HTTP handlers read
  the cache → the docker socket can never wedge `/api/stacks` or the SSE stream.
- Discovers containers by label `openml.managed=true`, groups by `openml.stack`
  (registry in `app/stacks.py`: `STACKS`, `CONTAINER_NAME`, `SETUP_JOBS`).
- Exposes `/metrics` (per-container CPU/mem with name labels) — the **reliable**
  source on Docker Desktop, where cAdvisor can't resolve container names.
- **Stack operations run in the background** (`app/ops.py`): start/stop/restart
  return immediately; compose output streams into a per-stack ring buffer
  (`GET /api/stack/{key}/op`, card's *activity log*). Toggles show **desired**
  state, persisted in the `consolestate` volume — a failed start stays ON (red)
  with the reason instead of flipping off. Each service gets a plain-English
  `problem` + `hint` (port clash, OOM, exit-code meaning, crash loop, failing
  healthcheck output, aborted-by-dependency). 📄 = container logs
  (`GET /api/service/{svc}/logs?tail=N`); deep links `#logs=<svc>`,
  `#activity=<stack>`. SSE pushes `stacks_state` every 1 s.
- Hosts the **Secrets Vault** (`app/vault.py`, `/api/vault/*`) — see below.
- Mounts the docker socket + the project dir **at the same absolute path** as the
  host, so `docker compose` run inside resolves bind mounts/build contexts.
- Rebuild after editing `app/*.py` or `static/index.html`:
  `docker compose up -d --build control-dashboard`.

## Secrets Vault (in the console)

Envelope encryption: one random DEK per vault encrypts all secrets (AES-256-GCM);
the DEK is wrapped by multiple key slots (passphrase / access codes / recovery
key / optional auto-unseal) — any one unlocks. **Multiple named vaults**; each
secret is scoped `global` or to a **project name**. Storage = Postgres
(`vault_*` tables); DEK only in the dashboard process memory. CLI for other
projects: `cli/openml-secret` (pure stdlib). Never-locked-out nets: recovery key,
encrypted backup/restore, guarded reset. See `docs/vault.md`.

## Repo layout

```
docker-compose.yml         # single source of truth — all services + profiles
.env.example / Makefile
control-dashboard/         # the console (FastAPI + docker-py + static UI + vault)
  app/{main,docker_ctl,stacks,vault}.py · static/index.html
jupyter/ mlflow/ zenml/    # custom image build contexts
minio/                     # MinIO server+mc built from source (no upstream images)
serving/{bentoml,fastapi,gradio}/   # Phase 5 serve images (bentoml=default, fastapi=example)
monitoring/                # prometheus.yml + blackbox/ + grafana dashboards (5)
cicd/                      # ci-runner image, runner-config.yaml, demo-repo/
cli/openml-secret          # stdlib CLI for the vault (other projects)
notebooks/                 # demos (see below) + openml_telemetry.py helper
workspace/                 # shared bind-mount (jupyter + label-studio local files)
docs/                      # architecture, macos-constraints, reliability, labeling,
                           #   pipelines, cicd, serving, vault, memory-and-profiles
```

## Notebooks & demos (`notebooks/`)

- `00_minio_smoke_test.ipynb` — Phase 0: MinIO r/w, Postgres, Redis, torch(cpu).
- `01_training_telemetry.ipynb` — Phase 1: torch training → MLflow + Aim + live
  Grafana gauges (via `openml_telemetry.py`, which fans metrics to MLflow +
  Pushgateway + Aim and clears the pushgateway group on exit).
- `02_labeling_and_dvc.ipynb` — Phase 2: generate images → Label Studio (local
  storage) → DVC push to MinIO.
- `03_pipeline.ipynb` — Phase 3: ZenML `ingest→preprocess→train→evaluate→register`.
- Serving (Phase 5) has no notebook — use `curl :8000/predict` or the Gradio
  playground; the demo model `serve-demo` (sklearn iris, alias `@champion`) is
  registered via the snippet in `docs/serving.md`.

## Conventions

- **Every service** carries labels `openml.managed=true`, `openml.stack=<profile>`,
  `openml.service=<name>`; `container_name: openml-<service>`.
- **Adding a service:** give it a `profiles:` entry, the three labels,
  `restart: unless-stopped` (one-shots use `restart: "no"`), a healthcheck, a
  `mem_limit`, `${BIND_HOST}:` on published ports, a named volume for any path
  the image declares `VOLUME` on (else you get orphan anon volumes), and register
  it in `control-dashboard/app/stacks.py` (STACKS + CONTAINER_NAME). Add its port
  to `.env.example` and to the dashboard's `environment:` block (for link building).
- **One-shot init jobs** (`db-init`, `minio-init`, `gitea-init`, `ci-runner`):
  `Exited (0)` = success. They show in the console's "Setup jobs" strip.
- **Postgres** backs metadata; per-service DBs (`mlflow`, `labelstudio`, `zenml`,
  `gitea`) are created idempotently by `db-init`.
- **MinIO** is the S3 backbone (buckets `mlflow`, `datasets`, `models`).

## Hard-won gotchas (don't re-discover these)

- **cAdvisor on Docker Desktop** can't resolve container names (empty
  DockerVersion). Per-container Grafana panels use the dashboard's `/metrics`
  exporter (`openml_container_*`), not `container_*{name=...}`.
- **node-exporter**: `rslave` propagation on `/` is rejected by the VM → mount
  `/proc` + `/sys` read-only instead.
- **ZenML server image is amd64-only** → we build a native arm64 image; the
  client (`zenml` in jupyter) must match the server version — both unpinned and
  rebuilt together by `make update` (verified 0.99.0 ↔ 0.99.0). Server runs
  SQLite single-worker with `NO_AUTH`; `zenml/entrypoint.sh` seeds the default
  user (the app doesn't, so NO_AUTH otherwise 500s on a fresh DB). From a
  notebook, run `zenml init` first (no `__file__` for flavor source root); the
  MLflow tracker needs dummy creds for its remote URI.
- **Gitea Actions**: `generate-runner-token` hits Gitea's *internal* API — only
  works via `docker exec` into the running gitea (not a standalone CLI).
  act-runner registers via **env vars** (`GITEA_RUNNER_REGISTRATION_TOKEN_FILE`),
  not `--instance` flags. Job containers join `openml_net` via the runner config.
- **Label Studio**: uses **Local Storage** on the shared `workspace` volume, not
  S3 — MinIO presigned URLs use the internal `minio` host the browser can't
  resolve (split-horizon).
- **BentoML** emits
  `bentoml_service_*` Prometheus metrics (the Serving dashboard uses those, not
  `openml_inference_*`). It serves `/predict` and `/metrics` on the same port.
- **Cross-profile `depends_on` breaks `up`**: e.g. `inference` (serve) must NOT
  `depends_on: mlflow` (track) — naming one service doesn't activate the other's
  profile → "no such service". Serve just requires Track to be on.
- **Image-declared `VOLUME` → orphan anon volumes**: redis/db-init got
  `project=none` anonymous volumes; give such services a named volume at that path
  (tmpfs does NOT prevent it in this Docker build).
- **Editing a single-file bind mount needs a container recreate.** Rewriting a
  bind-mounted *file* (e.g. `monitoring/prometheus/prometheus.yml`) creates a new
  inode; a container started earlier is still bound to the old inode and sees
  "no such file". `docker kill -s HUP` won't help — `docker compose up -d
  --force-recreate prometheus` re-resolves the mount. (Prometheus has no
  `--web.enable-lifecycle`, so SIGHUP is the only in-place reload anyway.)
- **Full monitoring coverage** (added post-Phase-5): Prometheus scrapes **25
  targets**. Native metrics enabled on **minio** (`MINIO_PROMETHEUS_AUTH_TYPE=
  public` → `/minio/v2/metrics/{cluster,node,bucket}`), **gitea**
  (`GITEA__metrics__ENABLED=true` → `/metrics`), and **grafana** (`/metrics` by
  default). Sidecar exporters for **postgres** and **redis**. A **blackbox**
  exporter gives HTTP up/down + latency for every app with no native `/metrics`.
  The `openml · Platform Overview` Grafana dashboard visualizes all of it.
- **`redis_exporter` is `FROM scratch`** — no shell/wget, so a Docker healthcheck
  can't run (it reports `unhealthy` on a working service). Leave it with no
  healthcheck; its liveness is the Prometheus `redis` target (`up == 1`).
- **MLflow spawns workers = CPU count** unless told otherwise → keep
  `mlflow server --workers 2`.
- **Pushgateway is batch-only.** It is empty at idle *by design* — the telemetry
  helper pushes live gauges *during* a run and deletes the group on exit
  (`notebooks/openml_telemetry.py`). Continuous services are **scraped**, not
  pushed. An empty pushgateway UI is not a bug; verify the path with a manual
  `curl --data-binary @- .../metrics/job/<j>` then a Prometheus query.
- **MinIO has no published images anymore** (2026): `minio/minio` and `minio/mc`
  are gone from Docker Hub *and* quay.io (`pull access denied`); upstream repos
  are archived. `minio/Dockerfile` builds the same pinned server release
  (`RELEASE.2025-09-07T16-13-09Z`) + `mc` from the GitHub tags into
  `openml/minio:<release>`. Only the `minio` service has `build:`;
  `minio-init` reuses the image with `pull_policy: never` — giving both a
  `build:` re-tags the image every `up` (attestation digests differ) and
  needlessly recreates minio.
- **Docker Desktop reset = data loss.** A Desktop "reset to factory defaults"/
  reinstall recreates `Docker.raw` — all named volumes go with it (seen
  2026-12-05; VM memory also fell back to 8 GB). "Data always survives" only
  holds across stop/start/restart, not a Desktop reset.
- **Serve on an empty MLflow** (fresh / after `make nuke`): fixed permanently.
  `inference` lazy-loads `serve-demo@champion` with a throttled retry (15 s) —
  stays healthy, `/predict` returns a readable 503 until the model exists, then
  picks it up with no restart. The `serve-seed` one-shot (serve profile, reuses
  the inference image, `pull_policy: never`) registers the demo model if missing
  and is a no-op otherwise; exit 1 = MLflow unreachable (turn on Track).
- **Host port clashes** (e.g. another project's uvicorn on :8000) make a stack
  sit at `Created` with `bind: address already in use`; the console doesn't log
  compose output, so reproduce with `docker compose -p openml up -d <svc>`.
  `make check` now warns about non-docker listeners on any `*_PORT` in `.env`.
  Fix by changing that `*_PORT` in `.env` (internal traffic uses `svc:port`).

## Floating versions (since 2026-12-05) — read before `make update`

Every image is `:latest` (or `postgres:alpine`/`redis:alpine`) and every Python
dep is unpinned — chosen by the owner over exact pins. Plain `make up` never
re-pulls an existing tag; **`make update`** pulls, rebuilds on the newest
bases, runs `make pg-upgrade`, and restarts what was running. Backups of the
2026-12-05 upgrade: `backups/pg-16-to-19-*.sql` (+ old cluster kept inside the
`pgdata` volume as `old-16-*/`). Expect a new major to break something — the
fixes below are the ones the 2026-12-05 jump (Postgres 16→19, MLflow 2→3,
Prometheus 2→3, Grafana 11→13, Python 3.12→3.15…) needed:

- **Postgres**: fixed `PGDATA=/var/lib/postgresql/data` with the volume at
  `/var/lib/postgresql` (pg ≥18 layout). A new major then *refuses* the old
  data (loud) instead of silently starting empty in a new per-major dir →
  run **`make pg-upgrade`** (`scripts/pg-upgrade.sh`: dump with old major →
  restore into new, old cluster kept, restore errors abort).
- **MLflow 3**: `mlflow/entrypoint.sh` runs `mlflow db upgrade` on every start
  (skips on an empty DB). Needs `psycopg[binary]` (SQLAlchemy ≥2.1 maps
  `postgresql://` to psycopg 3). `MLFLOW_SERVER_ENABLE_JOB_EXECUTION=false` —
  the default Huey job executor OOM-looped the container even at 2 GB (now
  ~785 MB, cap 1.5 GB). `--allowed-hosts mlflow,…localhost…` — its DNS-rebinding
  guard otherwise 403s every container calling `http://mlflow:5000`.
  `log_model(name=…)` replaces `artifact_path`; PyTorch defaults to `pt2`
  (needs `input_example`) → telemetry helper uses `serialization_format=
  "pickle"` without one; sklearn saves via **skops** and rejects tree models
  unless `skops_trusted_types=["sklearn.tree._tree.Tree"]` (seed does this).
- **Python floats ahead of the ecosystem**: `python:slim` hit 3.15 and pip
  found *no* zenml (requires <3.15) → `zenml/Dockerfile` holds
  `PYTHON_TAG=3.14-slim` (patches float). Bump when zenml supports it.
- **Aim client** is best-effort in Jupyter: `aimrocks` 0.5.2 ships wheels only
  to cp312; the base is py3.14 → skipped with a build WARNING; the telemetry
  helper already degrades to MLflow + Grafana. Aim *server* is unaffected.
- **`s3fs>=2025.1` floor** in jupyter requirements: without it pip resolves the
  boto3/aiobotocore conflict by backtracking s3fs to an ancient sdist that
  can't build on new Python. (A floor, not a pin.)
- **torch from the CPU index** (`--index-url …/whl/cpu`, in the Dockerfile):
  PyPI's linux-aarch64 torch now bundles CUDA → Jupyter image 15.1 GB vs 8.1 GB.
- **Old images survived `make nuke`**: `compose down --rmi all` only removes the
  tags the *current* compose file names, so after the pin→`:latest` switch every
  old tag (grafana:11.4.0, …) was invisible to it. `scripts/clean-images.sh`
  matches by **repository** (compose images + Dockerfile bases + postgres):
  `--all` in `make nuke`, `--stale` in `make update` / `make clean-images`
  (only versions no container uses), `--dry-run` to preview. Other projects'
  images are never touched.
- **Every rebuild changed the image ID** (BuildKit default provenance
  attestation) → tags moved, containers were left on untagged IDs, superseded
  images piled up. `BUILDX_NO_DEFAULT_ATTESTATIONS=1` is exported by the
  Makefile and set in the console's env (it runs `up --build` on toggles):
  rebuilds are now byte-identical when cached (verified: same ID twice).
- **Build one image at a time when debugging**: a single failure in a parallel
  `compose build` cancels the rest (and a transient quay.io DNS failure looks
  like a build error).

## Locked architecture decisions

- **Serving:** BentoML default (`serving/bentoml/`) + a small FastAPI example
  (`serving/fastapi/`, emits `openml_inference_*`) + a **Gradio** playground;
  MLServer→KServe/Seldon documented as the cluster path.
- **Tracking:** MLflow (registry) + Aim only. No self-hosted W&B (heavy/licensed);
  W&B/Comet/Neptune are opt-in via ZenML.
- **Console:** stays custom (it's a real-time control plane; Gradio is for the
  serving playground, not the console).
- **Pluggability via ZenML** is the "generic for everyone" story — trackers and
  deployers are swappable stack components.

## Where to look

- Full phased plan: `~/.claude/plans/bright-cooking-seahorse.md`
- Per-topic docs in `docs/` (architecture, reliability, vault, cicd, pipelines,
  serving, labeling, macos-constraints, memory-and-profiles).
