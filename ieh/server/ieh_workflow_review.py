"""Pure evidence routing. The caller, not this module, authenticates receipts.

The command line is for structural/advisory checks only. It has no trusted
verifier, no private capabilities, no files to write, and no host connection.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import re
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from ieh_support import IEHError, canonical, exact, issha, loads, sha, small


REQUEST_SCHEMA = "ieh.workflow-review-request/v1"
DECISION_SCHEMA = "ieh.workflow-review-decision/v1"
SPEC_SCHEMA = "ieh.workflow-review-spec/v1"
SET_SCHEMA = "ieh.workflow-review-set/v1"
MAX_INPUT = 96 * 1024
MAX_CHECKS = 64
MAX_UNITS = 64
MAX_PRIOR = 96
# The wire loader also enforces this integer width.
MAX_COUNTER = 9_999_999_999_999_999
_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}\Z", re.ASCII)
_UNIT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z", re.ASCII)
_OP = re.compile(r"[a-f0-9]{32}\Z", re.ASCII)
_SCOPE = ("goal_id", "project_id", "goal_epoch", "seat", "operation_id", "round",
          "candidate_sha256", "review_spec_sha256")
_SUBMISSIONS = ("unsubmitted", "recorded", "unknown")


class ReviewError(ValueError):
    """One stable no-action failure; never carries caller data."""


def _need(condition):
    if not condition:
        raise ReviewError("review_input_or_receipt_unverified")


def _identifier(value):
    return type(value) is str and _ID.fullmatch(value) is not None


def _scope(value):
    _need(exact(value, *_SCOPE))
    _need(all(issha(value[k]) for k in ("goal_id", "project_id", "candidate_sha256", "review_spec_sha256"))
          and small(value["goal_epoch"], 1, MAX_COUNTER) and small(value["round"], 1, MAX_COUNTER)
          and small(value["seat"], 1, 5) and type(value["operation_id"]) is str
          and _OP.fullmatch(value["operation_id"]) is not None)
    return dict(value)


def _units(values):
    # Preserve producer identifiers byte for byte; A and a are different units.
    _need(type(values) is list and len(values) <= MAX_UNITS
          and all(type(v) is str and _UNIT_ID.fullmatch(v) is not None for v in values))
    _need(len(values) == len(set(values)))
    return sorted(values)


def _checks(required):
    _need(type(required) is list and 1 <= len(required) <= MAX_CHECKS)
    out = {}
    for row in required:
        _need(exact(row, "check_id", "criterion_sha256", "units") and _identifier(row["check_id"])
              and issha(row["criterion_sha256"]) and row["check_id"] not in out)
        name = row["check_id"]
        out[name] = {"check_id": name, "criterion_sha256": row["criterion_sha256"], "units": _units(row["units"])}
    return out


def _spec_hash(checks):
    return sha(canonical({"schema": SPEC_SCHEMA, "checks": [checks[k] for k in sorted(checks)]}))


def review_spec_sha256(required_checks):
    """Freeze named criteria and their exact bounded units, independent of list order."""
    return _spec_hash(_checks(required_checks))


def _prior_scope(previous, current):
    # An independently recorded equivalent failure in this exact current
    # attempt also counts. A distinct operation must be strictly earlier.
    stable = ("goal_id", "project_id", "goal_epoch", "seat", "candidate_sha256", "review_spec_sha256")
    return (all(previous[k] == current[k] for k in stable) and
            ((previous["operation_id"] == current["operation_id"] and previous["round"] == current["round"])
             or (previous["operation_id"] != current["operation_id"] and previous["round"] < current["round"])))


def _finding(raw, scope, checks, *, prior=False):
    _need(exact(raw, "scope", "check_id", "outcome", "evidence_sha256", "failure_code", "affected_units"))
    found_scope = _scope(raw["scope"])
    _need(_prior_scope(found_scope, scope) if prior else found_scope == scope)
    check = raw["check_id"]
    outcome = raw["outcome"]
    _need(_identifier(check) and check in checks and type(outcome) is str
          and outcome in ("pass", "defect") and issha(raw["evidence_sha256"]))
    units = _units(raw["affected_units"])
    code = raw["failure_code"]
    if outcome == "pass":
        _need(not prior and code is None and not units)
    else:
        _need(_identifier(code) and set(units) <= set(checks[check]["units"]))
    return {"scope": found_scope, "check_id": check, "outcome": outcome,
            "evidence_sha256": raw["evidence_sha256"], "failure_code": code, "affected_units": units}


def _parent(raw, scope):
    if raw is None:
        return None
    _need(exact(raw, "scope", "kind", "parent_seat", "receipt_sha256", "review_set_sha256"))
    found_scope = _scope(raw["scope"])
    _need(found_scope == scope and type(raw["kind"]) is str and raw["kind"] == "ACCEPTED"
          and type(raw["parent_seat"]) is int and raw["parent_seat"] == 6
          and issha(raw["receipt_sha256"]) and issha(raw["review_set_sha256"]))
    return {**raw, "scope": found_scope}


def _parse(request):
    _need(exact(request, "schema", "scope", "required_checks", "evidence",
                "prior_failures", "submission_state", "parent_acceptance"))
    _need(type(request["schema"]) is str and request["schema"] == REQUEST_SCHEMA
          and type(request["submission_state"]) is str and request["submission_state"] in _SUBMISSIONS)
    scope = _scope(request["scope"])
    checks = _checks(request["required_checks"])
    _need(scope["review_spec_sha256"] == _spec_hash(checks))
    evidence, past = request["evidence"], request["prior_failures"]
    _need(type(evidence) is list and len(evidence) <= MAX_CHECKS and type(past) is list and len(past) <= MAX_PRIOR)
    current = {}
    for row in evidence:
        finding = _finding(row, scope, checks)
        name = finding["check_id"]
        # Do not use timestamp or packet order to break contradictory evidence.
        _need(name not in current)
        current[name] = finding
    prior = [_finding(row, scope, checks, prior=True) for row in past]
    parent = _parent(request["parent_acceptance"], scope)
    return scope, checks, current, prior, request["submission_state"], parent


def _verified(verifier, data, **context):
    if verifier is None:
        return False
    _need(callable(verifier))
    try:
        return verifier(deepcopy(data), **context) is True
    except Exception:
        # Do not expose an identity, a path, or an upstream exception string.
        raise ReviewError("review_input_or_receipt_unverified") from None


def _failure_key(row):
    # Re-sampling a known defect may produce a different evidence digest.
    # On the same candidate, this does not allow another automatic rework.
    return row["check_id"], row["failure_code"], tuple(row["affected_units"])


def _report(decision, *, reason, scope=None, missing=(), units=(), reconcile=False, review_set=None, parent=None):
    return {"schema": DECISION_SCHEMA, "decision": decision, "reason": reason, "scope": scope,
            "missing_checks": list(missing), "rework_units": list(units), "preserve_existing": True,
            "reconcile": ({"operation_id": scope["operation_id"], "round": scope["round"]} if reconcile else None),
            "review_set_sha256": review_set, "parent_receipt_sha256": parent,
            "complete": decision == "complete", "writes_performed": False, "dispatch_performed": False,
            "replay_authorized": False, "native_host_connected": False}


def _unverified():
    return _report("unverified", reason="review_input_or_receipt_unverified")


def classify(request, *, verify_independent=None, verify_parent=None):
    """Route exact-scope data, never execute.

    `verify_independent(normalized_finding, *, purpose)` is a trusted host
    verification/read port. For 'current' it must authenticate the independent
    source and exact candidate/scope/criterion/outcome and evidence bytes. For
    'prior' it must additionally attest that this failure was already recorded
    in the permitted scope. `verify_parent(normalized_receipt)` must authenticate
    the existing authorized parent 6 acceptance of the exact completed review
    set, not a draft, acknowledgement, numeric role label, or caller assertion.
    With either port missing its evidence is not confirmed. No port is exposed
    through CLI arguments or input. The ports are not given work capabilities.
    """
    try:
        scope, checks, current, prior, submission, parent = _parse(request)
        if submission == "unknown":
            return _report("reconcile_submission", reason="same_operation_and_round_lookup_only",
                           scope=scope, reconcile=True)

        verified = {name: row for name, row in current.items()
                    if _verified(verify_independent, row, purpose="current")}
        missing = sorted(set(checks) - set(verified))
        defects = [row for row in verified.values() if row["outcome"] == "defect"]
        keys = {_failure_key(row) for row in defects}
        if keys and any(_failure_key(row) in keys and _verified(verify_independent, row, purpose="prior")
                        for row in prior):
            return _report("parent_reconcile", reason="same_candidate_and_failure_already_observed",
                           scope=scope, missing=missing, reconcile=True)
        if missing:
            return _report("sample_more", reason="independent_evidence_missing_or_unverified",
                           scope=scope, missing=missing)
        if defects:
            if any(not row["affected_units"] for row in defects):
                return _report("parent_reconcile", reason="confirmed_defect_needs_bounded_impact",
                               scope=scope, reconcile=True)
            units = sorted({unit for row in defects for unit in row["affected_units"]})
            return _report("rework_affected", reason="independently_confirmed_bounded_defect",
                           scope=scope, units=units)

        review_set = sha(canonical({"schema": SET_SCHEMA, "scope": scope,
                                   "independent_passes": [verified[k] for k in sorted(verified)]}))
        if parent is not None:
            _need(parent["review_set_sha256"] == review_set and submission == "recorded")
            if _verified(verify_parent, parent):
                return _report("complete", reason="exact_verified_parent_acceptance",
                               scope=scope, review_set=review_set, parent=parent["receipt_sha256"])
        return _report("await_parent_acceptance", reason="independent_checks_passed_parent_not_verified",
                       scope=scope, review_set=review_set)
    except ReviewError:
        return _unverified()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="ieh-workflow-review", allow_abbrev=False, description=__doc__)
    parser.parse_args(argv)
    try:
        request = loads(sys.stdin.buffer.read(MAX_INPUT + 1), MAX_INPUT, "invalid_workflow_review_input")
        result = classify(request)
    except (IEHError, OSError, ValueError):
        result = _unverified()
    sys.stdout.buffer.write(canonical(result) + b"\n")
    return 4 if result["decision"] == "unverified" else 0


if __name__ == "__main__":
    raise SystemExit(main())
