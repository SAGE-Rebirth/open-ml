#!/bin/sh
# OpenML — MLflow entrypoint: migrate the DB schema, then start the server.
#
# The image floats on ghcr.io/mlflow/mlflow:latest. A newer MLflow refuses to
# start on a DB created by an older one ("out-of-date database schema … run
# `mlflow db upgrade`"). So on every start:
#   * DB already has an MLflow schema (alembic_version table) → `mlflow db
#     upgrade` (idempotent: a no-op when already current)
#   * fresh/empty DB → skip; `mlflow server` creates the schema itself
#     (`db upgrade` on an empty DB fails — it expects the base tables)
# A failed migration aborts startup (set -e) so the console shows the reason.
set -e

URI="${MLFLOW_BACKEND_STORE_URI:?MLFLOW_BACKEND_STORE_URI must be set}"

if python - "$URI" <<'PY'
import sys
from sqlalchemy import create_engine, inspect
engine = create_engine(sys.argv[1])
sys.exit(0 if inspect(engine).has_table("alembic_version") else 1)
PY
then
  echo "openml-mlflow: existing schema found → mlflow db upgrade"
  mlflow db upgrade "$URI"
else
  echo "openml-mlflow: empty database → server will initialise the schema"
fi

exec "$@"
