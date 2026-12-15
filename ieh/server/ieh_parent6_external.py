"""Owner/worker command line for the no-plugin, no-model Parent 6 external pull lane."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import hmac
import os
from pathlib import Path
import re
import secrets
import select
import stat
import sys
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from ieh_goal_user_entry import GoalInputError
from ieh_loop_witness import artifacts, check_spec, observe
from ieh_parent6_continue import CHILDREN, canonical, digest, ident, saved_goal, sha
from ieh_support import IEHError, loads

SCHEMA = "ieh.parent6-external-cli/v1"
RULES = "ieh.parent6-external-rules/v1"
TOKEN = "ieh.parent6-external-token/v1"
TICKET = "ieh.parent6-external-claim/v1"
DB = "ieh-parent6-external.sqlite3"
SPOOL = "ieh-parent6-external-artifacts"
SOURCE = "external_pull"
MAX_RULES = 64 * 1024
MAX_RESULT = 90_000
MAX_SECRET = 4096
OP_ID = re.compile(r"[a-f0-9]{32}\Z")
FLAGS = os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
PARENT_ACTIONS = {"setup", "assign", "offer", "revoke", "accept", "pause", "resume", "cancel"}
WORKER_ACTIONS = {"claim", "started", "submit", "result"}
KEYS = ("goal_id", "project_id", "seat", "worker_id", "binding_id")


class ExternalError(ValueError):
    pass


def need(ok, code):
    if not ok:
        raise ExternalError(code)


def positive(v):
    return type(v) is int and v >= 1


def isop(value):
    return type(value) is str and OP_ID.fullmatch(value) is not None


def now_ms():
    return time.time_ns() // 1_000_000


@contextmanager
def private_dir(path):
    p = Path(path)
    need(p.is_absolute() and len(p.parts) > 1 and ".." not in p.parts,
         "absolute_private_directory_required")
    d = os.open("/", os.O_RDONLY | os.O_DIRECTORY | FLAGS)
    try:
        for name in p.parts[1:]:
            child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | FLAGS, dir_fd=d)
            os.close(d)
            d = child
        s = os.fstat(d)
        need(s.st_uid == os.geteuid() and stat.S_IMODE(s.st_mode) == 0o700,
             "private_directory_must_be_0700")
        yield d
    finally:
        os.close(d)


def priv_regular(st):
    return (stat.S_ISREG(st.st_mode) and st.st_uid == os.geteuid() and st.st_nlink == 1
            and stat.S_IMODE(st.st_mode) == 0o600)


def read_file(path, limit):
    p = Path(path)
    need(p.is_absolute() and ".." not in p.parts, "absolute_private_file_required")
    with private_dir(p.parent) as d:
        fd = os.open(p.name, os.O_RDONLY | FLAGS, dir_fd=d)
        with os.fdopen(fd, "rb") as f:
            first = os.fstat(f.fileno())
            need(priv_regular(first) and 0 < first.st_size <= limit,
                 "private_bounded_file_must_be_0600")
            raw = f.read(limit+1)
            last = os.fstat(f.fileno())
            need(len(raw) == first.st_size == last.st_size
                 and first.st_mtime_ns == last.st_mtime_ns and first.st_ctime_ns == last.st_ctime_ns,
                 "private_file_changed")
    return raw


def _bounded_fd(fd, limit):
    need(type(fd) is int and fd >= 3, "explicit_inherited_private_fd_required")
    info = os.fstat(fd)
    need(stat.S_ISFIFO(info.st_mode) or priv_regular(info), "private_pipe_or_0600_file_fd_required")
    if priv_regular(info):
        raw = os.pread(fd, limit+1, 0)
        last = os.fstat(fd)
        need(0 < len(raw) == info.st_size == last.st_size <= limit
             and info.st_mtime_ns == last.st_mtime_ns and info.st_ctime_ns == last.st_ctime_ns,
             "invalid_or_changed_private_file_fd")
        return raw
    raw = bytearray()
    deadline = time.monotonic() + 5
    while len(raw) <= limit:
        wait = deadline - time.monotonic()
        need(wait > 0 and bool(select.select([fd], [], [], wait)[0]), "capability_fd_incomplete")
        b = os.read(fd, limit+1-len(raw))
        if not b:
            break
        raw.extend(b)
    need(0 < len(raw) <= limit, "invalid_bounded_capability")
    return bytes(raw)


def _atomic(path, raw, *, replace=False):
    p = Path(path)
    with private_dir(p.parent) as d:
        tmp = ".ieh-external-stage-" + secrets.token_hex(12)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | FLAGS, 0o600, dir_fd=d)
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(raw)
                out.flush()
                os.fsync(out.fileno())
            if replace:
                try:
                    before = os.stat(p.name, dir_fd=d, follow_symlinks=False)
                except FileNotFoundError:
                    before = None
                need(before is None or priv_regular(before), "unsafe_ticket_destination")
                os.replace(tmp, p.name, src_dir_fd=d, dst_dir_fd=d)
            else:
                os.link(tmp, p.name, src_dir_fd=d, dst_dir_fd=d, follow_symlinks=False)
                os.unlink(tmp, dir_fd=d)
            os.fsync(d)
        finally:
            try:
                os.unlink(tmp, dir_fd=d)
            except FileNotFoundError:
                pass


@contextmanager
def _ticket_lock(path):
    p = Path(path)
    with private_dir(p.parent) as d:
        f = os.open(p.name + ".lock", os.O_RDWR | os.O_CREAT | FLAGS, 0o600, dir_fd=d)
        try:
            need(priv_regular(os.fstat(f)), "private_ticket_lock_required")
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ExternalError("worker_ticket_busy") from None
            yield
        finally:
            os.close(f)


def outside(path, state):
    p = Path(path)
    need(p.is_absolute() and ".." not in p.parts and p != state and state not in p.parents,
         "capability_file_must_be_outside_shared_state")
    with private_dir(p.parent):
        pass
    return p


def parent_secret(args):
    if args.parent_key_fd is not None:
        raw = _bounded_fd(args.parent_key_fd, 129)
    else:
        raw = read_file(outside(args.parent_key_file, args.state), 129)
    try:
        key = raw.decode("ascii").removesuffix("\n")
    except UnicodeError:
        key = ""
    need(digest(key), "parent_capability_must_be_64_lowercase_hex")
    return key


def valid_token(value):
    need(type(value) is dict and set(value) == {"schema", "worker_grant", *KEYS}
         and value["schema"] == TOKEN and digest(value["goal_id"]) and digest(value["project_id"])
         and type(value["seat"]) is int and value["seat"] in CHILDREN and ident(value["worker_id"])
         and ident(value["binding_id"]) and digest(value["worker_grant"]), "invalid_worker_grant_file")
    return value


def get_token(args):
    raw = (_bounded_fd(args.token_fd, MAX_SECRET) if args.token_fd is not None
           else read_file(outside(args.token_file, args.state), MAX_SECRET))
    return valid_token(loads(raw, MAX_SECRET, "invalid_worker_grant_file"))


def scope(token):
    return {k: token[k] for k in KEYS}


def args_for(token):
    return {k: token[k] for k in (*KEYS, "worker_grant")}


def valid_ticket(value, token, op_id=None):
    need(type(value) is dict and set(value) == {"schema", "scope", "operation_id", "round", "goal_epoch",
                                              "request_id", "claim_ticket", "phase"}
         and value["schema"] == TICKET and value["scope"] == scope(token)
         and isop(value["operation_id"]) and (op_id is None or op_id == value["operation_id"])
         and positive(value["round"]) and positive(value["goal_epoch"]) and ident(value["request_id"])
         and digest(value["claim_ticket"]) and value["phase"] in ("prepared", "claimed"),
         "invalid_claim_ticket_file")
    return value


def get_ticket(path, token, op_id=None):
    r = valid_ticket(loads(read_file(path, MAX_SECRET), MAX_SECRET, "invalid_claim_ticket_file"), token, op_id)
    need(r["phase"] == "claimed", "claim_delivery_not_confirmed_do_not_replay")
    return r


def claim_path(args):
    p = args.claim_file
    if p is None and args.token_file is not None:
        p = Path(args.token_file).with_name(Path(args.token_file).name + ".claim")
    need(p is not None, "explicit_claim_file_required_for_fd_grant")
    p = outside(p, args.state)
    need(args.token_file is None or p not in (Path(args.token_file),
            Path(str(args.token_file) + ".lock")), "claim_path_must_not_replace_worker_grant")
    return p


def utf8_data(value):
    # The JSON wire format may carry escaped lone surrogates. Reject these
    # before hashing or rule evaluation so the same bytes always verify.
    import json
    try:
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8", "strict")
    except (UnicodeError, ValueError, TypeError):
        raise ExternalError("invalid_utf8_data") from None


def rule_spec(rules, goal):
    need(type(rules) is dict and set(rules) == {"schema", "artifacts", "checks"}
         and rules["schema"] == RULES and len(canonical(rules)) <= MAX_RULES,
         "invalid_frozen_public_rules")
    utf8_data(rules)
    # Only the data-only operator allowlist in check_spec is accepted. No
    # executable, template evaluation, command, regex or path lookup.
    return check_spec({"goal": goal, "context": "", "artifacts": rules["artifacts"],
                       "checks": rules["checks"], "holdout": []})


def validated_submission(value, spec=None):
    need(type(value) is dict and set(value) == {"reply", "artifacts"} and type(value["reply"]) is str
         and bool(value["reply"].strip()) and len(canonical(value["reply"])) <= 3200
         and type(value["artifacts"]) is dict and len(canonical(value)) <= MAX_RESULT,
         "invalid_bounded_artifact_submission")
    utf8_data(value)
    allowed = spec["artifacts"] if spec is not None else tuple(value["artifacts"])
    artifacts(value["artifacts"], allowed)
    return value


def _check_outcome(frozen_rules, submission):
    s = rule_spec(frozen_rules, "Frozen external Goal public acceptance")
    validated_submission(submission, s)
    report = observe(s, submission["artifacts"])
    outcome = {
        "schema": "ieh.parent6-external-rule-evidence/v1",
        "rules_sha256": sha(canonical(frozen_rules)),
        "artifact_sha256": sha(canonical(submission["artifacts"])),
        "passed": report["passed"], "failed_checks": report["failed"],
        "missing_artifacts": report["missing_artifacts"],
    }
    evidence = {"verdict": "MET" if report["passed"] else "UNMET",
                "evidence_sha256": sha(canonical(outcome))}
    return evidence, {"failed_checks": report["failed"], "missing_artifacts": report["missing_artifacts"]}


def evaluate(frozen_rules, submission):
    """Fixed data-only callback, never selected by artifact/worker input."""
    return _check_outcome(frozen_rules, submission)[0]


def _project_identity(state, goal_id):
    with private_dir(state) as d:
        info = os.fstat(d)
        return sha(canonical(["ieh-parent6-external-project/v1", goal_id, info.st_dev, info.st_ino]))


def _parent_goal(state):
    goal_id, goal_text = saved_goal()
    need(digest(goal_id), "no_current_saved_goal")
    return goal_id, goal_text, _project_identity(state, goal_id)


def _open(state, *, create=False):
    # All executable entry points reuse the governed file-backed ledger,
    # including its evidence review and linked-work scope checks.
    from ieh_parent6_reconcile import ReconciledParent6State

    p = state / DB
    if create:
        with private_dir(state) as d:
            for name in ("ieh-modes.json", "ieh-modes.lock", "ieh-provider-loop.json",
                         "ieh-owned-windows.sqlite3", "ieh-seats.sqlite3"):
                try:
                    os.stat(name, dir_fd=d, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                raise ExternalError("external_goal_requires_dedicated_state")
    if not create:
        with private_dir(state) as d:
            need(priv_regular(os.stat(p.name, dir_fd=d, follow_symlinks=False)),
                 "private_external_state_unavailable")
    return ReconciledParent6State(p, evaluate=evaluate)


def _spool_path(state, op_id, payload_sha256):
    need(isop(op_id) and digest(payload_sha256), "invalid_artifact_scope")
    return state / SPOOL / (op_id + "." + payload_sha256 + ".json")


def _store_artifacts(state, op_id, submission):
    raw = canonical(submission)
    body_sha = sha(raw)
    with private_dir(state) as d:
        try:
            os.mkdir(SPOOL, 0o700, dir_fd=d)
            os.fsync(d)
        except FileExistsError:
            pass
    path = _spool_path(state, op_id, body_sha)
    try:
        _atomic(path, raw)
    except FileExistsError:
        need(hmac.compare_digest(read_file(path, MAX_RESULT), raw), "local_artifact_digest_mismatch")
    return body_sha


def response(status, **details):
    return {"schema": SCHEMA, "source": SOURCE, "status": status, "native_host_connected": False,
            "background_wake": False, **details}


def brief(op):
    if type(op) is not dict:
        return None
    return {k: op[k] for k in ("operation_id", "round", "status", "authorization", "goal_epoch",
                               "dispatch_state", "started_at_ms", "terminal_at_ms", "terminal_kind",
                               "needs_reconciliation", "last_kind", "started_source", "terminal_source")
            if k in op}


def _snap(state, goal_id, project, parent):
    return state.snapshot(goal_id, project_id=project, parent_authority=parent)


def _row(snap, seat):
    workers = snap.get("workers")
    need(type(workers) is list, "owner_scope_unavailable")
    rows = [r for r in workers if type(r) is dict and r.get("seat") == seat]
    need(len(rows) == 1, "owner_scope_unavailable")
    return rows[0]


def _poll(state, token):
    p = state.poll(**args_for(token))
    need(type(p) is dict and all(p.get(k) == token[k] for k in KEYS), "worker_scope_mismatch")
    return p


def _ensure_grant_file(path, token_info):
    try:
        token = valid_token(loads(read_file(path, MAX_SECRET), MAX_SECRET, "invalid_worker_grant_file"))
        need(scope(token) == token_info, "worker_grant_destination_conflict")
        return token
    except FileNotFoundError:
        token = {**token_info, "schema": TOKEN, "worker_grant": secrets.token_hex(32)}
        _atomic(path, canonical(token))
        return token


def _confirm_current_goal(goal_id):
    current, _ = saved_goal()
    need(current == goal_id, "saved_goal_changed")


def _parent(args):
    parent = parent_secret(args)
    goal, text, project = _parent_goal(args.state)
    st = _open(args.state, create=args.action == "setup")
    action = args.action
    base = {"goal_id": goal, "project_id": project, "parent_authority": parent}
    if action == "setup":
        rules = None
        if args.rules is not None:
            rules = loads(read_file(args.rules, MAX_RULES), MAX_RULES, "invalid_public_rules_json")
            rule_spec(rules, text)
        _confirm_current_goal(goal)
        st.initialize(goal, text, project_id=project, goal_text_sha256=goal, parent_authority=parent, rules=rules)
        view = _snap(st, goal, project, parent)
        return response("setup_ready" if view.get("rules_sha256") else "pending_owner_rules",
                        goal_id=goal, project_id=project, rules_sha256=view.get("rules_sha256"),
                        goal_status=view.get("status"), parent_seat=6, children=list(CHILDREN))
    view = _snap(st, goal, project, parent)
    epoch = view.get("goal_epoch")
    need(positive(epoch), "invalid_parent_goal_epoch")
    if action == "status":
        return response("parent_status", goal_id=goal, project_id=project, goal_status=view.get("status"),
                        goal_epoch=epoch, rules_sha256=view.get("rules_sha256"),
                        workers=[{"seat": seat, "operation": brief(_row(view, seat).get("operation"))}
                                 for seat in CHILDREN])
    _confirm_current_goal(goal)
    if action == "assign":
        rules_sha = view.get("rules_sha256")
        need(view.get("status") == "ACTIVE", "goal_not_active")
        need(digest(rules_sha), "pending_owner_rules")
        path = outside(args.token_out, args.state)
        if args.parent_key_file is not None:
            need(path != Path(args.parent_key_file), "parent_capability_cannot_be_worker_grant")
        need(ident(args.worker) and ident(args.binding), "explicit_worker_and_binding_required")
        token = _ensure_grant_file(path, dict(goal_id=goal, project_id=project, seat=args.seat,
                                               worker_id=args.worker, binding_id=args.binding))
        st.grant_worker(**base, seat=args.seat, worker_id=args.worker, binding_id=args.binding,
                        worker_grant=token["worker_grant"], continuation_rule_sha256=rules_sha)
        p = _poll(st, token)
        op = p.get("operation")
        if op is None:
            f = _snap(st, goal, project, parent)
            row = _row(f, args.seat)
            need(f.get("goal_epoch") == epoch and row.get("binding_id") == args.binding,
                 "binding_or_goal_epoch_changed")
            n = row.get("next_round")
            prev = row.get("operation")
            if (type(prev) is dict and prev.get("verdict") in ("MET", "UNMET", "UNEVALUATED")
                    and (prev.get("binding_id"), prev.get("worker_generation"))
                        != (row.get("binding_id"), row.get("worker_generation"))):
                # Rebinding can enroll a grant, not turn a prior worker's
                # evaluated output into implied authority to issue work.
                return response("worker_granted", goal_id=goal, project_id=project, seat=args.seat,
                                operation=None, token_written=True, scope_requires_parent_review=True)
            previous_id = prev.get("operation_id") if type(prev) is dict else None
            need(positive(n) and (n == 1 or isop(previous_id)), "exact_previous_round_required")
            rid = "external-initial-" + sha(canonical([goal, project, args.seat, args.binding, epoch, n, previous_id]))
            op = st.offer_round(**base, seat=args.seat, binding_id=args.binding, expected_round=n,
                                request_id=rid, expected_epoch=epoch, after_operation_id=previous_id)
        return response("worker_granted", goal_id=goal, project_id=project, seat=args.seat,
                        operation=brief(op), token_written=True)
    if action in ("pause", "resume", "cancel"):
        out = getattr(st, action)(**base, expected_epoch=epoch)
        return response("control_recorded", goal_id=goal, goal_status=out.get("status"))
    row = _row(view, args.seat)
    if action == "revoke":
        binding = row.get("binding_id")
        generation = row.get("worker_generation")
        need(ident(binding) and positive(generation), "worker_has_no_current_binding")
        st.revoke_worker(**base, seat=args.seat, binding_id=binding, expected_epoch=epoch,
                         expected_generation=generation)
        return response("worker_revoked", goal_id=goal, seat=args.seat)
    if action == "offer":
        need(view.get("status") == "ACTIVE" and digest(view.get("rules_sha256")),
             "active_goal_with_frozen_rules_required")
        current = row.get("operation")
        binding = row.get("binding_id")
        need(type(current) is dict and isop(args.after) and current.get("operation_id") == args.after
             and ident(binding) and current.get("binding_id") == binding and row.get("grant_status") == "ACTIVE"
             and positive(current.get("round")), "current_closed_operation_required")
        safely_stopped = (current.get("status") == "INTERRUPTED"
                          and (current.get("dispatch_state") == "UNCLAIMED"
                               or ident(current.get("reconciliation_receipt_id"))))
        reviewed_unmet = (current.get("status") == "SUCCEEDED" and current.get("verdict") == "UNMET"
                          and current.get("terminal_source") == SOURCE
                          and digest(current.get("verdict_evidence_sha256")))
        need(current.get("needs_reconciliation") is False and (safely_stopped or reviewed_unmet),
             "previous_attempt_not_safe_to_replace")
        n = current["round"] + 1
        review = args.review_verdict_sha256
        need((digest(review) and review == current.get("verdict_evidence_sha256")) if reviewed_unmet
             else review is None, "parent6_exact_unmet_review_required")
        rid = "external-parent-offer-" + sha(canonical([goal, project, args.seat, binding, epoch, n, args.after, review]))
        out = st.offer_round(**base, seat=args.seat, binding_id=binding, expected_round=n, request_id=rid,
                             expected_epoch=epoch, after_operation_id=args.after, review_verdict_sha256=review)
        return response("work_offered", goal_id=goal, seat=args.seat, operation=brief(out))
    if action == "accept":
        op = row.get("operation")
        need(type(op) is dict and op.get("operation_id") == args.operation,
             "current_verified_operation_required")
        out = st.accept(**base, expected_epoch=epoch, seat=args.seat, binding_id=row.get("binding_id"),
                        after_operation_id=args.operation, terminal_receipt_id=op.get("terminal_receipt_id"))
        return response("goal_accepted" if out.get("status") == "ACCEPTED" else "acceptance_not_committed",
                        goal_id=goal, goal_status=out.get("status"), operation_id=args.operation)
    raise ExternalError("unknown_parent_action")


def _worker_claim(st, token, path):
    with _ticket_lock(path):
        p = _poll(st, token)
        op = p.get("operation")
        if p.get("status") != "ACTIVE":
            return response("goal_not_active", goal_status=p.get("status"), request=None)
        rules = p.get("rules")
        if rules is None:
            return response("pending_owner_rules", request=None)
        spec = rule_spec(rules, p.get("goal_text"))
        rules_sha = sha(canonical(rules))
        need(p.get("rules_sha256") == rules_sha and p.get("continuation_rule_sha256") == rules_sha,
             "worker_public_rules_unverified")
        if type(op) is not dict or op.get("status") != "AUTHORIZED":
            status = ("needs_parent_review" if type(op) is dict and op.get("needs_parent_review") is True
                      else "no_new_operation")
            return response(status, operation=brief(op), request=None)
        if op.get("dispatch_state") == "ATTEMPTED":
            return response("already_attempted", operation=brief(op), request=None)
        need(op.get("dispatch_state") == "UNCLAIMED" and op.get("goal_epoch") == p.get("goal_epoch"),
             "current_unclaimed_operation_required")
        t = valid_ticket({"schema": TICKET, "scope": scope(token), "operation_id": op.get("operation_id"),
             "round": op.get("round"), "goal_epoch": op.get("goal_epoch"), "request_id": op.get("request_id"),
             "claim_ticket": secrets.token_hex(32), "phase": "prepared"}, token)
        # Never clobber a different worker's ticket under a caller-specified path.
        try:
            prior = loads(read_file(path, MAX_SECRET), MAX_SECRET, "invalid_claim_ticket_file")
            valid_ticket(prior, token)
        except FileNotFoundError:
            pass
        _atomic(path, canonical(t), replace=True)
        result = st.claim(**args_for(token), round=t["round"], operation_id=t["operation_id"],
                          request_id=t["request_id"], expected_epoch=t["goal_epoch"],
                          claim_ticket=t["claim_ticket"])
        if result.get("disposition") != "claimed":
            return response("already_attempted", operation=brief(op), request=None)
        _atomic(path, canonical({**t, "phase": "claimed"}), replace=True)
        return response("claimed", request={"goal_id": token["goal_id"], "project_id": token["project_id"],
                           "seat": token["seat"], "goal": spec["goal"], "round": t["round"],
                           "operation_id": t["operation_id"], "rules_sha256": rules_sha,
                           "artifacts": spec["artifacts"], "checks": spec["checks"],
                           "after_operation_id": op.get("after_operation_id"),
                           "after_operation_round": t["round"]-1 if op.get("after_operation_id") else None})


def _worker_result(st, token, args):
    operation = args.operation
    need(isop(operation) and positive(args.round), "exact_result_operation_and_round_required")
    result = st.result(**args_for(token), round=args.round, operation_id=operation)
    need(type(result) is dict, "exact_worker_result_unavailable")
    payload_hash = result.get("submission_sha256")
    if args.restore_from is not None:
        need(digest(payload_hash), "no_committed_digest_for_artifact_restore")
        raw = (sys.stdin.buffer.read(MAX_RESULT+1) if args.restore_from == "-"
               else read_file(args.restore_from, MAX_RESULT))
        candidate = validated_submission(loads(raw, MAX_RESULT, "invalid_artifact_submission"))
        need(hmac.compare_digest(sha(canonical(candidate)), payload_hash), "restore_digest_mismatch")
        _store_artifacts(args.state, operation, candidate)
    output = response("result" if digest(payload_hash) else "result_not_available",
                      operation=brief(result.get("operation")), operation_id=operation, round=args.round,
                      submission_sha256=payload_hash if digest(payload_hash) else None,
                      verdict=result.get("verdict"), verdict_evidence_sha256=result.get("verdict_evidence_sha256"))
    if digest(payload_hash) and (args.artifacts or args.restore_from is not None):
        try:
            raw = read_file(_spool_path(args.state, operation, payload_hash), MAX_RESULT)
        except FileNotFoundError:
            return {**output, "status": "committed_artifacts_not_published",
                    "restore_requires_exact_committed_digest": True}
        need(hmac.compare_digest(sha(raw), payload_hash), "local_artifact_digest_mismatch")
        output["submission"] = validated_submission(loads(raw, MAX_RESULT, "invalid_artifact_submission"))
    return output


def _worker(args):
    token = get_token(args)
    need(_project_identity(args.state, token["goal_id"]) == token["project_id"],
         "worker_grant_not_for_this_private_volume")
    st = _open(args.state)
    if args.action == "status":
        p = _poll(st, token)
        return response("worker_status", goal_id=token["goal_id"], seat=token["seat"],
                        goal_status=p.get("status"), rules_sha256=p.get("rules_sha256"),
                        operation=brief(p.get("operation")))
    if args.action == "result":
        return _worker_result(st, token, args)
    path = claim_path(args)
    if args.action == "claim":
        return _worker_claim(st, token, path)
    need(isop(args.operation), "exact_operation_required")
    with _ticket_lock(path):
        t = get_ticket(path, token, args.operation)
        p = _poll(st, token)
        op = p.get("operation")
        need(p.get("status") == "ACTIVE" and type(op) is dict and op.get("operation_id") == args.operation
             and op.get("round") == t["round"] and p.get("goal_epoch") == t["goal_epoch"],
             "operation_not_current_query_result")
        base = {**args_for(token), "round": t["round"], "operation_id": t["operation_id"],
                "expected_epoch": t["goal_epoch"], "claim_ticket": t["claim_ticket"]}
        if args.action == "started":
            if op.get("status") == "STARTED":
                return response("already_started", operation=brief(op))
            observed = now_ms()
            evidence = sha(canonical([SOURCE, "STARTED", scope(token), t["operation_id"], t["round"], t["goal_epoch"]]))
            receipt = st.record_worker_receipt(**base, receipt_id="external-started-" + evidence,
                       sequence=1, kind="STARTED", evidence_sha256=evidence, observed_at_ms=observed)
            return response("started", operation=brief(receipt))
        if args.action == "submit":
            need(op.get("status") == "STARTED", "trusted_worker_started_required")
            rules = p.get("rules")
            spec = rule_spec(rules, p.get("goal_text"))
            pinned = sha(canonical(rules))
            need(p.get("rules_sha256") == pinned and p.get("continuation_rule_sha256") == pinned,
                 "worker_public_rules_unverified")
            raw = (sys.stdin.buffer.read(MAX_RESULT+1) if args.result == "-"
                   else read_file(args.result, MAX_RESULT))
            submission = validated_submission(loads(raw, MAX_RESULT, "invalid_artifact_submission"), spec)
            body_sha = sha(canonical(submission))
            result = st.submit_worker_result(**base, submission=submission)
            need(result.get("submission_sha256") == body_sha, "stored_result_digest_mismatch")
            # The state has already authenticated the exact ticket and atomically
            # recorded the verdict. Until that point, touch no shared spool.
            body_ready = True
            try:
                _store_artifacts(args.state, args.operation, submission)
            except (OSError, ExternalError, IEHError):
                # The verdict still committed. Recover this exact body by
                # result --restore-from; never rerun or resubmit the operation.
                body_ready = False
            expected, feedback = _check_outcome(rules, submission)
            if (result.get("verdict") != expected["verdict"]
                    or result.get("verdict_evidence_sha256") != expected["evidence_sha256"]):
                feedback = None  # Never show uncommitted or mismatched evidence.
            return response("submission_recorded" if body_ready else "committed_artifacts_not_published",
                            goal_id=token["goal_id"], seat=token["seat"], artifacts_published=body_ready,
                            submission_sha256=body_sha, operation=brief(result.get("operation")),
                            verdict=result.get("verdict"), verdict_evidence_sha256=result.get("verdict_evidence_sha256"),
                            feedback=feedback, next_operation=brief(result.get("next_operation")),
                            needs_parent_review=result.get("needs_parent_review") is True,
                            disposition=result.get("disposition"))
    raise ExternalError("unknown_worker_action")


class Parser(argparse.ArgumentParser):
    def error(self, _reason):
        raise ExternalError("invalid_cli_arguments")


def _parser():
    p = Parser(prog="ieh-parent6-external", allow_abbrev=False,
               description="Parent 6 owner/worker local external pull. No network, model or native host.")
    p.add_argument("--state", required=True, type=Path, help="absolute existing 0700 dedicated state directory")
    parent = p.add_mutually_exclusive_group()
    parent.add_argument("--parent-key-fd", type=int, help="parent only; inherited pipe or authorized 0600 file FD")
    parent.add_argument("--parent-key-file", type=Path, help="parent only; independent private 0600 capability")
    worker = p.add_mutually_exclusive_group()
    worker.add_argument("--token-file", type=Path, help="worker-only grant file issued by parent")
    worker.add_argument("--token-fd", type=int, help="worker-only grant on an inherited private FD")
    p.add_argument("--claim-file", type=Path, help="private worker claim file; default TOKEN_FILE.claim")
    commands = p.add_subparsers(dest="action", required=True)
    setup = commands.add_parser("setup", allow_abbrev=False)
    setup.add_argument("--rules", type=Path, help="owner-provided bounded public rule JSON, fixed once")
    assign = commands.add_parser("assign", allow_abbrev=False)
    assign.add_argument("--seat", required=True, type=int, choices=CHILDREN)
    assign.add_argument("--worker", required=True)
    assign.add_argument("--binding", required=True)
    assign.add_argument("--token-out", required=True, type=Path)
    offer = commands.add_parser("offer", allow_abbrev=False, help="explicit parent review after a safe closed operation")
    offer.add_argument("--seat", required=True, type=int, choices=CHILDREN)
    offer.add_argument("--after", required=True, help="exact safely closed predecessor operation")
    offer.add_argument("--review-verdict-sha256",
                       help="parent 6 only: explicitly review the exact UNMET evidence before retrying")
    revoke = commands.add_parser("revoke", allow_abbrev=False)
    revoke.add_argument("--seat", required=True, type=int, choices=CHILDREN)
    accept = commands.add_parser("accept", allow_abbrev=False)
    accept.add_argument("--seat", required=True, type=int, choices=CHILDREN)
    accept.add_argument("--operation", required=True)
    for a in ("status", "pause", "resume", "cancel", "claim"):
        commands.add_parser(a, allow_abbrev=False)
    started = commands.add_parser("started", allow_abbrev=False)
    started.add_argument("--operation", required=True)
    submit = commands.add_parser("submit", allow_abbrev=False)
    submit.add_argument("--operation", required=True)
    submit.add_argument("--result", required=True, help="exact private JSON file or standard input")
    result = commands.add_parser("result", allow_abbrev=False)
    result.add_argument("--operation", required=True)
    result.add_argument("--round", required=True, type=int)
    retrieval = result.add_mutually_exclusive_group()
    retrieval.add_argument("--artifacts", action="store_true", help="read exact verified local artifact body")
    retrieval.add_argument("--restore-from", help="recover an already-committed exact JSON body from file or stdin")
    return p


def main(argv=None):
    # Legacy direct Python launch uses the same governed CLI, never a second
    # router. Import only here so the shared protocol module has no cycle.
    from ieh_parent6_external_entry import main as governed_main
    return governed_main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
