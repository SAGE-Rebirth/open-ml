"""
Stack operations, desired state, and diagnostics for the console.

Why this exists (the old behaviour left you clueless):
  * a stack toggle ran ONE blocking `docker compose up` request (up to 10 min)
    and then flashed the last 3 output lines in a 3-second toast;
  * the toggle showed "is any container running?", so a stack whose container
    failed to start silently flipped back to OFF;
  * nothing surfaced WHY a container wasn't up (port clash, OOM, exit code,
    failing healthcheck) — you had to open Docker Desktop.

Now:
  * every start/stop/restart is a background OPERATION with live, retained
    output (ring buffer) and a final succeeded/failed state;
  * the toggle reflects DESIRED state (what you asked for), persisted to disk,
    so a failed start stays ON and turns red with the reason;
  * each service gets a human-readable `problem` + `hint` derived from docker
    state, and the stack gets an overall phase (running/starting/degraded/...).
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from collections import deque
from pathlib import Path
from typing import Optional

from . import docker_ctl as dc

STATE_FILE = Path(os.environ.get("OPENML_CONSOLE_STATE", "/state/console-state.json"))
MAX_LINES = 1500          # retained output lines per operation
_lock = threading.RLock()

# --------------------------------------------------------------------------- #
# desired state  (persisted: survives console restarts)
# --------------------------------------------------------------------------- #
_desired: dict[str, bool] = {}


def _load_desired() -> None:
    try:
        data = json.loads(STATE_FILE.read_text())
        if isinstance(data, dict):
            _desired.update({str(k): bool(v) for k, v in data.get("desired", {}).items()})
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:  # corrupt/unreadable → start fresh, but say so
        print(f"console: ignoring unreadable state file {STATE_FILE}: {exc}")


def _save_desired() -> None:
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"desired": _desired}, indent=1))
        tmp.replace(STATE_FILE)               # atomic
    except OSError as exc:
        print(f"console: could not persist desired state: {exc}")


_load_desired()


def desired(key: str) -> Optional[bool]:
    """True/False if the user set it; None = unknown (never toggled here)."""
    with _lock:
        return _desired.get(key)


def set_desired(key: str, on: bool) -> None:
    with _lock:
        _desired[key] = on
        _save_desired()


# --------------------------------------------------------------------------- #
# background operations
# --------------------------------------------------------------------------- #
class Operation:
    def __init__(self, key: str, action: str, target: str, args: list[str]):
        self.id = f"{key}-{int(time.time() * 1000)}"
        self.key, self.action, self.target, self.args = key, action, target, args
        self.state = "running"                # running | succeeded | failed
        self.started = time.time()
        self.ended: Optional[float] = None
        self.exit_code: Optional[int] = None
        self.lines: deque[str] = deque(maxlen=MAX_LINES)
        self.lines.append(f"$ docker compose {' '.join(args)}")

    def _on_line(self, line: str) -> None:
        if line.strip():
            self.lines.append(line)

    def run(self) -> None:
        try:
            rc = dc.compose_stream(self.args, self._on_line)
        except Exception as exc:  # docker CLI missing, socket gone, ...
            self.lines.append(f"⚠ could not run docker compose: {exc}")
            rc = -1
        self.exit_code = rc
        self.state = "succeeded" if rc == 0 else "failed"
        self.ended = time.time()
        self.lines.append(f"— {self.state} (exit {rc}) in {self.ended - self.started:.0f}s")
        if ON_DONE is not None:
            try:
                ON_DONE()
            except Exception as exc:  # never let a refresh error mask the op result
                self.lines.append(f"(snapshot refresh failed: {exc})")

    def error_summary(self) -> str:
        """The most useful failure line(s) from compose output."""
        if self.state != "failed":
            return ""
        body = [l for l in self.lines if not l.startswith(("$ ", "— "))]
        # docker/compose put the real cause on an "Error ..." line; prefer it
        errs = [l for l in body if l.lstrip().lower().startswith(("error", "✘", "failed"))]
        if errs:
            return errs[-1].strip()[:400]
        pat = re.compile(r"(error|denied|not available|in use|no such|unhealthy|timed out|dependency failed)", re.I)
        hits = [l for l in body if pat.search(l)]
        return (hits[-1] if hits else (body[-1] if body else "")).strip()[:400]

    def culprit(self) -> str:
        """Container name compose was acting on when it failed (best effort)."""
        if self.state != "failed":
            return ""
        lines = list(self.lines)
        for i, l in enumerate(lines):
            if l.lstrip().lower().startswith("error"):
                for prev in reversed(lines[:i]):
                    m = re.search(r"Container (\S+)\s+(Starting|Creating|Recreate|Waiting|Error)", prev)
                    if m:
                        return m.group(1)
                break
        m = re.search(r"container (\S+) is unhealthy|Container (\S+)\s+Error", self.error_summary())
        return next((g for g in (m.groups() if m else ()) if g), "")

    def to_dict(self, full: bool = False) -> dict:
        d = {
            "id": self.id, "key": self.key, "action": self.action, "target": self.target,
            "state": self.state, "started": self.started, "ended": self.ended,
            "exit_code": self.exit_code, "error": self.error_summary(),
            "last_line": self.lines[-1] if self.lines else "",
        }
        if full:
            d["lines"] = list(self.lines)
        return d


_ops: dict[str, Operation] = {}               # latest op per stack key

# set by main.py: refresh the docker snapshot right when an op ends, so the UI
# never shows a stale "still running"/"partial" for a poll cycle
ON_DONE = None


class Busy(Exception):
    pass


def start(key: str, action: str, target: str, args: list[str]) -> Operation:
    """Start a background compose operation for a stack (one at a time per stack)."""
    with _lock:
        cur = _ops.get(key)
        if cur and cur.state == "running":
            raise Busy(f"'{cur.action} {cur.target}' is still running for this stack")
        op = Operation(key, action, target, args)
        _ops[key] = op
    threading.Thread(target=op.run, name=f"op-{op.id}", daemon=True).start()
    return op


def latest(key: str) -> Optional[Operation]:
    with _lock:
        return _ops.get(key)


# --------------------------------------------------------------------------- #
# diagnostics: docker state → problem + hint (plain English)
# --------------------------------------------------------------------------- #
def _hint_for(text: str, info: dict) -> str:
    t = text.lower()
    if "address already in use" in t or "ports are not available" in t:
        m = re.search(r":(\d+)\s*->|tcp4? [\d.]+:(\d+)", text)
        port = next((g for g in (m.groups() if m else ()) if g), "?")
        return (f"Host port {port} is used by another program on your Mac. Stop it "
                f"(`lsof -nP -iTCP:{port} -sTCP:LISTEN`) or change that *_PORT in .env, then start again.")
    if info.get("oom_killed"):
        return "Killed for exceeding its mem_limit. Free RAM (stop other stacks) or raise the limit in .env/compose."
    if "pull access denied" in t or "manifest unknown" in t or "no such image" in t:
        return "The image can't be pulled — it may have been removed upstream. Check the image tag in docker-compose.yml."
    if "no such service" in t:
        return "A dependency lives in another stack's profile — turn that stack on first."
    if "alias" in t and "not found" in t:
        return "The model isn't registered yet — the serve-seed job does it when Track is on."
    return ""


def diagnose(svc: str, info: Optional[dict], stack_on: bool) -> dict:
    """Return {'level': ok|info|warn|error, 'problem': str, 'hint': str}."""
    if not info:
        return {"level": "error" if stack_on else "info",
                "problem": "not created" + (" — start failed before this container was created" if stack_on else ""),
                "hint": ""}
    status, health = info.get("status"), info.get("health")
    err, code = info.get("error") or "", info.get("exit_code")
    restarts = info.get("restart_count", 0)
    problem, level = "", "ok"

    if status == "created":
        problem = f"created but never started{': ' + err if err else ''}"
        level = "error" if stack_on else "info"
    elif status == "restarting" or (status == "running" and restarts >= 3 and health != "healthy"):
        problem = f"crash-looping — restarted {restarts}×" + (f" (last exit {code})" if code else "")
        level = "error"
    elif status in ("exited", "dead"):
        if info.get("oom_killed"):
            problem, level = f"killed: out of memory (exit {code})", "error"
        elif code not in (0, None):
            meaning = {1: "application error", 2: "misuse/bad arguments", 126: "command not executable",
                       127: "command not found", 137: "killed (SIGKILL — `docker stop` timeout or OOM)",
                       139: "segfault", 143: "terminated (SIGTERM)"}.get(code, "")
            problem = f"exited with code {code}" + (f" — {meaning}" if meaning else "") + (f": {err}" if err else "")
            level = "error" if stack_on and code not in (137, 143) else "warn"
        else:
            problem, level = "stopped", ("warn" if stack_on else "info")
    elif status == "running":
        if health == "unhealthy":
            out = info.get("health_output") or "no probe output"
            problem, level = f"unhealthy ({info.get('failing_streak', 0)} failed checks): {out.splitlines()[-1][:200]}", "error"
        elif health == "starting":
            problem, level = "starting — waiting for healthcheck", "warn"
        elif restarts:
            problem, level = f"running (restarted {restarts}× since created)", "info"
    elif status == "paused":
        problem, level = "paused", "warn"

    hint = _hint_for(" ".join([problem, err, info.get("health_output") or ""]), info) if level in ("error", "warn") else ""
    return {"level": level, "problem": problem, "hint": hint}


def stack_phase(services: list[str], status: dict, key: str, always_on: bool) -> dict:
    """Overall stack state for the card header, combining desire + reality + op."""
    op = latest(key)
    want = True if always_on else desired(key)
    running = [s for s in services if (status.get(s) or {}).get("status") == "running"]
    if want is None:                       # never toggled from this console:
        want = bool(running)               # infer from reality (old behaviour)
    diags = {s: diagnose(s, status.get(s), want) for s in services}
    op_hint = ""
    if op and op.state == "failed":
        err = op.error_summary()
        op_hint = _hint_for(err, {})
        culprit = op.culprit()
        for s in services:
            info = status.get(s) or {}
            if culprit and info.get("name") == culprit and info.get("status") != "running":
                diags[s] = {"level": "error", "problem": f"failed to start: {err}",
                            "hint": op_hint or diags[s]["hint"]}
            elif info.get("status") == "created" and not diags[s]["hint"]:
                diags[s]["hint"] = ("Not started because the start was aborted"
                                    + (f" when {culprit} failed" if culprit else "")
                                    + " — fix that, then turn the stack on again.")
    errors = [s for s, d in diags.items() if d["level"] == "error"]
    starting = [s for s, d in diags.items() if d["problem"].startswith("starting")]

    if op and op.state == "running":
        phase = "starting" if op.action in ("up", "start", "restart") else "stopping"
        detail = op.to_dict()["last_line"]
    elif want:
        all_ok = len(running) == len(services) and not errors and not starting
        # grace window: compose has just reported success but the cached docker
        # snapshot can lag ~2 s — don't flash "needs attention" during a normal start
        just_started = (op is not None and op.state == "succeeded" and op.ended is not None
                        and op.action in ("up", "start", "restart") and time.time() - op.ended < 10)
        if all_ok:          # reality wins: a past failed op that has since been
            phase, detail = "running", "all services up"   # fixed is history
        elif just_started and len(running) < len(services):
            phase, detail = "starting", "containers are starting"
            for s in services:
                if diags[s]["level"] == "error":
                    diags[s] = {"level": "warn", "problem": "starting", "hint": ""}
        elif op and op.state == "failed" and op.action in ("up", "start", "restart"):
            phase, detail = "failed", op.error_summary() or "start failed — see activity log"
        elif errors:
            phase = "degraded"
            detail = f"{len(errors)} service(s) with problems: {', '.join(errors)}"
        elif starting:
            phase, detail = "starting", f"waiting for health: {', '.join(starting)}"
        elif len(running) == len(services):
            phase, detail = "running", "all services up"
        else:
            phase, detail = "degraded", f"{len(running)}/{len(services)} services running"
    else:
        if op and op.state == "failed" and op.action in ("down", "stop"):
            phase, detail = "failed", op.error_summary() or "stop failed — see activity log"
        elif running:
            phase, detail = "stopping" if op and op.state == "running" else "partial", \
                f"turned off, but still running: {', '.join(running)}"
        else:
            phase, detail = "stopped", ""
    return {"desired": bool(want), "phase": phase, "detail": detail,
            "hint": op_hint if phase == "failed" else "",
            "diagnostics": diags, "op": op.to_dict() if op else None}
