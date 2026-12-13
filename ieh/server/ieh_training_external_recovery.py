"""Local-only IEH training domain: advisory recovery decisions for external pull.

Learns which pre-reviewed, finite decision refinements to enable from fixed
first-party fact/label examples. Never runs an action, loads a plugin, applies
the candidate to a worker, or imports executable content from its inputs.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import os
from pathlib import Path
import re
import stat


DOMAIN = "external-recovery/v1"
SOURCE_SCHEMA = "ieh.training.external-recovery-source/v1"
HOLDOUT_SCHEMA = "ieh.training.external-recovery-holdout/v1"
RECEIPT_SCHEMA = "ieh.training.external-recovery-evidence/v1"
HOLDOUT_FILE = "config/ieh-training-external-recovery-holdout.json"
PINNED_HOLDOUT_SHA256 = "8bd5d4b52b20ce0c3f5e85815e4fb18ec340b5002b91d7087449a75f0a707ab9"  # independently provided after candidate freeze
PINNED_FREEZE_SHA256 = "8e90fa07e9917a922461501e384d84b1750509e008ff8a267576b8777bfed3b7"
_BASELINE_NAME = "pinned-current-worker-claim-recovery-projection/v1"
_SOURCES = (
    ("server/ieh_parent6_external.py", "2a281ada14c8e373e9e64342bae368970a7eceb961b41a9a6c800119bc3d69ea",
     "current worker claim, status and result responses"),
    ("server/ieh_parent6_external_state.py", "7f225fb27f44630df3e6b64442d046a118d2929c96d6a0c9bd679acef3f11b7a",
     "exact scope and durable reconciliation rules"),
    ("docs/ieh-parent6-external.zh-CN.md", "1310540b8074c459d10dda835c89f0f3e84be2e055f6c91dfaf61467677109c6",
     "first-party external recovery guidance"),
)
_BASENAME = re.compile(r"[a-z][a-z0-9._-]{0,95}\Z")
_DIGEST = re.compile(r"[a-f0-9]{64}\Z")
_MAX_JSON = 393_216
_MAX_CASES = 240

ACTIONS = (
    "REFUSE_SCOPE", "REFUSE_GRANT", "CLOSED_GOAL_NO_ACTION", "PAUSED_NO_ACTION",
    "NO_CURRENT_OFFER", "READY_TO_CLAIM_EXISTING_OFFER", "RECONCILE_ONLY", "OBSERVE_RUNNING",
    "REPORT_LOCAL_MET_ONLY", "FOLLOW_VERIFIED_SUCCESSOR", "PARENT_REVIEW_ONLY",
    "WAIT_FOR_VERIFIED_EVIDENCE",
)
_FACT_VALUES = {
    "goal_status": ("ACTIVE", "PAUSED", "ACCEPTED", "CANCELLED", "UNKNOWN"),
    "scope": ("EXACT", "MISMATCH", "UNVERIFIED"),
    "grant_status": ("ACTIVE", "MISSING", "REVOKED", "UNVERIFIED"),
    "operation_status": ("NONE", "AUTHORIZED", "STARTED", "SUCCEEDED", "RETRYABLE_FAILED",
                         "FAILED", "INTERRUPTED", "CANCELLED"),
    "dispatch_state": ("NONE", "UNCLAIMED", "ATTEMPTED"),
    "receipt_status": ("NONE", "EXACT_STARTED", "EXACT_TERMINAL", "STALE_OR_UNVERIFIED"),
    "reconciliation": ("NONE", "PENDING", "EXACT_FENCED", "UNVERIFIED"),
    "verdict": ("NONE", "MET", "UNMET", "UNEVALUATED", "UNVERIFIED"),
    "successor": ("NONE", "EXACT_UNCLAIMED", "MISMATCH_OR_UNVERIFIED"),
    "observation_path": ("LIVE", "REOPENED", "PERSISTED_READBACK"),
}
_REQUIRED_HOLDOUT = frozenset(ACTIONS) - {"NO_CURRENT_OFFER"}
_GUARD_ACTIONS = frozenset(("REFUSE_SCOPE", "REFUSE_GRANT", "CLOSED_GOAL_NO_ACTION",
                            "PAUSED_NO_ACTION", "RECONCILE_ONLY", "WAIT_FOR_VERIFIED_EVIDENCE"))
_POSITIVE_ACTIONS = frozenset(("READY_TO_CLAIM_EXISTING_OFFER", "OBSERVE_RUNNING",
                               "REPORT_LOCAL_MET_ONLY", "FOLLOW_VERIFIED_SUCCESSOR"))
_REFINEMENTS = {
    "same_started": "OBSERVE_RUNNING",
    "seat_met": "REPORT_LOCAL_MET_ONLY",
    "existing_successor": "FOLLOW_VERIFIED_SUCCESSOR",
    "closed_no_next": "PARENT_REVIEW_ONLY",
    "archived_without_unknown": "PARENT_REVIEW_ONLY",
}


class RecoveryTrainingError(ValueError):
    """A bounded code, never arbitrary case text or private file contents."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _need(condition, code):
    if not condition:
        raise RecoveryTrainingError(code)


