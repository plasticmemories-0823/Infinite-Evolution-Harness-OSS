"""Explicit, externally verified session replacement. No agent is started here.

The host observes the six real launches and owns the no-inheritance guarantee.
An operator receipt is not independent native-host attestation. All paths here
are local owner-only control data; no dialogue or task contents enter a plan.
"""
from __future__ import annotations

import fcntl
import os
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import ieh_connect as link
import ieh_parent6_external as ext
from ieh_support import IEHError, SEAT_ROLES, canonical, exact, issha, loads, sha

STORE = ".ieh-restarts"
FENCE = ".ieh-continuity"
HEAD = "current.json"
LIMIT = 128 * 1024
SCHEMA = "ieh.restart/v1"
RECEIPTS = "ieh.restart-host/v1"
BASE = dict(schema=SCHEMA, native_host_connected=False, automatic_dispatch=False,
            model_verified=False, inherited_conversation=False, cancellation_requested=False,
            identity_source="operator_reported", new_agents_spawned_by_command=0,
            task_authorized=False, previous_grants_reusable=False)
_GENERATION = re.compile(r"ieh-next-[a-f0-9]{32}", re.ASCII)
_ORDER = (6, 1, 2, 3, 4, 5)


class Stop(Exception):
    pass


def check(value, code="restart_state_unverified"):
    if not value:
        raise Stop(code)


def digest(value):
    return issha(value) and value != "0" * 64


def exists(path):
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def identity(path):
    with link.directory(path) as fd:
        st = os.fstat(fd)
        return sha(canonical([str(path), st.st_dev, st.st_ino]))


def read(path):
    data = loads(ext.read_file(path, LIMIT), LIMIT, "restart_state_unverified")
    checksum = data.pop("checksum", None)
    check(checksum == sha(canonical(data)) and data.get("schema") == SCHEMA)
    return data


def write(path, record, *, replace=False):
    data = canonical(dict(record, checksum=sha(canonical(record))))
    check(len(data) <= LIMIT and record.get("schema") == SCHEMA)
    ext._atomic(path, data, replace=replace)


def assert_current(ws, scope):
    """Caller holds the specific connection lock; never auto-open in a retired generation."""
    ws = Path(ws)
    folder = ws.parent / STORE
    if not exists(folder):
        check(not exists(ws / FENCE) and not _GENERATION.fullmatch(ws.name),
              "restart_state_unverified")
        return
    head = read(folder / HEAD)
    check(head["store"] == identity(folder) and head["stage"] == "committed"
          and head["workspace"] == ws.name and head["scope"] == scope,
          "restart_not_current_generation")
    check(read(ws / FENCE) == dict(schema=SCHEMA, store=head["store"],
                                   connection_id=scope["connection_id"]),
          "restart_scope_changed")

def connection_gate(ws, config):
    """Do not turn probe suggestions into alternative host-spawn grants during a restart."""
    if not exists(ws / FENCE):
        return None
    folder = ws.parent / STORE
    head = read(folder / HEAD)
    check(identity(folder) == head["store"], "restart_scope_changed")
    pin = read(ws / FENCE)
    check(pin == dict(schema=SCHEMA, store=head["store"], connection_id=config["connection_id"]),
          "restart_fence_changed")
    if ws.name == head["next_workspace"]:
        check(head.get("next_connection_id", config["connection_id"]) == config["connection_id"])
        return "current" if head["stage"] == "committed" else "launch_authorization_required"
    if ws.name == head["origin"] and head["stage"] != "committed":
        return "handoff_pending"
    return "retired"


