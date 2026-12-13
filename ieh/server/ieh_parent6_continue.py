"""Parent 6 Goal continuation. No implicit host or scheduler is installed here."""
from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
import re
import sys
from typing import Protocol

SCHEMA = "ieh.parent6-continuation/v1"
HANDOFF = "ieh.parent6-handoff/v1"
HEX = re.compile(r"[a-f0-9]{64}\Z")
IDENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+~-]{0,191}\Z")
CHILDREN = (1, 2, 3, 4, 5)
TERMINAL = {"SUCCEEDED", "RETRYABLE_FAILED", "FAILED"}
EVENTS = TERMINAL | {"STARTED", "PROGRESS"}
FENCE_RESULTS = {"EXACT_NOT_FOUND_AND_FENCED", "EXACT_TERMINAL_AND_FENCED"}
HOST = "host"
MANUAL = "manual_relay"
FIXTURE = "fixture"
LANES = (HOST, MANUAL, FIXTURE)


class ContinueError(ValueError):
    pass


class HostUnavailable(Exception):
    """The enrolled transport could not verify availability or return a result."""


def need(condition, code):
    if not condition:
        raise ContinueError(code)


def ident(value):
    return type(value) is str and IDENT.fullmatch(value) is not None


def digest(value):
    return type(value) is str and HEX.fullmatch(value) is not None


def positive(value):
    return type(value) is int and value >= 1


def canonical(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"),
                      sort_keys=True, allow_nan=False).encode("ascii")


def sha(value):
    return hashlib.sha256(value).hexdigest()


def saved_goal():
    """Use exactly the existing Goal entry's validation and byte identity."""
    from ieh_goal_user_entry import desired_directory, read_desired_bytes

    with desired_directory(create=False) as directory:
        raw = read_desired_bytes(directory)
    return (sha(raw), raw.decode("utf-8")) if raw is not None else (None, None)


def bootstrap_saved_goal(state, *, parent_authority, expected_goal_id=None):
    """Record the desired Goal locally. This neither binds nor starts workers."""
    goal_id, goal_text = saved_goal()
    need(goal_id is not None, "no_saved_goal")
    need(expected_goal_id is None or expected_goal_id == goal_id, "saved_goal_mismatch")
    return state.initialize(goal_id, goal_text, parent_authority=parent_authority)


@dataclass(frozen=True)
class TerminalRef:
    goal_id: str
    seat: int
    binding_id: str
    goal_epoch: int
    operation_epoch: int
    round: int
    operation_id: str
    receipt_id: str
    evidence_sha256: str
    kind: str
    source: str


@dataclass(frozen=True)
class ParentDecision:
    """Supplied by the trusted current parent evaluator, not by the child."""
    terminal: TerminalRef
    verdict: str  # UNMET, MET, UNKNOWN


@dataclass(frozen=True)
class Handoff:
    schema: str
    goal_id: str
    seat: int
    binding_id: str
    goal_epoch: int
    round: int
    after_operation_id: str | None
    lane: str
    action: str

    @property
    def request_id(self):
        return "p6-" + self.lane + "-" + sha(canonical(asdict(self)))


@dataclass(frozen=True)
class Operation:
    goal_id: str
    seat: int
    binding_id: str
    goal_epoch: int
    round: int
    operation_id: str
    request_id: str
    handoff: Handoff | None = None

    @property
    def identity(self):
        return (self.goal_id, self.seat, self.binding_id, self.goal_epoch,
                self.round, self.operation_id, self.request_id)


@dataclass(frozen=True)
class Receipt:
    receipt_id: str
    sequence: int
    kind: str
    evidence_sha256: str
    observed_at_ms: int
    proof: object = None


@dataclass(frozen=True)
class FenceReceipt:
    receipt_id: str
    result: str
    evidence_sha256: str
    observed_at_ms: int
    proof: object = None


@dataclass(frozen=True)
class Observation:
    """A verifier's result, never a type accepted directly from external input."""
    operation_identity: tuple
    disposition: str  # NOT_FOUND, FOUND, UNKNOWN, THROTTLED, DENIED, FENCED
    receipts: tuple[Receipt, ...] = ()
    source: str = HOST
    fence: FenceReceipt | None = None


