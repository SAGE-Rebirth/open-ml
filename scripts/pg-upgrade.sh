#!/usr/bin/env bash
# ============================================================================
# OpenML — Postgres MAJOR-version upgrade (dump with old major → restore new).
#
# Why: the stack floats on `postgres:alpine`. A new major (e.g. 19 → 20) can't
# open the previous major's data directory, so postgres refuses to start.
# This script:
#   1. detects the data dir's major (PG_VERSION) and the image's major
#   2. if they differ: starts a TEMPORARY postgres:<old>-alpine on the volume,
#      pg_dumpall → backups/pg-<old>-to-<new>-<timestamp>.sql
#   3. moves the old data dir aside inside the volume (old-<major>-<ts>/) —
#      kept for rollback, never deleted by this script
#   4. starts the compose `postgres` service (new major → fresh initdb) and
#      restores the dump
# Also migrates the legacy layout (data at the volume ROOT, from the old
# `pgdata:/var/lib/postgresql/data` mount) to the `data/` subdirectory.
#
# The temporary helper containers are one-off maintenance (`docker run --rm`),
# labeled openml.project=openml; everything permanent stays in compose.
# ============================================================================
set -euo pipefail

PROJECT="${COMPOSE_PROJECT_NAME:-openml}"
VOL="${PROJECT}_pgdata"
IMAGE="postgres:alpine"
PGUSER="${POSTGRES_USER:-openml}"
PGPASS="${POSTGRES_PASSWORD:-openml}"
TS="$(date +%Y%m%d-%H%M%S)"
BACKUPS="$(pwd)/backups"
LABELS=(--label openml.project=openml --label openml.stack=maintenance)
TMP="openml-pg-upgrade-tmp"

say() { printf '\033[36m[pg-upgrade]\033[0m %s\n' "$*"; }
die() { printf '\033[31m[pg-upgrade] ✘ %s\033[0m\n' "$*" >&2; exit 1; }
cleanup() { docker rm -f "$TMP" >/dev/null 2>&1 || true; }
trap cleanup EXIT

docker volume inspect "$VOL" >/dev/null 2>&1 || { say "no $VOL volume yet — nothing to upgrade"; exit 0; }

# --- where is the data, and which major wrote it? ---------------------------
probe() { docker run --rm "${LABELS[@]}" --entrypoint sh -v "$VOL":/v "$IMAGE" -c "$1"; }
layout="$(probe 'if [ -f /v/data/PG_VERSION ]; then echo sub; elif [ -f /v/PG_VERSION ]; then echo root; else echo empty; fi')"
[ "$layout" = "empty" ] && { say "volume has no cluster yet — nothing to upgrade"; exit 0; }
if [ "$layout" = "sub" ]; then old="$(probe 'cat /v/data/PG_VERSION')"; else old="$(probe 'cat /v/PG_VERSION')"; fi
old="${old%%.*}"

docker pull -q "$IMAGE" >/dev/null || die "cannot pull $IMAGE"
new="$(docker run --rm "${LABELS[@]}" "$IMAGE" postgres --version | sed -E 's/.* ([0-9]+)(\.[0-9]+)?.*/\1/')"
say "data dir: major $old (layout: $layout) · image $IMAGE: major $new"

if [ "$old" = "$new" ] && [ "$layout" = "sub" ]; then
  say "✔ already on major $new with the current layout — nothing to do"; exit 0
fi

# --- 1. dump with the OLD major ---------------------------------------------
mkdir -p "$BACKUPS"
DUMP="$BACKUPS/pg-${old}-to-${new}-${TS}.sql"
say "stopping compose postgres (dependents will reconnect after)…"
docker compose --profile "*" stop postgres >/dev/null 2>&1 || true

if [ "$layout" = "root" ]; then MNT=/var/lib/postgresql/data; PGD=/var/lib/postgresql/data
else MNT=/var/lib/postgresql; PGD=/var/lib/postgresql/data; fi
say "starting temporary postgres:${old}-alpine to dump…"
docker run -d --name "$TMP" "${LABELS[@]}" -e POSTGRES_PASSWORD="$PGPASS" -e PGDATA="$PGD" \
  -v "$VOL":"$MNT" "postgres:${old}-alpine" >/dev/null
for _ in $(seq 1 60); do docker exec "$TMP" pg_isready -U "$PGUSER" >/dev/null 2>&1 && break; sleep 1; done
docker exec "$TMP" pg_isready -U "$PGUSER" >/dev/null || die "old-major postgres didn't become ready (docker logs $TMP)"
docker exec "$TMP" pg_dumpall -U "$PGUSER" > "$DUMP" || die "pg_dumpall failed"
[ -s "$DUMP" ] || die "dump is empty"
say "dump written: $DUMP ($(du -h "$DUMP" | cut -f1), $(grep -c '^CREATE DATABASE' "$DUMP") databases)"
docker rm -f "$TMP" >/dev/null

# --- 2. move the old cluster aside (kept for rollback) -----------------------
say "moving old data dir aside → old-${old}-${TS}/ inside the volume (kept)"
probe "set -e; cd /v; mkdir old-${old}-${TS};
       if [ '$layout' = sub ]; then mv data old-${old}-${TS}/;
       else for f in \$(ls -A | grep -v '^old-'); do mv \"\$f\" old-${old}-${TS}/; done; fi"

# --- 3. start the new major (fresh initdb) and restore -----------------------
say "starting compose postgres on major $new (fresh cluster)…"
docker compose up -d postgres >/dev/null
for _ in $(seq 1 90); do
  [ "$(docker inspect -f '{{.State.Health.Status}}' openml-postgres 2>/dev/null)" = healthy ] && break; sleep 2; done
[ "$(docker inspect -f '{{.State.Health.Status}}' openml-postgres)" = healthy ] || die "new postgres not healthy (docker logs openml-postgres)"
say "restoring dump…"
# the bootstrap role already exists in the fresh cluster → "already exists" is expected
errs="$(docker exec -i openml-postgres psql -U "$PGUSER" -d postgres -q -o /dev/null -v ON_ERROR_STOP=0 < "$DUMP" 2>&1 \
  | grep -E 'ERROR|FATAL' | grep -v 'already exists' || true)"
if [ -n "$errs" ]; then
  printf '%s\n' "$errs" | head -20
  die "restore reported errors (above). Old data is intact in old-${old}-${TS}/; dump: $DUMP"
fi
dbs="$(docker exec openml-postgres psql -U "$PGUSER" -d postgres -Atc "select string_agg(datname, ' ') from pg_database where not datistemplate")"
say "✔ upgraded $old → $new. databases: $dbs"
say "rollback copy: volume $VOL:/old-${old}-${TS}  ·  dump: $DUMP"
