"""Observe an exact local Goal and resume its explicitly selected Training runner.

This recovery entry does not enroll workers or training. The trusted local
caller supplies the exact pair; the two ledgers do not issue cross-authority.
A saved intent, a prior STARTED, and a boot change do not prove live Goal work.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import subprocess
import sys
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import ieh_training_auto as auto
import ieh_training_mode as mode
from ieh_parent6_continue import canonical, digest, saved_goal, sha
from ieh_parent6_external import DB as GOAL_DB, _project_identity, priv_regular, private_dir
from ieh_parent6_external_state import Parent6ExternalState, SOURCE, VIEW_SCHEMA

SCHEMA = "ieh.goal-recover/v1"
_ROOT = Path(__file__).resolve().parent.parent
_RUN = _ROOT / "bin" / "ieh-training-auto"
_BOOT_UUID = re.compile(rb"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z")
_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,95}\Z")
_GOAL_PHASES = frozenset(("ACTIVE", "PAUSED", "CANCELLED", "ACCEPTED"))
_TERMINAL = frozenset(("SUCCEEDED", "FAILED", "RETRYABLE_FAILED"))
_FENCES = frozenset(("EXACT_NOT_FOUND_AND_FENCED", "EXACT_TERMINAL_AND_FENCED"))
_READ_ERRORS = (OSError, ValueError, TypeError, RuntimeError, KeyError, sqlite3.Error, ImportError)


class RecoveryError(ValueError):
    pass


def _need(ok, code):
    if not ok:
        raise RecoveryError(code)


def _count(value):
    return type(value) is int and value >= 0


def _epoch(value):
    return _count(value) and value > 0


def _identity(value):
    return type(value) is str and _VERSION.fullmatch(value) is not None


def _private_path(path):
    return path.is_absolute() and len(path.parts) > 1 and ".." not in path.parts


def _boot(previous):
    now = None
    try:
        with Path("/proc/sys/kernel/random/boot_id").open("rb") as handle:
            raw = handle.read(65)
        uuid = raw[:-1] if raw.endswith(b"\n") else raw
        if _BOOT_UUID.fullmatch(uuid):
            now = sha(raw)
    except OSError:
        pass
    known = previous is not None and now is not None
    change = ("same" if previous == now else "changed") if known else "unknown"
    return {"source": "linux_kernel_boot_id_sha256", "current_sha256": now, "comparison": change}


def _goal(args):
    try:
        loaded, text = saved_goal()
    except _READ_ERRORS as error:
        raise RecoveryError("current_saved_goal_unavailable") from error
    _need(loaded == args.goal_id and isinstance(text, str)
          and sha(text.encode("utf-8")) == args.goal_id, "current_saved_goal_mismatch")
    try:
        actual_project = _project_identity(args.goal_state, args.goal_id)
    except _READ_ERRORS as error:
        raise RecoveryError("private_goal_state_unavailable") from error
    _need(actual_project == args.project_id, "goal_project_identity_mismatch")
    try:
        state = Parent6ExternalState(args.goal_state / GOAL_DB, read_only=True)
        view = state.read_view(args.goal_id, project_id=args.project_id)
    except _READ_ERRORS as error:
        raise RecoveryError("goal_ledger_unverified") from error
    phase, epoch = view.get("status"), view.get("goal_epoch")
    _need(view.get("schema") == VIEW_SCHEMA and view.get("goal_id") == args.goal_id
          and view.get("goal_text_sha256") == args.goal_id and view.get("project_id") == args.project_id
          and view.get("origin") == SOURCE and view.get("parent_seat") == 6 and
          view.get("child_seats") == [1, 2, 3, 4, 5] and phase in _GOAL_PHASES and _epoch(epoch),
          "goal_ledger_unverified")
    if args.expected_goal_epoch is not None:
        _need(epoch == args.expected_goal_epoch, "goal_epoch_mismatch")
    workers = view.get("workers")
    _need(type(workers) is list and all(type(w) is dict for w in workers)
          and [w.get("seat") for w in workers] == [1, 2, 3, 4, 5, 6], "goal_ledger_unverified")
    uncertain = []
    for worker in workers:
        op = worker.get("operation")
        if op is None:
            continue
        _need(type(op) is dict and op.get("goal_id") == args.goal_id and op.get("project_id") == args.project_id
              and op.get("seat") == worker["seat"] and op.get("origin") == SOURCE
              and op.get("dispatch_state") in {"UNCLAIMED", "ATTEMPTED"}, "goal_operation_scope_unverified")
        if op["dispatch_state"] != "ATTEMPTED":
            continue
        terminal = (op.get("status") in _TERMINAL and op.get("terminal_kind") == op.get("status")
                    and op.get("terminal_source") == SOURCE and bool(op.get("terminal_receipt_id"))
                    and digest(op.get("terminal_evidence_sha256")))
        fenced = (op.get("reconciliation_result") in _FENCES and op.get("reconciliation_source") == "external_fence"
                  and bool(op.get("reconciliation_receipt_id"))
                  and digest(op.get("reconciliation_evidence_sha256")))
        # Even a previously authentic STARTED does not show that the process
        # survived, exited, or may be safely resent. Do not report liveness.
        if not (terminal or fenced):
            uncertain.append(worker["seat"])
    return {"phase": phase, "epoch": epoch, "goal_id": args.goal_id, "project_id": args.project_id}, uncertain


def _training(args):
    try:
        current = auto.read_status(args.training_state, expected_scope_id=args.training_scope_id)
        underlying = mode.read_status(args.training_state / "mode", expected_scope_id=args.training_scope_id)
    except _READ_ERRORS as error:
        raise RecoveryError("original_training_scope_unverified") from error
    _need(current.get("schema") == auto.STATUS and underlying.get("schema") == mode.SCHEMA
          and current.get("scope_id") == underlying.get("scope_id") == args.training_scope_id
          and type(current.get("enabled")) is bool and type(underlying.get("enabled")) is bool
          and type(current.get("runner_lock_held")) is bool and _identity(current.get("version"))
          and _epoch(current.get("epoch")) and _identity(current.get("phase")),
          "original_training_scope_unverified")
    if args.expected_training_epoch is not None:
        _need(current["epoch"] == args.expected_training_epoch, "training_epoch_mismatch")
    if args.training_version is not None:
        _need(current["version"] == args.training_version, "training_version_mismatch")
    enabled = current["enabled"] and underlying["enabled"]
    catalog_ok = current.get("isolated_catalog_confirmed") is True and _count(current.get("isolated_active_count"))
    lock = current["runner_lock_held"]
    if not enabled:
        phase = "disabled"
        reason = "automatic_training_off" if not current["enabled"] else "isolated_training_mode_off"
    elif not catalog_ok:
        phase, reason = "unknown", "isolated_advisory_reconciliation_required"
    else:
        phase, reason = ("running" if lock else "enabled_disconnected"), None
    return {"phase": phase, "reason": reason, "scope_id": args.training_scope_id, "version": current["version"],
            "epoch": current["epoch"], "runner_phase": current["phase"], "runner_lock_held": lock,
            "active_work_confirmed": current.get("active_work_confirmed") is True and enabled and catalog_ok and lock,
            "isolated_catalog_confirmed": catalog_ok,
            "isolated_active_count": current.get("isolated_active_count") if catalog_ok else None,
            "last_receipt_sha256": current["last_receipt_sha256"]
                if digest(current.get("last_receipt_sha256")) else None,
            "isolated_last_receipt_sha256": current["isolated_last_receipt_sha256"]
                if catalog_ok and digest(current.get("isolated_last_receipt_sha256")) else None}


def observe(args):
    """Project only local status, without credentials, paths, content or writes."""
    result = {
        "schema": SCHEMA, "status": "unconfirmed", "reason": None, "resume_eligible": False,
        "operator_supplied_pair": True, "native_goal_training_binding": False,
        "automatic_host_wake": False, "native_host_connected": False, "goal_worker_dispatch": False,
        "resume_scope": "isolated_local_training_only", "parent6_session_resume_supported": False,
        "boot": _boot(args.previous_boot_sha256), "goal": {"phase": "UNKNOWN", "epoch": None},
        "training": {"phase": "unknown", "epoch": None}, "reconciliation_required_count": None,
        "reconciliation_required_seats": None,
    }
    try:
        _need(all(digest(x) for x in (args.goal_id, args.project_id, args.training_scope_id))
              and (args.previous_boot_sha256 is None or digest(args.previous_boot_sha256)),
              "exact_sha256_identities_required")
        _need(all(_private_path(x) for x in (args.goal_state, args.training_state))
              and args.goal_state != args.training_state, "distinct_absolute_private_state_directories_required")
        _need(all(e is None or _epoch(e) for e in (args.expected_goal_epoch, args.expected_training_epoch)),
              "positive_expected_epochs_required")
        _need(args.training_version is None or _identity(args.training_version), "invalid_expected_training_version")
        result["goal"], seats = _goal(args)
        result["reconciliation_required_count"] = len(seats)
        result["reconciliation_required_seats"] = seats
        result["training"] = _training(args)
    except RecoveryError as error:
        result["reason"] = str(error)
        return result
    if result["training"]["phase"] == "unknown":
        result["reason"] = result["training"]["reason"]
        return result
    result["status"] = "observed"
    result["resume_eligible"] = (result["goal"]["phase"] == "ACTIVE"
                                   and result["training"]["phase"] == "enabled_disconnected")
    return result


def _emit(result):
    print(json.dumps(result, sort_keys=True, ensure_ascii=True, separators=(",", ":")), flush=True)


def _deny(report, reason):
    _emit(dict(report, status="denied", resume_eligible=False, reason=reason))
    return 4


def _decision(report):
    if report["status"] != "observed":
        return report["reason"]
    if report["goal"]["phase"] != "ACTIVE":
        return "goal_not_active"
    if report["training"]["phase"] == "disabled":
        return report["training"]["reason"]
    return None


def _resume(args, report):
    denied = _decision(report)
    if denied:
        return _deny(report, denied)
    if report["training"]["phase"] == "running":
        _emit(dict(report, status="already_running", resume_eligible=False))
        return 0
    # Read exact durable identities again before handoff. The existing trainer
    # acquires its own exclusive lock and checks enabled/scope after acquisition.
    # Goal and Training use separate databases; this entry is not a shared lock
    # and does not turn a later Goal pause into a Training stop.
    latest = observe(args)
    denied = _decision(latest)
    if denied:
        return _deny(latest, denied)
    if latest["goal"] != report["goal"] or any(latest["training"][k] != report["training"][k]
                                               for k in ("scope_id", "version", "epoch")):
        return _deny(latest, "recovery_control_changed")
    if latest["training"]["phase"] == "running":
        _emit(dict(latest, status="already_running", resume_eligible=False))
        return 0
    if not latest["resume_eligible"]:
        return _deny(latest, "recovery_eligibility_unconfirmed")
    # A catalog/lock read can wait for SQLite. Fence an intervening Goal
    # change once more immediately before invoking the existing runner.
    try:
        final_goal, seats = _goal(args)
    except RecoveryError as error:
        return _deny(latest, str(error))
    if final_goal != latest["goal"]:
        return _deny(latest, "recovery_control_changed")
    latest.update(reconciliation_required_count=len(seats), reconciliation_required_seats=seats)
    _emit(dict(latest, status="handoff", resume_eligible=False, runner_started=False))
    try:
        os.execv(str(_RUN), [str(_RUN), "--state", str(args.training_state),
                            "run", "--scope-id", args.training_scope_id])
    except OSError:
        return _deny(latest, "existing_training_runner_unavailable")



_RECOVER = _ROOT / "bin" / "ieh-goal-recover"
_SUPERVISE_CONTROL_ENDED = frozenset((
    "goal_not_active", "goal_epoch_mismatch", "training_epoch_mismatch",
    "training_version_mismatch", "automatic_training_off", "isolated_training_mode_off",
))


def _control_ledger_ids(args):
    # Restart must continue the original controls, not a swapped copy of an
    # older epoch placed under the same directory. Keep this pin in memory
    # for this foreground supervision only; it grants no new authority.
    found = []
    for scope, name in ((args.goal_state, GOAL_DB), (args.training_state, auto.DB)):
        with private_dir(scope) as directory:
            parent = os.fstat(directory)
            database = os.stat(name, dir_fd=directory, follow_symlinks=False)
            _need(priv_regular(database), "supervisor_control_ledger_unverified")
            found.append((parent.st_dev, parent.st_ino, database.st_dev, database.st_ino))
    return tuple(found)


def _notice(status, report=None, **fields):
    _emit(dict(report or {}, schema=SCHEMA, status=status, supervisor=True, foreground_only=True,
               automatic_host_wake=False, native_host_connected=False, goal_worker_dispatch=False,
               resume_eligible=False, **fields))


def _resume_argv(args):
    # Child uses the pre-existing exact resume gate, including its final Goal
    # check. It execs the normal trainer in this foreground process group.
    argv = [str(_RECOVER), "--goal-state", str(args.goal_state), "--goal-id", args.goal_id,
            "--project-id", args.project_id, "--training-state", str(args.training_state),
            "--training-scope-id", args.training_scope_id,
            "--expected-goal-epoch", str(args.expected_goal_epoch),
            "--expected-training-epoch", str(args.expected_training_epoch),
            "--training-version", args.training_version]
    if args.previous_boot_sha256 is not None:
        argv.extend(("--previous-boot-sha256", args.previous_boot_sha256))
    argv.append("resume")
    return argv


def _wait_poll(seconds, interrupted):
    # Keep the handler itself side-effect free. In particular, do not acquire
    # a Python lock from a signal handler while the foreground loop owns it.
    end = time.monotonic() + seconds
    while not interrupted():
        left = end - time.monotonic()
        if left <= 0:
            break
        time.sleep(min(left, 0.10))


def _stop_owned(process):
    """Stop only the foreground child launched by this supervisor."""
    if process is None or process.poll() is not None:
        return False, True
    try:
        process.terminate()
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)
        return True, True
    except (OSError, subprocess.TimeoutExpired):
        return False, process.poll() is not None


def _supervise(args):
    if not (_epoch(args.expected_goal_epoch) and _epoch(args.expected_training_epoch)
            and _identity(args.training_version)):
        _notice("denied", reason="supervise_exact_guards_required")
        return 4
    seconds = 1.0 if args.poll_seconds is None else args.poll_seconds
    if not 0.05 <= seconds <= 30.0:
        _notice("denied", reason="invalid_supervisor_poll_interval")
        return 4

    stop_signal = None

    def request_exit(signum, _frame):
        nonlocal stop_signal
        if stop_signal is None:
            stop_signal = signum

    prior = [(sig, signal.signal(sig, request_exit)) for sig in (signal.SIGINT, signal.SIGTERM)]
    child, report = None, None
    accepted, waiting = False, False
    pinned = None
    retry_at, delay = 0.0, 1.0
    created_at = None
    reason, code = None, 0
    try:
        while stop_signal is None:
            failure = None
            if child is not None and (returncode := child.poll()) is not None:
                _notice("runner_exited", runner_pid=child.pid, returncode=returncode)
                if created_at is not None and time.monotonic() - created_at >= 30.0:
                    delay = 1.0
                child, created_at = None, None
                failure = "owned_runner_exited"

            report = observe(args)
            if stop_signal is not None:
                break
            denied = _decision(report)
            if denied:
                reason = denied
                code = 0 if accepted and denied in _SUPERVISE_CONTROL_ENDED else 4
                break
            try:
                current = _control_ledger_ids(args)
            except _READ_ERRORS:
                reason, code = "supervisor_control_ledger_unverified", 4
                break
            if pinned is None:
                pinned = current
            elif pinned != current:
                reason, code = "supervisor_control_ledger_replaced", 4
                break
            if stop_signal is not None:
                break
            if not accepted:
                accepted = True
                _notice("supervising", report)

            if child is None and report["training"]["phase"] == "running":
                if not waiting:
                    _notice("waiting_existing_runner", report)
                    waiting = True
            else:
                waiting = False

            if child is None and failure is None and report["resume_eligible"] and time.monotonic() >= retry_at:
                if stop_signal is not None:
                    break
                try:
                    # No shell, new session, detached process, capability or
                    # inherited stdin. Existing training lock is the arbiter.
                    child = subprocess.Popen(_resume_argv(args), stdin=subprocess.DEVNULL, close_fds=True)
                except OSError:
                    failure = "runner_spawn_unavailable"
                else:
                    created_at = time.monotonic()
                    _notice("runner_launched", report, runner_pid=child.pid, runner_started=False)

            if failure is not None and stop_signal is None:
                retry_at = time.monotonic() + delay
                _notice("retry_scheduled", report, reason=failure, retry_in_seconds=delay)
                delay = min(delay * 2.0, 60.0)
            _wait_poll(seconds, lambda: stop_signal is not None)
    finally:
        stopped, confirmed = _stop_owned(child)
        for sig, handler in prior:
            signal.signal(sig, handler)

    if stop_signal is not None:
        reason = "signal_sigint" if stop_signal == signal.SIGINT else "signal_sigterm"
        code = 0
    if not confirmed:
        reason, code = "owned_runner_termination_unconfirmed", 4
    _notice("stopped" if accepted or stop_signal is not None else "denied", report,
            reason=reason, owned_runner_stopped=stopped)
    return code


def cli(argv=None):
    parser = argparse.ArgumentParser(prog="ieh-goal-recover", allow_abbrev=False,
                                      description="On an already running host, inspect the original Goal and optionally resume or supervise existing local Training.")
    parser.add_argument("--goal-state", required=True, type=Path, help="existing private external Goal state directory")
    parser.add_argument("--goal-id", required=True, help="SHA-256 of the current saved Goal TXT")
    parser.add_argument("--project-id", required=True, help="exact external project ID on its original volume")
    parser.add_argument("--training-state", required=True, type=Path, help="existing private Auto Training scope directory")
    parser.add_argument("--training-scope-id", required=True, help="exact existing Auto Training scope ID")
    parser.add_argument("--previous-boot-sha256",
                        help="prior sha256sum /proc/sys/kernel/random/boot_id (complete digest, comparison only)")
    parser.add_argument("--expected-goal-epoch", type=int)
    parser.add_argument("--expected-training-epoch", type=int)
    parser.add_argument("--training-version", help="optional exact authorized Training version")
    parser.add_argument("--poll-seconds", type=float,
                        help="supervise only: seconds between local checks (default: 1)")
    parser.add_argument("action", choices=("status", "resume", "supervise"),
                        help="supervise also requires both expected epochs and the exact training version")
    args = parser.parse_args(argv)
    if args.action == "supervise":
        return _supervise(args)
    if args.poll_seconds is not None:
        parser.error("--poll-seconds requires supervise")
    report = observe(args)
    if args.action == "resume":
        return _resume(args, report)
    _emit(report)
    return 0 if report["status"] == "observed" else 4


if __name__ == "__main__":
    raise SystemExit(cli())
