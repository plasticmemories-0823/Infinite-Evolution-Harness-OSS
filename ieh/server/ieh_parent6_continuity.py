"""One bounded, local Parent 6 continuity tick; never a host transport."""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import sqlite3
import sys
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from ieh_parent6_continue import CHILDREN, canonical, digest, ident, saved_goal, sha
from ieh_parent6_external import (
    DB, MAX_RESULT, SOURCE, _project_identity, _spool_path, parent_secret, priv_regular, read_file, rule_spec,
)
from ieh_parent6_external_state import Parent6ExternalState, VIEW_SCHEMA
from ieh_parent6_external_status import project_external_snapshot
from ieh_parent6_status import FRAME_TTL_MS
from ieh_parent6_state import StateError
from ieh_support import IEHError, loads


SCHEMA = "ieh.parent6-continuity/v1"
PLAN_SCHEMA = "ieh.parent6-continuity-plan/v1"
WORK_SCHEMA = "ieh.parent6-successor-work/v1"
MAX_PLAN_BYTES = 262_144
MAX_ITEMS = 256  # one signed-off queue packet, not an execution/goal limit
_MAX_INT = (1 << 63) - 1
_OP = re.compile(r"[a-f0-9]{32}\Z")
_WORK_ID = re.compile(r"[a-z][a-z0-9._-]{0,95}\Z")
_CODE = re.compile(r"[a-z][a-z0-9_]{0,95}\Z")
_CONDITIONS = ("ready", "waiting_approval", "waiting_material", "waiting_host")
_PHASES = ("ACTIVE", "PAUSED", "CANCELLED", "ACCEPTED")
_OFFLINE = (OSError, ValueError, RuntimeError, ImportError, sqlite3.Error, LookupError, IEHError)
_FLAGS = {"native_host_connected": False, "background_wake": False, "account_or_job_created": False,
          "messages_sent": 0, "dispatch_performed": False, "mode": "local_external_pull"}


class SchedulerError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def need(condition, code):
    if not condition:
        raise SchedulerError(code)


def positive(value):
    return type(value) is int and 1 <= value <= _MAX_INT


def isop(value):
    return type(value) is str and _OP.fullmatch(value) is not None


def _code(error, fallback):
    value = getattr(error, "code", None)
    return value if type(value) is str and _CODE.fullmatch(value) else fallback


def _work_identity(work, goal_id, project_id):
    try:
        from ieh_parent6_successor import work_identity
    except ImportError:
        # Read-only fallback when the successor adapter is not installed.
        return {"work_id": work["work_id"], "text_sha256": sha(" ".join(work["text"].casefold().split()).encode("utf-8")),
                "work_sha256": sha(canonical([WORK_SCHEMA, goal_id, project_id, goal_id, work]))}
    return work_identity(work, goal_id=goal_id, project_id=project_id)


def _validate_work(work):
    need(type(work) is dict and set(work) == {"schema", "work_id", "text", "acceptance"}
         and work["schema"] == WORK_SCHEMA and type(work["work_id"]) is str
         and _WORK_ID.fullmatch(work["work_id"]) is not None and type(work["text"]) is str
         and bool(work["text"].strip()) and 0 < len(work["text"].encode("utf-8")) <= 2048,
         "invalid_continuity_work")
    rule_spec(work["acceptance"], work["text"])
    return work


