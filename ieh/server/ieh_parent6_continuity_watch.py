"""Foreground observation of the same bounded, owner-approved local tick."""
from __future__ import annotations

import argparse
from pathlib import Path
import signal
import sys
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import ieh_parent6_continuity as core
from ieh_parent6_continue import canonical, digest
from ieh_parent6_external import parent_secret

SCHEMA = "ieh.parent6-continuity-watch/v1"
_TRANSIENT = frozenset(("state_temporarily_busy", "committed_artifacts_not_published"))


def _emit(event, **data):
    payload = {"schema": SCHEMA, "event": event, "foreground_only": True,
               "host_wake": False, "dispatch_performed": False, "messages_sent": 0, **data}
    sys.stdout.buffer.write(canonical(payload) + b"\n")
    sys.stdout.buffer.flush()


def _state_identity(report):
    # Read-time frame expiry may be recomputed; that is not new work evidence.
    # Retain operation transitions, authority, and actionable conflicts.
    return canonical([report["goal_phase"], report["goal_epoch"], report["plan_state"],
                      [[row[k] for k in ("seat", "state", "reason", "round", "operation_id",
                                         "active_work_confirmed", "can_offer", "observe_until_settled")]
                       for row in report["lanes"]],
                      report["conflicts"]])


def binding_snapshot(frame):
    return {r["seat"]: (r["binding_id"], r["worker_generation"]) for r in frame["workers"]
            if r["grant_status"] == "ACTIVE" and r["seat"] in core.CHILDREN}


def _watch(a, parent_key, identity, interrupted, sig, *, pinned_epoch=None, pinned_bindings=None,
           before_tick=None, on_ready=None):
    _, _, _, start, *_ = core._read(a.state, a.goal_id, project_id=a.project_id,
                                    parent_key=parent_key, expected_identity=identity)
    if start["status"] != "ACTIVE":
        _emit("watch_stopped", reason="goal_not_active", goal_phase=start["status"])
        return 0
    epoch = start["goal_epoch"]
    bindings = binding_snapshot(start)
    core.need((pinned_epoch is None or pinned_epoch == epoch)
              and (pinned_bindings is None or pinned_bindings == bindings), "original_watcher_binding_changed")
    core._read_plan(a.plan, a.plan_sha256, goal_id=a.goal_id, project_id=a.project_id, goal_epoch=epoch)
    if before_tick is not None:
        before_tick()
    if on_ready is not None:
        on_ready()
    signature = None
    while not interrupted[0]:
        core._database_identity(a.state, a.goal_id, a.project_id, identity)
        previous = core.read_status(a.state, a.goal_id, project_id=a.project_id)
        if previous["goal_phase"] != "ACTIVE" or previous["goal_epoch"] != epoch:
            _emit("watch_stopped", reason="goal_epoch_or_phase_changed", goal_phase=previous["goal_phase"],
                  goal_epoch=previous["goal_epoch"])
            return 0
        if interrupted[0]:
            break
        try:
            if before_tick is not None:
                before_tick()
            report = core.tick(a.state, a.goal_id, project_id=a.project_id, plan=a.plan, plan_sha256=a.plan_sha256,
                               parent_key=parent_key, expected_identity=identity, expected_bindings=bindings,
                               managed=pinned_bindings is not None)
        except core._OFFLINE:
            # Pause may race the observational read. No fallback can offer
            # under a different epoch; a confirmed pause is a normal stop.
            check = core.read_status(a.state, a.goal_id, project_id=a.project_id)
            if check["goal_phase"] != "ACTIVE" or check["goal_epoch"] != epoch:
                _emit("watch_stopped", reason="goal_epoch_or_phase_changed", goal_phase=check["goal_phase"],
                      goal_epoch=check["goal_epoch"])
                return 0
            raise
        current = _state_identity(report)
        if current != signature or report["offers"]:
            _emit("continuity_changed", observation=report)
            signature = current
        if report["status"] != "observed":
            _emit("watch_stopped", reason=report["reason"] or "continuity_recheck_required")
            return 4
        if interrupted[0]:
            break
        if report["goal_phase"] != "ACTIVE" or report["goal_epoch"] != epoch:
            _emit("watch_stopped", reason="goal_epoch_or_phase_changed", goal_phase=report["goal_phase"])
            return 0
        conflicts = {c["seat"]: c["reason"] for c in report["conflicts"]}
        waiting = any(row["state"] in {"queued", "working"} or row.get("observe_until_settled")
                      or (row["can_offer"] and conflicts.get(row["seat"], "state_temporarily_busy") in _TRANSIENT)
                      for row in report["lanes"])
        if not waiting:
            _emit("watch_stopped", reason="no_unblocked_approved_work", goal_phase=report["goal_phase"],
                  goal_epoch=epoch)
            return 0
        stop_at = time.monotonic() + a.poll_seconds
        while not interrupted[0]:
            remaining = stop_at - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(remaining, .1))
    _emit("watch_stopped", reason="signal_sigint" if sig[0] == signal.SIGINT else "signal_sigterm")
    return 0


def cli(argv=None):
    p = argparse.ArgumentParser(prog="ieh-parent6-continuity-watch", allow_abbrev=False,
                                description="Foreground local tick loop; validates exact approved plan and never wakes workers.")
    p.add_argument("--state", type=Path, required=True)
    p.add_argument("--goal-id", required=True)
    p.add_argument("--project-id", required=True)
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--plan-sha256", required=True)
    p.add_argument("--poll-seconds", type=float, default=1)
    auth = p.add_mutually_exclusive_group(required=True)
    auth.add_argument("--parent-key-fd", type=int)
    auth.add_argument("--parent-key-file", type=Path)
    a = p.parse_args(argv)
    interrupted, sig = [False], [None]

    def stop(signum, _frame):
        sig[0] = signum
        interrupted[0] = True

    previous = [(s, signal.signal(s, stop)) for s in (signal.SIGINT, signal.SIGTERM)]
    try:
        core.need(digest(a.goal_id) and digest(a.project_id) and digest(a.plan_sha256),
                  "explicit_parent_and_plan_required")
        core.need(0.1 <= a.poll_seconds <= 120, "invalid_continuity_poll_interval")
        identity = core._database_identity(a.state, a.goal_id, a.project_id)
        key = parent_secret(a)
        return _watch(a, key, identity, interrupted, sig)
    except core._OFFLINE as error:
        _emit("watch_stopped", reason=core._code(error, "continuity_input_or_ledger_unverified"))
        return 4
    finally:
        for s, h in previous:
            signal.signal(s, h)


if __name__ == "__main__":
    raise SystemExit(cli())