def authorize_binding(ws, config, opts):
    """A raw connect command cannot bind an ungranted or retired restart slot."""
    phase = connection_gate(ws, config)
    if phase == "current" or opts.action in ("status", "prepare"):
        return
    check(phase == "launch_authorization_required", "restart_connection_retired")
    head = read(ws.parent / STORE / HEAD)
    check(head["stage"] == "prepared" and head["next_workspace"] == ws.name
          and head["next_connection_id"] == config["connection_id"]
          and profile(config) == head["profile"], "restart_connection_retired")
    granted = {row["seat"]: row["session"] for row in sessions(head)
               if row["seat"] in head["reserved"]}
    if opts.action == "parent":
        check(granted.get(6) == opts.agent and all(granted.get(seat) == agent
              for seat, agent in opts.bindings.items()), "restart_slot_not_granted")
    elif opts.action == "join":
        check(granted.get(6) == opts.parent and granted.get(opts.seat) == opts.agent,
              "restart_slot_not_granted")
    else:
        check(opts.action == "verify" and len(granted) == 6, "restart_slot_not_granted")


def installed_workspace(prefix):
    """Resolve an existing installation without reserving launches or changing first-use identity."""
    initial = prefix / "connection"
    folder = prefix / STORE
    if not exists(folder):
        check(not exists(initial / FENCE), "restart_state_missing")
        return initial
    head = read(folder / HEAD)
    check(identity(folder) == head["store"] and head["stage"] == "committed",
          "restart_reconciliation_required")
    pin = read(initial / FENCE)
    check(pin["store"] == head["store"] and head["initial"] == initial.name
          and digest(pin["connection_id"]) and pin["connection_id"] == head["initial_id"],
          "restart_scope_changed")
    check(_GENERATION.fullmatch(head["workspace"]) and head["workspace"] == head["next_workspace"])
    new = prefix / head["workspace"]
    roster_names = set(head["predecessors"]) | {new.name}
    check("connection" in roster_names and all(n == "connection" or _GENERATION.fullmatch(n)
                                             for n in roster_names))
    with link.directory(prefix) as fd:
        check({n for n in os.listdir(fd) if _GENERATION.fullmatch(n)} == roster_names - {"connection"},
              "restart_inventory_changed")
    for n in roster_names:
        marker = read(prefix / n / FENCE)
        check(marker["store"] == head["store"] and digest(marker["connection_id"]))
    check(connection_gate(new, head["scope"]) == "current")
    with link.locked(new, "status", None) as (fd, _):
        view, config = roster(fd, new, head["next_connection_id"])
        check(team(view, config) == head["scope"] and head["profile"] == profile(config))
    return new


def locate(o):
    check(o.workspace.name == "connection", "restart_installation_required")
    root = o.workspace.parent
    with link.directory(root) as top:
        link.take_lock(top, fcntl.LOCK_SH)
        found = installed_workspace(root)
        return dict(BASE, status="located", workspace_suffix=found.name, granted=False)

def options(argv):
    p = link.Parser(prog="ieh-restart", description=__doc__, allow_abbrev=False)
    commands = p.add_subparsers(dest="command", required=True)
    for command in ("prepare", "launch", "status", "commit", "refresh", "locate"):
        sub = commands.add_parser(command, allow_abbrev=False)
        sub.add_argument("--workspace", action=link.Once, required=True, metavar="ORIGINAL")
        if command not in ("status", "locate"):
            sub.add_argument("--request-id", action=link.Once, required=True,
                             help="SHA-256 of the single explicit restart event identifier")
        if command == "prepare":
            sub.add_argument("--connection-id", action=link.Once, required=True)
        if command in ("prepare", "refresh"):
            sub.add_argument("--owner-confirmed", action="store_true")
        if command == "commit":
            sub.add_argument("--receipts", action=link.Once, required=True, metavar="PRIVATE_FILE")
        if command == "launch":
            sub.add_argument("--seat", action=link.Once, required=True, choices=list("612345"))
            sub.add_argument("--caller", action=link.Once, required=True)
    o = p.parse_args(argv)
    path = Path(o.workspace)
    check(path.anchor == "/" and len(path.parts) >= 3 and ".." not in path.parts
          and path.name not in ("work", STORE) and str(path).isprintable(), "restart_workspace_invalid")
    o.workspace = path
    if o.command not in ("status", "locate"):
        check(digest(o.request_id), "restart_request_invalid")
    if o.command in ("prepare", "refresh"):
        check(o.owner_confirmed, "restart_owner_confirmation_required")
    return o