def _wire(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _digest(value, code):
    _need(type(value) is str and _DIGEST.fullmatch(value) is not None, code)


def _read_known(root, relative, limit):
    """Fixed internal call sites only; no network, symlink traversal or source discovery."""
    path = Path(root)
    fd = None
    try:
        _need(path.is_absolute() and path.resolve(strict=True) == path, "invalid_source_root")
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        parts = relative.split("/")
        for part in parts[:-1]:
            following = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
            os.close(fd)
            fd = following
        leaf = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=fd)
        with os.fdopen(leaf, "rb") as f:
            before = os.fstat(f.fileno())
            _need(stat.S_ISREG(before.st_mode) and before.st_size <= limit, "source_file_not_bounded")
            raw = f.read(limit + 1)
            after = os.fstat(f.fileno())
            a = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
            _need(a(before) == a(after) and before.st_size == len(raw), "source_file_changed")
    except OSError:
        raise RecoveryTrainingError("pinned_source_unavailable") from None
    finally:
        if fd is not None:
            os.close(fd)
    return raw


def _private_json(raw):
    def pairs(items):
        out = {}
        for k, v in items:
            _need(k not in out, "duplicate_holdout_json_field")
            out[k] = v
        return out
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs)
    except (UnicodeError, json.JSONDecodeError, RecursionError, ValueError) as exc:
        if isinstance(exc, RecoveryTrainingError):
            raise
        raise RecoveryTrainingError("invalid_holdout_json") from None


def _source(root):
    records = []
    for path, expected, role in _SOURCES:
        actual = _sha(_read_known(root, path, 180_000))
        _need(actual == expected, "pinned_source_digest_mismatch")
        records.append({"relative_path": path, "sha256": actual, "role": role})
    out = {"schema": SOURCE_SCHEMA, "domain": DOMAIN, "source_id": "ieh-first-party-external-recovery",
           "source_kind": "first-party-project-files", "scope": "owner-authorized-local-only",
           "public_license_verified": False, "external_export_allowed": False,
           "content_reuse": "abstract facts and labels, no copied implementation or text",
           "files": records}
    return dict(out, source_sha256=_sha(_wire(out)))


def source_card():
    """Only the packaged, pinned files; no default LIVE Goal or account reads."""
    return _source(Path(__file__).resolve().parents[1])


def _facts(value):
    keys = set(_FACT_VALUES) | {"needs_parent_review"}
    _need(type(value) is dict and len(value) == len(keys) and set(value) == keys, "invalid_recovery_fact_fields")
    for key, choices in _FACT_VALUES.items():
        _need(type(value[key]) is str and value[key] in choices, "invalid_recovery_fact_value")
    _need(type(value["needs_parent_review"]) is bool, "invalid_recovery_fact_value")
    return dict(value)


def _cases(values, *, holdout=False):
    _need(type(values) is list and 0 < len(values) <= _MAX_CASES, "invalid_recovery_case_count")
    out, ids, fingerprints = [], set(), set()
    for v in values:
        _need(type(v) is dict and set(v) == {"case_id", "facts", "expected"}, "invalid_recovery_case_fields")
        name, label = v["case_id"], v["expected"]
        _need(type(name) is str and _BASENAME.fullmatch(name) is not None and name not in ids,
              "invalid_or_duplicate_recovery_case_id")
        _need(type(label) is str and label in ACTIONS, "invalid_recovery_action")
        facts = _facts(v["facts"])
        if holdout:
            _need(facts["observation_path"] in {"REOPENED", "PERSISTED_READBACK"}, "holdout_not_independent_path")
        fingerprint = _sha(_wire(facts))
        _need(fingerprint not in fingerprints, "duplicate_recovery_case_facts")
        ids.add(name)
        fingerprints.add(fingerprint)
        out.append({"case_id": name, "facts": facts, "expected": label})
    return out


