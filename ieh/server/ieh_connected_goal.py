"""First authorized work after connection. Only bind tickets, never execute work.

The calling host must first check the actual parent, its five current children,
the owner's new goal and the exact task-specific acceptance rules. A separate
FD authenticates the current enrolled Parent 6 capability locally. No input
to this adapter proves native Dot identity or supplies the user's consent.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import secrets
import stat
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import ieh_parent6_external as ext
from ieh_connect import Once, Parser, Usage, identity, locked, read_config
from ieh_connect_ledger import dispatch
from ieh_connect_probe import _Probe, _run
from ieh_parent6_external_state import Parent6ExternalState, StateError
from ieh_goal_user_entry import MAX_TEXT, text_intent
from ieh_support import IEHError, canonical, issha, loads, sha

BASE = dict(schema="ieh.connected-goal/v1", native_host_connected=False, automatic_dispatch=False,
            host_identity_verified=False, work_started_by_command=False, redispatch_authorized=False,
            connection_parent_capability_verified=False)


class Halt(Exception):
    pass


def check(ok, reason="work_scope_unconfirmed"):
    if not ok:
        raise Halt(reason)


def cli(argv):
    p = Parser(prog="ieh-connected-goal", description=__doc__, allow_abbrev=False)
    sub = p.add_subparsers(dest="action", required=True).add_parser(
        "open", allow_abbrev=False, help="Parent 6 only: use an accepted external roster with new owner-approved work")
    for opt in ("workspace", "agent", "connection-id", "goal-file", "rules"):
        sub.add_argument("--" + opt, action=Once, required=True)
    sub.add_argument("--connector-parent-key-fd", action=Once, type=int, required=True,
                     help="current original Parent 6 connection capability, private inherited FD")
    return p.parse_args(argv)


def folder(path, *, create=False):
    with ext.private_dir(path.parent) as fd:
        if create:
            try:
                os.mkdir(path.name, 0o700, dir_fd=fd)
                os.fsync(fd)
            except FileExistsError:
                pass
    with ext.private_dir(path) as fd:
        return set(os.listdir(fd))


def pin(path, raw, allow_new):
    try:
        check(ext.read_file(path, len(raw)) == raw, "saved_intent_conflict")
    except FileNotFoundError:
        check(allow_new, "saved_intent_missing")
        ext._atomic(path, raw)
        check(ext.read_file(path, len(raw)) == raw)


def load(path):
    return loads(ext.read_file(path, 16384), 16384, "invalid_task_record")


def verified_team(opts, path, fd):
    conf = read_config(fd, path)
    check(issha(opts.connection_id) and opts.connection_id == conf["connection_id"], "wrong_connection")
    view = dispatch("status", path, conf)
    check(view["status"] == "external_verified" and view["accepted_evidence_verified"] is True
          and view["external_verified_count"] == 6 and not view["pending_seats"], "connection_not_accepted")
    parent = identity(opts.agent)
    check(view["parent"] == parent, "wrong_parent")
    roster = [identity(x["agent"], parent) for x in view["workers"]]
    check(len(set(roster)) == 5 and [x["seat"] for x in view["workers"]] == list(ext.CHILDREN))
    return dict(connection_id=conf["connection_id"], workspace_sha256=conf["workspace_sha256"],
                parent=parent, roster=roster)


def authenticate_connection_parent(opts, ws, scope):
    # A successful handshake is evidence of the recorded roster, not proof
    # the caller is that roster's Parent 6. Authenticate the latter against
    # the existing probe ledger, never a newly minted task key or a seat name.
    try:
        key = ext.parent_secret(argparse.Namespace(parent_key_fd=opts.connector_parent_key_fd,
                                                   parent_key_file=None))
        probe = _Probe(ws, scope["connection_id"], scope["parent"]).open()
        source = Parent6ExternalState(probe.state / ext.DB, read_only=True)
        with source._base._tx() as tx:
            route, goal = source._owner(tx, probe.base["goal_id"], probe.base["project_id"], key)
            check((goal["status"], goal["goal_epoch"], route["rules_sha256"]) ==
                  ("ACCEPTED", 2, probe.base["rules_sha256"]), "connection_parent_capability_denied")
    except (OSError, ValueError, StateError, IEHError):
        raise Halt("connection_parent_capability_denied") from None


def route(work, scope, gid, rules_hash):
    return dict(schema="ieh.connected-goal-intent/v1", goal_id=gid, rules_sha256=rules_hash,
                **scope, path_sha256=sha(canonical([str(work), work.stat().st_dev, work.stat().st_ino])))


def parent(task, *args):
    return _run(task / "home", "ieh-parent6-external", "--state", task / "state",
                "--parent-key-file", task / "parent/key", *args)


def read_status(task, intent):
    status = parent(task, "status")
    check(status["status"] == "parent_status" and status["goal_id"] == intent["goal_id"]
          and status["rules_sha256"] == intent["rules_sha256"]
          and status["project_id"] == ext._project_identity(task / "state", intent["goal_id"])
          and [w["seat"] for w in status["workers"]] == list(ext.CHILDREN))
    return status


def check_previous(work, scope, previous, ws):
    # A prior, authenticated task may belong to an earlier team. Inspect
    # the original ledger and its evidence; never transfer closed tasks.
    from ieh_restart_transfer import snapshot
    state = snapshot(work / previous)
    if state["scope"] != scope:
        from ieh_restart import STORE, assert_current, exists
        check(exists(ws.parent / STORE), "saved_intent_conflict")
        assert_current(ws, scope)
    check(state["goal_status"] in {"ACCEPTED", "CANCELLED"}, "prior_goal_not_closed")
    check(state["closed_verified"] is True, "prior_goal_unconfirmed")


def reopen_transferred(task, scope, intent):
    """Project the same owner-confirmed work after a capability rotation."""
    from ieh_restart_transfer import snapshot
    view = snapshot(task)
    check(view["generation"] > 0 and view["scope"] == scope and view["goal_id"] == intent["goal_id"]
          and view["rules_sha256"] == intent["rules_sha256"], "saved_intent_conflict")
    workers = []
    for row in view["workers"]:
        check(row["state"] not in {"missing_grant", "evidence_unconfirmed", "not_enrolled"},
              "existing_operation_unconfirmed")
        fields = ("seat", "agent", "operation_id", "status", "dispatch_state", "round", "needs_reconciliation")
        workers.append(dict(reconciliation=row["state"], **{k: row[k] for k in fields}))
    from ieh_dot0 import policy
    return dict(BASE, dot_policy=policy(), status="goal_reconciled", connection_id=scope["connection_id"], parent=scope["parent"],
                goal_id=view["goal_id"], goal_status=view["goal_status"], goal_epoch=view["goal_epoch"],
                project_id=view["project_id"], rules_sha256=view["rules_sha256"], workers=workers,
                prior_operations_preserved=True, transfer_generation=view["generation"]) | {
                    "connection_parent_capability_verified": True}


def reconcile(task, st):
    report = parent(task, "reconcile", "--goal-id", st["goal_id"], "--project-id", st["project_id"],
                    "--expected-epoch", st["goal_epoch"])
    check(report["status"] == "reconciliation_observed" and report["redispatch_authorized"] is False
          and all(report[k] == st[k] for k in ("goal_id", "project_id", "goal_status", "goal_epoch"))
          and [w["seat"] for w in report["workers"]] == list(ext.CHILDREN))
    return report


def setup(task, intent, text, rules, new):
    names = folder(task, create=new)
    check(names <= {"intent.json", "state", "parent", "workers", "home", "ready.json"})
    pin(task / "intent.json", canonical(intent), new)
    closed = "ready.json" in names
    for item in ("parent", "home", "state", "workers"):
        folder(task / item, create=not closed)
    state, owner = task / "state", task / "parent"
    db = state / ext.DB
    has_db = ext.DB in folder(state)
    children = folder(task / "workers")
    check(children <= {str(s) for s in ext.CHILDREN})
    if not has_db:
        check(not closed and not children and not folder(state), "missing_existing_goal")
        if "key" not in folder(owner):
            ext._atomic(owner / "key", secrets.token_hex(32).encode("ascii"))
    pin(owner / "rules.json", canonical(rules), not has_db)
    if not has_db:
        # Do not put the owner's goal in a process command line.
        goal = task / "home/.ieh-goal"
        folder(goal, create=True)
        pin(goal / "goal.txt", text, True)
        view = _run(task / "home", "ieh-goal", "--status")
        check(view["goal_text_sha256"] == intent["goal_id"] and view["started"] is False)
        check(parent(task, "setup", "--rules", owner / "rules.json")["status"] == "setup_ready")
    status = read_status(task, intent)
    info = db.lstat()
    check(ext.priv_regular(info))
    identity = dict(goal_id=intent["goal_id"], project_id=status["project_id"],
                    volume_sha256=sha(canonical([info.st_dev, info.st_ino])))
    pin(owner / "identity.json", canonical(identity), not closed and not children)
    return status, closed


def grant(task, scope, assignment, status, closed):
    n, op = assignment["seat"], assignment["operation"]
    agent = scope["roster"][n - 1]
    base = task / "workers" / str(n)
    binding = sha(canonical(["ieh.connected-goal-binding/v1", scope, status["goal_id"],
                             status["project_id"], n, agent]))
    grant_file = base / "grant"
    if op is None:
        check(not closed and status["goal_status"] == "ACTIVE" and status["goal_epoch"] == 1,
              "existing_operation_unconfirmed")
        check(folder(base, create=True) <= {"grant"}, "existing_operation_unconfirmed")
        result = parent(task, "assign", "--seat", n, "--worker", agent, "--binding", binding,
                        "--token-out", grant_file)
        check(result["status"] == "worker_granted" and result["seat"] == n)
        op = result["operation"]
        check(op["status"] == "AUTHORIZED" and op["dispatch_state"] == "UNCLAIMED" and op["round"] == 1)
    token = ext.valid_token(load(grant_file))
    check(ext.scope(token) == dict(goal_id=status["goal_id"], project_id=status["project_id"],
                                  seat=n, worker_id=agent, binding_id=binding))
    worker = _run(task / "home", "ieh-parent6-external", "--state", task / "state",
                  "--token-file", grant_file, "status")
    check(worker["seat"] == n and worker["goal_id"] == status["goal_id"]
          and worker["goal_status"] == status["goal_status"]
          and worker["rules_sha256"] == status["rules_sha256"] and worker["operation"] == op)
    check(ext.isop(op["operation_id"]) and ext.positive(op["round"]))
    return dict(seat=n, agent=agent, **{key: op[key] for key in
                ("operation_id", "status", "dispatch_state", "round", "needs_reconciliation")})


def open_goal(opts):
    ws = Path(opts.workspace)
    check(ws.anchor == "/" and len(ws.parts) >= 3 and ".." not in ws.parts and ws.name != "work")
    work = ws.parent / "work"
    files = [Path(opts.goal_file), Path(opts.rules)]
    check(all(not f.is_relative_to(ws.parent) for f in files), "separate_inputs_required")
    with locked(ws, "open", None) as (fd, _):
        scope = verified_team(opts, ws, fd)
        from ieh_restart import assert_current
        assert_current(ws, scope)
        authenticate_connection_parent(opts, ws, scope)
        text = ext.read_file(files[0], MAX_TEXT)
        rules_raw = ext.read_file(files[1], ext.MAX_RULES)
        try:
            goal = text_intent(text.decode("utf-8"))["goal"]
            rules = loads(rules_raw, ext.MAX_RULES, "invalid_task_rules")
            ext.rule_spec(rules, goal)
            check(not goal.startswith("IEH external connection check only;")
                  and "connection.json" not in rules["artifacts"], "probe_not_a_project")
        except Halt:
            raise
        except (ValueError, KeyError, TypeError, UnicodeError, ext.IEHError):
            raise Halt("task_inputs_invalid") from None
        gid, rh = sha(text), sha(canonical(rules))
        names = folder(work, create=True)
        check(all(issha(n) for n in names), "foreign_work_directory")
        intent = route(work, scope, gid, rh)
        task = work / gid
        fresh = gid not in names
        if fresh:
            for previous in sorted(names):
                check_previous(work, scope, previous, ws)
        elif load(task / "intent.json") != intent:
            result = reopen_transferred(task, scope, intent)
            check(read_config(fd, ws)["connection_id"] == scope["connection_id"])
            return result
        status, closed = setup(task, intent, text, rules, fresh)
        rows = [grant(task, scope, row, status, closed) for row in status["workers"]]
        check(len(set(r["operation_id"] for r in rows)) == 5)
        again = read_status(task, intent)
        audit = reconcile(task, again)
        for actual, worker in zip(audit["workers"], rows):
            check(actual["operation_id"] == worker["operation_id"] and actual["round"] == worker["round"]
                  and actual["state"] not in {"missing_grant", "evidence_unconfirmed", "not_enrolled"},
                  "existing_operation_unconfirmed")
            worker["reconciliation"] = actual["state"]
        check(read_config(fd, ws)["connection_id"] == scope["connection_id"])
        pin(task / "ready.json", canonical({"intent_sha256": sha(canonical(intent)),
                                            "project_id": status["project_id"]}), not closed)
        from ieh_dot0 import policy
        return dict(BASE, dot_policy=policy(), status="goal_registered" if fresh else "goal_reconciled",
                    connection_id=scope["connection_id"], parent=scope["parent"], goal_id=gid,
                    goal_status=again["goal_status"], goal_epoch=again["goal_epoch"],
                    project_id=status["project_id"], rules_sha256=rh, workers=rows,
                    prior_operations_preserved=True) | {"connection_parent_capability_verified": True}


def main(argv=None):
    os.umask(0o077)
    try:
        answer = open_goal(cli(argv))
        code = 0
    except Usage:
        answer, code = dict(BASE, status="blocked", reason="invalid_arguments"), 2
    except Exception as exc:
        reason = str(exc) if isinstance(exc, Halt) else "work_scope_unconfirmed"
        if isinstance(exc, IEHError) and exc.code == "restart_transfer_worker_inventory":
            reason = exc.code
        answer = dict(BASE, status="blocked", reason=reason)
        code = 4
    print(canonical(answer).decode("ascii"))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