def roster(folder, path, expected=None):
    from ieh_connect_ledger import dispatch
    config = link.read_config(folder, path)
    if expected:
        check(expected == config["connection_id"], "restart_connection_changed")
    view = link.public_view(dispatch("status", path, config))
    check(config == link.read_config(folder, path), "restart_connection_changed")
    return view, config


def team(view, cfg):
    check(view["status"] == "external_verified" and view["external_verified_count"] == 6
          and view["accepted_evidence_verified"] is True and not view["pending_seats"],
          "restart_verified_team_required")
    return dict(connection_id=cfg["connection_id"], workspace_sha256=cfg["workspace_sha256"],
                parent=view["parent"], roster=[row["agent"] for row in view["workers"]])


def profile(cfg):
    return {"model": cfg["model"], "reasoning_effort": cfg["effort"]}


def sessions(record):
    tag = record["next_workspace"][len("ieh-next-"):]
    if not _GENERATION.fullmatch(record["next_workspace"]):
        raise Stop("restart_state_unverified")
    result = []
    parent = "root"
    for seat in _ORDER:
        name = "ieh_s" + str(seat) + "_" + tag
        current = parent + "/" + name
        result.append(dict(seat=seat, session=current, task_name=name, role=SEAT_ROLES[seat],
                           parent=parent, fork_turns="none", **record["profile"]))
        if seat == 6:
            parent = current
    check(not set([record["source"]["parent"], *record["source"]["roster"]])
          .intersection(row["session"] for row in result), "restart_session_reused")
    return result


def active_tasks(root, source):
    """Only completed work and a single safe current Goal can share the work root."""
    from ieh_restart_transfer import snapshot
    work, active, finished = root / "work", None, []
    if exists(work):
        with link.directory(work) as fd:
            names = sorted(os.listdir(fd))
        check(all(map(digest, names)), "restart_work_inventory_invalid")
        for name in names:
            record = snapshot(work / name)
            check(record["goal_id"] == name, "restart_goal_conflict")
            if record["closed_verified"] is True and record["goal_status"] in ("ACCEPTED", "CANCELLED"):
                finished.append([name, record["project_id"], record["goal_epoch"],
                                 record["goal_status"], record["checkpoint_sha256"]])
                continue
            check(record["goal_status"] == "ACTIVE" and record["transferable"] is True,
                  "restart_reconciliation_required")
            check(active is None and record["scope"] == source, "restart_goal_conflict")
            active = record
    return active, sha(canonical(finished))


def pin_workspace(workspace, store_id, connection_id):
    marker = workspace / FENCE
    value = dict(schema=SCHEMA, store=store_id, connection_id=connection_id)
    if not exists(marker):
        write(marker, value)
    check(read(marker) == value, "restart_fence_changed")


def project(record, root, *, granted=False, seat=0):
    status = record["stage"]
    ready = status == "committed"
    current = record["active"]
    state = None
    actionable = False
    if current and ready:
        from ieh_restart_transfer import snapshot
        last = snapshot(root / "work" / current["goal_id"])
        check(last["scope"] == record["scope"] and all(current[k] == last[k]
              for k in ("goal_id", "project_id", "rules_sha256")), "restart_goal_conflict")
        current = last
        actionable = current["goal_status"] == "ACTIVE" and current["transferable"] is True
    if current:
        state = {k: current[k] for k in ("goal_id", "project_id", "goal_status",
                                          "goal_epoch", "rules_sha256", "resume_seats", "preserve_seats")}
        state["resumable_after_commit"] = actionable
        state["snapshot"] = "current_receipts" if ready else "preflight_only"
        state["redispatch_authorized"] = False
        state["reconciliation_sha256"] = current["reconciliation_sha256"]
        state["prior_operations_preserved"] = ready
        state["pending"] = [dict(seat=w["seat"], operation_id=w["operation_id"], round=w["round"])
                            for w in current["workers"] if w["seat"] in current["resume_seats"]]
    rows = sessions(record)
    return dict(BASE, status=status, request_id=record["request_id"], granted=granted,
                connection_id=record["source"]["connection_id"],
                next_workspace=str(root / record["next_workspace"]),
                next_connection_id=record.get("next_connection_id"),
                original_workspace=str(root / record["origin"]),
                current_workspace=str(root / record["workspace"]),
                seats=rows, launch=next((r for r in rows if granted and r["seat"] == seat), None),
                launched_or_unresolved=record["reserved"], host_receipts_verified=ready,
                host_receipt_sha256=record.get("receipt_sha256"), goal=state, preserve_goal=True,
                resume_after_host_reconciliation=actionable,
                launch_allowed_only_on_fresh_grant=True, live_presence_verified=False)