class HostPort(Protocol):
    """Trusted integration only: admission must check parent epoch and exact scope.

    lookup is a read-only, exact operation lookup. NOT_FOUND is authoritative for
    that operation, not a transport failure or a missing conversation. submit
    may only admit the operation under the existing host grant and policy.
    Returned data is untrusted until the verifier accepts it.
    """

    def lookup(self, operation: Operation) -> object: ...

    def submit(self, operation: Operation) -> object: ...


def default_plan(ref):
    return "continue_same_goal"


def select(snapshot, goal_id, seat):
    need(digest(goal_id) and type(seat) is int and seat in CHILDREN, "invalid_goal_or_seat")
    need(type(snapshot) is dict and snapshot.get("goal_id") == goal_id
         and snapshot.get("parent_seat") == 6
         and snapshot.get("child_seats") == list(CHILDREN)
         and positive(snapshot.get("goal_epoch"))
         and type(snapshot.get("workers")) is list, "state_scope_mismatch")
    matches = [x for x in snapshot["workers"] if type(x) is dict and x.get("seat") == seat]
    need(len(matches) <= 1, "duplicate_child_binding")
    if matches and matches[0].get("binding_id") is not None:
        worker = matches[0]
        need(worker.get("parent_seat") == 6 and ident(worker.get("binding_id"))
             and positive(worker.get("next_round")), "invalid_child_binding")
        return worker
    return None


def terminal_ref(snapshot, worker):
    """Only accepted start and terminal observations on the same current operation."""
    row = worker.get("operation")
    if (
        type(row) is not dict or row.get("status") not in TERMINAL
        or row.get("terminal_kind") != row.get("status")
        or not ident(row.get("operation_id")) or row.get("binding_id") != worker["binding_id"]
        or row.get("goal_id") != snapshot["goal_id"] or row.get("seat") != worker["seat"]
        or not positive(row.get("round")) or row["round"] + 1 != worker["next_round"]
        or not positive(row.get("goal_epoch")) or row["goal_epoch"] > snapshot["goal_epoch"]
        or not ident(row.get("started_receipt_id")) or row.get("started_sequence") != 1
        or not ident(row.get("terminal_receipt_id"))
        or row["started_receipt_id"] == row["terminal_receipt_id"]
        or not digest(row.get("terminal_evidence_sha256"))
        or row.get("started_source") not in LANES
        or row.get("started_source") != row.get("terminal_source")
        or not positive(row.get("started_at_ms")) or not positive(row.get("terminal_at_ms"))
        or row["started_at_ms"] > row["terminal_at_ms"]
    ):
        return None
    return TerminalRef(snapshot["goal_id"], worker["seat"], worker["binding_id"],
                       snapshot["goal_epoch"], row["goal_epoch"], row["round"],
                       row["operation_id"], row["terminal_receipt_id"],
                       row["terminal_evidence_sha256"], row["terminal_kind"],
                       row["terminal_source"])


def valid_handoff(h):
    need(h.schema == HANDOFF and digest(h.goal_id) and type(h.seat) is int and h.seat in CHILDREN
         and ident(h.binding_id) and positive(h.goal_epoch) and positive(h.round) and h.lane in LANES
         and ((h.round == 1 and h.after_operation_id is None and h.action == "start_same_goal")
              or (h.round > 1 and ident(h.after_operation_id) and h.action == "continue_same_goal")),
         "invalid_handoff")
    return h


def plan_next(ref, decision, plan=default_plan):
    """Pure proposal. No write, admission or transport capability is created here."""
    need(type(ref) is TerminalRef and type(decision) is ParentDecision
         and decision.terminal == ref and decision.verdict == "UNMET",
         "current_parent_unmet_confirmation_required")
    return valid_handoff(Handoff(HANDOFF, ref.goal_id, ref.seat, ref.binding_id,
                                 ref.goal_epoch, ref.round + 1, ref.operation_id, ref.source, plan(ref)))


def operation_for(snapshot, worker):
    row = worker["operation"]
    need(type(row) is dict and ident(row.get("operation_id")) and ident(row.get("request_id"))
         and positive(row.get("round")) and positive(row.get("goal_epoch")), "invalid_operation")
    base = (snapshot["goal_id"], worker["seat"], worker["binding_id"], row["goal_epoch"], row["round"])
    for key, expected in zip(("goal_id", "seat", "binding_id"), base):
        if key in row:
            need(row[key] == expected, "operation_scope_mismatch")
    prefix = next((lane for lane in LANES if row["request_id"].startswith("p6-" + lane + "-")), None)
    h = None
    if prefix is not None:
        verb = "start_same_goal" if row["round"] == 1 else "continue_same_goal"
        h = valid_handoff(Handoff(HANDOFF, *base, row.get("after_operation_id"), prefix, verb))
        need(row["request_id"] == h.request_id, "durable_handoff_mismatch")
    return Operation(*base, row["operation_id"], row["request_id"], h)


