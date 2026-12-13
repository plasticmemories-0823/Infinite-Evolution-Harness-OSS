"""Bounded first-party local SemVer witnesses for the existing Auto Training runner.

The local operator declares scope/permission for their own synthetic facts.
Supplemental integer/constructor checks independently refute bad assertions;
they neither replace the fixed packaged holdout nor teach a new behavior.
"""
from __future__ import annotations

import os
from pathlib import Path

from ieh_support import canonical, issha, loads, sha
import ieh_training_mode as mode
import ieh_training_semver as semver

MATERIAL = "ieh.training.local-semver-witness/v1"
ADMISSION = "ieh.training.local-semver-admission/v1"
EVALUATION = "ieh.training.local-semver-evaluation/v1"
STATUS = "ieh.training.local-intake-status/v1"
POLICY = "integer-and-constructed-semver-oracle/v1"
ORIGIN = "owner-authored-local-fixture"
PERMISSION = "owner-authorized-local-only"
MAX_BYTES = 24_576
MAX_CASES = 64
CREATE = """CREATE TABLE IF NOT EXISTS local_semver_witness_evaluations (
 pin_sha256 TEXT PRIMARY KEY REFERENCES pins(pin_sha256),
 proof_sha256 TEXT NOT NULL, proof_json TEXT NOT NULL)"""


class IntakeError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _need(ok, code):
    if not ok:
        raise IntakeError(code)


def _fields(obj, *wanted):
    return type(obj) is dict and set(obj) == set(wanted)


def _num(value):
    return type(value) is int and 0 <= value <= 999_999


def _base(value):
    return type(value) is list and len(value) == 3 and all(_num(i) for i in value)


def _semver(value):
    return ".".join(str(i) for i in value)


def _order(a, b):
    return "LT" if a < b else "GT" if b < a else "EQ"


def _case(row):
    _need(type(row) is dict and row.get("expected") in ("LT", "EQ", "GT", "REJECT"),
          "invalid_local_witness_case")
    kind = row.get("kind")
    if kind == "core_numbers":
        _need(_fields(row, "kind", "left", "right", "expected") and _base(row["left"]) and _base(row["right"]),
              "invalid_local_core_numbers")
        a, b = row["left"], row["right"]
        return _semver(a), _semver(b), _order(tuple(a), tuple(b))
    if kind in ("numeric_prerelease", "build_equivalence"):
        _need(_fields(row, "kind", "base", "left", "right", "expected") and _base(row["base"])
              and _num(row["left"]) and _num(row["right"]), "invalid_local_version_identifiers")
        base, left, right = _semver(row["base"]), row["left"], row["right"]
        if kind == "build_equivalence":
            return f"{base}+build.{left:02}", f"{base}+build.{right:02}", "EQ"
        return f"{base}-rc.{left}", f"{base}-rc.{right}", _order(left, right)
    if kind == "release_boundary":
        _need(_fields(row, "kind", "base", "prerelease", "release_side", "expected") and _base(row["base"])
              and _num(row["prerelease"]) and row["release_side"] in ("left", "right"),
              "invalid_local_release_boundary")
        release = _semver(row["base"])
        pre = f"{release}-rc.{row['prerelease']}"
        return (release, pre, "GT") if row["release_side"] == "left" else (pre, release, "LT")
    if kind == "invalid_leading_zero":
        _need(_fields(row, "kind", "base", "side", "expected") and _base(row["base"])
              and row["side"] in ("left", "right"), "invalid_local_leading_zero_case")
        valid = _semver(row["base"])
        malformed = "0" + valid
        return (malformed, valid, "REJECT") if row["side"] == "left" else (valid, malformed, "REJECT")
    raise IntakeError("invalid_local_witness_kind")


def _material(manifest):
    _need(_fields(manifest, "schema", "origin", "permission", "cases") and manifest["schema"] == MATERIAL
          and manifest["origin"] == ORIGIN and manifest["permission"] == PERMISSION,
          "unapproved_local_witness_provenance")
    cases = manifest["cases"]
    _need(type(cases) is list and 1 <= len(cases) <= MAX_CASES, "invalid_local_witness_case_count")
    seen = set()
    # Neither learning rows nor published-by-this-bundle holdout rows count as
    # supplemental material; reversing the sides does not make a case new.
    reference = {tuple(sorted((a, b))) for _, a, b, _ in (*semver.TRAIN, *semver.holdout())}
    for row in cases:
        a, b, _ = _case(row)
        pair = tuple(sorted((a, b)))
        _need(pair not in reference and pair not in seen, "duplicate_or_reference_local_witness_case")
        seen.add(pair)
    return dict(manifest, cases=sorted(cases, key=canonical))


def _identity(s):
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def _read(path):
    _need(isinstance(path, Path) and path.is_absolute() and ".." not in path.parts,
          "absolute_private_local_witness_file_required")
    try:
        with mode.directory(path.parent) as directory:
            fd = os.open(path.name, os.O_RDONLY | mode.FLAGS, dir_fd=directory)
            with os.fdopen(fd, "rb") as handle:
                a = os.fstat(fd)
                _need(mode._private_file(a) and 1 <= a.st_size <= MAX_BYTES, "unsafe_or_oversize_local_witness_file")
                data = handle.read(MAX_BYTES + 1)
                b = os.fstat(fd)
                bound = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
                _need(_identity(a) == _identity(b) == _identity(bound) and len(data) == a.st_size,
                      "local_witness_file_changed")
                return data
    except OSError:
        raise IntakeError("local_witness_file_unavailable") from None


