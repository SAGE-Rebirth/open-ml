# Native arm64 ZenML server (the official image is amd64-only → would run under
# QEMU emulation on Apple Silicon). Unpinned like the Jupyter client — both are
# rebuilt together by `make update`, so REST client/server versions match.
# Python minor is held at the newest one ZenML supports (zenml requires
# Python <3.15; `python:slim` floated to 3.15 and pip found no zenml at all).
# Patch releases still float. Bump when zenml supports the next minor.
ARG PYTHON_TAG=3.14-slim
FROM python:${PYTHON_TAG}

RUN pip install --no-cache-dir "zenml[server]" && rm -rf /root/.cache

ENV ZENML_CONFIG_PATH=/zenml/.zenconfig \
    ZENML_CONTAINER=1 \
    ZENML_ANALYTICS_OPT_IN=false \
    ZENML_DEBUG=false

RUN mkdir -p /zenml/.zenconfig
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
WORKDIR /zenml
EXPOSE 8080

# entrypoint seeds the default user (see entrypoint.sh) then starts a single
# uvicorn worker → SQLite store has one writer (no lock races).
CMD ["/entrypoint.sh"]