def _result(goal_id, seat, status, op=None, **details):
    value = {"schema": SCHEMA, "goal_id": goal_id, "seat": seat, "status": status,
             "parent_seat": 6, "active_now_confirmed": False, **details}
    if op is not None:
        value.update(operation_id=op.operation_id, request_id=op.request_id, round=op.round)
    return value


class ContinuationController:
    """One decision or exact-operation reconciliation per invocation, no goal caps.

    The injected assessor speaks for the current parent; the injected verifier
    validates exact external replies. The state store independently validates
    the proof of every lifecycle receipt. User input/CLI files do not supply
    these capabilities. A transport that cannot enforce the current admission
    fence must not be enrolled.
    """

    def __init__(self, state, *, parent_authority, assess, plan=default_plan,
                 host: HostPort | None = None, verify_observation=None, evidence_source=HOST):
        need(evidence_source in (HOST, FIXTURE), "invalid_automatic_evidence_lane")
        self.state, self.parent_authority = state, parent_authority
        self.assess, self.plan = assess, plan
        self.host, self.verify_observation = host, verify_observation
        self.evidence_source = evidence_source

    def reserve_initial(self, goal_id, *, seat, lane=HOST):
        """Explicit parent action to prepare the first operation; never sends it."""
        need(lane in (self.evidence_source, MANUAL), "initial_lane_not_enrolled")
        snap = self.state.snapshot(goal_id)
        worker = select(snap, goal_id, seat)
        need(snap.get("status") == "ACTIVE" and worker is not None, "active_child_binding_required")
        if worker.get("operation") is not None:
            op = operation_for(snap, worker)
            need(op.handoff is not None and op.handoff.lane == lane and op.round == 1
                 and op.goal_epoch == snap["goal_epoch"], "initial_operation_already_exists")
            return op
        need(worker["next_round"] == 1, "initial_round_already_used")
        handoff = valid_handoff(Handoff(HANDOFF, goal_id, seat, worker["binding_id"],
                                       snap["goal_epoch"], 1, None, lane, "start_same_goal"))
        return self._reserve(handoff)

    def _reserve(self, h):
        self.state.authorize_round(
            h.goal_id, seat=h.seat, binding_id=h.binding_id, expected_round=h.round,
            request_id=h.request_id, parent_authority=self.parent_authority,
            expected_epoch=h.goal_epoch, after_operation_id=h.after_operation_id,
        )
        fresh = self.state.snapshot(h.goal_id)
        current = select(fresh, h.goal_id, h.seat)
        need(fresh.get("status") == "ACTIVE" and fresh["goal_epoch"] == h.goal_epoch
             and current is not None and type(current.get("operation")) is dict
             and current["operation"].get("request_id") == h.request_id,
             "authorization_no_longer_current")
        return operation_for(fresh, current)

    def reserve_replacement(self, goal_id, *, seat, lane=HOST):
        """Explicit parent action after a safe interruption; never an automatic retry."""
        need(lane in (self.evidence_source, MANUAL), "replacement_lane_not_enrolled")
        snap = self.state.snapshot(goal_id)
        worker = select(snap, goal_id, seat)
        need(snap.get("status") == "ACTIVE" and worker is not None, "active_child_binding_required")
        old = worker.get("operation")
        need(type(old) is dict and old.get("status") == "INTERRUPTED"
             and old.get("needs_reconciliation") is False
             and (old.get("dispatch_state") == "UNCLAIMED"
                  or (ident(old.get("reconciliation_receipt_id"))
                      and old.get("reconciliation_source") == lane)),
             "replacement_requires_exact_closed_dispatch")
        h = valid_handoff(Handoff(HANDOFF, goal_id, seat, worker["binding_id"],
                                   snap["goal_epoch"], worker["next_round"],
                                   old["operation_id"], lane, "continue_same_goal"))
        return self._reserve(h)

    def reserve_manual_next(self, goal_id, *, seat):
        """Prepare the next handoff for a human/parent relay, never an automatic send."""
        snap = self.state.snapshot(goal_id)
        worker = select(snap, goal_id, seat)
        need(snap.get("status") == "ACTIVE" and worker is not None, "active_child_binding_required")
        row = worker.get("operation")
        if type(row) is dict and row.get("status") in ("AUTHORIZED", "STARTED"):
            op = operation_for(snap, worker)
            need(op.handoff is not None and op.handoff.lane == MANUAL
                 and op.goal_epoch == snap["goal_epoch"], "manual_handoff_not_enrolled")
            return op
        ref = terminal_ref(snap, worker)
        need(ref is not None and ref.source == MANUAL, "trusted_manual_terminal_required")
        decision = self.assess(ref)
        if type(decision) is ParentDecision and decision.terminal == ref and decision.verdict == "MET":
            self._accept(ref)
            return None
        return self._reserve(plan_next(ref, decision, self.plan))

    def claim_manual(self, op):
        """Only for the current parent before its explicitly authorized external relay."""
        need(type(op) is Operation and op.handoff is not None and op.handoff.lane == MANUAL,
             "manual_handoff_required")
        snap = self.state.snapshot(op.goal_id)
        worker = select(snap, op.goal_id, op.seat)
        need(snap.get("status") == "ACTIVE" and worker is not None
             and worker.get("operation") is not None and snap["goal_epoch"] == op.goal_epoch
             and operation_for(snap, worker) == op, "manual_operation_not_current")
        return self._claim(op)

    def record_manual_receipt(self, op, receipt):
        """Record actual external collaboration as manual provenance, with verifier proof."""
        need(type(op) is Operation and op.handoff is not None and op.handoff.lane == MANUAL
             and type(receipt) is Receipt, "verified_manual_receipt_required")
        snap = self.state.snapshot(op.goal_id)
        worker = select(snap, op.goal_id, op.seat)
        need(snap.get("status") == "ACTIVE" and worker is not None
             and type(worker.get("operation")) is dict and snap["goal_epoch"] == op.goal_epoch
             and operation_for(snap, worker) == op
             and worker["operation"].get("dispatch_state") == "ATTEMPTED",
             "manual_operation_not_current_or_unclaimed")
        return self._save_receipt(op, receipt, MANUAL)

    def _accept(self, ref):
        # Acceptance is global, and must be persisted before reporting success.
        self.state.accept(ref.goal_id, parent_authority=self.parent_authority,
                          expected_epoch=ref.goal_epoch, seat=ref.seat,
                          after_operation_id=ref.operation_id, terminal_receipt_id=ref.receipt_id)
        return self.state.snapshot(ref.goal_id).get("status") == "ACCEPTED"

    def step(self, goal_id, *, seat):
        snap = self.state.snapshot(goal_id)
        worker = select(snap, goal_id, seat)
        result = lambda status, **kw: _result(goal_id, seat, status, **kw)
        if snap.get("status") != "ACTIVE":
            return result("goal_not_active", goal_status=snap.get("status"))
        if worker is None:
            return result("child_not_bound")
        row = worker.get("operation")
        if row is None:
            return result("awaiting_initial_round")
        if row.get("status") == "INTERRUPTED" and row.get("needs_reconciliation") is True:
            return self._reconcile_fence(operation_for(snap, worker))
        if row.get("status") in ("AUTHORIZED", "STARTED"):
            op = operation_for(snap, worker)
            if op.goal_epoch != snap["goal_epoch"]:
                return result("stale_operation_fence", op=op)
            return self._drive(op, row)
        ref = terminal_ref(snap, worker)
        if ref is None:
            return result("awaiting_trusted_start_and_terminal")
        if ref.source != self.evidence_source:
            return result("manual_relay_only" if ref.source == MANUAL else "evidence_lane_mismatch",
                          evidence_source=ref.source)
        decision = self.assess(ref)
        if (type(decision) is not ParentDecision or decision.terminal != ref
                or decision.verdict not in ("UNMET", "MET")):
            return result("awaiting_current_parent_verdict")
        if decision.verdict == "MET":
            try:
                accepted = self._accept(ref)
            except (ContinueError, ValueError, RuntimeError):
                accepted = False
            return result("goal_accepted" if accepted else "acceptance_not_committed")
        try:
            op = self._reserve(plan_next(ref, decision, self.plan))
        except (ContinueError, ValueError, RuntimeError) as error:
            code = getattr(error, "code", str(error) if type(error) is ContinueError else "state_conflict")
            return result("authorization_not_committed", reason=code)
        # Reserving is one durable transition; a future driver can restart from
        # this exact operation without repeating planning or receiving old text.
        return result("handoff_reserved", op=op, durable_handoff=True, attempted=False)

    def reconcile_exact(self, goal_id, *, seat, operation_id, request_id):
        """Queue timeout/duplicate handler. Never drives a later operation or submits."""
        need(ident(operation_id) and ident(request_id), "exact_queue_operation_required")
        snap = self.state.snapshot(goal_id)
        worker = select(snap, goal_id, seat)
        result = lambda status: _result(goal_id, seat, status)
        if snap.get("status") != "ACTIVE":
            return result("goal_not_active")
        row = worker.get("operation") if worker is not None else None
        if (type(row) is not dict or row.get("operation_id") != operation_id
                or row.get("request_id") != request_id):
            return result("queue_operation_not_current")
        if row.get("status") in TERMINAL:
            return result("queue_operation_already_terminal")
        op = operation_for(snap, worker)
        if row.get("status") == "INTERRUPTED" and row.get("needs_reconciliation") is True:
            return self._reconcile_fence(op)
        if row.get("status") not in ("AUTHORIZED", "STARTED") or op.goal_epoch != snap["goal_epoch"]:
            return result("queue_operation_not_dispatchable")
        return self._drive(op, row, allow_submit=False)

    def _verified(self, op, raw):
        observed = self.verify_observation(op, raw)
        need(type(observed) is Observation and observed.operation_identity == op.identity
             and observed.source == self.evidence_source
             and observed.disposition in ("NOT_FOUND", "FOUND", "UNKNOWN", "THROTTLED", "DENIED", "FENCED")
             and type(observed.receipts) is tuple and len(observed.receipts) <= 128
             and (not observed.receipts or observed.disposition == "FOUND")
             and (observed.fence is None if observed.disposition != "FENCED"
                  else type(observed.fence) is FenceReceipt), "unverified_host_observation")
        if observed.fence is not None:
            f = observed.fence
            need(ident(f.receipt_id) and type(f.result) is str and f.result in FENCE_RESULTS
                 and digest(f.evidence_sha256) and positive(f.observed_at_ms),
                 "invalid_exact_fence_receipt")
        prev = 0
        seen = set()
        for r in observed.receipts:
            need(type(r) is Receipt and ident(r.receipt_id) and r.receipt_id not in seen
                 and positive(r.sequence) and r.sequence > prev
                 and type(r.kind) is str and r.kind in EVENTS
                 and digest(r.evidence_sha256) and positive(r.observed_at_ms),
                 "invalid_host_receipt_batch")
            prev = r.sequence
            seen.add(r.receipt_id)
        return observed

    def _claim(self, op):
        reply = self.state.claim_dispatch(
            op.goal_id, seat=op.seat, binding_id=op.binding_id, round=op.round,
            operation_id=op.operation_id, request_id=op.request_id,
            parent_authority=self.parent_authority, expected_epoch=op.goal_epoch,
        )
        need(type(reply) is dict and reply.get("disposition") in ("claimed", "already_attempted")
             and reply.get("goal_id") == op.goal_id and reply.get("seat") == op.seat
             and reply.get("binding_id") == op.binding_id and reply.get("round") == op.round
             and reply.get("operation_id") == op.operation_id
             and reply.get("request_id") == op.request_id and reply.get("goal_epoch") == op.goal_epoch,
             "claim_receipt_scope_mismatch")
        return reply["disposition"] == "claimed"

    def _save_receipt(self, op, r, source):
        return self.state.record_receipt(
            op.goal_id, seat=op.seat, binding_id=op.binding_id, round=op.round,
            operation_id=op.operation_id, receipt_id=r.receipt_id, sequence=r.sequence,
            kind=r.kind, evidence_sha256=r.evidence_sha256, observed_at_ms=r.observed_at_ms,
            proof=r.proof, source=source,
        )

    def _record(self, op, observed, *, dispatch_claimed):
        new = []
        try:
            for r in observed.receipts:
                v = self._save_receipt(op, r, self.evidence_source)
                need(type(v) is dict and v.get("disposition") in ("applied", "replayed"),
                     "unrecognized_receipt_result")
                if v["disposition"] == "applied":
                    new.append(r.kind)
        except (ValueError, RuntimeError) as err:
            return _result(op.goal_id, op.seat, "host_receipt_rejected", op,
                           attempted=dispatch_claimed, new_receipt_kinds=new,
                           reason=getattr(err, "code", "receipt_validation_failed"))
        status = "linked_host_receipts" if observed.receipts else "awaiting_started_receipt"
        return _result(op.goal_id, op.seat, status, op, attempted=dispatch_claimed,
                       new_receipt_kinds=new, evidence_source=self.evidence_source)

    def _record_fence(self, op, observed):
        result = lambda status, **kw: _result(op.goal_id, op.seat, status, op, **kw)
        f = observed.fence
        try:
            v = self.state.record_reconciliation(
                op.goal_id, seat=op.seat, binding_id=op.binding_id, round=op.round,
                operation_id=op.operation_id, receipt_id=f.receipt_id, result=f.result,
                evidence_sha256=f.evidence_sha256, observed_at_ms=f.observed_at_ms,
                proof=f.proof, source=self.evidence_source,
            )
            need(type(v) is dict and v.get("disposition") in ("applied", "replayed")
                 and v.get("needs_reconciliation") is False, "fence_not_committed")
        except (ValueError, RuntimeError) as err:
            return result("host_fence_rejected", attempted=True,
                          reason=getattr(err, "code", "fence_validation_failed"))
        return result("old_operation_fenced", attempted=True, evidence_source=self.evidence_source,
                      replacement_requires_parent=True)

    def _reconcile_fence(self, op):
        result = lambda status, **kw: _result(op.goal_id, op.seat, status, op, **kw)
        if op.handoff is not None and op.handoff.lane != self.evidence_source:
            return result("manual_relay_reconciliation_required" if op.handoff.lane == MANUAL
                          else "evidence_lane_mismatch", attempted=True)
        if self.host is None or not callable(self.verify_observation):
            return result("host_unavailable", attempted=True, exact_fence_required=True)
        try:
            observed = self._verified(op, self.host.lookup(op))
        except (HostUnavailable, OSError, ValueError):
            return result("reconcile_only", attempted=True, exact_fence_required=True)
        if observed.disposition == "FENCED":
            return self._record_fence(op, observed)
        return result("reconcile_only", attempted=True, exact_fence_required=True)

    def _drive(self, op, row, *, allow_submit=True):
        result = lambda status, **kw: _result(op.goal_id, op.seat, status, op, **kw)
        dispatch_state = row.get("dispatch_state")
        need(dispatch_state in ("UNCLAIMED", "ATTEMPTED"), "unknown_dispatch_state")
        attempted = dispatch_state == "ATTEMPTED"
        if op.handoff is not None and op.handoff.lane != self.evidence_source:
            return result("manual_relay_only" if op.handoff.lane == MANUAL else "evidence_lane_mismatch",
                          attempted=attempted, evidence_source=op.handoff.lane)
        if self.host is None or not callable(self.verify_observation):
            return result("host_unavailable", attempted=attempted,
                          durable_handoff=op.handoff is not None, evidence_source=None)
        try:
            looked_up = self._verified(op, self.host.lookup(op))
        except (HostUnavailable, OSError):
            return result("host_unavailable", attempted=attempted, evidence_source=None)
        except (ContinueError, ValueError):
            return result("host_evidence_unverified", attempted=attempted, evidence_source=None)

        if looked_up.disposition == "FENCED":
            if attempted:
                return self._record_fence(op, looked_up)
            return result("unexpected_fence_for_unattempted_operation", attempted=False)
        if looked_up.disposition == "FOUND":
            if not attempted and row.get("status") == "AUTHORIZED":
                try:
                    # A pre-existing operation may have no lifecycle event yet.
                    # Fence any future submit even if a later lookup is empty.
                    self._claim(op)
                    attempted = True
                except (ValueError, RuntimeError) as err:
                    return result("existing_operation_not_claimable",
                                  attempted=False, reason=getattr(err, "code", "claim_failed"))
            return self._record(op, looked_up, dispatch_claimed=attempted)
        if looked_up.disposition in ("THROTTLED", "DENIED"):
            return result("host_policy_blocked", attempted=attempted)
        if attempted or row.get("status") == "STARTED" or looked_up.disposition != "NOT_FOUND":
            return result("reconcile_only", attempted=attempted)
        if not allow_submit:
            return result("reconcile_only", attempted=False)
        if op.handoff is None:
            return result("dispatch_not_prepared_by_controller", attempted=False)
        try:
            if not self._claim(op):
                return result("reconcile_only", attempted=True)
        except (ValueError, RuntimeError) as err:
            return result("dispatch_not_claimable", attempted=False,
                          reason=getattr(err, "code", "claim_failed"))

        # Narrow the local race with pause/cancel/accept after claim. The host
        # itself is still required to check this fence at actual admission.
        try:
            current = self.state.snapshot(op.goal_id)
            worker = select(current, op.goal_id, op.seat)
            if (current.get("status") != "ACTIVE" or current["goal_epoch"] != op.goal_epoch
                    or worker is None or type(worker.get("operation")) is not dict
                    or operation_for(current, worker) != op
                    or worker["operation"].get("authorization") != "GRANTED"
                    or worker["operation"].get("status") != "AUTHORIZED"):
                return result("dispatch_fence_moved", attempted=True)
        except (ValueError, RuntimeError):
            return result("awaiting_reconciliation", attempted=True)
        # No fallback submit exists past this line. Timeout, rejection, empty
        # lookup or process death after the durable claim is reconcile-only.
        try:
            submitted = self._verified(op, self.host.submit(op))
        except (HostUnavailable, OSError, ValueError):
            return result("awaiting_reconciliation", attempted=True, evidence_source=None)
        if submitted.disposition == "FENCED":
            return self._record_fence(op, submitted)
        if submitted.disposition == "FOUND":
            return self._record(op, submitted, dispatch_claimed=True)
        if submitted.disposition in ("THROTTLED", "DENIED"):
            return result("host_policy_blocked", attempted=True)
        return result("awaiting_reconciliation", attempted=True)