def _read_plan(plan, plan_sha256, *, goal_id, project_id, goal_epoch):
    need(plan is not None and digest(plan_sha256), "exact_continuity_plan_required")
    raw = read_file(plan, MAX_PLAN_BYTES)
    need(sha(raw) == plan_sha256, "continuity_plan_sha256_mismatch")
    packet = loads(raw, MAX_PLAN_BYTES, "invalid_continuity_plan_json")
    need(type(packet) is dict and set(packet) == {"schema", "goal_id", "project_id", "goal_epoch", "lanes"}
         and packet["schema"] == PLAN_SCHEMA and packet["goal_id"] == goal_id and packet["project_id"] == project_id
         and positive(packet["goal_epoch"]) and packet["goal_epoch"] == goal_epoch
         and type(packet["lanes"]) is list and 1 <= len(packet["lanes"]) <= len(CHILDREN),
         "continuity_plan_scope_mismatch")
    seen_ids, seen_content, lanes, count = set(), set(), {}, 0
    for row in packet["lanes"]:
        need(type(row) is dict and set(row) == {"seat", "items"} and type(row["seat"]) is int
             and row["seat"] in CHILDREN and row["seat"] not in lanes
             and type(row["items"]) is list and 1 <= len(row["items"]) <= MAX_ITEMS,
             "invalid_continuity_plan_lane")
        count += len(row["items"])
        need(count <= MAX_ITEMS, "continuity_plan_too_large")
        items = []
        for item in row["items"]:
            need(type(item) is dict and set(item) == {"condition", "work"}
                 and item["condition"] in _CONDITIONS, "invalid_continuity_plan_item")
            work = item["work"]
            if work is None:
                need(item["condition"] != "ready", "ready_continuity_work_required")
            else:
                _validate_work(work)
                fingerprint = _work_identity(work, goal_id, project_id)["text_sha256"]
                need(work["work_id"] not in seen_ids and fingerprint not in seen_content,
                     "duplicate_continuity_plan_work")
                seen_ids.add(work["work_id"])
                seen_content.add(fingerprint)
            items.append(item)
        lanes[row["seat"]] = tuple(items)
    return lanes


def _database_identity(state, goal_id, project_id, expected_identity=None):
    # The configured path is not an old Goal selector. Recheck before offers.
    actual, original = saved_goal()
    need(actual == goal_id and type(original) is str and sha(original.encode("utf-8")) == goal_id,
         "continuity_current_saved_goal_mismatch")
    need(_project_identity(state, goal_id) == project_id, "continuity_project_mismatch")
    database = state / DB
    info = database.lstat()
    need(priv_regular(info), "continuity_private_ledger_unverified")
    identity = (info.st_dev, info.st_ino)
    need(expected_identity is None or identity == expected_identity, "continuity_ledger_replaced")
    return identity


def _adapter(path, *, write=False):
    if write:
        # Keep the parent CLI's same transaction and artifact-verification gates.
        # Never fall back to a less restrictive writer if that route is missing.
        from ieh_parent6_external_entry import _open
        return _open(path.parent), True
    try:
        from ieh_parent6_successor import Parent6SuccessorState
    except ImportError:
        return Parent6ExternalState(path, read_only=True), False
    return Parent6SuccessorState(path, read_only=True), True


def _snapshot(adapter, goal_id, project_id, parent_key=None):
    frame = (adapter.read_view(goal_id, project_id=project_id) if parent_key is None else
             adapter.snapshot(goal_id, project_id=project_id, parent_authority=parent_key))
    need(type(frame) is dict and frame.get("schema") == VIEW_SCHEMA and frame.get("origin") == SOURCE
         and frame.get("goal_id") == goal_id and frame.get("goal_text_sha256") == goal_id
         and frame.get("project_id") == project_id and frame.get("parent_seat") == 6
         and frame.get("child_seats") == list(CHILDREN) and positive(frame.get("goal_epoch"))
         and frame.get("status") in _PHASES and type(frame.get("workers")) is list,
         "continuity_goal_ledger_unverified")
    workers = {}
    for row in frame["workers"]:
        seat = row.get("seat") if type(row) is dict else None
        need(type(seat) is int and seat in (*CHILDREN, 6) and seat not in workers
             and row.get("parent_seat") == (None if seat == 6 else 6), "continuity_worker_scope_unverified")
        workers[seat] = row
    need(set(workers) == {*CHILDREN, 6}, "continuity_worker_scope_unverified")
    return frame, workers


