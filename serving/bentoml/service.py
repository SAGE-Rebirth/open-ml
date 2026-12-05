"""BentoML serving service for the OpenML `serve-demo` iris model.

Loads the champion model from the MLflow registry and exposes a single
POST /predict endpoint. MLflow/MinIO endpoints and credentials are injected by
docker-compose at runtime (never hardcoded).

The model is loaded LAZILY with a throttled retry instead of in __init__:
on a fresh/wiped platform there is no `champion` model yet, and failing in
__init__ made BentoML crash-loop every ~10 s (and the playground, which waits
for inference to be healthy, never started). Now the service stays up,
/predict answers 503 with an actionable message until the model exists, and
picks it up on the first request after it is registered — no restart needed.
"""

import logging
import os
import threading
import time

import bentoml
import mlflow
import numpy as np
from mlflow.exceptions import MlflowException

LABELS = ["setosa", "versicolor", "virginica"]
MODEL_URI = os.environ.get("MODEL_URI", "models:/serve-demo@champion")
# don't hammer MLflow: at most one load attempt per this many seconds
RETRY_SECONDS = float(os.environ.get("MODEL_RETRY_SECONDS", "15"))

log = logging.getLogger("openml.inference")


@bentoml.service
class ServeDemo:
    def __init__(self) -> None:
        self.model = None
        self._last_attempt = 0.0
        self._last_error = "not loaded yet"
        self._lock = threading.Lock()
        self._try_load(force=True)

    def _try_load(self, force: bool = False) -> None:
        """Load the model if absent; throttled so requests can't stampede MLflow."""
        with self._lock:
            if self.model is not None:
                return
            now = time.monotonic()
            if not force and now - self._last_attempt < RETRY_SECONDS:
                return
            self._last_attempt = now
            try:
                self.model = mlflow.pyfunc.load_model(MODEL_URI)
                log.warning("OpenML: loaded model %s", MODEL_URI)
            except (MlflowException, OSError) as exc:
                # expected on a fresh platform (no model registered) or while
                # MLflow/MinIO are still starting — one line, not a traceback
                self._last_error = str(exc).splitlines()[0][:300]
                log.warning(
                    "OpenML: model %s not available yet (%s) — serving 503 on "
                    "/predict; retrying every %ss. Register it per docs/serving.md.",
                    MODEL_URI, self._last_error, int(RETRY_SECONDS),
                )

    @bentoml.api
    def predict(self, inputs: list[list[float]], ctx: bentoml.Context) -> dict:
        self._try_load()
        if self.model is None:
            # explicit 503 body: BentoML masks raised 5xx messages as
            # "unexpected error", which hides the actionable reason
            ctx.response.status_code = 503
            return {
                "error": f"No model at {MODEL_URI} ({self._last_error}). The "
                "serve-seed job registers the demo model when the Track stack is "
                "on; or register your own with the `champion` alias "
                "(docs/serving.md). Retry in a few seconds."
            }
        preds = self.model.predict(np.array(inputs)).astype(int).tolist()
        return {
            "predictions": preds,
            "labels": [LABELS[p] for p in preds],
        }
