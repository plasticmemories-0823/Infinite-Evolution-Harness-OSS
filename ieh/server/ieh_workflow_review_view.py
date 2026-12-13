"""Single-scope, read-only review projection for the workbench and Chat 0.

A pin selects a scope; it does not authenticate an artifact or a decision. The
already-authorized local host must supply a code-level trusted evidence reader.
Neither the viewer URL, a user's text, a worker file nor CLI JSON can install one.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import hmac
import json
import re
from typing import Callable

from ieh_support import canonical

SCHEMA = "ieh.frontend.workflow-review/v1"
DECISION_SCHEMA = "ieh.workflow-review-decision/v1"
_SHA = re.compile(r"[0-9a-f]{64}")
_OP = re.compile(r"[0-9a-f]{32}")
_SCOPE_FIELDS = frozenset(("goal_id","project_id","goal_epoch","seat","operation_id","round",
                           "candidate_sha256","review_spec_sha256"))
_DECISION_FIELDS = frozenset(("schema","scope","decision","missing_checks","rework_units",
                              "preserve_existing","reconcile","review_set_sha256",
                              "parent_receipt_sha256","complete","reason","writes_performed",
                              "dispatch_performed","replay_authorized","native_host_connected"))
_LABELS = {
    "unconnected":"审片源未接，无法确认",
    "unverified":"审片回执待核验",
    "sample_more":"待补证",
    "rework_affected":"发现缺陷，局部返工",
    "parent_reconcile":"待对账（原操作）",
    "reconcile_submission":"待对账（提交）",
    "await_parent_acceptance":"待父6整体验收",
    "complete":"终验通过（父6有效回执）",
}


def _hex(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None


def _positive(value):
    return type(value) is int and 0 < value <= 9_999_999_999_999_999


def valid_pin(value):
    return _hex(_SHA,value)


def scope_sha256(scope):
    if (type(scope) is not dict or set(scope) != _SCOPE_FIELDS
            or any(not valid_pin(scope[name]) for name in ("goal_id","project_id","candidate_sha256","review_spec_sha256"))
            or not _hex(_OP,scope["operation_id"]) or type(scope["seat"]) is not int or not 1<=scope["seat"]<=5
            or not _positive(scope["goal_epoch"]) or not _positive(scope["round"])):
        raise ValueError("invalid_workflow_review_scope")
    return hashlib.sha256(canonical(scope)).hexdigest()


@dataclass(frozen=True)
class ReviewEvidenceSource:
    """Trusted code only. `read_current(pin)` never returns a historical revision.

    All three callers are read-only. The reader returns only the classifier's
    structured request for the authorized current pin, not the raw media, links,
    conversation or API credentials. It returns None for an absent, superseded,
    or revoked source. The independent/parent validators establish provenance;
    worker text or an unrecognized proof format is not a trusted receipt.
    """
    read_current: Callable
    verify_independent: Callable
    verify_parent: Callable


@dataclass(frozen=True)
class _ReviewReadout:
    state: str
    missing_count: int | None = None
    affected_count: int | None = None
    goal_id: str | None = None

    def wire(self):
        return {"schema":SCHEMA,"state":self.state,"missing_count":self.missing_count,
                "affected_count":self.affected_count,"terminal_receipt_observed":self.state=="complete"}


def _public(state, missing=None, affected=None):
    return _ReviewReadout(state,missing,affected)


def _valid_count(value):
    return type(value) is int and 1 <= value <= 64


def review_summary(readout, *, expected_goal_id=None):
    """Format the typed host view only; JSON packets cannot impersonate it."""
    if type(readout) is not _ReviewReadout or readout.state not in _LABELS:
        return _LABELS["unconnected"]+"。"
    state=readout.state
    if state not in ("unconnected","unverified") and (
            not valid_pin(expected_goal_id) or readout.goal_id!=expected_goal_id):
        return _LABELS["unconnected"]+"。"
    for count,needed in ((readout.missing_count,state=="sample_more"),(readout.affected_count,state=="rework_affected")):
        if not (_valid_count(count) if needed else count is None):
            return _LABELS["unconnected"]+"。"
    suffix = (f"（{readout.missing_count} 项）" if state=="sample_more" else
              f"（{readout.affected_count} 项）" if state=="rework_affected" else "")
    return _LABELS[state]+suffix+"。"


def _exact_live_scope(scope, view):
    if (type(view) is not dict or view.get("status") not in ("ACTIVE","ACCEPTED")
            or any(type(view.get(key)) is not type(scope[key]) or view[key]!=scope[key]
                   for key in ("goal_id","project_id"))
            or type(view.get("goal_epoch")) is not int or type(view.get("workers")) is not list):
        return False
    rows=[row for row in view["workers"] if type(row) is dict and row.get("seat")==scope["seat"]]
    if len(rows)!=1 or type(rows[0].get("seat")) is not int or rows[0].get("grant_status")!="ACTIVE":
        return False
    row=rows[0]
    op=row.get("operation")
    if (type(op) is not dict or type(op.get("goal_epoch")) is not int or type(op.get("round")) is not int
            or op["goal_epoch"]!=scope["goal_epoch"] or op["round"]!=scope["round"]
            or op.get("operation_id")!=scope["operation_id"] or op.get("origin")!="external_pull"
            or op.get("goal_id")!=scope["goal_id"] or op.get("project_id")!=scope["project_id"]
            or not _positive(op.get("worker_generation")) or type(row.get("worker_generation")) is not int
            or op["worker_generation"]!=row["worker_generation"]
            or type(row.get("binding_id")) is not str or op.get("binding_id")!=row["binding_id"]
            or op.get("status") not in ("AUTHORIZED","STARTED","SUCCEEDED","RETRYABLE_FAILED","FAILED")):
        return False
    if view["status"]=="ACTIVE":
        return view["goal_epoch"]==scope["goal_epoch"]
    # A scoped genuine Parent6 accept advances the Goal epoch once. This is
    # not a license to reuse earlier revisions: the accepted operation and its
    # authenticated external terminal receipt must still be exact. The review
    # classifier must also verify a separate, same-candidate review-set proof.
    terminal=op.get("terminal_receipt_id")
    return (view["goal_epoch"]==scope["goal_epoch"]+1 and type(view.get("acceptance_seat")) is int
            and view["acceptance_seat"]==scope["seat"] and view.get("acceptance_operation_id")==scope["operation_id"]
            and op.get("status")=="SUCCEEDED" and op.get("verdict")=="MET"
            and op.get("terminal_kind")=="SUCCEEDED" and op.get("terminal_source")=="external_pull"
            and type(terminal) is str and bool(terminal) and view.get("acceptance_receipt_id")==terminal)


def _project_decision(decision, scope):
    if (type(decision) is not dict or set(decision)!=_DECISION_FIELDS
            or decision.get("schema")!=DECISION_SCHEMA or decision.get("scope")!=scope
            or decision.get("preserve_existing") is not True or type(decision.get("decision")) is not str
            or any(decision.get(k) is not False for k in ("writes_performed","dispatch_performed",
                                                         "replay_authorized","native_host_connected"))):
        return _public("unverified")
    state=decision["decision"]
    missing,affected=decision["missing_checks"],decision["rework_units"]
    review,parent=decision["review_set_sha256"],decision["parent_receipt_sha256"]
    if (state not in _LABELS or state in ("unconnected","unverified")
            or decision["complete"] is not (state=="complete")
            or any(type(xs) is not list or len(xs)>64 or any(type(x) is not str for x in xs)
                   or len(xs)!=len(set(xs)) for xs in (missing,affected))):
        return _public("unverified")
    if state in ("await_parent_acceptance","complete"):
        if (missing or affected or decision["reconcile"] is not None or not valid_pin(review)
                or (not valid_pin(parent) if state=="complete" else parent is not None)):
            return _public("unverified")
    elif parent is not None:
        return _public("unverified")
    expected_reconcile={"operation_id":scope["operation_id"],"round":scope["round"]}
    if decision["reconcile"]!=(expected_reconcile if state in ("parent_reconcile","reconcile_submission") else None):
        return _public("unverified")
    if state=="sample_more":
        return _public(state,missing=len(missing)) if missing and not affected else _public("unverified")
    if state=="rework_affected":
        return _public(state,affected=len(affected)) if affected else _public("unverified")
    return _public(state)


def read_review_view(pin, source, view, *, refresh_view=None):
    """Return only a current-stage display; all malformed/raced evidence fails closed."""
    if not valid_pin(pin) or type(source) is not ReviewEvidenceSource:
        return _public("unconnected")
    if type(view) is not dict or view.get("status") not in ("ACTIVE","ACCEPTED"):
        return _public("unverified")
    if not all(callable(x) for x in (source.read_current,source.verify_independent,source.verify_parent,refresh_view)):
        return _public("unconnected")
    try:
        from ieh_workflow_review import MAX_INPUT, classify
    except ImportError:
        return _public("unconnected")
    try:
        request=source.read_current(pin)
        if type(request) is not dict:
            return _public("unverified")
        scope=request.get("scope")
        if not hmac.compare_digest(scope_sha256(scope),pin) or not _exact_live_scope(scope,view):
            return _public("unverified")
        before=canonical(request)
        if len(before)>MAX_INPUT:
            return _public("unverified")
        scope=dict(scope)
        # Work on our own copy. Neither a validator mutating its argument nor
        # a source mutating its buffer can change the pinned expected scope.
        decided=classify(json.loads(before),verify_independent=source.verify_independent,
                         verify_parent=source.verify_parent)
        projected=_project_decision(decided,scope)
        # Don't reuse a historical successful frame if the source changed or
        # the operation / saved Goal was withdrawn while reading it.
        repeated=source.read_current(pin)
        if type(repeated) is not dict or not hmac.compare_digest(canonical(repeated),before):
            return _public("unverified")
        newest=refresh_view()
        if not _exact_live_scope(scope,newest) or newest["status"]!=view["status"]:
            return _public("unverified")
        if (projected.state=="complete") is not (newest["status"]=="ACCEPTED"):
            return _public("unverified")
        return replace(projected,goal_id=scope['goal_id'])
    except Exception:
        # A reader or a verifier can disconnect. Do not echo private diagnostics,
        # reuse a cached answer, query another project or wake a workstation.
        return _public("unverified")
