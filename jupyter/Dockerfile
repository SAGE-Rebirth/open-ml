# JupyterLab for OpenML — arm64-native (Apple Silicon) scientific Python stack.
# Base provides numpy/pandas/sklearn/matplotlib/jupyterlab out of the box.
FROM quay.io/jupyter/scipy-notebook:latest

LABEL org.opencontainers.image.title="OpenML JupyterLab"

# system libs OpenCV needs at runtime (headless still wants libgl/glib)
USER root
RUN apt-get update && apt-get install -y --no-install-recommends \
      libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
USER ${NB_UID}

# torch/torchvision (latest) from the official CPU-only index FIRST: PyPI's
# linux-aarch64 wheels now pull the CUDA stack (~8.6 GB of nvidia-* libs) —
# useless in a container (no GPU passthrough on macOS; GPU work runs on host).
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch torchvision

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
    && fix-permissions "${CONDA_DIR}" \
    && fix-permissions "/home/${NB_USER}"

# Aim client, BEST-EFFORT: its storage engine (aimrocks) ships wheels only up to
# a certain Python (0.5.2 → cp312) and the base floats to the newest Python.
# If it can't install, the image still builds; notebooks/openml_telemetry.py
# already degrades gracefully (logs to MLflow + Grafana, warns about Aim).
# It comes back automatically on a later `make update` once aimrocks catches up.
RUN pip install --no-cache-dir aim \
    || echo "WARNING: Aim client not installable on Python $(python -V 2>&1 | cut -d' ' -f2) (no aimrocks wheel) — skipping; notebooks log to MLflow+Grafana only"

# default working area (bind-mounted from the host in docker-compose.yml)
WORKDIR /home/${NB_USER}/work
