"""Trusted Goal task contract. Registration belongs to the installed release only."""
from __future__ import annotations
from dataclasses import dataclass

from ieh_support import ROOT, EDGE_IDS, IEHError, canonical, exact, issha, loads, read, sha, small


@dataclass(frozen=True, slots=True)
class Task:
    slug: str
    executor: str
    verifier: str
    fixtures: tuple[str, ...]
    baseline: str
    revision: str
    sources: tuple[str, str, str]

    def phase(self, number):
        if number not in (1, 2, 3):
            raise IEHError("goal_phase_unrecognized")
        return ("diagnose", "repair", "holdout")[number - 1], self.baseline if number == 1 else self.revision

    def commands(self, number):
        phase, method = self.phase(number)
        # No URL/path/command is taken from a goal, user input or a generated patch.
        prefix = ["/usr/bin/unshare", "--user", "--map-root-user", "--net", "/usr/bin/python3", "-I", "-S", "-B"]
        family = [self.slug] if self.slug in EDGE_IDS else []
        # Help's independent process itself establishes a narrower private-root
        # plus network/user/PID sandbox before the approved CLI can run.
        verify_prefix = prefix[4:] if self.slug in ("ieh-edge-seat3-help", "ieh-edge-seat5-data") and phase == "holdout" else prefix
        return ([*prefix, str(ROOT / self.executor), phase, method, *family],
                [*verify_prefix, str(ROOT / self.verifier), phase, method, *family])


_REGISTRY = {
    "math": Task("math", "server/ieh_math_exec.py", "server/ieh_math_verify.py",
                 ("config/ieh-goal-holdout.json",), "floor", "ceil",
                 ("baseline-boundary-oracles", "independent-integer-interval-invariants", "frozen-exact-answer-holdout")),
    "format": Task("format", "server/ieh_format_exec.py", "server/ieh_format_verify.py",
                   ("config/ieh-format-holdout.json",), "insertion", "canonical", ("local_format_fixture",) * 3),
}
for _slug in EDGE_IDS:
    _REGISTRY[_slug] = Task(_slug, "server/ieh_edge_exec.py", "server/ieh_edge_verify.py",
                             ("config/ieh-edge-contracts.json", "server/ieh_edge.py", "server/ieh_edge_rules.py",
                              "server/ieh_edge_isolation.py", "server/ieh_edge_help_witness.py",
                              "server/ieh_edge_help_guest.py", "server/ieh_edge_data_witness.py",
                              "server/ieh_edge_data_guest.py", "server/ieh_support.py", "config/ieh-default.json",
                              "server/ieh_edge_ui_witness.py", "config/ieh-edge-ui-witness.json"),
                             "owner-baseline", "owner-candidate",
                             ("edge-baseline-registry", "edge-development-contract", "edge-independent-holdout"))
_REGISTRY_LOCK = ROOT / "config" / "ieh-goal-lock.json"
_SELF = "server/ieh_task_registry.py"


def load(name):
    if name not in _REGISTRY:
        raise IEHError("goal_track_not_available_in_this_slice")
    task = _REGISTRY[name]
    raw = read(_REGISTRY_LOCK, 8192, "goal_policy_unavailable")
    lock = loads(raw, 8192, "goal_policy_unavailable")
    if not exact(lock, "schema", "files") or lock["schema"] != "ieh.goal-lock/v2" or type(lock["files"]) is not dict:
        raise IEHError("goal_policy_unavailable")
    files = lock["files"]
    expected = {_SELF, *(fp for entry in _REGISTRY.values() for fp in (entry.executor, entry.verifier, *entry.fixtures))}
    if set(files) != expected:
        raise IEHError("goal_policy_unavailable")
    for path in sorted({_SELF, task.executor, task.verifier, *task.fixtures}):
        want = files[path]
        if not issha(want) or sha(read(ROOT / path, 65536, "goal_policy_unavailable")) != want:
            raise IEHError("goal_policy_changed")
    return task, sha(raw)


def evidence(task, number, observed):
    phase, method = task.phase(number)
    if (not exact(observed, "phase", "method", "source", "status", "tested", "failures", "observation_sha256")
            or observed["phase"] != phase or observed["method"] != method
            or observed["source"] != task.sources[number - 1]
            or not small(observed["tested"], 1, 15000) or not small(observed["failures"], 0, observed["tested"])
            or observed["status"] != ("pass" if observed["failures"] == 0 else "reject")
            or observed["observation_sha256"] != sha(canonical(
                {k: v for k, v in observed.items() if k != "observation_sha256"}))):
        raise IEHError("goal_evidence_invalid")
    return observed