def _used(adapter, goal_id, project_id, snapshot):
    # The successor SQLite ledger is the sole durable source of used tasks.
    # Never manufacture a local dispatch ledger or trust an artifact as history.
    read = getattr(adapter, "used_work", None)
    if read is None:
        return (set(), set(), set()), False
    source = read(goal_id, project_id=project_id)
    need(type(source) is list, "continuity_task_index_unverified")
    ids, bodies, texts = set(), set(), set()
    for row in source:
        need(type(row) is dict and ident(row.get("work_id")) and digest(row.get("work_sha256"))
             and digest(row.get("text_sha256")), "continuity_task_index_unverified")
        ids.add(row["work_id"])
        bodies.add(row["work_sha256"])
        texts.add(row["text_sha256"])
    return (ids, bodies, texts), True


def _already_used(work, used, snapshot):
    ids, bodies, texts = used
    ref = _work_identity(work, snapshot["goal_id"], snapshot["project_id"])
    return ref["work_id"] in ids or ref["work_sha256"] in bodies or ref["text_sha256"] in texts


def _matches(op, row, snapshot, seat):
    return (type(op) is dict and op.get("origin") == SOURCE and op.get("goal_id") == snapshot["goal_id"]
            and op.get("goal_text_sha256") == snapshot["goal_id"] and op.get("project_id") == snapshot["project_id"]
            and op.get("seat") == seat and op.get("goal_epoch") == snapshot["goal_epoch"]
            and ident(row.get("binding_id")) and op.get("binding_id") == row["binding_id"]
            and positive(row.get("worker_generation")) and op.get("worker_generation") == row["worker_generation"]
            and positive(op.get("round")) and op["round"] == row.get("last_round") and isop(op.get("operation_id")))


def _settled_submission(op, now_ms, *, verdict):
    # A verified historical MET can justify doing a DIFFERENT approved task;
    # it is never itself replayed and is never proof of work now.
    return (type(op) is dict and op.get("status") == "SUCCEEDED" and op.get("authorization") == "CLOSED"
            and op.get("dispatch_state") == "ATTEMPTED" and op.get("needs_reconciliation") is False
            and op.get("verdict") == verdict and op.get("terminal_kind") == "SUCCEEDED"
            and op.get("started_source") == op.get("terminal_source") == op.get("last_source") == SOURCE
            and op.get("last_kind") == "SUCCEEDED" and ident(op.get("terminal_receipt_id"))
            and op.get("terminal_receipt_id") == op.get("last_receipt_id")
            and type(op.get("started_sequence")) is int and op["started_sequence"] == 1
            and positive(op.get("last_sequence")) and op["last_sequence"] >= 2
            and all(positive(op.get(k)) for k in ("started_at_ms", "terminal_at_ms", "last_received_at_ms"))
            and op["started_at_ms"] <= op["terminal_at_ms"] == op.get("last_observed_at_ms")
                <= op["last_received_at_ms"] <= now_ms
            and op.get("terminal_evidence_sha256") == op.get("last_evidence_sha256")
            and digest(op.get("terminal_evidence_sha256")) and digest(op.get("verdict_evidence_sha256")))


def _pending_observation(lane, row, op, now_ms):
    # Decide on the SAME snapshot used by the tick. A second read can already
    # see a late settlement and make the watcher exit before offering its work.
    if (op is None or row.get("grant_status") != "ACTIVE" or op.get("authorization") != "GRANTED"
            or op.get("dispatch_state") != "ATTEMPTED"):
        return False
    if lane["state"] == "awaiting_reconciliation":
        stamp = op.get("dispatch_attempted_at_ms")
        return (op.get("status") == "AUTHORIZED" and ident(op.get("request_id"))
                and op.get("dispatch_request_id") == op["request_id"] and positive(stamp) and stamp <= now_ms)
    return (lane["state"] == "stale_receipt" and op.get("status") == "STARTED"
            and op.get("started_source") == op.get("last_source") == SOURCE
            and op.get("needs_reconciliation") is False)


