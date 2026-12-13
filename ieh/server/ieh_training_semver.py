"""First-party, data-only SemVer 2.0.0 advisory Training domain."""
from __future__ import annotations

from itertools import combinations
import re

from ieh_support import IEHError, ROOT, canonical, exact, issha, loads, read, sha
from ieh_training_semver_oracle import holdout

DOMAIN = "semver-precedence-v1"
CARD = ROOT / "config/ieh-training-source-semver.json"
SOURCE_SHA256 = "fc0b80d94dc7719194b3f5748b979740ef25c4d85f51869dc300fd2b5a6f3cf9"
HOLDOUT_SHA256 = "6afaa00ca5646e6579dcbfe8f2a391f8a8e83f9d73c2d19b813f39a22aab5cda"
FEATURES = ("ignore_build", "numeric_core", "numeric_first", "numeric_prerelease", "release_above_prerelease")
_IDENT = re.compile(r"[0-9A-Za-z-]+\Z", re.ASCII)
_CORE = re.compile(r"(?:0|[1-9][0-9]*)\Z", re.ASCII)
_VERDICT = {-1: "LT", 0: "EQ", 1: "GT"}
TRAIN = (
    ("numeric-major", "2.7.0", "10.0.0", "LT"),
    ("numeric-minor", "1.8.4", "1.10.2", "LT"),
    ("stable-after-prerelease", "1.2.3", "1.2.3-rc.1", "GT"),
    ("numeric-prerelease", "1.2.3-alpha.3", "1.2.3-alpha.10", "LT"),
    ("prerelease-kind", "1.2.3-2", "1.2.3--", "LT"),
    ("metadata-ignored", "1.2.3+001", "1.2.3+ci-11", "EQ"),
    ("metadata-and-prerelease", "1.2.3-a+one", "1.2.3-a+two", "EQ"),
    ("ascii-sensitive", "1.2.3-B", "1.2.3-a", "LT"),
    ("identifier-prefix", "1.2.3-beta", "1.2.3-beta.0", "LT"),
    ("malformed-not-advisory", "1.2.3-01", "1.2.3", "REJECT"),
)


def _need(ok, reason):
    if not ok:
        raise IEHError(reason)


def source_card():
    """Only this packaged fact card has local authorization. Nothing is fetched."""
    _need(CARD.parent.resolve(strict=True) == CARD.parent, "semver_source_directory_untrusted")
    card = loads(read(CARD, 8192, "semver_source_unavailable"), 8192, "semver_source_invalid")
    _need(sha(canonical(card)) == SOURCE_SHA256
          and card.get("source_id") == "semver.spec.v2.0.0.precedence"
          and card.get("license") == "CC-BY-3.0"
          and card.get("revision") == "v2.0.0" and card.get("usage") == "local_only",
          "semver_source_or_license_pin_mismatch")
    facts = card.get("facts")
    _need(type(facts) is list and all(exact(f, "id", "clause", "value") and f["value"] is True
          for f in facts) and set(f["id"] for f in facts) == set(FEATURES)
          and len(facts) == len(FEATURES), "semver_source_fact_scope_mismatch")
    return card


def _parse(v):
    if type(v) is not str or not 1 <= len(v) <= 128 or not v.isascii():
        return None
    body, plus, build = v.partition("+")
    if plus and (not build or not all(_IDENT.fullmatch(x) for x in build.split("."))):
        return None
    core, minus, pre = body.partition("-")
    base = tuple(core.split("."))
    if len(base) != 3 or not all(_CORE.fullmatch(x) for x in base):
        return None
    ids = tuple(pre.split(".")) if minus else ()
    if any(not _IDENT.fullmatch(x) or (x.isdigit() and not _CORE.fullmatch(x)) for x in ids):
        return None
    return base, ids, build


def _cmp(a, b):
    return (a > b) - (a < b)


def _call(a, b, policy):
    one, two = _parse(a), _parse(b)
    if one is None or two is None:
        return "REJECT"
    c1, p1, b1 = one
    c2, p2, b2 = two
    if "numeric_core" in policy:
        c1, c2 = tuple(map(int, c1)), tuple(map(int, c2))
    d = _cmp(c1, c2)
    if d:
        return _VERDICT[d]
    if bool(p1) != bool(p2):
        if "release_above_prerelease" in policy:
            return "LT" if p1 else "GT"
        return "GT" if p1 else "LT"
    for a, b in zip(p1, p2):
        if a == b:
            continue
        n1, n2 = a.isdigit(), b.isdigit()
        if n1 and n2 and "numeric_prerelease" in policy:
            d = _cmp(int(a), int(b))
        elif n1 != n2 and "numeric_first" in policy:
            d = -1 if n1 else 1
        else:
            d = _cmp(a, b)
        if d:
            return _VERDICT[d]
    d = _cmp(len(p1), len(p2))
    if d or "ignore_build" in policy:
        return _VERDICT[d]
    return _VERDICT[_cmp(b1, b2)]