def cli(argv=None):
    """Without an installed Host, this operator entry cannot dispatch or sign."""
    from ieh_goal_user_entry import GoalInputError

    parser = argparse.ArgumentParser(prog="ieh-parent6", allow_abbrev=False,
        description="Inspect Parent 6 continuation for the exact saved Goal. "
                    "This build does not connect an official host.")
    parser.add_argument("action", choices=("status", "step"))
    parser.add_argument("--state", type=Path, required=True, help="the exact Parent 6 state database")
    parser.add_argument("--goal-id", help="optional assertion of the saved Goal SHA-256")
    parser.add_argument("--seat", type=int, choices=CHILDREN)
    args = parser.parse_args(argv)
    if args.action == "step" and args.seat is None:
        parser.error("step requires --seat")
    goal_id = None
    try:
        goal_id, _ = saved_goal()
        need(goal_id is not None, "no_saved_goal")
        need(args.goal_id is None or args.goal_id == goal_id, "saved_goal_mismatch")
        need(args.state.is_absolute() and ".." not in args.state.parts,
             "exact_absolute_state_path_required")
        from ieh_parent6_state import Parent6State
        state = Parent6State(args.state, read_only=True)
        snap = state.snapshot(goal_id)
        workers = []
        for seat in CHILDREN if args.seat is None else (args.seat,):
            worker = select(snap, goal_id, seat)
            row = worker.get("operation") if worker else None
            workers.append({"seat": seat, "operation_id": row.get("operation_id") if row else None,
                            "round": row.get("round") if row else None,
                            "state": row.get("status") if row else "UNBOUND" if worker is None else "IDLE",
                            "dispatch_state": row.get("dispatch_state") if row else None,
                            "active_now_confirmed": False})
        value = _result(goal_id, args.seat,
                        "host_unavailable" if args.action == "step" else "read_only_status",
                        goal_status=snap.get("status"), workers=workers,
                        official_host_connected=False, runtime_authority=False)
        code = 3 if args.action == "step" else 0
    except (ContinueError, GoalInputError, OSError, ValueError, RuntimeError) as error:
        reason = getattr(error, "code", str(error) if type(error) in (ContinueError, GoalInputError)
                         else "state_unavailable")
        value = _result(goal_id, args.seat, "denied", reason=reason,
                        official_host_connected=False, runtime_authority=False)
        code = 2
    except ImportError:
        value = _result(goal_id, args.seat, "denied", reason="state_component_unavailable",
                        official_host_connected=False, runtime_authority=False)
        code = 2
    print(json.dumps(value, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    # The launcher uses Python isolated mode; trust only this packaged directory.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(cli())
