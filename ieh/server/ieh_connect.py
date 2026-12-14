"""Local, explicit IEH connection ceremony; this process cannot spawn Dot agents.

The same OS principal must already control the private workspace. The path and
receipt digests protect against stale copies; they do not authenticate a host.
The connector never reads or changes the caller's active task or settings.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from ieh_support import (IEHError, MODEL, SEAT_DUTIES, SEAT_ROLES, canonical, exact, issha,
                         loads, settings, sha, small, valid_selection)

SCHEMA = "ieh.connect/v1"
CONFIG = "connect.json"
LOCK = ".connect.lock"
FLAGS = os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | FLAGS
CHILDREN = (1, 2, 3, 4, 5)
NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,63}", re.ASCII)
PHASES = {"prepared", "parent_pending", "waiting", "ready_to_verify", "external_verified"}
STAGES = {"unbound", "binding", "unclaimed", "claimed", "started", "verified_met"}
STATIC = {"schema": SCHEMA, "native_host_connected": False, "automatic_dispatch": False,
          "model_verified": False, "identity_source": "operator_reported",
          "task_authorized": False}
PUBLIC_ERRORS = {
    "connect_agent_invalid", "connect_parent_conflict", "connect_agent_conflict",
    "connect_binding_conflict", "connect_parent_required", "connect_binding_required",
    "connect_parent_pending", "connect_scope_mismatch", "connect_ledger_invalid",
    "connect_probe_mismatch", "connect_state_unavailable", "connect_workspace_invalid",
    "connect_workspace_not_prepared", "connect_workspace_not_empty", "connect_workspace_changed",
    "connect_config_invalid", "connect_profile_conflict", "connect_lock_invalid",
    "connect_busy", "connect_profile_invalid", "connect_view_invalid", "configuration_invalid",
}


def need(ok, reason):
    if not ok:
        raise IEHError(reason)


class Usage(ValueError):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse would echo arbitrary rejected arguments, including credentials.
        raise Usage()

    def format_help(self):
        return canonical(dict(STATIC, status="help", usage=super().format_help())).decode() + "\n"


class Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            raise Usage()
        setattr(namespace, self.dest, values)


def identity(value, owner=None):
    need(type(value) is str, "connect_agent_invalid")
    value = value.removeprefix("/")
    parts = value.split("/")
    need(len(parts) == (2 if owner is None else 3) and parts[0] == "root"
         and all(NAME.fullmatch(part) for part in parts[1:])
         and (owner is None or "/".join(parts[:2]) == owner), "connect_agent_invalid")
    return value


def arguments(argv):
    parser = Parser(prog="ieh-connect", allow_abbrev=False,
                    description="Connect one private external team. No login, dispatch or task authorization.")
    actions = parser.add_subparsers(dest="action", required=True)
    for command, summary in (
            ("prepare", "Create or reconcile a private workspace; host inventory comes first."),
            ("parent", "Seat 6: register first, then bind direct children, never replace them."),
            ("join", "One pre-bound worker only: perform its own external handshake."),
            ("verify", "Seat 6: accept a complete probe or report the missing seats."),
            ("status", "Read-only receipt view; not proof of live host presence.")):
        sub = actions.add_parser(command, help=summary, description=summary, allow_abbrev=False)
        sub.add_argument("--workspace", action=Once, required=True, metavar="ABS",
                         help="Dedicated absolute owner-only directory, not the installation or a task.")
        if command == "prepare":
            sub.add_argument("--model", action=Once)
            sub.add_argument("--effort", action=Once)
        if command in ("parent", "join"):
            sub.add_argument("--agent", action=Once, required=True, metavar="ACTUAL_AGENT_ID")
        if command == "parent":
            sub.add_argument("--worker", action="append", default=[], metavar="N=ACTUAL_CHILD_ID",
                             help="Repeat with distinct seats 1-5 from the host inventory.")
        if command == "join":
            sub.add_argument("--parent", action=Once, required=True, metavar="ACTUAL_PARENT_ID")
            sub.add_argument("--seat", action=Once, required=True, choices=list("12345"))
    opts = parser.parse_args(argv)
    if opts.action == "parent":
        opts.agent = identity(opts.agent)
        opts.bindings = {}
        for binding in opts.worker:
            number, sep, agent = binding.partition("=")
            if not sep or number not in ("1", "2", "3", "4", "5"):
                raise Usage()
            worker = identity(agent, opts.agent)
            need(int(number) not in opts.bindings and worker not in opts.bindings.values(),
                 "connect_binding_conflict")
            opts.bindings[int(number)] = worker
    if opts.action == "join":
        opts.parent = identity(opts.parent)
        opts.agent = identity(opts.agent, opts.parent)
        opts.seat = int(opts.seat)
    raw = opts.workspace
    path = Path(raw)
    need(path.anchor == "/" and len(path.parts) > 1 and ".." not in path.parts
         and len(os.fsencode(raw)) < 4096 and raw.isprintable(), "connect_workspace_invalid")
    opts.workspace = path
    return opts


@contextmanager
def directory(path, create=False, *, initial_profile=None):
    """Walk every ancestor without following links, including on first creation."""
    fd = os.open("/", DIR_FLAGS)
    try:
        for part in path.parts[1:]:
            try:
                child = os.open(part, DIR_FLAGS, dir_fd=fd)
            except FileNotFoundError:
                need(create, "connect_workspace_not_prepared")
                if initial_profile is not None:
                    need(valid_selection(**initial_profile), "connect_profile_invalid")
                try:
                    os.mkdir(part, mode=0o700, dir_fd=fd)
                except FileExistsError:  # concurrent prepare: reopen and inspect, never chmod
                    pass
                child = os.open(part, DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
            info = os.fstat(fd)
            need((info.st_uid in (0, os.geteuid()))
                 and (not info.st_mode & 0o022 or info.st_mode & stat.S_ISVTX),
                 "connect_workspace_invalid")
        info = os.fstat(fd)
        need(info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o700,
             "connect_workspace_invalid")
        yield fd
    finally:
        os.close(fd)


def private(info):
    return (stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
            and stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1)


def take_lock(fd, mode):
    # Several real workers can arrive together. Each has multiple receipt
    # checks to finish; a timeout must not authorize a second dispatch.
    deadline = time.monotonic() + 30
    while True:
        try:
            fcntl.flock(fd, mode | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            need(time.monotonic() < deadline, "connect_busy")
            time.sleep(.025)


def attachment(folder, path, lock):
    """Do not acknowledge a different directory or replaced lock after the call."""
    with directory(path) as current:
        need(os.path.samestat(os.fstat(folder), os.fstat(current)), "connect_workspace_changed")
    info = os.stat(LOCK, dir_fd=folder, follow_symlinks=False)
    need(private(info) and info.st_size == 0 and os.path.samestat(info, os.fstat(lock)),
         "connect_lock_invalid")


def check_contents(folder):
    """Never combine the handshake with someone else's directory or task.

    A crash during a ledger publication may leave an inert temporary file.
    It is never interpreted as committed state, followed, renamed or removed.
    """
    with os.scandir(folder) as entries:
        for row in entries:
            info = row.stat(follow_symlinks=False)
            if row.name == "probe":
                need(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
                     and stat.S_IMODE(info.st_mode) == 0o700, "connect_workspace_invalid")
            elif row.name in (LOCK, CONFIG, "connect-ledger.json", ".ieh-continuity") or re.fullmatch(
                    r"\.ledger-new-[0-9a-f]{32}", row.name):
                need(private(info), "connect_workspace_invalid")
            else:
                raise IEHError("connect_workspace_not_empty")


@contextmanager
def locked(path, action, profile):
    # The initial directory lock coordinates empty -> scoped. All actual state
    # transitions also hold the same persistent file lock. Readers create neither.
    preparing = action == "prepare"
    with directory(path, preparing, initial_profile=profile) as folder:
        if preparing:
            take_lock(folder, fcntl.LOCK_EX)
        initial = False
        if preparing:
            with os.scandir(folder) as entries:
                initial = next(entries, None) is None
            if initial:
                need(valid_selection(**profile), "connect_profile_invalid")
        try:
            if initial:
                mode = os.O_CREAT | os.O_EXCL | os.O_RDWR
            else:
                mode = os.O_RDONLY if action == "status" else os.O_RDWR
                need(private(os.stat(LOCK, dir_fd=folder, follow_symlinks=False)), "connect_lock_invalid")
            lock = os.open(LOCK, FLAGS | mode, 0o600, dir_fd=folder)
        except FileNotFoundError:
            raise IEHError("connect_workspace_not_empty" if preparing
                           else "connect_workspace_not_prepared") from None
        try:
            attachment(folder, path, lock)
            take_lock(lock, fcntl.LOCK_SH if action == "status" else fcntl.LOCK_EX)
            attachment(folder, path, lock)
            check_contents(folder)
            yield folder, initial
            check_contents(folder)
            attachment(folder, path, lock)
        finally:
            os.close(lock)


def scope(path, folder, body):
    info = os.fstat(folder)
    return sha(canonical([str(path), info.st_dev, info.st_ino, body]))


def write_config(folder, config):
    name = ".connect-new-" + secrets.token_hex(12)
    fd = os.open(name, FLAGS | os.O_WRONLY | os.O_EXCL | os.O_CREAT, 0o600, dir_fd=folder)
    try:
        with os.fdopen(fd, "wb") as stream:
            need(private(os.fstat(fd)), "connect_config_invalid")
            stream.write(canonical(config) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        # Atomic no-replace publication, even in the face of an unexpected file.
        os.link(name, CONFIG, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
    finally:
        os.unlink(name, dir_fd=folder)
    os.fsync(folder)


def read_config(folder, path):
    reason = "connect_config_invalid"
    fd = os.open(CONFIG, FLAGS | os.O_RDONLY, dir_fd=folder)
    with os.fdopen(fd, "rb") as stream:
        a = os.fstat(fd)
        need(private(a) and 0 < a.st_size <= 2048, reason)
        raw = stream.read(2049)
        b = os.fstat(fd)
        need(private(b) and len(raw) == a.st_size == b.st_size
             and a.st_ctime_ns == b.st_ctime_ns and a.st_mtime_ns == b.st_mtime_ns
             and os.path.samestat(b, os.stat(CONFIG, dir_fd=folder, follow_symlinks=False)), reason)
    data = loads(raw, 2048, reason)
    need(exact(data, "schema", "connection_id", "model", "effort", "workspace_sha256")
         and data["schema"] == SCHEMA and issha(data["connection_id"])
         and valid_selection(data["model"], data["effort"]), reason)
    stored = data.pop("workspace_sha256")
    need(stored == scope(path, folder, data), "connect_scope_mismatch")
    data["workspace_sha256"] = stored
    return data


def public_view(result):
    """Project only the public contract; never print a probe or a raw exception."""
    bad = "connect_view_invalid"
    need(type(result) is dict and result.get("native_host_connected") is False
         and {"parent", "external_verified_count", "workers", "pending_seats"} <= result.keys(), bad)
    phase = result.get("status")
    need(type(phase) is str and phase in PHASES, bad)
    owner = result["parent"]
    need((owner is None and phase == "prepared") or
         (phase != "prepared" and identity(owner) == owner), bad)
    workers = []
    seen = set()
    need(type(result["workers"]) is list and len(result["workers"]) == 5, bad)
    for n, item in zip(CHILDREN, result["workers"]):
        need(type(item) is dict and type(item.get("seat")) is int and item["seat"] == n
             and {"status", "agent"} <= item.keys(), bad)
        stage, agent = item["status"], item["agent"]
        need(type(stage) is str and stage in STAGES, bad)
        if stage == "unbound":
            need(agent is None, bad)
        else:
            need(owner is not None and identity(agent, owner) == agent and agent not in seen, bad)
            seen.add(agent)
        workers.append({"seat": n, "agent": agent, "status": stage})
    pending = [w["seat"] for w in workers if w["status"] != "verified_met"]
    ready = phase not in ("prepared", "parent_pending")
    accepted = phase == "external_verified"
    count = result["external_verified_count"]
    need(type(result["pending_seats"]) is list and all(type(n) is int for n in result["pending_seats"])
         and result["pending_seats"] == pending and small(count, 0, 6)
         and count == int(ready) + len(CHILDREN) - len(pending)
         and ((not pending) == (phase in ("ready_to_verify", "external_verified")))
         and result.get("parent_ready", ready) is ready
         and result.get("accepted_evidence_verified", False) is accepted, bad)
    return dict(status=phase, external_verified_count=count, parent=owner, workers=workers,
                pending_seats=pending, parent_ready=ready, accepted_evidence_verified=accepted)


def instructions(view, config, action="status"):
    """Data for an authorized host, not commands to execute here."""
    def command(caller, verb, *args):
        return {"caller": caller, "action": verb,
                "argv": ["ieh-connect", verb, "--workspace", "<workspace>", *args]}

    def reconcile(caller):
        return {"caller": caller, "action": "inventory_and_reconcile",
                "tool": "collaboration.list_agents", "only_direct_children": True,
                "check": ["actual_identity", "authorized_workspace", "model_and_effort",
                          "available_host_slots", "original_direct_ownership"],
                "on_uncertain_identity_or_permissions": "stop_and_report"}

    def locate(caller, seat):
        return {"caller": caller, "action": "reuse_or_spawn", "seat": seat,
                "role": SEAT_ROLES[seat], "tool": "collaboration.spawn_agent",
                "spawn_only_if": "authorized_host_inventory_confirms_absent",
                "model": config["model"], "reasoning_effort": config["effort"], "fork_turns": "none",
                "on_unsupported_or_denied": "stop_and_report", "allow_downgrade": False}

    phase = view["status"]
    if phase == "external_verified":
        return []
    if action == "join":
        # A child has no parent credential. It must never be prompted to
        # provision a sibling, dispatch another agent or accept the probe.
        return [command(6, "status")]
    if phase == "prepared":
        return [reconcile("root"), locate("root", 6),
                command(6, "parent", "--agent", "<actual_parent_id>")]
    parent = view["parent"]
    steps = [reconcile(6)]
    if phase == "parent_pending":
        steps.append(command(6, "parent", "--agent", parent))
    elif phase == "ready_to_verify":
        steps.append(command(6, "verify"))
    else:
        for worker in view["workers"]:
            n, stage = worker["seat"], worker["status"]
            if stage == "verified_met":
                continue
            agent = worker["agent"] or f"<actual_worker_{n}_id>"
            if stage == "unbound":
                steps.append(locate(6, n))
            if stage in ("unbound", "binding"):
                steps.append(command(6, "parent", "--agent", parent, "--worker", f"{n}={agent}"))
            join = command(n, "join", "--seat", str(n), "--parent", parent, "--agent", agent)
            join["only_if"] = "same_direct_child_confirmed_and_prebound"
            join["resume_only"] = stage in ("claimed", "started")
            steps.append(join)
    return steps


def connect(opts):
    # Import only from the installed package. A missing part is not a successful
    # 'prepared' result, and must not be replaced with a simulated receipt.
    from ieh_connect_ledger import dispatch
    from ieh_dot0 import policy
    from ieh_connect_probe import join, observe, setup, verify

    if not all(map(callable, (dispatch, join, observe, setup, verify))):
        raise ImportError

    path, action = opts.workspace, opts.action
    profile = {}
    if action == "prepare":
        defaults = settings()
        profile = {"model": opts.model if opts.model is not None else defaults["requested_model"],
                   "effort": opts.effort if opts.effort is not None else defaults["requested_effort"]}
        need(defaults["seats"] == 6, "configuration_invalid")
        if opts.effort is not None or opts.model is None:
            need(valid_selection(**profile), "connect_profile_invalid")
        else:
            # A model-only re-entry may retain an explicit existing effort.
            # A new workspace must still validate the full default pair.
            need(MODEL.fullmatch(opts.model), "connect_profile_invalid")
    with locked(path, action, profile) as (folder, initial):
        if initial:
            config = dict(schema=SCHEMA, connection_id=secrets.token_hex(32), **profile)
            config["workspace_sha256"] = scope(path, folder, config)
            write_config(folder, config)
        config = read_config(folder, path)
        if action == "prepare":
            for field in profile:
                need(getattr(opts, field) in (None, config[field]), "connect_profile_conflict")
        if ".ieh-continuity" in os.listdir(folder):
            from ieh_restart import authorize_binding
            authorize_binding(path, config, opts)
        kw = {}
        if action == "parent":
            kw = dict(agent=opts.agent, bindings=opts.bindings)
        elif action == "join":
            kw = dict(agent=opts.agent, seat=opts.seat, parent=opts.parent)
        result = dispatch("status" if action == "prepare" else action, path, dict(config), **kw)
        need(config == read_config(folder, path), "connect_workspace_changed")
        view = public_view(result)
        response = dict(STATIC, **view, dot_policy=policy(), action=action, connection_id=config["connection_id"],
                    model=config["model"], effort=config["effort"],
                    topology={"root_children": [6], "parent6_children": list(CHILDREN),
                              "assignments": [{"seat": n, "parent": 6 if n != 6 else "root",
                                               "role": SEAT_ROLES[n], "duty": SEAT_DUTIES[n]}
                                              for n in (6, *CHILDREN)]},
                    authority="external_probe_only", next_actions=instructions(view, config, action))
        if ".ieh-continuity" in os.listdir(folder):
            from ieh_restart import connection_gate
            response["restart_state"] = connection_gate(path, config)
            if response["restart_state"] != "current":
                response["next_actions"] = []
                response["new_task_allowed"] = False
                return response
        if view["accepted_evidence_verified"]:
            response["readiness"] = {
                "probe": "closed", "next_task": "new_separate_goal",
                "requires": ["fresh_user_authorization", "verified_host_inventory", "task_specific_rules"],
                "reuse_probe_state": False, "live_presence_verified": False,
            }
        return response


def main(argv=None):
    os.umask(0o077)
    try:
        output = connect(arguments(argv))
        code = 0
    except Usage:
        output = dict(STATIC, status="error", reason="invalid_arguments", next_actions=[])
        code = 2
    except Exception as exc:
        reason = "connect_state_unavailable"
        if isinstance(exc, IEHError) and type(exc.code) is str:
            if exc.code in PUBLIC_ERRORS or re.fullmatch("connect_probe_[a-z_]{1,48}", exc.code):
                reason = exc.code
        elif isinstance(exc, ImportError):
            reason = "connect_components_missing"
        output = dict(STATIC, status="error", reason=reason, next_actions=[])
        code = 4
    sys.stdout.buffer.write(canonical(output) + b"\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