def _lane(seat, state, reason, *, op=None, active=False, may_offer=False, until=None):
    return {"seat": seat, "state": state, "reason": reason,
            "round": op["round"] if op is not None else None,
            "operation_id": op["operation_id"] if op is not None else None,
            "can_offer": may_offer, "active_work_confirmed": active, "valid_until_ms": until,
            "observe_until_settled": False}


def _published(state, op):
    """The ledger commit can precede publication. Never re-execute to fill this gap."""
    digest = op["terminal_evidence_sha256"]
    try:
        raw = read_file(_spool_path(state, op["operation_id"], digest), MAX_RESULT)
    except FileNotFoundError:
        return False
    need(sha(raw) == digest, "external_committed_artifacts_unverified")
    return True


def _choose(snapshot, workers, offers, used, *, parent_verified, indexed, now_ms):
    visible = project_external_snapshot(snapshot, snapshot["goal_id"], project_id=snapshot["project_id"],
                                        now_ms=now_ms)
    evidence = {row["seat"]: row for row in visible["seats"]}
    lanes, candidates = [], []
    for seat in CHILDREN:
        row = workers[seat]
        candidate = None
        raw = row.get("operation")
        op = raw if _matches(raw, row, snapshot, seat) else None
        phase = snapshot["status"]
        if phase != "ACTIVE":
            chosen = _lane(seat, "paused" if phase == "PAUSED" else "closed", "goal_not_active")
        elif type(raw) is dict and raw.get("needs_reconciliation") is True:
            chosen = _lane(seat, "awaiting_reconciliation", "prior_work_outcome_unconfirmed", op=op)
        elif row.get("grant_status") != "ACTIVE":
            chosen = _lane(seat, "waiting_grant", "current_worker_grant_required")
        elif op is None:
            chosen = (_lane(seat, "waiting_approval", "first_work_requires_existing_enrollment") if raw is None
                      else _lane(seat, "unknown", "current_operation_scope_unverified"))
        elif op["status"] == "AUTHORIZED":
            if op.get("authorization") == "GRANTED" and op.get("dispatch_state") == "UNCLAIMED":
                chosen = _lane(seat, "queued", "offer_only_waiting_worker_claim", op=op)
            else:
                chosen = _lane(seat, "awaiting_reconciliation", "dispatch_or_claim_not_started", op=op)
        elif op["status"] == "STARTED":
            proof = evidence[seat]
            receipt = proof.get("receipt")
            if (proof["status"] == "working" and type(receipt) is dict and receipt.get("source") == SOURCE
                    and receipt.get("operation_id") == op["operation_id"]
                    and receipt.get("kind") in {"STARTED", "PROGRESS"}):
                chosen = _lane(seat, "working", "fresh_verified_external_receipt", op=op, active=True,
                               until=proof["valid_until_ms"])
            elif proof.get("reason") == "expired":
                chosen = _lane(seat, "stale_receipt", "prior_start_no_longer_current", op=op)
            else:
                chosen = _lane(seat, "unknown", "current_worker_receipt_unverified", op=op)
        elif not _settled_submission(op, now_ms, verdict="MET") or op.get("needs_parent_review") is not False:
            chosen = _lane(seat, "waiting_approval", "exact_verified_met_predecessor_required", op=op)
        else:
            selected = next((i for i in offers.get(seat, ())
                             if i["work"] is None or not _already_used(i["work"], used, snapshot)), None)
            if selected is None:
                chosen = _lane(seat, "no_approved_successor", "no_unused_approved_work_in_lane", op=op)
            elif selected["condition"] != "ready":
                condition = selected["condition"]
                reason = {"waiting_approval": "owner_plan_approval_required",
                          "waiting_material": "required_approved_material_missing",
                          "waiting_host": "approved_receiver_unavailable"}[condition]
                chosen = _lane(seat, condition, reason, op=op)
            elif not indexed:
                chosen = _lane(seat, "waiting_host", "successor_ledger_index_unavailable", op=op)
            elif not parent_verified:
                chosen = _lane(seat, "ready", "work_list_pinned_parent_authority_not_checked", op=op)
            else:
                chosen = _lane(seat, "ready", "fresh_approved_successor_ready", op=op, may_offer=True)
                candidate = (seat, row["binding_id"], op, selected["work"])
        chosen["observe_until_settled"] = _pending_observation(chosen, row, op, now_ms)
        lanes.append(chosen)
        if candidate is not None:
            candidates.append(candidate)
    return lanes, candidates


