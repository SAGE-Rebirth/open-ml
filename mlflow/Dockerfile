# MLflow tracking server + model registry, with Postgres and S3 (MinIO) drivers.
FROM ghcr.io/mlflow/mlflow:latest
# psycopg (v3) — SQLAlchemy ≥2.1 maps postgresql:// to it by default; psycopg2
# kept for anything still asking for postgresql+psycopg2://
RUN pip install --no-cache-dir "psycopg[binary]" psycopg2-binary boto3

# migrate the DB schema on every start (image floats on :latest) — see entrypoint.sh
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
ENTRYPOINT ["/entrypoint.sh"]