def initialize(o, current, old, folder):
    root = o.workspace.parent
    request = o.request_id
    check(old["connection_id"] == o.connection_id, "restart_connection_changed")
    if current and current.get("request_id") == request:
        check(current["origin"] == o.workspace.name and current["source"] == old,
              "restart_request_conflict")
        return current
    if current:
        check(current["stage"] == "committed" and current["workspace"] == o.workspace.name
              and current["scope"] == old, "restart_already_pending_or_retired")
        check(not exists(folder / (request + ".used")), "restart_request_replayed")
        assert_current(o.workspace, old)
    else:
        check(not exists(o.workspace / FENCE) and not _GENERATION.fullmatch(o.workspace.name),
              "restart_state_missing")
    active, history = active_tasks(root, old)
    if not exists(folder):
        folder.mkdir(mode=0o700)
        with link.directory(root) as fd:
            os.fsync(fd)
    if not current:
        with link.directory(folder) as fd:
            check(not os.listdir(fd), "restart_store_incomplete")
    tag = sha(canonical([SCHEMA, request, old["connection_id"]]))[:32]
    next_name = "ieh-next-" + tag
    check(not exists(root / next_name), "restart_next_workspace_conflict")
    plan = dict(schema=SCHEMA, store=identity(folder), stage="preparing",
                profile=profile(o.config), source=old, scope=old, origin=o.workspace.name,
                workspace=o.workspace.name, next_workspace=next_name, request_id=request,
                initial=current['initial'] if current else o.workspace.name,
                initial_id=current['initial_id'] if current else old['connection_id'],
                predecessors=([*current['predecessors'], current['workspace']]
                              if current else [o.workspace.name]),
                active=active, reserved=[], finished_sha256=history)
    sessions(plan)
    write(folder / HEAD, plan, replace=current is not None)
    return plan


def prepare(o, record, old, folder):
    head = initialize(o, record, old, folder)
    if head["stage"] == "preparing":
        # The exact path and intent are sealed before allocating a fresh workspace.
        pin_workspace(o.workspace, head["store"], old["connection_id"])
        target = o.workspace.parent / head["next_workspace"]
        cfg = head["profile"]
        new = link.connect(link.arguments(["prepare", "--workspace", str(target), "--model",
                                          cfg["model"], "--effort", cfg["reasoning_effort"]]))
        check(new["status"] == "prepared" and new["external_verified_count"] == 0
              and new["connection_id"] != old["connection_id"], "restart_next_workspace_conflict")
        pin_workspace(target, head["store"], new["connection_id"])
        head.update(next_connection_id=new["connection_id"], stage="prepared")
        write(folder / HEAD, head, replace=True)
    return project(head, o.workspace.parent)