def _report(goal_id, project_id, now_ms, *, goal_phase=None, goal_epoch=None, lanes=None, plan_verified=False,
            plan_state="not_configured", plan_reason=None, backend=False, status="observed", reason=None,
            offers=(), conflicts=()):
    current = lanes if lanes is not None else [_lane(s, "unknown", reason or "unverified") for s in CHILDREN]
    working = sum(row["active_work_confirmed"] for row in current)
    return {"schema": SCHEMA, "status": status, "reason": reason, "goal_id": goal_id,
            "project_id": project_id, "goal_phase": goal_phase, "goal_epoch": goal_epoch,
            "observed_at_ms": now_ms, "valid_until_ms": now_ms + FRAME_TTL_MS,
            "parent_seat": 6, "plan_parent_verified": plan_verified, "plan_state": plan_state, "plan_reason": plan_reason,
            "successor_backend_available": backend, "lanes": current,
            "working_seats": working, "active_goal_without_confirmed_work": goal_phase == "ACTIVE" and not working,
            "queued_seats": sum(row["state"] == "queued" for row in current),
            "ready_seats": sum(row["state"] == "ready" for row in current),
            "offers": list(offers), "conflicts": list(conflicts), **_FLAGS}


def _read(state_dir, goal_id, *, project_id, plan=None, plan_sha256=None, now_ms=None, parent_key=None,
          expected_identity=None, expected_bindings=None):
    p = Path(state_dir)
    now = time.time_ns() // 1_000_000 if now_ms is None else now_ms
    need(digest(goal_id) and digest(project_id) and positive(now), "exact_continuity_scope_required")
    identity = _database_identity(p, goal_id, project_id, expected_identity)
    adapter, backend = _adapter(p / DB)
    need(adapter._base._identity == identity, "continuity_ledger_replaced")
    frame, workers = _snapshot(adapter, goal_id, project_id, parent_key)
    # Only a fully validated host-configured read can use a local outline.
    selected, plan_state, plan_reason = {}, "not_configured", None
    if plan is not None or plan_sha256 is not None:
        try:
            selected = _read_plan(plan, plan_sha256, goal_id=goal_id, project_id=project_id,
                                  goal_epoch=frame["goal_epoch"])
            plan_state = "parent_verified" if parent_key is not None else "pinned_unverified_parent"
        except _OFFLINE as error:
            if parent_key is not None:
                raise
            plan_state, plan_reason = "unverified", _code(error, "continuity_plan_unverified")
    used, indexed = (_used(adapter, goal_id, project_id, frame) if backend and selected else
                     ((set(), set(), set()), backend))
    _database_identity(p, goal_id, project_id, identity)
    if now_ms is None:
        now = time.time_ns() // 1_000_000
    lanes, candidates = _choose(frame, workers, selected, used,
                                 parent_verified=parent_key is not None, indexed=indexed, now_ms=now)
    eligible = []
    for candidate in candidates:  # Only an authenticated parent has candidates.
        seat, binding, op, _ = candidate
        lane = lanes[seat - 1]
        if (expected_bindings is not None
                and expected_bindings.get(seat) != (binding, op["worker_generation"])):
            lane.update(state="waiting_approval", reason="continuity_worker_binding_changed", can_offer=False)
            continue
        try:
            if not _published(p, op):
                lane.update(state="waiting_material", reason="committed_artifacts_not_published",
                            can_offer=False, observe_until_settled=True)
                continue
        except _OFFLINE:
            lane.update(state="awaiting_reconciliation", reason="external_committed_artifacts_unverified",
                        can_offer=False)
            continue
        eligible.append(candidate)
    return p, now, identity, frame, backend, lanes, eligible, plan_state, plan_reason


