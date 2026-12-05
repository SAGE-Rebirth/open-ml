#!/usr/bin/env bash
# ============================================================================
# OpenML — remove OpenML's Docker images, matched by REPOSITORY (any tag).
#
# Why by repository: `docker compose down --rmi all` only removes the exact
# tags the *current* compose file names. After a version change
# (grafana:11.4.0 → grafana:latest) every old tag became invisible to it and
# survived `make nuke`. Here we take every repository OpenML uses —
# compose `image:` refs, Dockerfile `FROM` bases, the openml/* images, plus the
# postgres images `make pg-upgrade` pulls — and match all local tags of them.
#
# Modes:
#   --all    remove every local image of those repositories (used by `make nuke`)
#   --stale  remove only images of those repositories that NO container uses
#            and that are not the tag compose currently wants (used by
#            `make update`: drops superseded versions, keeps what runs)
#
#   add --dry-run to only print what would be removed
#
# Never touches images of other repositories. `docker rmi` (without -f) also
# refuses any image a container still uses, so nothing in use is removed.
# ============================================================================
set -uo pipefail
MODE="${1:---stale}"; DRY="${2:-}"
case "$MODE" in --all|--stale) ;; *) echo "usage: $0 --all|--stale [--dry-run]" >&2; exit 2;; esac

cd "$(dirname "$0")/.."
export OPENML_PROJECT_DIR="${OPENML_PROJECT_DIR:-$(pwd)}"

repo_of() {  # strip @digest and :tag (but keep registry host:port)
  local ref="${1%%@*}" last="${1##*/}"
  [[ "$last" == *:* ]] && ref="${ref%:*}"
  # docker lists Docker Hub official images without the library/ prefix
  echo "${ref#docker.io/}" | sed 's#^library/##'
}

# images compose wants right now (exact refs) and the repositories behind them
wanted="$(docker compose --profile '*' config --images 2>/dev/null | sort -u)"
bases="$(grep -hiE '^FROM ' $(git ls-files '*Dockerfile*' 2>/dev/null || find . -name 'Dockerfile*' -not -path './.git/*') 2>/dev/null \
         | awk '{print $2}' | grep -v '^\$' || true)"
# expand ${ARG} defaults in FROM lines we know (golang:${GO_TAG}, alpine:${ALPINE_VERSION}, python:${PYTHON_TAG})
bases="$(printf '%s\n' "$bases"; grep -hE '^FROM .*\$\{' minio/Dockerfile zenml/Dockerfile 2>/dev/null | awk '{print $2}' | sed -E 's/:\$\{[A-Z_]+\}//')"

repos="$( { printf '%s\n' "$wanted"; printf '%s\n' "$bases"; echo "postgres"; } \
          | grep -v '^\s*$' | while read -r r; do repo_of "$r"; done | sort -u)"

cids="$(docker ps -aq)"
used_ids="$( [ -n "$cids" ] && docker inspect -f '{{.Image}}' $cids 2>/dev/null | sort -u )"

removed=0; kept=0
while IFS=$'\t' read -r ref id; do
  repo="${ref%:*}"
  grep -qxF "$repo" <<<"$repos" || continue              # not an OpenML repository
  if [ "$MODE" = "--stale" ]; then
    grep -qxF "$ref" <<<"$wanted" && { kept=$((kept+1)); continue; }   # current tag
    full="$(docker image inspect -f '{{.Id}}' "$ref" 2>/dev/null)"
    grep -qxF "$full" <<<"$used_ids" && { kept=$((kept+1)); continue; } # in use
  fi
  if [ "$DRY" = "--dry-run" ]; then echo "  would remove $ref"; removed=$((removed+1)); continue; fi
  if docker rmi "$ref" >/dev/null 2>&1; then
    echo "  removed $ref"; removed=$((removed+1))
  else
    echo "  kept    $ref (in use by a container)"; kept=$((kept+1))
  fi
done < <(docker image ls --format '{{.Repository}}:{{.Tag}}\t{{.ID}}' | grep -v ':<none>')

echo "✔ images: removed $removed, kept $kept (OpenML repositories only)"