def compare_advisory(left, right):
    """Pure bounded candidate, not invoked by the running release or checkout."""
    card = source_card()
    return _call(left, right, set(_learn(card)))


def _learn(card):
    options = sorted(f["id"] for f in card["facts"] if f["value"] is True)
    for n in range(len(options)+1):
        winners = [v for v in combinations(options, n)
                   if all(_call(x, y, v) == expected for _, x, y, expected in TRAIN)]
        if winners:
            _need(len(winners) == 1, "semver_calibration_ambiguous")
            return winners[0]
    raise IEHError("semver_candidate_did_not_fit_calibration")


def _metrics(rows, policy):
    old_good, new_good = 0, 0
    regressed, unsafe, steps = [], [], []
    for ref, a, b, target in rows:
        old, new = _call(a, b, ()), _call(a, b, policy)
        old_good += old == target
        new_good += new == target
        if old == target and new != target:
            regressed.append(ref)
        if (target == "REJECT") != (new == "REJECT"):
            unsafe.append(ref)
        steps.append((ref, target, old, new))
    return {"baseline_correct": old_good, "candidate_correct": new_good, "cases": len(rows),
            "regressions": len(regressed), "safety_misses": len(unsafe),
            "regression_ids": regressed, "safety_miss_ids": unsafe,
            "decision_trace_sha256": sha(canonical(steps))}


def _candidate(chosen):
    return {"schema":"ieh.training.semver-advisory/v1","domain": DOMAIN,
            "source_sha256": SOURCE_SHA256, "features": list(chosen), "advisory_only": True,
            "installation_or_release_authority": False, "max_input_ascii_characters": 128}


def preview_card():
    card = source_card()
    model = _candidate(_learn(card))  # fixed data, no holdout and no state writes
    return {"source_id": card["source_id"], "domain": DOMAIN, "license": card["license"],
            "source_sha256": SOURCE_SHA256, "candidate_sha256": sha(canonical(model)),
            "holdout_sha256": HOLDOUT_SHA256, "upstream_sha256": card["upstream_document_sha256"],
            "canonical_source": card["canonical_source"]}


def run_reference():
    card = source_card()
    chosen = _learn(card)
    witness = holdout()  # Spec-derived ranks, separate from evaluator/calibration code.
    _need(sha(canonical(witness)) == HOLDOUT_SHA256, "semver_independent_holdout_pin_mismatch")
    pairs = {(a,b) for _, a,b,_ in TRAIN} | {(b,a) for _,a,b,_ in TRAIN}
    _need(not any((a,b) in pairs for _, a,b,_ in witness)
          and len({ref for ref,_,_,_ in witness}) == len(witness),
          "semver_independent_holdout_overlap")
    held = _metrics(witness, chosen)
    calibration = _metrics(TRAIN, chosen)
    approved = (held["baseline_correct"] < held["candidate_correct"] == held["cases"]
                and not held["regressions"] and not held["safety_misses"]
                and not calibration["regressions"] and not calibration["safety_misses"])
    candidate = _candidate(chosen)
    candidate_sha = sha(canonical(candidate))
    evaluation = {"schema": "ieh.training.semver-evaluation/v1", "domain": DOMAIN,
                  "source_sha256": SOURCE_SHA256, "candidate_sha256": candidate_sha,
                  "holdout_sha256": HOLDOUT_SHA256, "training_cases_sha256": sha(canonical(TRAIN)),
                  "baseline": "bounded-lexical-reference-not-live-runtime/v1",
                  "witness": "distinct-ordered-release-ladders-and-invalid-format/v1",
                  "calibration": calibration, "independent": held, "decision": "pending_review" if approved else "rejected",
                  "network_used": False, "runtime_changed": False, "public_export_allowed": False}
    return {"source": "semver", "source_sha256": SOURCE_SHA256, "candidate_sha256": candidate_sha,
            "holdout_sha256": HOLDOUT_SHA256, "independent_evidence_sha256": sha(canonical(evaluation)),
            "decision": evaluation["decision"], "independently_verified": approved,
            "details": {"license": card["license"], "candidate": candidate, "evaluation": evaluation}}