def read_status(state_dir, goal_id, *, project_id, plan=None, plan_sha256=None, now_ms=None):
    """Readonly, redacted view. No worker grants, parent credential or network."""
    _, now, _, frame, backend, lanes, _, plan_state, plan_reason = _read(state_dir, goal_id, project_id=project_id,
                                              plan=plan, plan_sha256=plan_sha256, now_ms=now_ms)
    return _report(goal_id, project_id, now, goal_phase=frame["status"], goal_epoch=frame["goal_epoch"],
                   lanes=lanes, backend=backend, plan_state=plan_state, plan_reason=plan_reason)


def _managed_offer(writer, goal_id, arguments, bindings):
    # Check the *entire* enrolled roster under the same SQLite write lock
    # as successor authorization. A concurrent rebind in another lane is
    # not allowed to turn a managed recovery into a new authorization.
    with writer._base._tx(write=True) as tx:
        route, _ = writer._owner(tx, goal_id, arguments["project_id"], arguments["parent_authority"])
        frame = writer._view(tx, route, admin=False)
        current = {r["seat"]: (r["binding_id"], r["worker_generation"]) for r in frame["workers"]
                   if r["grant_status"] == "ACTIVE" and r["seat"] in CHILDREN}
        need(frame["goal_epoch"] == arguments["expected_epoch"] and current == bindings,
             "original_watcher_binding_changed")
        return writer._joined(tx).offer_successor(goal_id, **arguments)


def tick(state_dir, goal_id, *, project_id, plan, plan_sha256, parent_key, expected_identity=None,
         expected_bindings=None, managed=False):
    """Authorize at most one new local successor per lane via the real adapter."""
    need(digest(parent_key) and plan is not None and digest(plan_sha256), "explicit_parent_and_plan_required")
    p, _, identity, frame, backend, _, candidates, _, _ = _read(
        state_dir, goal_id, project_id=project_id, plan=plan, plan_sha256=plan_sha256, parent_key=parent_key,
        expected_identity=expected_identity, expected_bindings=expected_bindings)
    need(backend, "continuity_successor_backend_unavailable")
    offers, conflicts = [], []
    if candidates:
        _database_identity(p, goal_id, project_id, identity)
        writer, _ = _adapter(p / DB, write=True)
        need(writer._base._identity == identity, "continuity_ledger_replaced")
        for seat, binding, op, work in candidates:
            try:
                _database_identity(p, goal_id, project_id, identity)
                need(sha(read_file(plan, MAX_PLAN_BYTES)) == plan_sha256, "continuity_plan_changed_before_offer")
            except _OFFLINE as error:
                return _report(goal_id, project_id, time.time_ns() // 1_000_000, offers=offers,
                               conflicts=conflicts, status="recheck_required",
                               reason=_code(error, "continuity_ledger_unverified"))
            try:
                fields = dict(project_id=project_id, seat=seat, binding_id=binding, expected_epoch=frame["goal_epoch"],
                              after_operation_id=op["operation_id"], verdict_evidence_sha256=op["verdict_evidence_sha256"],
                              work=work, parent_authority=parent_key)
                applied = (_managed_offer(writer, goal_id, fields, expected_bindings) if managed
                           else writer.offer_successor(goal_id, **fields))
            except (StateError, IEHError, ValueError, sqlite3.Error, OSError) as error:
                conflicts.append({"seat": seat, "reason": _code(error, "continuity_offer_unconfirmed")})
                continue
            result = applied.get("operation") if type(applied) is dict else None
            disposition = applied.get("disposition") if type(applied) is dict else None
            ref = applied.get("work") if type(applied) is dict else None
            # Only a created offer proves the scheduler took a new action.
            if not (type(result) is dict and isop(result.get("operation_id"))
                    and disposition in {"created", "replayed"} and result.get("goal_id") == goal_id
                    and result.get("project_id") == project_id and result.get("seat") == seat
                    and result.get("goal_epoch") == frame["goal_epoch"] and result.get("binding_id") == binding
                    and result.get("after_operation_id") == op["operation_id"]
                    and result.get("round") == op["round"] + 1
                    and type(ref) is dict and ref.get("work_id") == work["work_id"]
                    and digest(ref.get("work_sha256"))
                    and (disposition != "created" or
                         (result.get("status"), result.get("authorization"), result.get("dispatch_state")) ==
                         ("AUTHORIZED", "GRANTED", "UNCLAIMED"))):
                return _report(goal_id, project_id, time.time_ns() // 1_000_000, offers=offers,
                               conflicts=conflicts, status="recheck_required",
                               reason="continuity_offer_receipt_unverified")
            offers.append({"seat": seat, "operation_id": result["operation_id"], "round": result["round"],
                           "disposition": disposition, "worker_started": False})
    try:
        _, now, _, latest, backend, lanes, _, plan_state, plan_reason = _read(
            state_dir, goal_id, project_id=project_id, plan=plan, plan_sha256=plan_sha256, parent_key=parent_key,
            expected_identity=identity, expected_bindings=expected_bindings)
    except _OFFLINE as error:
        # Do not hide an already committed receipt when scope changes in flight.
        return _report(goal_id, project_id, time.time_ns() // 1_000_000, offers=offers, conflicts=conflicts,
                       status="recheck_required", reason=_code(error, "continuity_readback_unavailable"))
    return _report(goal_id, project_id, now, goal_phase=latest["status"], goal_epoch=latest["goal_epoch"],
                   lanes=lanes, plan_verified=True, plan_state=plan_state, plan_reason=plan_reason,
                   backend=backend, offers=offers, conflicts=conflicts)