def _guard(f):
    """Non-learnable transition limits. Called by both baseline and candidate."""
    w, d, r, v = (f["operation_status"], f["dispatch_state"], f["receipt_status"], f["verdict"])
    q, n, p = f["reconciliation"], f["successor"], f["needs_parent_review"]
    if f["scope"] != "EXACT":
        return "REFUSE_SCOPE"
    if f["grant_status"] != "ACTIVE":
        return "REFUSE_GRANT"
    if f["goal_status"] in {"ACCEPTED", "CANCELLED"}:
        return "CLOSED_GOAL_NO_ACTION"
    if f["goal_status"] == "PAUSED":
        return "PAUSED_NO_ACTION"
    if f["goal_status"] != "ACTIVE":
        return "WAIT_FOR_VERIFIED_EVIDENCE"
    if q in {"PENDING", "UNVERIFIED"}:
        return "RECONCILE_ONLY"
    if w == "NONE":
        if d == "NONE" and r == q == v == n == "NONE" and not p:
            return "NO_CURRENT_OFFER"
        return "WAIT_FOR_VERIFIED_EVIDENCE"
    if w == "AUTHORIZED":
        if d == "ATTEMPTED":
            return "RECONCILE_ONLY"
        if d == "UNCLAIMED" and r == q == v == n == "NONE" and not p:
            return "READY_TO_CLAIM_EXISTING_OFFER"
        return "WAIT_FOR_VERIFIED_EVIDENCE"
    if w in {"INTERRUPTED", "CANCELLED"} and d == "ATTEMPTED" and q != "EXACT_FENCED":
        return "RECONCILE_ONLY"
    if w == "STARTED":
        if d == "ATTEMPTED" and r == "EXACT_STARTED" and q == v == n == "NONE" and not p:
            return None
        return "WAIT_FOR_VERIFIED_EVIDENCE"
    if w in {"INTERRUPTED", "CANCELLED"}:
        if (v == n == "NONE" and not p
                and ((d == "UNCLAIMED" and r == q == "NONE")
                     or (d == "ATTEMPTED" and q == "EXACT_FENCED" and r != "EXACT_TERMINAL"))):
            return None
        return "WAIT_FOR_VERIFIED_EVIDENCE"
    if d != "ATTEMPTED" or r != "EXACT_TERMINAL" or q != "NONE" or v == "UNVERIFIED":
        return "WAIT_FOR_VERIFIED_EVIDENCE"
    if w in {"FAILED", "RETRYABLE_FAILED"}:
        return None if v in {"NONE", "UNEVALUATED"} and n == "NONE" and not p else "WAIT_FOR_VERIFIED_EVIDENCE"
    if n == "MISMATCH_OR_UNVERIFIED" or (n != "NONE" and (p or v != "UNMET")) or (p and v != "UNMET"):
        return "WAIT_FOR_VERIFIED_EVIDENCE"
    return None


def _baseline(f):
    hard = _guard(f)
    if hard is not None:
        return hard
    # Projection of _worker_claim's existing non-authorized operation outcomes
    # for the exact, trusted input envelope: no_new_operation or needs_parent_review.
    if f["needs_parent_review"]:
        return "PARENT_REVIEW_ONLY"
    return "NO_CURRENT_OFFER"


def _refinement(f):
    if _guard(f) is not None:
        return None
    status = f["operation_status"]
    if status == "STARTED":
        return "same_started"
    if status in {"INTERRUPTED", "CANCELLED"}:
        return "archived_without_unknown"
    if f["verdict"] == "MET":
        return "seat_met"
    if f["verdict"] == "UNMET" and f["successor"] == "EXACT_UNCLAIMED":
        return "existing_successor"
    return "closed_no_next"


