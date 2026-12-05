"""
Thin control layer over the Docker daemon.

- Listing / status  -> docker-py (clean objects)
- Live stats        -> `docker stats --no-stream` (reliable, ready-computed)
- Stack up/stop     -> `docker compose ...` run in OPENML_PROJECT_DIR
"""
from __future__ import annotations

import json
import os
import subprocess
from typing import Optional

import docker

PROJECT_DIR = os.environ.get("OPENML_PROJECT_DIR", "/project")
PROJECT_NAME = os.environ.get("COMPOSE_PROJECT_NAME", "openml")
_MANAGED = {"label": "openml.managed=true"}

_client: Optional[docker.DockerClient] = None


def client() -> docker.DockerClient:
    global _client
    if _client is None:
        # bound every docker-py call — otherwise a wedged daemon socket would
        # block the poller thread forever and freeze the cached snapshot.
        _client = docker.from_env(timeout=10)
    return _client


# --------------------------------------------------------------------------- #
# status / listing
# --------------------------------------------------------------------------- #
def list_managed() -> dict[str, dict]:
    """Return {compose_service_name: {status, health, id, name}} for our containers."""
    out: dict[str, dict] = {}
    for c in client().containers.list(all=True, filters=_MANAGED):
        labels = c.labels or {}
        svc = labels.get("openml.service") or labels.get(
            "com.docker.compose.service"
        )
        if not svc:
            continue
        state = c.attrs.get("State", {}) or {}
        hstate = state.get("Health") or {}
        health = hstate.get("Status")  # healthy | unhealthy | starting | None
        hlog = hstate.get("Log") or []
        last_probe = (hlog[-1].get("Output") or "").strip() if hlog else ""
        out[svc] = {
            "id": c.short_id,
            "name": c.name,
            "status": c.status,               # running | exited | created | ...
            "health": health,                 # healthy | unhealthy | starting | None
            "stack": labels.get("openml.stack"),
            "exit_code": state.get("ExitCode"),  # for one-shot setup jobs
            # --- diagnostics: WHY a container isn't running / healthy ---
            "error": (state.get("Error") or "").strip(),  # e.g. port bind failure
            "oom_killed": bool(state.get("OOMKilled")),
            "restart_count": int(c.attrs.get("RestartCount") or 0),
            "started_at": state.get("StartedAt"),
            "finished_at": state.get("FinishedAt"),
            "health_output": last_probe[-400:],
            "failing_streak": int(hstate.get("FailingStreak") or 0),
        }
    return out


def container_logs(name: str, tail: int = 300) -> str:
    """Last `tail` log lines (stdout+stderr, timestamped) of one container."""
    c = client().containers.get(name)
    raw = c.logs(stdout=True, stderr=True, tail=tail, timestamps=True)
    return raw.decode("utf-8", errors="replace")


def vm_mem_bytes() -> int:
    try:
        total = int(client().info().get("MemTotal", 0))
    except Exception:
        total = 0
    if total <= 0:
        # fall back to the operator-declared VM size when the daemon doesn't report it
        try:
            total = int(float(os.environ.get("OPENML_VM_MEM_GB", "0")) * 1024**3)
        except ValueError:
            total = 0
    return total


# services the console must never stop/restart on itself
PROTECTED = {"control-dashboard"}


# --------------------------------------------------------------------------- #
# live stats  (docker stats --no-stream, parsed)
# --------------------------------------------------------------------------- #
_UNITS = {"B": 1, "KB": 1e3, "KiB": 1024, "MB": 1e6, "MiB": 1024**2,
          "GB": 1e9, "GiB": 1024**3, "TB": 1e12, "TiB": 1024**4}


def _to_bytes(text: str) -> float:
    text = text.strip()
    for unit in ("TiB", "GiB", "MiB", "KiB", "TB", "GB", "MB", "KB", "B"):
        if text.endswith(unit):
            try:
                return float(text[: -len(unit)]) * _UNITS[unit]
            except ValueError:
                return 0.0
    return 0.0


def live_stats() -> dict[str, dict]:
    """{container_name: {cpu_pct, mem_bytes}} for all running managed containers."""
    running = [
        c.name for c in client().containers.list(filters=_MANAGED)
    ]
    if not running:
        return {}
    try:
        proc = subprocess.run(
            ["docker", "stats", "--no-stream", "--format", "{{json .}}", *running],
            capture_output=True, text=True, timeout=30,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return {}
    stats: dict[str, dict] = {}
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        mem_usage = (row.get("MemUsage") or "0B / 0B").split("/")[0]
        cpu = (row.get("CPUPerc") or "0%").rstrip("%")
        try:
            cpu_pct = float(cpu)
        except ValueError:
            cpu_pct = 0.0
        stats[row.get("Name", "")] = {
            "cpu_pct": cpu_pct,
            "mem_bytes": _to_bytes(mem_usage),
        }
    return stats


# --------------------------------------------------------------------------- #
# lifecycle
# --------------------------------------------------------------------------- #
def _compose(*args: str) -> tuple[bool, str]:
    cmd = ["docker", "compose", "-p", PROJECT_NAME, *args]
    try:
        proc = subprocess.run(
            cmd, cwd=PROJECT_DIR, capture_output=True, text=True, timeout=600
        )
    except subprocess.TimeoutExpired:
        return False, "timed out"
    ok = proc.returncode == 0
    return ok, (proc.stdout + proc.stderr).strip()[-4000:]


def compose_stream(args: list[str], on_line, timeout: int = 900) -> int:
    """Run `docker compose <args>` streaming each output line to on_line(str).

    Returns the exit code (124 on timeout). Used by the background operation
    runner (app/ops.py) so the UI can show compose progress live instead of
    blocking one HTTP request for minutes and then showing 3 lines.
    """
    import threading

    cmd = ["docker", "compose", "-p", PROJECT_NAME, "--progress", "plain", *args]
    proc = subprocess.Popen(
        cmd, cwd=PROJECT_DIR, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, bufsize=1, errors="replace",
    )
    fired = threading.Event()

    def _kill() -> None:
        fired.set()
        proc.kill()

    timer = threading.Timer(timeout, _kill)
    timer.start()
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            on_line(line.rstrip("\n"))
        rc = proc.wait()
    finally:
        timer.cancel()
    if fired.is_set():
        on_line(f"⚠ timed out after {timeout}s — killed")
        return 124
    return rc


def stack_up(services: list[str]) -> tuple[bool, str]:
    # naming services explicitly enables their profile
    return _compose("up", "-d", "--build", *services)


def stack_stop(services: list[str]) -> tuple[bool, str]:
    # `stop` keeps containers (fast restart) but frees their RAM
    return _compose("stop", *services)


def service_action(service: str, action: str) -> tuple[bool, str]:
    if action == "start":
        return _compose("up", "-d", service)
    if action == "stop":
        return _compose("stop", service)
    if action == "restart":
        return _compose("restart", service)
    return False, f"unknown action: {action}"