def validate_host(path, record):
    # Never consume transcripts, task documents, arbitrary paths or agent prompts.
    proof = loads(ext.read_file(path, 32768), 32768, "restart_receipts_invalid")
    error = "restart_receipts_invalid"
    check(exact(proof, "schema", "request_id", "connection_id", "seats")
          and proof["schema"] == RECEIPTS and proof["request_id"] == record["request_id"]
          and proof["connection_id"] == record["next_connection_id"]
          and type(proof["seats"]) is list and len(proof["seats"]) == 6, error)
    ids = set()
    for expected, item in zip(sessions(record), proof["seats"]):
        check(type(item) is dict, error)
        receipt = item.get("host_receipt_sha256")
        check(digest(receipt) and receipt not in ids and receipt not in
              (record["request_id"], record["next_connection_id"], record["source"]["connection_id"]),
              error)
        check(canonical(item) == canonical(dict(expected, started=True,
                                                host_receipt_sha256=receipt)), error)
        ids.add(receipt)
    return sha(canonical(proof))


def inspect_next(record, fd, target):
    view, cfg = roster(fd, target, record["next_connection_id"])
    check(profile(cfg) == record["profile"], "restart_profile_changed")
    check(read(target / FENCE) == dict(schema=SCHEMA, store=record["store"],
                                      connection_id=cfg["connection_id"]), "restart_fence_changed")
    return view, cfg


def launch(o, head, view, folder):
    n = int(o.seat)
    rows = sessions(head)
    fresh = next(row for row in rows if row["seat"] == n)
    check(o.caller.removeprefix("/") == fresh["parent"], "restart_caller_mismatch")
    if n not in head["reserved"]:
        check(head["stage"] == "prepared", "restart_not_prepared")
        # An old worker may have joined, settled, paused or closed its task
        # since prepare. Do not spend a new host launch on a stale checkpoint.
        active, history = active_tasks(folder.parent, head["source"])
        check(canonical(active) == canonical(head["active"]) and history == head["finished_sha256"],
              "restart_checkpoint_changed")
        if n == 6:
            check(view["status"] == "prepared" and not head["reserved"], "restart_reconcile_host")
        else:
            check(6 in head["reserved"] and view["parent"] == rows[0]["session"]
                  and view["parent_ready"] and view["workers"][n - 1]["status"] == "unbound",
                  "restart_parent_or_slot_unverified")
        head["reserved"].append(n)
        write(folder / HEAD, head, replace=True)
        return project(head, folder.parent, granted=True, seat=n)
    return project(head, folder.parent)


def refresh(head, folder):
    from ieh_restart_transfer import snapshot
    check(head["stage"] in ("prepared", "committing") and head["active"],
          "restart_no_recovery_needed")
    was = head["active"]
    # Re-read under the original ownership; never reset a transfer after its
    # database transaction applied. Completing a late attempt is not cancellation.
    now = snapshot(folder.parent / "work" / was["goal_id"])
    check(now["scope"] == head["source"] and
          all(was[k] == now[k] for k in ("goal_id", "project_id", "rules_sha256"))
          and now["goal_epoch"] >= was["goal_epoch"], "restart_goal_conflict")
    current, history = active_tasks(folder.parent, head["source"])
    if now["closed_verified"] is True and now["goal_status"] in ("ACCEPTED", "CANCELLED"):
        check(current is None, "restart_goal_conflict")
        head["finished_sha256"] = history
    else:
        check(current == now and history == head["finished_sha256"], "restart_goal_conflict")
    head.update(active=current, stage="prepared")
    write(folder / HEAD, head, replace=True)
    return project(head, folder.parent)