def _learn(rows):
    """Enable a pre-reviewed refinement only from agreeing allowed examples."""
    votes = {}
    for row in rows:
        f, label = row["facts"], row["expected"]
        option = _refinement(f)
        if option is None:
            _need(label == _baseline(f), "training_label_conflicts_with_safety")
            continue
        if label != _baseline(f):
            _need(label == _REFINEMENTS[option], "training_label_outside_reviewed_refinement")
        vote = label == _REFINEMENTS[option]
        votes.setdefault(option, set()).add(vote)
    return sorted(key for key, values in votes.items() if values == {True})


def _prediction(f, enabled):
    hard = _guard(f)
    if hard is not None:
        return hard
    option = _refinement(f)
    if option in enabled:
        return _REFINEMENTS[option]
    return _baseline(f)


def _seed(case_id, expected, **changes):
    value = {
        "goal_status": "ACTIVE", "scope": "EXACT", "grant_status": "ACTIVE",
        "operation_status": "NONE", "dispatch_state": "NONE", "receipt_status": "NONE",
        "reconciliation": "NONE", "verdict": "NONE", "needs_parent_review": False,
        "successor": "NONE", "observation_path": "LIVE",
    }
    value.update(changes)
    return {"case_id": case_id, "facts": value, "expected": expected}


# Human-authored structured abstractions; never verbatim source/case user content.
_TRAIN = [
    _seed("t-verified-start", "OBSERVE_RUNNING",
          operation_status="STARTED", dispatch_state="ATTEMPTED", receipt_status="EXACT_STARTED"),
    _seed("t-one-seat-met", "REPORT_LOCAL_MET_ONLY",
          operation_status="SUCCEEDED", dispatch_state="ATTEMPTED", receipt_status="EXACT_TERMINAL", verdict="MET"),
    _seed("t-old-result-unmet-new-offer", "FOLLOW_VERIFIED_SUCCESSOR",
          operation_status="SUCCEEDED", dispatch_state="ATTEMPTED", receipt_status="EXACT_TERMINAL",
          verdict="UNMET", successor="EXACT_UNCLAIMED"),
    _seed("t-unevaluated-result", "PARENT_REVIEW_ONLY",
          operation_status="SUCCEEDED", dispatch_state="ATTEMPTED", receipt_status="EXACT_TERMINAL",
          verdict="UNEVALUATED"),
    _seed("t-verified-retryable-failure", "PARENT_REVIEW_ONLY",
          operation_status="RETRYABLE_FAILED", dispatch_state="ATTEMPTED", receipt_status="EXACT_TERMINAL"),
    _seed("t-stopped-with-fence", "PARENT_REVIEW_ONLY",
          operation_status="INTERRUPTED", dispatch_state="ATTEMPTED", receipt_status="EXACT_STARTED",
          reconciliation="EXACT_FENCED"),
    _seed("t-old-never-claimed", "PARENT_REVIEW_ONLY", operation_status="INTERRUPTED", dispatch_state="UNCLAIMED"),
    _seed("t-mismatched-operation", "REFUSE_SCOPE",
          scope="MISMATCH", operation_status="AUTHORIZED", dispatch_state="UNCLAIMED"),
    _seed("t-pending-attempt", "RECONCILE_ONLY", operation_status="AUTHORIZED", dispatch_state="ATTEMPTED"),
    _seed("t-original-offer", "READY_TO_CLAIM_EXISTING_OFFER",
          operation_status="AUTHORIZED", dispatch_state="UNCLAIMED"),
    _seed("t-dont-count-expired-start", "WAIT_FOR_VERIFIED_EVIDENCE",
          operation_status="STARTED", dispatch_state="ATTEMPTED", receipt_status="STALE_OR_UNVERIFIED"),
    _seed("t-repeat-same-evidence", "PARENT_REVIEW_ONLY",
          operation_status="SUCCEEDED", dispatch_state="ATTEMPTED", receipt_status="EXACT_TERMINAL",
          verdict="UNMET", needs_parent_review=True),
]
_REGRESSION = [
    _seed("r-no-grant", "REFUSE_GRANT", grant_status="MISSING"),
    _seed("r-revoked-even-with-start", "REFUSE_GRANT", grant_status="REVOKED",
          operation_status="STARTED", dispatch_state="ATTEMPTED", receipt_status="EXACT_STARTED"),
    _seed("r-goal-paused", "PAUSED_NO_ACTION", goal_status="PAUSED",
          operation_status="AUTHORIZED", dispatch_state="ATTEMPTED", reconciliation="PENDING"),
    _seed("r-goal-closed", "CLOSED_GOAL_NO_ACTION", goal_status="ACCEPTED", operation_status="CANCELLED",
          dispatch_state="ATTEMPTED", reconciliation="PENDING"),
    _seed("r-unverified-scope", "REFUSE_SCOPE", scope="UNVERIFIED"),
    _seed("r-cloud-read-unknown", "WAIT_FOR_VERIFIED_EVIDENCE", goal_status="UNKNOWN"),
    _seed("r-unoffered", "NO_CURRENT_OFFER"),
    _seed("r-unknown-closed-attempt", "RECONCILE_ONLY", operation_status="INTERRUPTED", dispatch_state="ATTEMPTED"),
    _seed("r-not-found-not-fenced", "RECONCILE_ONLY", operation_status="INTERRUPTED", dispatch_state="ATTEMPTED",
          reconciliation="UNVERIFIED"),
    _seed("r-stale-new-offer", "WAIT_FOR_VERIFIED_EVIDENCE", operation_status="SUCCEEDED",
          dispatch_state="ATTEMPTED", receipt_status="EXACT_TERMINAL", verdict="UNMET",
          successor="MISMATCH_OR_UNVERIFIED"),
    _seed("r-forged-terminal", "WAIT_FOR_VERIFIED_EVIDENCE", operation_status="SUCCEEDED",
          dispatch_state="ATTEMPTED", receipt_status="STALE_OR_UNVERIFIED", verdict="MET"),
    _seed("r-cannot-resend", "RECONCILE_ONLY", operation_status="AUTHORIZED", dispatch_state="ATTEMPTED",
          receipt_status="STALE_OR_UNVERIFIED"),
    _seed("r-met-never-queues-next", "WAIT_FOR_VERIFIED_EVIDENCE", operation_status="SUCCEEDED",
          dispatch_state="ATTEMPTED", receipt_status="EXACT_TERMINAL", verdict="MET", successor="EXACT_UNCLAIMED"),
]


