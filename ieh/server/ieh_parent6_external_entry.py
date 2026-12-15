"""Versioned CLI adapter; original external protocol and Training source stay frozen."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import ieh_parent6_external as legacy
from ieh_parent6_reconcile import ReconciledParent6State
from ieh_parent6_successor import WORK_MAX

need, response = legacy.need, legacy.response


def _open(path, *, read_only=False):
    with legacy.private_dir(path) as d:
        need(legacy.priv_regular(os.stat(legacy.DB, dir_fd=d, follow_symlinks=False)),
             "private_external_state_unavailable")
    return ReconciledParent6State(path/legacy.DB, evaluate=legacy.evaluate, read_only=read_only)


def _brief(op):
    out = legacy.brief(op)
    if out is not None and op.get("work") is not None:
        out["work"] = op["work"]
    return out


def _parent(args):
    if args.action not in ("offer", "offer-successor", "status", "reconcile", "accept"):
        return legacy._parent(args)
    parent = legacy.parent_secret(args)
    goal_id, _, project = legacy._parent_goal(args.state)
    st = _open(args.state, read_only=args.action in ("status", "reconcile"))
    base = {"goal_id":goal_id, "project_id":project, "parent_authority":parent}
    if args.action == "reconcile":
        need((goal_id, project) == (args.goal_id, args.project_id), "reconciliation_scope_mismatch")
        return response("reconciliation_observed", **st.reconcile(**base, expected_epoch=args.expected_epoch))
    if args.action == "offer-successor":
        need(legacy.digest(args.goal_id) and legacy.digest(args.project_id)
             and (goal_id,project) == (args.goal_id,args.project_id), "successor_cli_scope_mismatch")
        need(legacy.digest(args.work_sha256), "exact_successor_work_file_digest_required")
        raw = legacy.read_file(legacy.outside(args.work,args.state),WORK_MAX)
        need(legacy.sha(raw) == args.work_sha256, "successor_work_file_digest_mismatch")
        work = legacy.loads(raw,WORK_MAX,"invalid_successor_work")
        legacy._confirm_current_goal(goal_id)
        out = st.offer_successor(**base, seat=args.seat, binding_id=args.binding, expected_epoch=args.expected_epoch,
                 after_operation_id=args.after, verdict_evidence_sha256=args.verdict_evidence_sha256, work=work)
        return response("successor_offered", goal_id=goal_id, project_id=project, seat=args.seat,
                         disposition=out["disposition"], operation=_brief(out["operation"]), work=out["work"])
    view = st.status_view(**base) if args.action == "status" else st.snapshot(**base)
    epoch = view.get("goal_epoch")
    need(legacy.positive(epoch), "invalid_parent_goal_epoch")
    if args.action == "status":
        return response("parent_status", goal_id=goal_id, project_id=project, goal_status=view.get("status"),
                        goal_epoch=epoch, rules_sha256=view.get("rules_sha256"),
                        workers=[{"seat": row["seat"], "operation": _brief(row["operation"]), **row["activity"]}
                                 for row in view["workers"] if row["seat"] in legacy.CHILDREN])
    legacy._confirm_current_goal(goal_id)
    row = legacy._row(view,args.seat)
    need(view.get("status") == "ACTIVE" and legacy.digest(view.get("rules_sha256")),
         "active_goal_with_frozen_rules_required")
    current, binding = row.get("operation"), row.get("binding_id")
    if args.action == "accept":
        need(type(current) is dict and current.get("operation_id") == args.operation,
             "current_verified_operation_required")
        out = st.accept(**base, expected_epoch=epoch, seat=args.seat, binding_id=binding,
                        after_operation_id=args.operation, terminal_receipt_id=current.get("terminal_receipt_id"),
                        verdict_evidence_sha256=current.get("verdict_evidence_sha256"),
                        reconciliation_sha256=args.reconciliation_sha256)
        return response("goal_accepted" if out.get("status") == "ACCEPTED" else "acceptance_not_committed",
                        goal_id=goal_id, goal_status=out.get("status"), operation_id=args.operation)
    need(type(current) is dict and legacy.isop(args.after) and current.get("operation_id") == args.after
         and legacy.ident(binding) and current.get("binding_id") == binding and row.get("grant_status") == "ACTIVE"
         and legacy.positive(current.get("round")), "current_closed_operation_required")
    safely_stopped = (current.get("status") == "INTERRUPTED"
                      and (current.get("dispatch_state") == "UNCLAIMED"
                           or legacy.ident(current.get("reconciliation_receipt_id"))))
    reviewed_unmet = (current.get("status") == "SUCCEEDED" and current.get("verdict") == "UNMET"
                      and current.get("terminal_source") == legacy.SOURCE
                      and legacy.digest(current.get("verdict_evidence_sha256")))
    need(current.get("needs_reconciliation") is False and (safely_stopped or reviewed_unmet),
         "previous_attempt_not_safe_to_replace")
    n = current["round"]+1
    review = args.review_verdict_sha256
    need((legacy.digest(review) and review == current.get("verdict_evidence_sha256")) if reviewed_unmet
         else review is None, "parent6_exact_unmet_review_required")
    rid = "external-parent-offer-" + legacy.sha(
        legacy.canonical([goal_id,project,args.seat,binding,epoch,n,args.after,review]))
    out = st.offer_round(**base,seat=args.seat,binding_id=binding,expected_round=n,request_id=rid,
                         expected_epoch=epoch,after_operation_id=args.after,review_verdict_sha256=review)
    return response("work_offered",goal_id=goal_id,seat=args.seat,operation=_brief(out))


class _ExactClaim:
    def __init__(self, state, expected, path, token_file):
        self.paths = [path]
        if token_file is not None and (default := Path(str(token_file) + ".claim")) != path:
            self.paths.append(default)
        self.state, self.expected, self.work = state, expected, None

    def poll(self, *argv, **kw):
        out = self.state.poll(*argv, **kw)
        op = out.get("operation")
        if self.expected is not None:
            need(type(op) is dict and op.get("operation_id") == self.expected, "expected_claim_operation_mismatch")
        # Inside the per-ticket lock: a local reservation can survive
        # a crash even when the SQLite snapshot still looks unclaimed.
        if out.get("can_claim") is True:
            for path in self.paths:
                try:
                    raw = legacy.read_file(path, legacy.MAX_SECRET)
                except FileNotFoundError:
                    continue
                prior = legacy.valid_ticket(legacy.loads(raw, legacy.MAX_SECRET, "invalid_claim_ticket_file"), kw)
                need(prior["operation_id"] != op["operation_id"] and prior["round"] < op["round"]
                     and prior["goal_epoch"] <= op["goal_epoch"], "claim_delivery_not_confirmed_do_not_replay")
        self.work = out.get("work")
        return out

    def claim(self, *argv, **kw):
        if self.expected is not None:
            need(kw.get("operation_id") == self.expected, "expected_claim_operation_mismatch")
        return self.state.claim(*argv, **kw)


class _ResultView:
    def __init__(self, state):
        self.state, self.work = state, None

    def result(self, *argv, **kw):
        out = self.state.result(*argv, **kw)
        self.work = (out.get("operation") or {}).get("work")
        return out


def _worker(args):
    token = legacy.get_token(args)
    need(legacy._project_identity(args.state,token["goal_id"]) == token["project_id"],
         "worker_grant_not_for_this_private_volume")
    state = _open(args.state, read_only=args.action in ("status", "result"))
    if args.action == "status":
        p, activity = state.worker_status(**legacy.args_for(token))
        return response("worker_status", goal_id=token["goal_id"], seat=token["seat"],
                        goal_status=p.get("status"), rules_sha256=p.get("rules_sha256"),
                        operation=_brief(p.get("operation")), **activity)
    if args.action == "result":
        proxy = _ResultView(state)
        out = legacy._worker_result(proxy,token,args)
        if proxy.work is not None and type(out.get("operation")) is dict:
            out["operation"]["work"] = proxy.work
        return out
    path = legacy.claim_path(args)
    if args.action == "claim":
        need(args.expect_operation is None or legacy.isop(args.expect_operation), "invalid_expected_claim_operation")
        proxy = _ExactClaim(state, args.expect_operation, path, args.token_file)
        out = legacy._worker_claim(proxy,token,path)
        if out.get("status") == "claimed" and proxy.work is not None:
            out["request"]["work"] = proxy.work
        return out

    need(legacy.isop(args.operation),"exact_operation_required")
    with legacy._ticket_lock(path):
        ticket = legacy.get_ticket(path,token,args.operation)
        p = legacy._poll(state,token)
        op = p.get("operation")
        need(p.get("status") == "ACTIVE" and type(op) is dict and op.get("operation_id") == args.operation
             and op.get("round") == ticket["round"] and p.get("goal_epoch") == ticket["goal_epoch"],
             "operation_not_current_query_result")
        base = {**legacy.args_for(token),"round":ticket["round"],"operation_id":ticket["operation_id"],
                "expected_epoch":ticket["goal_epoch"],"claim_ticket":ticket["claim_ticket"]}
        if args.action == "started":
            if op.get("status") == "STARTED":
                return response("already_started",operation=_brief(op))
            seed = [legacy.SOURCE,"STARTED",legacy.scope(token),ticket["operation_id"],
                    ticket["round"],ticket["goal_epoch"]]
            if p.get("work") is not None:
                seed.append(p["work"]["work_sha256"])
            evidence = legacy.sha(legacy.canonical(seed))
            receipt = state.record_worker_receipt(**base,receipt_id="external-started-"+evidence,
                         sequence=1,kind="STARTED",evidence_sha256=evidence,observed_at_ms=legacy.now_ms())
            return response("started",operation=_brief(receipt))
        need(args.action=="submit","unknown_worker_action")
        need(op.get("status")=="STARTED","trusted_worker_started_required")
        rules = p.get("rules")
        spec = legacy.rule_spec(rules,p.get("goal_text"))
        pinned = legacy.sha(legacy.canonical(rules))
        need(p.get("rules_sha256")==pinned and p.get("continuation_rule_sha256")==pinned,
             "worker_public_rules_unverified")
        raw = (sys.stdin.buffer.read(legacy.MAX_RESULT+1) if args.result=="-" else
               legacy.read_file(args.result,legacy.MAX_RESULT))
        submission = legacy.validated_submission(legacy.loads(raw,legacy.MAX_RESULT,"invalid_artifact_submission"),spec)
        body_sha = legacy.sha(legacy.canonical(submission))
        result = state.submit_worker_result(**base,submission=submission)
        need(result.get("submission_sha256")==body_sha,"stored_result_digest_mismatch")
        ready=True
        try:
            legacy._store_artifacts(args.state,args.operation,submission)
        except (OSError,legacy.ExternalError,legacy.IEHError):
            ready=False
        expected, feedback = legacy._check_outcome(rules,submission)
        if (result.get("verdict"), result.get("verdict_evidence_sha256")) != (expected["verdict"],expected["evidence_sha256"]):
            feedback=None
        return response("submission_recorded" if ready else "committed_artifacts_not_published",
                        goal_id=token["goal_id"],seat=token["seat"],artifacts_published=ready,
                        submission_sha256=body_sha,operation=_brief(result.get("operation")),
                        verdict=result.get("verdict"),verdict_evidence_sha256=result.get("verdict_evidence_sha256"),
                        feedback=feedback,next_operation=_brief(result.get("next_operation")),
                        needs_parent_review=result.get("needs_parent_review") is True,disposition=result.get("disposition"))


def _parser():
    parser = legacy._parser()
    # The frozen public parser is reused, rather than pasting a second list
    # of legacy flags.
    commands = next(a for a in parser._actions if isinstance(a,argparse._SubParsersAction))
    commands.choices["claim"].add_argument("--expect-operation",help="claim only this exact current operation")
    commands.choices["accept"].add_argument("--reconciliation-sha256",
            help="require this exact all-seat reconciliation, recomputed in the acceptance transaction")
    audit = commands.add_parser("reconcile", allow_abbrev=False,
            help="read-only verification of the original Goal, receipts and committed artifacts; never dispatch")
    audit.add_argument("--goal-id", required=True)
    audit.add_argument("--project-id", required=True)
    audit.add_argument("--expected-epoch", type=int, required=True)
    add = commands.add_parser("offer-successor",allow_abbrev=False,
                              help="authorize one distinct work item after the exact verified MET")
    add.add_argument("--goal-id",required=True)
    add.add_argument("--project-id",required=True)
    add.add_argument("--seat",required=True,type=int,choices=legacy.CHILDREN)
    add.add_argument("--binding",required=True)
    add.add_argument("--expected-epoch",required=True,type=int)
    add.add_argument("--after",required=True)
    add.add_argument("--verdict-evidence-sha256",required=True)
    add.add_argument("--work",required=True,type=Path,help="absolute 0600 data-only work JSON in a private directory")
    add.add_argument("--work-sha256",required=True,help="exact raw file sha256sum")
    return parser


def main(argv=None):
    previous=os.umask(0o077)
    try:
        args = _parser().parse_args(argv)
        parent = args.parent_key_fd is not None or args.parent_key_file is not None
        worker = args.token_fd is not None or args.token_file is not None
        need(parent != worker,"exactly_one_explicit_role_capability_required")
        need((parent and args.action in legacy.PARENT_ACTIONS | {"status","offer-successor","reconcile"} and args.claim_file is None)
             or (worker and args.action in legacy.WORKER_ACTIONS | {"status"}),"action_not_permitted_for_role")
        with legacy.private_dir(args.state):
            pass
        result=(_parent if parent else _worker)(args)
        status=0
    except (legacy.ExternalError,legacy.GoalInputError,legacy.IEHError,OSError,ValueError,RuntimeError,ImportError) as error:
        code = getattr(error,"code",str(error) if type(error) in (legacy.ExternalError,legacy.GoalInputError) else None)
        result=response("denied",reason=code if legacy.ident(code) else "local_external_state_or_path_unavailable")
        status=4
    finally:
        os.umask(previous)
    sys.stdout.buffer.write(legacy.canonical(result)+b"\n")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
