"""One-shot, idempotent seed for the Serve stack's demo model.

Run by the `serve-seed` compose service every time the Serve stack starts.
- `serve-demo@champion` already resolvable  -> no-op, exit 0 (never overwrites)
- missing (fresh platform, after `make nuke`) -> train the iris demo model,
  register it, point the `champion` alias at it, exit 0
- MLflow unreachable after the wait          -> exit 1 (shows red in the
  console's Setup-jobs strip: the Serve stack needs the Track stack on)

Endpoints/creds come from compose env (never hardcoded).
"""

import os
import sys
import time
import urllib.request
import warnings

warnings.filterwarnings("ignore")

TRACKING_URI = os.environ.get("MLFLOW_TRACKING_URI", "http://mlflow:5000")
MODEL_NAME = os.environ.get("SEED_MODEL_NAME", "serve-demo")
ALIAS = os.environ.get("SEED_MODEL_ALIAS", "champion")
WAIT_SECONDS = int(os.environ.get("SEED_WAIT_SECONDS", "240"))


def wait_for_mlflow() -> bool:
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{TRACKING_URI}/health", timeout=5) as r:
                if r.status == 200:
                    return True
        except OSError:
            pass
        time.sleep(5)
    return False


def main() -> int:
    if not wait_for_mlflow():
        print(f"OpenML seed: MLflow not reachable at {TRACKING_URI} after "
              f"{WAIT_SECONDS}s — turn on the Track stack, then restart Serve.")
        return 1

    import mlflow
    from mlflow import MlflowClient
    from mlflow.exceptions import MlflowException

    mlflow.set_tracking_uri(TRACKING_URI)
    client = MlflowClient()
    try:
        v = client.get_model_version_by_alias(MODEL_NAME, ALIAS)
        print(f"OpenML seed: {MODEL_NAME}@{ALIAS} already exists (v{v.version}) — nothing to do.")
        return 0
    except MlflowException:
        pass  # model or alias missing -> seed it

    from sklearn.datasets import load_iris
    from sklearn.ensemble import RandomForestClassifier

    mlflow.set_experiment(MODEL_NAME)
    X, y = load_iris(return_X_y=True)
    with mlflow.start_run(run_name="seed-demo-model"):
        clf = RandomForestClassifier(random_state=0).fit(X, y)
        # MLflow ≥3.x saves sklearn models with skops (safe format) and refuses
        # tree models unless their node type is explicitly trusted. We trained
        # this model ourselves, so trust exactly that one type (not pickle).
        info = mlflow.sklearn.log_model(
            clf, name="model", registered_model_name=MODEL_NAME,
            skops_trusted_types=["sklearn.tree._tree.Tree"],
        )
    version = info.registered_model_version
    client.set_registered_model_alias(MODEL_NAME, ALIAS, version)
    print(f"OpenML seed: registered {MODEL_NAME} v{version} and set @{ALIAS}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