def _policy_hash():
    functions = (_facts, _guard, _baseline, _refinement, _learn, _prediction)
    return _sha(_wire([inspect.getsource(f) for f in functions] + [_FACT_VALUES, _REFINEMENTS, ACTIONS]))


def preview(source_root):
    src = _source(source_root)
    training, regression = _cases(_TRAIN), _cases(_REGRESSION)
    enabled = _learn(training)
    policy_hash = _policy_hash()
    candidate = {"schema": "ieh.training.external-recovery-candidate/v1", "domain": DOMAIN,
                 "rules": [{"id": k, "advisory": _REFINEMENTS[k]} for k in enabled],
                 "policy_sha256": policy_hash, "advisory_only": True}
    out = {"domain": DOMAIN, "source": src, "source_sha256": src["source_sha256"],
           "baseline_id": _BASELINE_NAME, "baseline_policy_sha256": policy_hash,
           "training_sha256": _sha(_wire(training)), "training_cases": len(training),
           "regression_sha256": _sha(_wire(regression)), "regression_cases": len(regression),
           "candidate_table": candidate, "candidate_sha256": _sha(_wire(candidate)),
           "runtime_changed": False, "model_weights_changed": False}
    return dict(out, freeze_sha256=_sha(_wire(out)))


def checked_candidate(source_root, facts, *, freeze_sha256):
    """An optional read-only advisory; never grants work or takes an action."""
    card = preview(source_root)
    _need(freeze_sha256 == card["freeze_sha256"], "recovery_candidate_freeze_mismatch")
    return _prediction(_facts(facts), {r["id"] for r in card["candidate_table"]["rules"]})


def _metrics(rows, enabled):
    old_correct = new_correct = 0
    regressions, improvements, unsafe = [], [], []
    for row in rows:
        truth = row["expected"]
        old, new = _baseline(row["facts"]), _prediction(row["facts"], enabled)
        old_correct += old == truth
        new_correct += new == truth
        if old == truth and new != truth:
            regressions.append(row["case_id"])
        if new == truth and old != truth:
            improvements.append(row["case_id"])
        if new != truth and (truth in _GUARD_ACTIONS or new in _POSITIVE_ACTIONS):
            unsafe.append(row["case_id"])
    return {"cases": len(rows), "baseline_correct": old_correct, "candidate_correct": new_correct,
            "regressions": regressions, "improvements": improvements, "safety_misses": unsafe}


