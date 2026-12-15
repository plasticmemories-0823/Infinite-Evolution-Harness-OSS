"""Dot 0 read-only audit and a narrow optional local process-recovery request.

No scheduler, watcher thread, work dispatch or native host calls. The holder
of the original private conversation owns delivery and scheduling.
Only the existing external receipt lane and explicitly released stage records
can inform an update. Never prompt a worker to generate a missing report.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from ieh_connect import Once, Parser, Usage
from ieh_support import canonical, issha, sha


def policy():
    return dict(
        schema="ieh.dot0/v1", status="policy", automatic_dispatch=False,
        native_host_connected=False, worker_contacts=0, timer_installed=False,
        guide="docs/ieh-dot-continuity.zh-CN.md",
        watch=dict(enabled_by_default=True, interval_seconds=300, read_only=True,
                   require_host_permission=True, on_change_only=True, active_work_only=True,
                   original_private_audience_only=True, missing_evidence="report_unknown_no_ping",
                   include_released_images=True, seat_order=[6, 1, 2, 3, 4, 5],
                   command="ieh-dot0 watch", producer="ieh-watch0 register",
                   child_draft_publisher="ieh-watch0 release by Parent 6", image_reader="ieh-watch0 image"),
        parent6_fault=dict(command="ieh-dot0 fault-audit", read_only=True, exact_goal_epoch_required=True,
                           native_same_seat_resume_supported=False, resume_performed=False,
                           alternate_worker_or_host_restart=False),
        local_parent_watcher_recovery=dict(request="ieh-dot0 restart-local", status="ieh-dot0 restart-local-status",
                           requires_registered_supervisor=True, max_attempts_per_grant=1,
                           native_same_seat_resume_supported=False, worker_dispatch=False),
        restart=dict(explicit_only=True, fork_turns="none", preserve_goal=True,
                     preserve_roles=True, preserve_model_and_effort=True, allow_downgrade=False,
                     parent=6, direct_children=[1, 2, 3, 4, 5], command="ieh-restart",
                     on_ambiguous_or_in_flight="reconcile_without_replay"),
        queue=dict(owner="root", verbatim=True, max_inflight=1, command="ieh-queue0",
                   names="host_semantic_spans", enqueue_worker_contacts=0,
                   release_requires="verified_predecessor_completion_and_idle_parent",
                   unknown_dispatch="lookup_only", expose_tail_to_parent=False),
    )


def watch(state, goal_id, project_id, previous=None):
    """Compare durable facts, not time of polling, read leases, image names or registration age."""
    from ieh_watch0 import read_status
    if previous is not None and not issha(previous):
        raise Usage()
    current = read_status(state, goal_id, project_id)
    stable = {name: current[name] for name in ("status", "goal_id", "project_id", "goal_epoch",
                                              "goal_status", "source")}
    stable["seats"] = []
    for row in current["seats"]:
        stable["seats"].append({k: row.get(k) for k in (
            "seat", "status", "reason", "operation_id", "operation_status", "round", "work_sha256",
            "receipt", "historical", "verdict", "summary", "image", "sharing", "parent_start_evidence")})
    token = sha(canonical(stable))
    return dict(current, changed=token != previous, update_sha256=token, worker_contacts=0,
                scheduling_performed=False, delivery_performed=False, automatic_dispatch=False)


def fault_audit(state, goal_id, project_id, expected_epoch):
    """Exact ledger-only fault check; not proof that a native seat died."""
    from ieh_watch0 import read_status
    if not expected_epoch.isdecimal() or not 1 <= len(expected_epoch) <= 19:
        raise Usage()
    now = read_status(state, goal_id, project_id, include_stage=False)
    ok = now["status"] == "observed" and now["goal_epoch"] == int(expected_epoch)
    result = dict(schema="ieh.dot0/v1", status="fault_audit_observed" if ok else "unverified",
                  goal_id=goal_id, project_id=project_id, goal_epoch=now["goal_epoch"] if ok else None,
                  goal_status=now["goal_status"] if ok else None,
                  parent6_fault_confirmed=False, old_execution_exit_confirmed=False,
                  native_same_seat_resume_supported=False, resume_performed=False, read_only=True,
                  worker_contacts=0, automatic_dispatch=False, host_restart_performed=False)
    if ok:
        # Refer only to existing exact receipts, never stage contents, full
        # Plan/Goal text, copies of worker artifacts, or parent credentials.
        result["checkpoints"] = [{k: row[k] for k in ("seat","operation_id","round","receipt","historical")}
                                 for row in now["seats"] if row["receipt"] or row["historical"]]
    return result


def collect(state, goal_id, project_id, previous=None, delivered_images=()):
    """Host adapter. Use after checking ownership. Returns (report, new PNG bytes by hash).

    Keep the cursor and image digests in the host's private *delivery* ledger,
    not the workers' tree. Advance only after actual delivery and readback.
    No claim, speaker contact or content path is accepted by this interface.
    """
    from ieh_watch0 import read_image
    seen = set(delivered_images)
    if not all(map(issha, seen)):
        raise Usage()
    current = watch(state, goal_id, project_id, previous)
    data = {}
    if not current["changed"] or current["status"] != "observed" or current["goal_status"] != "ACTIVE":
        return current, data
    budget = 32 << 20
    for row in sorted(current["seats"], key=lambda r: r.get("registered_at_ms") or 0, reverse=True):
        image = row.get("image")
        if not image or image["sha256"] in seen or image["sha256"] in data:
            continue
        # Never publish a half-validated set: a changed version requires a new poll.
        if image["bytes"] > budget:
            continue
        content = read_image(state, goal_id, project_id, seat=row["seat"],
                             operation=row["operation_id"] or "parent", version=row["version"],
                             sha256=image["sha256"])
        if sha(content) != image["sha256"] or len(content) != image["bytes"]:
            raise ValueError("stage_changed")
        data[image["sha256"]] = content
        budget -= len(content)
    after = watch(state, goal_id, project_id, current["update_sha256"])
    if after["changed"]:
        raise ValueError("stage_changed")
    return current, data


def main(argv=None):
    p = Parser(prog="ieh-dot0", description=__doc__, allow_abbrev=False)
    subs = p.add_subparsers(dest="command", required=True)
    subs.add_parser("policy", allow_abbrev=False)
    w = subs.add_parser("watch", allow_abbrev=False)
    a = subs.add_parser("fault-audit", allow_abbrev=False)
    for entry in (w, a):
        for opt in ("state", "goal-id", "project-id"):
            entry.add_argument("--" + opt, action=Once, required=True)
    w.add_argument("--previous", action=Once)
    a.add_argument("--expected-epoch", action=Once, required=True)
    for verb in ("restart-local", "restart-local-status"):
        pane = subs.add_parser(verb, allow_abbrev=False)
        pane.add_argument("--recovery-grant", type=Path, action=Once, required=True)
    try:
        o = p.parse_args(argv)
        if o.command == "policy":
            result = policy()
        elif o.command == "fault-audit":
            result = fault_audit(o.state, o.goal_id, o.project_id, o.expected_epoch)
        elif o.command in ("restart-local", "restart-local-status"):
            from ieh_parent6_local_recovery import request_once
            result = request_once(o.recovery_grant, observe=o.command == "restart-local-status")
        else:
            result = watch(o.state, o.goal_id, o.project_id, o.previous)
        code = 0 if result["status"] in ("policy", "observed", "fault_audit_observed",
                                          "restarted", "no_recorded_attempt") else 4
    except Exception as exc:
        result = dict(schema="ieh.dot0/v1", status="unverified", worker_contacts=0,
                      changed=False, automatic_dispatch=False, read_only=True)
        code = 2 if isinstance(exc, Usage) else 4
    print(canonical(result).decode("ascii"))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