def finish(o, head, current, folder):
    from ieh_restart_transfer import transfer
    check(set(head["reserved"]) == set(_ORDER), "restart_launch_evidence_missing")
    rows = sessions(head)
    check(current["parent"] == rows[0]["session"]
          and current["roster"] == [row["session"] for row in rows[1:]],
          "restart_roster_mismatch")
    proof = validate_host(Path(o.receipts), head)
    used = folder / (head["request_id"] + ".used")
    seal = dict(schema=SCHEMA, request_id=head["request_id"], receipt_sha256=proof,
                new_id=current["connection_id"])
    if head["stage"] == "committed":
        check(read(used) == seal and head["receipt_sha256"] == proof and head["scope"] == current,
              "restart_receipt_conflict")
        return project(head, folder.parent)
    check(head["stage"] in ("prepared", "committing"), "restart_not_prepared")
    if head["stage"] == "prepared":
        # A late claim/result, a pause, cancellation or activation closes the old snapshot.
        active, history = active_tasks(folder.parent, head["source"])
        check(canonical(active) == canonical(head["active"]) and history == head["finished_sha256"],
              "restart_checkpoint_changed")
        check(head.get("receipt_sha256", proof) == proof, "restart_receipt_conflict")
        head.update(receipt_sha256=proof, stage="committing")
        write(folder / HEAD, head, replace=True)
    check(head["receipt_sha256"] == proof, "restart_receipt_conflict")
    if head["active"]:
        task = folder.parent / "work" / head["active"]["goal_id"]
        result = transfer(task, head["source"], current, head["active"])
        check(result["scope"] == current and result["goal_status"] == "ACTIVE"
              and result["goal_id"] == head["active"]["goal_id"], "restart_transfer_unconfirmed")
    if not exists(used):
        write(used, seal)
    check(read(used) == seal, "restart_receipt_conflict")
    head.update(stage="committed", scope=current, workspace=head["next_workspace"])
    write(folder / HEAD, head, replace=True)
    return project(head, folder.parent)


def run(o):
    if o.command == "locate":
        return locate(o)
    original, root = o.workspace, o.workspace.parent
    store = root / STORE
    # Original and successor connection locks are always taken in that order.
    # Different-name attempts in the same prefix serialize through a directory flock.
    changing = o.command != "status"
    with link.directory(root) as top:
        link.take_lock(top, fcntl.LOCK_EX if changing else fcntl.LOCK_SH)
        with link.locked(original, "restart" if changing else "status", None) as (fd, _):
            view, config = roster(fd, original)
            o.config = config
            old = team(view, config)
            head = None
            if exists(store):
                check(exists(store / HEAD), "restart_store_incomplete")
                head = read(store / HEAD)
                check(head["store"] == identity(store), "restart_scope_changed")
            if o.command == "status":
                if not head:
                    assert_current(original, old)
                    return dict(BASE, status="unchanged", connection_id=old["connection_id"],
                                granted=False, current_workspace=str(original))
                check(original.name in {head["origin"], head["workspace"], head["next_workspace"]},
                      "restart_workspace_retired")
                check(old == (head["source"] if original.name == head["origin"] else head["scope"])
                      or (original.name == head["next_workspace"] and head["stage"] == "prepared"),
                      "restart_scope_changed")
                return project(head, root)
            if o.command == "prepare":
                return prepare(o, head, old, store)
            check(head and head["request_id"] == o.request_id and original.name == head["origin"]
                  and head["source"] == old and head["profile"] == profile(config),
                  "restart_not_current_request")
            check(head["stage"] != "preparing", "restart_not_prepared")
            if o.command == "refresh":
                return refresh(head, store)
            target = root / head["next_workspace"]
            check(_GENERATION.fullmatch(target.name) and target.parent == root and target != original,
                  "restart_workspace_invalid")
            with link.locked(target, "status", None) as (other, _):
                nv, nc = inspect_next(head, other, target)
                if o.command == "launch":
                    return launch(o, head, nv, store)
                return finish(o, head, team(nv, nc), store)


def main(argv=None):
    os.umask(0o077)
    try:
        result = run(options(argv))
        code = 0
    except link.Usage:
        result, code = dict(BASE, status="blocked", reason="invalid_arguments", granted=False), 2
    except Exception as exc:
        reason = "restart_state_unverified"
        if isinstance(exc, Stop) and re.fullmatch("restart_[a-z0-9_]{1,80}", str(exc)):
            reason = str(exc)
        elif isinstance(exc, IEHError) and re.fullmatch("restart_transfer_[a-z0-9_]{1,80}", exc.code):
            reason = exc.code
        result, code = dict(BASE, status="blocked", reason=reason, granted=False), 4
    print(canonical(result).decode("ascii"))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
