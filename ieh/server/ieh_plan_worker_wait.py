"""Read-only foreground standby for one repository Plan on its original worker.

No owner capability, host, transport or new runner. Only the existing worker-run
entry can claim, actually start and publish receipts. A stopped wait is not a
replay authorization or a statement that another process did not run.
"""
from __future__ import annotations

import fcntl
import os
from pathlib import Path
import time

import ieh_plan_room_relay as relay
import ieh_plan_work as work
from ieh_support import IEHError, canonical, issha, sha

MAX_SECONDS = 1500
POLL_SECONDS = 0.5
_WAIT = ("not_prepared", "prepared_not_displayed", "displayed_waiting_owner", "verifying_owner_event")
_APPROVED = "approved_waiting_original_worker"
_FLAGS = ("claim_observed", "start_observed", "terminal_observed")
need = work.need


def _no_run(status, reason):
    return {"schema": work.SCHEMA, "source": work.SOURCE, "status": status, "reason": reason,
            "run_invoked": False, "replay_authorized": False, **work.no_effect}


def _check_original(goal, scope, token, ticket, operation):
    """Also check the durable Goal if the Plan sidecar was lost after a claim."""
    ledger = work.ledger
    ledger.check_worker(goal, scope, token, ticket)
    db = ledger.Parent6ExternalState(goal / work.external.DB, read_only=True)
    with db._base._tx() as tx:
        *_, op = ledger._worker_row(db, tx, scope, token, ticket)
        need(ticket["request_id"] == op["request_id"] == op["dispatch_request_id"],
             "plan_wait_original_request_required")
        if operation is not None:
            keys = [ledger.key({"operation_id": operation, "kind": k})
                    for k in ("CLAIMED", "STARTED", "COMPLETED", "FAILED")]
            args = (scope["goal_id"], *keys)
            need(not tx.execute("""SELECT 1 FROM receipts
                    WHERE goal_id=? AND receipt_id IN (?,?,?,?)
                    UNION ALL SELECT 1 FROM ieh_external_receipts
                    WHERE goal_id=? AND receipt_id IN (?,?,?,?) LIMIT 1""", args + args).fetchone(),
                 "plan_wait_prior_receipt_reconcile_only")


def _observe(directory, path, revision, token_path, claim_path):
    # Never hold the draft lock while waiting, notifying the host or running.
    with work.draft._locked(path) as fd:
        need(os.path.samestat(os.fstat(directory), os.fstat(fd)), "plan_wait_directory_changed")
        cfg, rec = work._current(fd)
        catalog, scope = cfg["catalog"], cfg["scope"]
        need(rec["snapshot"]["revision_sha256"] == revision, "plan_wait_revision_changed")
        need(work.repo.is_catalog(catalog), "plan_wait_repository_required")
        for credential in (token_path, claim_path):
            work._separate(path, Path(catalog["path"]), Path(catalog["parent"]), credential.parent)
        work._scope_live(cfg)
        goal = Path(cfg["goal_path"])
        auth = work.ledger.worker_token(goal, scope, token_path, claim_path)
        state = relay.status(path, revision)
        phase = state.get("phase")
        need(state.get("schema") == relay.SCHEMA and state.get("source") == work.SOURCE
             and state.get("revision_sha256") == revision and state.get("repository_plan") is True
             and state.get("work_operation_id") == scope["work_operation_id"],
             "plan_wait_relay_scope_unconfirmed")
        if phase not in (*_WAIT, _APPROVED):
            reason = phase if phase in ("expired", "withdrawn", "completed", "failed", "reconcile_only",
                                        "started_terminal_unconfirmed", "claimed_start_unconfirmed") else "not_eligible"
            return _no_run("wait_stopped", reason), None
        need(all(state.get(k) is False for k in _FLAGS)
             and type(state.get("receipt_count")) is int and state["receipt_count"] == 0
             and state.get("requires_reconciliation") is False, "plan_wait_prior_receipt_reconcile_only")
        need(state.get("display_observed") is (phase not in _WAIT[:2])
             and state.get("approval_recorded") is (phase == _APPROVED), "plan_wait_unverified_approval")
        op = state.get("operation_id")
        if phase == _APPROVED:
            need(issha(op), "plan_wait_exact_operation_required")
            # Recheck the original sealed offer, deadline, withdrawal and
            # sidecar. worker-run repeats the guard under its write lock.
            work._work_guard(fd, op)
        else:
            need(op is None or (phase == "verifying_owner_event" and issha(op)),
                 "plan_wait_unconfirmed_reservation")
        _check_original(goal, scope, *auth, op)
        sealed = sha(canonical([cfg, {**rec, "ack": None}, auth]))
        return {"schema": work.SCHEMA, "source": work.SOURCE, "status": "worker_ready",
                "phase": phase, "revision_sha256": revision, "repository_plan": True,
                "goal_id": scope["goal_id"], "seat": scope["seat"], "work_operation_id": scope["work_operation_id"],
                "run_invoked": False, "claim_observed": False, "start_observed": False, "terminal_observed": False,
                "receipt_count": 0, "replay_authorized": False, **work.no_effect}, (sealed, rec["ack"], op)


def wait(plan_path, revision, token_file, claim_file, seconds=MAX_SECONDS, *, ready=None):
    """Emit one redacted readiness event, then forward exactly one approved operation."""
    invoked = False
    try:
        need(issha(revision) and type(seconds) in (int, float) and 0 <= seconds <= MAX_SECONDS
             and (ready is None or callable(ready)), "plan_wait_invalid_arguments")
        deadline = time.monotonic() + seconds
        path, token, claim = (work._absolute(Path(x)) for x in (plan_path, token_file, claim_file))
        with work.draft._directory(path, False) as folder:
            # No lock file/heartbeat is created. This is NOT the draft lock:
            # the original relay can still publish, approve or withdraw.
            try:
                fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return _no_run("wait_stopped", "plan_wait_already_listening")
            previous = None
            while time.monotonic() < deadline:
                report, pin = _observe(folder, path, revision, token, claim)
                if pin is None:
                    return report
                if previous is not None:
                    need(all(old is None or old == new for old, new in zip(previous, pin)),
                         "plan_wait_original_binding_changed")
                if time.monotonic() >= deadline:
                    break
                if previous is None and ready is not None:
                    ready(dict(report))
                    if report["phase"] == _APPROVED:
                        # The callback can take time; re-read before any action.
                        previous = pin
                        continue
                previous = pin
                if report["phase"] == _APPROVED:
                    invoked = True
                    return work.work(path, pin[2], token, claim)
                remaining = deadline - time.monotonic()
                if remaining > 0:
                    time.sleep(min(POLL_SECONDS, remaining))
            return _no_run("wait_timeout", "plan_wait_deadline_reached")
    except (Exception, KeyboardInterrupt) as exc:
        if invoked:
            # The original call may already have created a receipt/worktree.
            # Don't claim no effect, invoke again, or expose exception text.
            return {"schema": work.SCHEMA, "source": work.SOURCE, "status": "reconcile_only",
                    "reason": "plan_wait_worker_result_unconfirmed", "run_invoked": True,
                    "requires_reconciliation": True, "replay_authorized": False}
        reason = str(exc) if isinstance(exc, (IEHError, work.external.ExternalError, work.ledger.StateError)) else ""
        if not reason.startswith("plan_wait_") or not all(c in "abcdefghijklmnopqrstuvwxyz_0123456789" for c in reason):
            reason = "plan_wait_scope_or_authority_unconfirmed"
        return _no_run("denied_or_unconfirmed", reason)
