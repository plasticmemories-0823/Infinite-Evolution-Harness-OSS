"""Read-only impact of a pinned timeline candidate under one current Plan.

This module has no execution, network, communication or approval operation.
Known hits are review candidates, not validated defects or work authority.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import ieh_parent6_external as ext
import ieh_plan_draft as draft
import ieh_plan_work as plan
from ieh_support import IEHError, canonical, exact, issha, loads, sha, small

MANIFEST = "ieh.plan-impact-manifest/v1"
ACCEPTED = "ieh.plan-impact-accepted/v1"
SCOPE = "ieh.plan-impact-segment-scope/v1"
IMPACT = "ieh.plan-impact-diff/v1"
REPORT = "ieh.plan-impact-preview/v1"
MANIFEST_REPORT = "ieh.plan-impact-manifest-scopes/v1"
INVENTORY = ("segments", "windows", "dependencies", "callsites")
ID = re.compile(r"[A-Za-z][A-Za-z0-9._-]{0,63}\Z", re.ASCII)
MARKER = re.compile(r"\[IEH-IMPACT-SHA256:([a-f0-9]{64})\]")
MAX_READ = 384 * 1024
MAX_DURATION = 24 * 60 * 60 * 1000
FLAGS = {"read_only": True, "work_started": False, "task_dispatched": False, "authorization_created": False,
         "native_host_connected": False, "execution_authorized": False, "full_replay_authorized": False,
         "requires_same_room_owner_approval_of_exact_current_revision": True}


def need(ok, reason):
    if not ok:
        raise IEHError(reason)


def identifier(v):
    return type(v) is str and ID.fullmatch(v) is not None


def _rows(value, maximum, check, reason):
    need(type(value) is list and len(value) <= maximum and all(check(row) for row in value),
         reason)
    rows = {x["id"]: x for x in value}
    need(len(rows) == len(value), reason)
    return rows


def _sort(rows):
    return sorted(rows.values(), key=lambda row: row["id"])


def _intersects(a, b):
    return a["start_ms"] < b["end_ms"] and b["start_ms"] < a["end_ms"]


@dataclass(frozen=True)
class Timeline:
    manifest_sha256: str
    candidate_sha256: str
    timeline_id: str
    duration: int
    inventory: dict
    segments: dict
    windows: dict
    dependencies: dict
    calls: dict
    gaps: list
    call_paths: dict
    missing: list


def _covered_dependencies(dependencies, starts):
    seen, known, pending = set(), set(), list(starts)
    # Cycle-safe transitive closure; repeated references do not inflate the report.
    while pending:
        top = pending.pop()
        if top in seen:
            continue
        seen.add(top)
        if top in dependencies:
            known.add(top)
            pending.extend(dependencies[top]["depends_on"])
    return sorted(known)


def manifest(data, wire_hash):
    need(exact(data, "schema", "timeline_id", "candidate_sha256", "duration_ms", "inventory",
               "segments", "windows", "dependencies", "callsites") and data["schema"] == MANIFEST
         and identifier(data["timeline_id"]) and issha(data["candidate_sha256"]) and issha(wire_hash)
         and small(data["duration_ms"], 1, MAX_DURATION) and exact(data["inventory"], *INVENTORY)
         and all(type(v) is bool for v in data["inventory"].values()), "plan_impact_manifest_invalid")
    end = data["duration_ms"]

    def timed(x):
        return (exact(x, "id", "start_ms", "end_ms", "content_sha256") and identifier(x["id"])
                and small(x["start_ms"], 0, end-1) and small(x["end_ms"], x["start_ms"]+1, end)
                and issha(x["content_sha256"]))

    segments = _rows(data["segments"], 256, timed, "plan_impact_segment_manifest_invalid")
    windows = _rows(data["windows"], 512, timed, "plan_impact_window_manifest_invalid")

    dependencies = _rows(data["dependencies"], 256,
        lambda x: exact(x, "id", "content_sha256", "depends_on") and identifier(x["id"])
        and issha(x["content_sha256"]) and type(x["depends_on"]) is list and len(x["depends_on"]) <= 32
        and all(identifier(v) for v in x["depends_on"]) and len(set(x["depends_on"])) == len(x["depends_on"]),
        "plan_impact_dependency_manifest_invalid")
    dependencies = {k: {**v, "depends_on": sorted(v["depends_on"])} for k, v in dependencies.items()}
    calls = _rows(data["callsites"], 1024,
        lambda x: exact(x, "id", "segment_id", "dependency_id")
        and all(identifier(x[k]) for k in ("id", "segment_id", "dependency_id")),
        "plan_impact_callsite_manifest_invalid")

    gaps, cursor = [], 0
    for piece in sorted(segments.values(), key=lambda row: row["start_ms"]):
        start = piece["start_ms"]
        need(start >= cursor, "plan_impact_segment_ranges_overlap")
        if start > cursor:
            gaps.append({"start_ms": cursor, "end_ms": start})
        cursor = piece["end_ms"]
    if cursor < end:
        gaps.append({"start_ms": cursor, "end_ms": end})

    unresolved = []
    for field in INVENTORY:
        if not data["inventory"][field]:
            unresolved.append({"kind": "inventory_incomplete", "field": field})
    for gap in gaps:
        unresolved.append({"kind": "segment_range_uncovered", **gap})
    for dep in _sort(dependencies):
        for required in dep["depends_on"]:
            if required not in dependencies:
                unresolved.append({"kind": "unknown_dependency_reference", "dependency_id": required,
                                   "referred_by": dep["id"]})
    paths = {}
    for c in _sort(calls):
        if c["dependency_id"] not in dependencies:
            unresolved.append({"kind": "unknown_callsite_dependency", "callsite_id": c["id"],
                               "dependency_id": c["dependency_id"]})
        if c["segment_id"] not in segments:
            unresolved.append({"kind": "unknown_callsite_segment", "callsite_id": c["id"],
                               "segment_id": c["segment_id"]})
        paths[c["id"]] = _covered_dependencies(dependencies, [c["dependency_id"]])
    return Timeline(wire_hash, data["candidate_sha256"], data["timeline_id"], end, data["inventory"],
                    segments, windows, dependencies, calls, gaps, paths, unresolved)


def scopes(timeline):
    by_unit = defaultdict(list)
    for c in _sort(timeline.calls):
        by_unit[c["segment_id"]].append(c)
    result = {}
    for segment in _sort(timeline.segments):
        calls = by_unit[segment["id"]]
        depends = sorted({d for c in calls for d in timeline.call_paths[c["id"]]})
        win = [{"id": w["id"], "start_ms": max(w["start_ms"], segment["start_ms"]),
                "end_ms": min(w["end_ms"], segment["end_ms"]), "content_sha256": w["content_sha256"]}
               for w in _sort(timeline.windows) if _intersects(w, segment)]
        value = {"schema": SCOPE, "timeline_id": timeline.timeline_id, "segment": segment,
                 "covered_windows": win, "callsites": calls, "dependencies": [timeline.dependencies[d] for d in depends]}
        result[segment["id"]] = sha(canonical(value))
    return result


def _evidence(evidence, baseline):
    if evidence is None:
        return {}
    need(exact(evidence, "schema", "timeline_id", "candidate_sha256", "manifest_sha256", "accepted")
         and evidence["schema"] == ACCEPTED and evidence["timeline_id"] == baseline.timeline_id
         and evidence["candidate_sha256"] == baseline.candidate_sha256
         and evidence["manifest_sha256"] == baseline.manifest_sha256, "plan_impact_exact_baseline_evidence_required")
    rows = _rows(evidence["accepted"], 256, lambda x: exact(x, "id", "segment_scope_sha256", "output_sha256",
                                         "evidence_sha256") and identifier(x["id"]) and x["id"] in baseline.segments
                 and all(issha(x[k]) for k in ("segment_scope_sha256", "output_sha256", "evidence_sha256")),
                 "plan_impact_invalid_baseline_evidence")
    return rows


def _version(tl):
    return {"candidate_sha256": tl.candidate_sha256, "manifest_sha256": tl.manifest_sha256, "duration_ms": tl.duration}


def impact(baseline, candidate, evidence=None, evidence_sha256=None):
    need(baseline.timeline_id == candidate.timeline_id, "plan_impact_timeline_mismatch")
    need((evidence is None and evidence_sha256 is None) or (evidence is not None and issha(evidence_sha256)),
         "plan_impact_baseline_evidence_pin_required")
    accepted = _evidence(evidence, baseline)
    a_scope, b_scope = scopes(baseline), scopes(candidate)
    changes, hit, callsites = [], defaultdict(set), []
    candidate_order = sorted(candidate.segments.values(), key=lambda row: (row["start_ms"], row["id"]))
    missing = [{"version": role, **x} for role, tl in (("baseline", baseline), ("candidate", candidate))
               for x in tl.missing]
    if baseline.candidate_sha256 != candidate.candidate_sha256 and (
            baseline.segments, baseline.windows, baseline.calls, baseline.dependencies, baseline.duration) == (
            candidate.segments, candidate.windows, candidate.calls, candidate.dependencies, candidate.duration):
        missing.append({"version": "candidate", "kind": "new_candidate_has_no_traceable_change"})
    if (baseline.manifest_sha256 != candidate.manifest_sha256 and baseline.candidate_sha256 == candidate.candidate_sha256
            and (baseline.segments, baseline.windows, baseline.calls, baseline.dependencies, baseline.duration) !=
            (candidate.segments, candidate.windows, candidate.calls, candidate.dependencies, candidate.duration)):
        missing.append({"version": "candidate", "kind": "different_index_reuses_candidate_identity"})

    def cover(row, reason):
        if row is not None:
            for piece in candidate_order:
                if _intersects(row, piece):
                    hit[piece["id"]].add(reason)

    for kind, before, after in (("segment", baseline.segments, candidate.segments),
                                ("window", baseline.windows, candidate.windows),
                                ("dependency", baseline.dependencies, candidate.dependencies),
                                ("callsite", baseline.calls, candidate.calls)):
        for name in sorted(set(before) | set(after)):
            old, new = before.get(name), after.get(name)
            if old == new:
                continue
            changes.append({"kind": kind, "id": name, "before": old, "after": new})
            if kind in ("segment", "window"):
                cover(old, kind + ":" + name + ":baseline")
                cover(new, kind + ":" + name + ":candidate")

    changed_deps = {change["id"] for change in changes if change["kind"] == "dependency"}
    changed_calls = {change["id"] for change in changes if change["kind"] == "callsite"}
    for role, t in (("baseline", baseline), ("candidate", candidate)):
        for c in _sort(t.calls):
            matched = sorted(changed_deps & set(t.call_paths[c["id"]]))
            changed = c["id"] in changed_calls
            if changed or matched:
                callsites.append({"version": role, "callsite_id": c["id"], "segment_id": c["segment_id"],
                                  "dependency_id": c["dependency_id"], "matched_dependencies": matched,
                                  "callsite_changed": changed})
                cover(t.segments.get(c["segment_id"]), "callsite:" + c["id"] + ":" + role)

    # A localized scope difference without a cause should not be ignored or
    # translate into a guessed whole-project replay.
    for name in sorted(set(a_scope) & set(b_scope)):
        if a_scope[name] != b_scope[name] and not hit[name]:
            missing.append({"version": "candidate", "kind": "changed_scope_cause_unresolved", "segment_id": name})

    recheck = [{"id": row["id"], "start_ms": row["start_ms"], "end_ms": row["end_ms"],
                "scope_sha256": b_scope[row["id"]], "reasons": sorted(hit[row["id"]])}
               for row in candidate_order if hit[row["id"]]]
    preserved, held, not_verified = [], [], []
    for row in candidate_order:
        name = row["id"]
        prior = accepted.get(name)
        same_scope = a_scope.get(name) == b_scope[name] and not hit[name]
        prior_verified = prior is not None and prior["segment_scope_sha256"] == a_scope.get(name)
        if same_scope and prior_verified:
            (held if missing else preserved).append(prior)
        elif same_scope:
            not_verified.append({"id": name, "reason": "no_current_scope_accepted_evidence" if prior is None
                                 else "accepted_evidence_scope_mismatch"})
        elif prior_verified:
            held.append(prior)
    for name in sorted(set(baseline.segments) - set(candidate.segments)):
        prior = accepted.get(name)
        if prior is not None and prior["segment_scope_sha256"] == a_scope.get(name):
            held.append(prior)

    result = {"schema": IMPACT, "timeline_id": baseline.timeline_id, "baseline": _version(baseline),
              "candidate": _version(candidate), "baseline_evidence_sha256": evidence_sha256,
              "status": "manual_scope_review" if missing else "known_scope_only",
              "changes": changes, "known_recheck_segments": recheck, "known_impacted_callsites": callsites,
              "unknown_scope": sorted(missing, key=canonical),
              "preserved_segments": preserved, "held_prior_outputs": held,
              "unchanged_without_verified_acceptance": not_verified,
              "removed_segment_ids": sorted(set(baseline.segments) - set(candidate.segments))}
    result["impact_sha256"] = sha(canonical(result))
    return result


def _load(path, expected, reason):
    need(issha(expected), "plan_impact_exact_private_input_digest_required")
    raw = ext.read_file(path, MAX_READ)
    need(sha(raw) == expected, reason)
    return loads(raw, MAX_READ, "plan_impact_invalid_bounded_input")


def read_timeline(path, digest):
    return manifest(_load(path, digest, "plan_impact_manifest_digest_changed"), digest)


def _marker(impact_sha):
    return "[IEH-IMPACT-SHA256:" + impact_sha + "]"


def read_preview(path, expected_revision, baseline_path, baseline_sha256, candidate_path, candidate_sha256,
                 accepted_path=None, accepted_sha256=None):
    need(issha(expected_revision), "plan_impact_exact_current_revision_required")
    need((accepted_path is None) == (accepted_sha256 is None), "plan_impact_evidence_file_and_digest_required")
    with draft._locked(plan._absolute(Path(path))) as fd:
        cfg, rec = plan._current(fd)
        snap = rec["snapshot"]
        need(snap["revision_sha256"] == expected_revision, "plan_impact_exact_current_revision_required")
        plan._scope_live(cfg)
        a, b = read_timeline(baseline_path, baseline_sha256), read_timeline(candidate_path, candidate_sha256)
        evidence = None if accepted_path is None else _load(accepted_path, accepted_sha256,
                                                             "plan_impact_prior_evidence_digest_changed")
        report = impact(a, b, evidence, accepted_sha256)
        plan._scope_live(cfg)
        w = cfg["scope"]
        rev = {"revision_sha256": expected_revision, "intent_sha256": cfg["intent_sha256"],
               "goal_id": w["goal_id"], "project_id": w["project_id"], "seat": w["seat"],
               "work_operation_id": w["work_operation_id"], "plan_id": snap["plan_id"]}
        marker = _marker(report["impact_sha256"])
        pinned = MARKER.findall(cfg["recipe"]["objective"]) == [report["impact_sha256"]]
        output = {"schema": REPORT, "status": report["status"], "plan": rev, "impact": report, "same_revision_scope_marker": marker,
                  "current_revision_mentions_exact_impact": pinned,
                  "review_reference": {"candidate_sha256": b.candidate_sha256, "criterion_sha256": report["impact_sha256"],
                     "potential_units": [s["id"] for s in report["known_recheck_segments"]],
                     "is_defect_evidence": False, "requires_independent_review": True},
                  "possible_host_actions": (["review_changed_scope", "verify_selected_segments", "retain_prior_outputs"]
                                            if report["status"] == "known_scope_only" else ["resolve_unknown_scope"]),
                  **FLAGS}
        output["preview_sha256"] = sha(canonical(output))
        return output


def _path_flags(parser, name):
    parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--" + name + "-sha256", required=True)


def main():
    p = argparse.ArgumentParser(prog="ieh-plan-impact", description=__doc__, allow_abbrev=False)
    a = p.add_subparsers(dest="action", required=True)
    s = a.add_parser("scopes", allow_abbrev=False, help="calculate segment scope digests, NOT acceptance")
    _path_flags(s, "manifest")
    v = a.add_parser("preview", allow_abbrev=False, help="inspect a range under the one exact current Plan")
    v.add_argument("--plan-state", type=Path, required=True)
    v.add_argument("--expect-revision", required=True)
    _path_flags(v, "baseline")
    _path_flags(v, "candidate")
    v.add_argument("--accepted", type=Path)
    v.add_argument("--accepted-sha256")
    v.add_argument("--verify-preview-sha256")
    q = p.parse_args()
    try:
        if q.action == "scopes":
            t = read_timeline(q.manifest, q.manifest_sha256)
            out = {"schema": MANIFEST_REPORT, "timeline_id": t.timeline_id, **_version(t),
                   "segment_scope_sha256": scopes(t), "unknown_scope": t.missing, **FLAGS}
        else:
            out = read_preview(q.plan_state, q.expect_revision, q.baseline, q.baseline_sha256,
                               q.candidate, q.candidate_sha256, q.accepted, q.accepted_sha256)
            need(q.verify_preview_sha256 in (None, out["preview_sha256"]), "plan_impact_preview_digest_changed")
        rc = 0
    except (IEHError, OSError, ValueError) as e:
        reason = str(e) if isinstance(e, (IEHError, ext.ExternalError, plan.ledger.StateError)) else ""
        if not reason or not all(c in "abcdefghijklmnopqrstuvwxyz_0123456789" for c in reason):
            reason = "plan_impact_exact_source_unavailable"
        out, rc = {"schema": REPORT, "status": "denied_or_unconfirmed", "reason": reason, **FLAGS}, 4
    print(canonical(out).decode("ascii"))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