def admit_payload(path, input_sha256, *, scope_id, version, epoch, source_sha256):
    data = _read(path)
    _need(issha(input_sha256) and sha(data) == input_sha256, "local_witness_input_sha256_mismatch")
    manifest = _material(loads(data, MAX_BYTES, "invalid_local_witness_json"))
    body = {"schema": ADMISSION, "scope_id": scope_id, "version": version, "authorized_epoch": epoch,
            "source_sha256": source_sha256, "raw_material_sha256": input_sha256,
            "material_sha256": sha(canonical(manifest)), "policy": POLICY, "material": manifest}
    return dict(body, admission_sha256=sha(canonical(body)))


def pin_witness_digest(admission):
    return sha(canonical([MATERIAL, POLICY, admission["material_sha256"]]))


def batch_identity(admission, candidate_sha256):
    """Deduplicate a whole set of assertions, not individual cases or labels.

    A < B and B > A are the same assertion. A > B is a distinct (possibly
    false) claim that still has to face the independent oracle. Keep the
    original admission, raw digest, canonical digest and v1 pin untouched.
    """
    comparisons = []
    for row in admission["material"]["cases"]:
        left, right, _ = _case(row)
        label = row["expected"]
        if left > right:
            left, right = right, left
            label = {"LT": "GT", "GT": "LT"}.get(label, label)
        comparisons.append((left, right, label))
    return sha(canonical(["ieh.local-semver-equivalent-batch/v1", POLICY, admission["source_sha256"],
                          candidate_sha256, sorted(comparisons)]))


def validate(admission, *, scope_id, version, source_sha256):
    _need(_fields(admission, "schema", "scope_id", "version", "authorized_epoch", "source_sha256",
                  "raw_material_sha256", "material_sha256", "policy", "material", "admission_sha256")
          and admission["schema"] == ADMISSION and admission["policy"] == POLICY
          and issha(scope_id) and admission["scope_id"] == scope_id and admission["version"] == version
          and type(admission["authorized_epoch"]) is int and admission["authorized_epoch"] > 0
          and source_sha256 == semver.SOURCE_SHA256 == admission["source_sha256"]
          and all(issha(admission[k]) for k in ("raw_material_sha256", "material_sha256", "admission_sha256")),
          "local_witness_admission_scope_mismatch")
    material = _material(admission["material"])
    _need(material == admission["material"] and sha(canonical(material)) == admission["material_sha256"]
          and sha(canonical({k:v for k,v in admission.items() if k != "admission_sha256"}))
              == admission["admission_sha256"], "local_witness_admission_digest_mismatch")
    return material


def evaluate(admission, *, scope_id, version, source_sha256, candidate_sha256):
    material = validate(admission, scope_id=scope_id, version=version, source_sha256=source_sha256)
    frozen = semver.source_card()  # Checks registered upstream license and canonical local source SHA.
    choice = semver._learn(frozen)
    _need(sha(canonical(semver._candidate(choice))) == candidate_sha256,
          "local_witness_reference_candidate_changed")
    trace = []
    matches = old_good = new_good = regressions = misses = 0
    for row in material["cases"]:
        left, right, truth = _case(row)  # Derives truth without using the candidate parser/comparator.
        old, new = semver._call(left, right, ()), semver._call(left, right, choice)
        matches += row["expected"] == truth
        old_good += old == truth
        new_good += new == truth
        regressions += old == truth and new != truth
        misses += (new == "REJECT") != (truth == "REJECT")
        trace.append((sha(canonical(row)), truth, old, new))
    n = len(trace)
    metrics = {"cases": n, "oracle_label_matches": matches, "baseline_correct": old_good,
               "candidate_correct": new_good, "regressions": regressions, "safety_misses": misses}
    return {"schema": EVALUATION, "admission_sha256": admission["admission_sha256"], "policy": POLICY,
            "candidate_sha256": candidate_sha256, "metrics": metrics,
            "passed": matches == new_good == n and not regressions and not misses,
            "decision_trace_sha256": sha(canonical(trace))}


def stored_review(tx, pin_id):
    row = tx.execute("SELECT proof_sha256,proof_json FROM local_semver_witness_evaluations WHERE pin_sha256=?",
                     (pin_id,)).fetchone()
    if row is None:
        return None, None
    data = row["proof_json"].encode("ascii")
    _need(issha(row["proof_sha256"]) and sha(data) == row["proof_sha256"], "local_witness_review_digest_mismatch")
    proof = loads(data, MAX_BYTES, "local_witness_review_invalid")
    _need(canonical(proof) == data and proof.get("schema") == EVALUATION, "local_witness_review_invalid")
    return proof, row["proof_sha256"]


def record_review(tx, pin_id, evidence):
    raw = canonical(evidence)
    digest = sha(raw)
    old, old_sha = stored_review(tx, pin_id)
    if old is not None:
        _need(old == evidence and digest == old_sha, "local_witness_review_changed_after_reopen")
    else:
        tx.execute("INSERT INTO local_semver_witness_evaluations VALUES(?,?,?)",
                   (pin_id, digest, raw.decode("ascii")))
    return digest