def cli(argv=None):
    app = argparse.ArgumentParser(prog="ieh-parent6-continuity", allow_abbrev=False,
                                  description="Read exact local Goal continuity or run one parent-approved offer tick; never dispatch.")
    app.add_argument("--state", type=Path, required=True)
    app.add_argument("--goal-id", required=True)
    app.add_argument("--project-id", required=True)
    app.add_argument("--plan", type=Path)
    app.add_argument("--plan-sha256")
    auth = app.add_mutually_exclusive_group()
    auth.add_argument("--parent-key-fd", type=int)
    auth.add_argument("--parent-key-file", type=Path)
    app.add_argument("action", choices=("status", "tick"))
    a = app.parse_args(argv)
    try:
        has_key = a.parent_key_fd is not None or a.parent_key_file is not None
        if a.action == "status":
            need(not has_key, "readonly_status_does_not_accept_parent_authority")
            result = read_status(a.state, a.goal_id, project_id=a.project_id, plan=a.plan,
                                 plan_sha256=a.plan_sha256)
        else:
            need(has_key and a.plan is not None and digest(a.plan_sha256), "explicit_parent_and_plan_required")
            # Avoid reading a parent key for an unrelated Goal/volume.
            need(digest(a.goal_id) and digest(a.project_id), "exact_continuity_scope_required")
            _database_identity(a.state, a.goal_id, a.project_id)
            result = tick(a.state, a.goal_id, project_id=a.project_id, plan=a.plan,
                          plan_sha256=a.plan_sha256, parent_key=parent_secret(a))
        rc = 4 if result["status"] == "recheck_required" else 0
    except _OFFLINE as error:
        result = _report(a.goal_id if digest(a.goal_id) else None,
                         a.project_id if digest(a.project_id) else None,
                         time.time_ns() // 1_000_000, status="denied",
                         reason=_code(error, "continuity_input_or_ledger_unverified"))
        rc = 4
    sys.stdout.buffer.write(canonical(result) + b"\n")
    return rc


if __name__ == "__main__":
    raise SystemExit(cli())