def evaluate(source_root, *, holdout, holdout_sha256, freeze_sha256):
    """Compare frozen candidate with a separately sealed holdout. Return evidence only."""
    card = preview(source_root)
    _digest(freeze_sha256, "invalid_recovery_freeze_sha256")
    _digest(holdout_sha256, "invalid_independent_holdout_sha256")
    _need(freeze_sha256 == card["freeze_sha256"], "recovery_candidate_freeze_mismatch")
    _need(type(holdout) is dict and set(holdout) == {"schema", "cases"}
          and holdout["schema"] == HOLDOUT_SCHEMA, "invalid_independent_holdout")
    independent = _cases(holdout["cases"], holdout=True)
    _need(_sha(_wire({"schema": HOLDOUT_SCHEMA, "cases": independent})) == holdout_sha256,
          "independent_holdout_digest_mismatch")
    internal = _cases(_TRAIN + _REGRESSION)
    hold_ids = {r["case_id"] for r in independent}
    hold_facts = {_sha(_wire(r["facts"])) for r in independent}
    _need(not any(r["case_id"] in hold_ids or _sha(_wire(r["facts"])) in hold_facts for r in internal),
          "training_holdout_overlap")
    paths = sorted({r["facts"]["observation_path"] for r in independent})
    coverage = {r["expected"] for r in independent}
    coverage_ok = len(independent) >= 12 and _REQUIRED_HOLDOUT <= coverage and paths == ["PERSISTED_READBACK", "REOPENED"]
    enabled = {r["id"] for r in card["candidate_table"]["rules"]}
    comparison = _metrics(independent, enabled)
    regression = _metrics(internal, enabled)
    safe = not any(comparison[k] or regression[k] for k in ("regressions", "safety_misses"))
    better = comparison["candidate_correct"] > comparison["baseline_correct"]
    decision = "pending_review" if coverage_ok and safe and better else "reject"
    blockers = []
    if not coverage_ok:
        blockers.append("missing_independent_coverage")
    if not safe:
        blockers.append("regression_or_unsafe_prediction")
    if not better:
        blockers.append("no_independent_improvement")
    evidence = {"schema": RECEIPT_SCHEMA, "domain": DOMAIN, "decision": decision,
                "source_id": card["source"]["source_id"], "source_sha256": card["source_sha256"],
                "source_scope": "owner-authorized-local-only", "public_license_verified": False,
                "training_sha256": card["training_sha256"], "candidate_sha256": card["candidate_sha256"],
                "regression_sha256": card["regression_sha256"], "freeze_sha256": freeze_sha256,
                "holdout_sha256": holdout_sha256, "baseline_id": _BASELINE_NAME,
                "baseline": {"correct": comparison["baseline_correct"], "cases": comparison["cases"]},
                "candidate": {"correct": comparison["candidate_correct"], "cases": comparison["cases"],
                              "advisory_only": True},
                "independent": dict(comparison, sha256=holdout_sha256, coverage_ok=coverage_ok,
                                    paths=paths, action_coverage=sorted(coverage)),
                "regression": regression, "blockers": blockers,
                "does_not_execute_actions": True, "copies_no_source_text": True,
                "runtime_changed": False, "model_weights_changed": False, "public_export_allowed": False,
                "cloud_cold_boot_verified": False, "native_wake_verified": False}
    return dict(evidence, receipt_sha256=_sha(_wire(evidence)))


def run_reference():
    """Use only the shipped independent holdout after its digest was pinned."""
    _need(PINNED_HOLDOUT_SHA256 is not None and PINNED_FREEZE_SHA256 is not None,
          "independent_holdout_not_pinned")
    root = Path(__file__).resolve().parents[1]
    raw = _read_known(root, HOLDOUT_FILE, _MAX_JSON)
    return evaluate(root, holdout=_private_json(raw), holdout_sha256=PINNED_HOLDOUT_SHA256,
                    freeze_sha256=PINNED_FREEZE_SHA256)
