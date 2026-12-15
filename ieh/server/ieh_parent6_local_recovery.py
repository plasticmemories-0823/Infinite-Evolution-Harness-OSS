"""Recover one previously enrolled local Parent 6 watcher, never a Dot session."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import hmac
import os
from pathlib import Path
import secrets
import select
import signal
import stat
import subprocess
import sys
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import ieh_parent6_continuity as core
import ieh_parent6_continuity_watch as watch
import ieh_parent6_external as ext
from ieh_support import canonical, exact, issha, loads, sha

SCHEMA = "ieh.parent6-local-process-recovery/v1"
ENTRY = Path(__file__).resolve()
LIMIT = 8192
LEASE = "watcher.lease"
REQUEST, RESPONSE = "request.json", "response.json"
BASE = {"schema": SCHEMA, "native_session_restart": False, "host_restart": False,
        "worker_contacts": 0, "worker_dispatch": False}
ERRORS = (*core._OFFLINE, subprocess.SubprocessError, KeyError, TypeError, OverflowError)


def need(value, reason):
    core.need(value, reason)


def now_ms():
    return time.time_ns() // 1_000_000


def ident(info):
    return [info.st_dev, info.st_ino]


def file_id(fd, name):
    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    need(ext.priv_regular(info), "original_private_recovery_file_required")
    return ident(info)

def wire(data):
    return canonical(data) + b"\n"


def emit(data):
    print(wire(data).decode("ascii"), end="", flush=True)


def report(status, **fields):
    return dict(BASE, status=status, **fields)


def stamp_program():
    paths = [ENTRY, Path(core.__file__).resolve(), Path(watch.__file__).resolve()]
    entries = []
    for path in paths:
        with path.open("rb") as f:
            first = os.fstat(f.fileno())
            need(stat.S_ISREG(first.st_mode) and not first.st_mode & 0o022,
                 "fixed_watcher_program_unverified")
            raw = f.read(200_001)
            last = os.fstat(f.fileno())
            need(0 < len(raw) <= 200_000 and len(raw) == first.st_size == last.st_size
                 and first.st_ctime_ns == last.st_ctime_ns and ident(first) == ident(path.stat()),
                 "fixed_watcher_program_unverified")
            entries.append([str(path), *ident(first), sha(raw)])
    python = Path(sys.executable).resolve(strict=True)
    return sha(canonical([str(python), ident(python.stat()), entries]))


def snapshot(a, key):
    ledger = core._database_identity(a.state, a.goal_id, a.project_id)
    adapter, backend = core._adapter(a.state / ext.DB)
    need(backend and list(adapter._base._identity) == list(ledger), "original_goal_ledger_required")
    goal, _ = core._snapshot(adapter, a.goal_id, a.project_id, key)
    need(goal["status"] == "ACTIVE", "original_goal_not_active")
    epoch = goal["goal_epoch"]
    core._read_plan(a.plan, a.plan_sha256, goal_id=a.goal_id, project_id=a.project_id, goal_epoch=epoch)
    need(list(core._database_identity(a.state, a.goal_id, a.project_id, ledger)) == list(ledger),
         "original_goal_ledger_required")
    return {"state": str(a.state), "goal_id": a.goal_id, "project_id": a.project_id,
            "ledger": list(ledger), "epoch": epoch, "plan": str(a.plan), "plan_sha256": a.plan_sha256,
            "bindings": sorted([[s, b, g] for s, (b, g) in watch.binding_snapshot(goal).items()])}


@contextmanager
def fd_packet(packet):
    data = wire(packet)
    need(len(data) <= 4096, "fixed_watcher_scope_too_large")
    fd, writer = os.pipe2(os.O_CLOEXEC)
    try:
        try:
            need(os.write(writer, data) == len(data), "fixed_watcher_scope_unconfirmed")
        finally:
            os.close(writer)
        yield fd
    finally:
        os.close(fd)


def read_packet(path):
    return loads(ext.read_file(path, LIMIT), LIMIT, "invalid_recovery_record")


def signature(token, scope, grant_id, request_id):
    return hmac.digest(bytes.fromhex(token),
                       canonical([SCHEMA, "recover-once", scope, grant_id, request_id]), "sha256").hex()


def submit_request(directory, grant):
    request_id = secrets.token_hex(32)
    request = {k:grant[k] for k in ("schema","grant_id","scope_sha256")}
    request.update(request_id=request_id, proof=signature(grant["token"], grant["scope_sha256"],
                                                          grant["grant_id"], request_id))
    ext._atomic(directory / REQUEST, wire(request))
    return request_id


class Supervisor:
    def __init__(self, a, key, directory, fd, stopping):
        self.a, self.key, self.directory, self.fd, self.stopping = a, key, directory, fd, stopping
        self.identity = ident(os.fstat(fd))
        self.scope = snapshot(a, key)
        self.program = stamp_program()
        self.pin = sha(canonical([SCHEMA, self.identity, self.scope, self.program, os.getpid(),
                                  secrets.token_hex(32)]))
        self.grant_id, self.token = secrets.token_hex(32), secrets.token_hex(32)
        self.wall_limit = now_ms() + a.recovery_seconds * 1000
        self.mono_limit = time.monotonic() + a.recovery_seconds
        self.child = None

    def record(self, name, value):
        self.check_dir()
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                     0o600, dir_fd=self.fd)
        with os.fdopen(fd, "wb") as f:
            f.write(wire(value))
            f.flush()
            os.fsync(f.fileno())
        os.fsync(self.fd)

    def check_dir(self):
        with ext.private_dir(self.directory) as d:
            need(ident(os.fstat(d)) == self.identity, "original_supervisor_directory_required")

    def check_scope(self):
        self.check_dir()
        need(stamp_program() == self.program and snapshot(self.a, self.key) == self.scope,
             "original_goal_plan_bindings_or_program_changed")

    def take_lease(self):
        self.check_dir()
        fd = os.open(LEASE, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=self.fd)
        try:
            need(ext.priv_regular(os.fstat(fd)) and ident(os.fstat(fd)) == self.lease
                 and file_id(self.fd, LEASE) == self.lease, "original_watcher_lease_required")
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            need(file_id(self.fd, LEASE) == self.lease, "original_watcher_lease_required")
            return fd
        except BlockingIOError:
            os.close(fd)
            return None
        except BaseException:
            os.close(fd)
            raise

    def launch(self, lease):
        need(not self.stopping[0], "supervisor_stopping")
        self.check_scope()
        a = self.a
        config = dict(scope=self.scope, program=self.program, pin=self.pin, supervisor=os.getpid(),
                      directory=str(self.directory), directory_id=self.identity, lease_id=self.lease,
                      key=self.key, poll_ms=round(a.poll_seconds*1000))
        ack, writer = os.pipe2(os.O_CLOEXEC)
        try:
            try:
                with fd_packet(config) as reader:
                    self.child = subprocess.Popen(
                        [sys.executable, "-I", "-B", str(ENTRY), "_owned", "--config-fd", str(reader),
                         "--lease-fd", str(lease), "--ready-fd", str(writer)],
                        env={"HOME": str(Path.home()), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        pass_fds=(reader, lease, writer), close_fds=True)
            finally:
                os.close(writer)
            ready = bool(select.select([ack], [], [], 4.0)[0])
            if ready:
                data = os.read(ack, LIMIT)
                return data == wire({"pid": self.child.pid, "scope_sha256": self.pin})
            return False
        finally:
            os.close(ack)

    def recover(self, request):
        if (not exact(request, "schema", "scope_sha256", "grant_id", "request_id", "proof")
                or request["schema"] != SCHEMA or request["scope_sha256"] != self.pin
                or request["grant_id"] != self.grant_id or not issha(request["request_id"])
                or not issha(request["proof"]) or not hmac.compare_digest(
                    request["proof"], signature(self.token, self.pin, self.grant_id, request["request_id"]))):
            return report("denied", reason="exact_recovery_capability_required")
        self.check_dir()
        try:
            prior = os.stat("consumed.json", dir_fd=self.fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            need(ext.priv_regular(prior), "original_recovery_journal_required")
            return report("reconcile_only", reason="single_recovery_already_consumed")
        if self.stopping[0] or now_ms() >= self.wall_limit or time.monotonic() >= self.mono_limit:
            return report("denied", reason="recovery_authority_expired_or_stopping")
        old = self.child
        if old is None or old.poll() is None:
            return report("denied", reason="original_watcher_exit_not_confirmed")
        # Both the actual owned child wait and an independent kernel lease
        # are required. Never infer death from a missing PID or heartbeat.
        rc, old_pid = old.wait(timeout=0), old.pid
        if rc == 0:
            return report("denied", reason="original_watcher_stopped_normally")
        self.check_scope()
        lease = self.take_lease()
        if lease is None:
            return report("denied", reason="original_watcher_lease_held")
        try:
            anchor = {"schema": SCHEMA, "grant_id": self.grant_id, "scope_sha256": self.pin,
                      "request_id": request["request_id"],
                      "old_pid": old_pid, "old_wait_returncode": rc, "old_wait_confirmed": True,
                      "lease_verified": True, "consumed_at_ms": now_ms()}
            # Commit before *any* launch. A crash, missing ACK or dropped
            # response can only be reconciled, never sent as another attempt.
            self.record("consumed.json", anchor)
            result = report("reconcile_only", reason="replacement_start_unconfirmed", **{
                k:v for k,v in anchor.items() if k != "schema"})
            if not self.stopping[0] and now_ms() < self.wall_limit and time.monotonic() < self.mono_limit:
                try:
                    if self.launch(lease):
                        need(self.child.pid != old_pid, "replacement_pid_not_distinct")
                        result.update(status="restarted", reason=None, new_pid=self.child.pid,
                                      replacement_ready_receipt=True)
                except ERRORS:
                    # Unknown is intentionally terminal for this authority.
                    pass
            try:
                self.record("result.json", result)
            except OSError:
                return report("reconcile_only", reason="replacement_result_unconfirmed")
            return result
        finally:
            # Do not LOCK_UN on a description inherited by the watcher.
            os.close(lease)

    def check_request(self):
        self.check_dir()
        try:
            stamp = file_id(self.fd,REQUEST)
        except FileNotFoundError:
            return
        request = read_packet(self.directory / REQUEST)
        need(file_id(self.fd, REQUEST) == stamp, "original_recovery_request_changed")
        request_id = request.get("request_id")
        if not issha(request_id):
            # Not an enrolled request. No additional storage or work.
            return
        try:
            response = self.recover(request)
        except ERRORS as exc:
            response = report("denied", reason=core._code(exc, "reconcile_scope_or_request_unconfirmed"))
        self.check_dir()
        need(file_id(self.fd, REQUEST) == stamp, "original_recovery_request_changed")
        ext._atomic(self.directory / RESPONSE, wire({"request_id":request_id,"response":response}), replace=True)
        os.unlink(REQUEST, dir_fd=self.fd)
        os.fsync(self.fd)

    def run(self):
        lease = os.open(LEASE, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600, dir_fd=self.fd)
        try:
            self.lease = ident(os.fstat(lease))
        finally:
            os.close(lease)
        lease = self.take_lease()
        need(lease is not None, "original_watcher_lease_unavailable")
        try:
            need(self.launch(lease), "initial_owned_watcher_readiness_unconfirmed")
        finally:
            os.close(lease)
        self.record("enrolled.json", report("enrolled", scope_sha256=self.pin, grant_id=self.grant_id,
                    broker_pid=os.getpid(), old_pid=self.child.pid, goal_id=self.scope["goal_id"],
                    project_id=self.scope["project_id"], epoch=self.scope["epoch"]))
        grant = dict(schema=SCHEMA, scope_sha256=self.pin, grant_id=self.grant_id, token=self.token,
                     expires_at_ms=self.wall_limit, directory=str(self.directory), directory_id=self.identity)
        ext._atomic(self.a.recovery_grant_out, wire(grant))
        emit(report("supervisor_ready", old_pid=self.child.pid, broker_pid=os.getpid(),
                    goal_id=self.a.goal_id, project_id=self.a.project_id, epoch=self.scope["epoch"],
                    scope_sha256=self.pin))
        unverified = False
        while not self.stopping[0]:
            try:
                self.check_request()
                unverified = False
            except ERRORS:
                # An unreadable local request never controls the live runner.
                if not unverified:
                    emit(report("reconcile_only", reason="original_recovery_request_unconfirmed"))
                    unverified = True
            time.sleep(min(.2,self.a.poll_seconds))
        return 0


def child_main(a):
    data = loads(ext._bounded_fd(a.config_fd, 4096), 4096, "invalid_owned_watcher_configuration")
    os.close(a.config_fd)
    for fd in (a.lease_fd, a.ready_fd):
        os.set_inheritable(fd, False)
    fcntl.flock(a.lease_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    scope = data["scope"]
    opts = argparse.Namespace(state=Path(scope["state"]), goal_id=scope["goal_id"], project_id=scope["project_id"],
                              plan=Path(scope["plan"]), plan_sha256=scope["plan_sha256"],
                              poll_seconds=data["poll_ms"]/1000)
    path = Path(data["directory"])
    stop, selected = [False], [None]
    def handle(signum, _):
        stop[0], selected[0] = True, signum
    for s in (signal.SIGINT, signal.SIGTERM):
        signal.signal(s, handle)
    def check():
        need(os.getppid() == data["supervisor"] and stamp_program() == data["program"],
             "original_running_supervisor_required")
        with ext.private_dir(path) as d:
            need(ident(os.fstat(d)) == data["directory_id"] and file_id(d, LEASE) == data["lease_id"]
                 and ident(os.fstat(a.lease_fd)) == data["lease_id"], "original_watcher_lease_required")
        need(snapshot(opts, data["key"]) == scope, "original_goal_plan_or_bindings_changed")
    def ready():
        payload = wire({"pid": os.getpid(), "scope_sha256": data["pin"]})
        need(os.write(a.ready_fd, payload) == len(payload), "watcher_start_receipt_unconfirmed")
        os.close(a.ready_fd)
    check()
    return watch._watch(opts, data["key"], tuple(scope["ledger"]), stop, selected,
                        pinned_epoch=scope["epoch"], pinned_bindings={n:(b,g) for n,b,g in scope["bindings"]},
                        before_tick=check, on_ready=ready)


def public_grant(path):
    grant = read_packet(path)
    need(exact(grant, "schema", "scope_sha256", "grant_id", "token", "expires_at_ms", "directory",
               "directory_id") and grant["schema"] == SCHEMA
         and all(issha(grant[k]) for k in ("scope_sha256","grant_id","token"))
         and type(grant["directory"]) is str and type(grant["expires_at_ms"]) is int,
         "exact_recovery_capability_required")
    return grant


def _request_once(path, *, observe=False):
    grant = public_grant(path)
    directory = Path(grant["directory"])
    with ext.private_dir(directory) as fd:
        need(ident(os.fstat(fd)) == grant["directory_id"], "original_supervisor_directory_required")
        enrolled = read_packet(directory / "enrolled.json")
        keys = ("scope_sha256","grant_id")
        need(all(enrolled.get(k) == grant[k] for k in keys), "original_recovery_enrollment_required")
        if observe:
            try:
                prior = read_packet(directory / "consumed.json")
            except FileNotFoundError:
                try:
                    file_id(fd, REQUEST)
                except FileNotFoundError:
                    return report("no_recorded_attempt", scope_sha256=grant["scope_sha256"])
                return report("reconcile_only", reason="original_request_pending_no_receipt",
                              scope_sha256=grant["scope_sha256"])
            need(all(prior.get(k) == grant[k] for k in keys), "original_recovery_journal_required")
            try:
                result = read_packet(directory / "result.json")
            except FileNotFoundError:
                return report("reconcile_only", **{k:prior[k] for k in
                    ("old_pid","old_wait_returncode","old_wait_confirmed","lease_verified","scope_sha256")})
            need(all(result.get(k) == grant[k] for k in keys), "original_recovery_journal_required")
            return result
        try:
            consumed = read_packet(directory / "consumed.json")
        except FileNotFoundError:
            pass
        else:
            need(all(consumed.get(k) == grant[k] for k in keys), "original_recovery_journal_required")
            return report("reconcile_only", reason="single_recovery_already_consumed")
        need(now_ms() < grant["expires_at_ms"], "recovery_authority_expired_or_stopping")
        try:
            # The registered process owns the directory lease. A free
            # lease cannot be used to start a new supervisor from seat 0.
            fcntl.flock(fd,fcntl.LOCK_SH|fcntl.LOCK_NB)
        except BlockingIOError:
            pass
        else:
            return report("reconcile_only", reason="original_supervisor_not_running")
        try:
            request_id = submit_request(directory,grant)
        except FileExistsError:
            return report("reconcile_only", reason="original_request_already_pending")
        deadline = time.monotonic()+6
        while time.monotonic()<deadline:
            try:
                data = read_packet(directory/RESPONSE)
            except FileNotFoundError:
                pass
            else:
                if exact(data,"request_id","response") and data["request_id"]==request_id:
                    return data["response"]
            time.sleep(.04)
        return report("reconcile_only", reason="local_supervisor_reply_unconfirmed")


def request_once(path, *, observe=False):
    try:
        return _request_once(path, observe=observe)
    except ERRORS as e:
        return report("denied", reason=core._code(e, "local_recovery_scope_or_authority_unconfirmed"))


def cli(argv=None):
    p = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    commands = p.add_subparsers(dest="verb", required=True)
    serve = commands.add_parser("serve", allow_abbrev=False)
    serve.add_argument("--state", type=Path, required=True)
    serve.add_argument("--goal-id", required=True)
    serve.add_argument("--project-id", required=True)
    serve.add_argument("--plan", type=Path, required=True)
    serve.add_argument("--plan-sha256", required=True)
    serve.add_argument("--control-directory", type=Path, required=True)
    serve.add_argument("--recovery-grant-out", type=Path, required=True)
    serve.add_argument("--recovery-seconds", type=int, required=True)
    serve.add_argument("--poll-seconds", type=float, default=.4)
    serve.add_argument("--parent-key-fd", type=int, required=True)
    child = commands.add_parser("_owned", allow_abbrev=False)
    for arg in ("config-fd", "lease-fd", "ready-fd"):
        child.add_argument("--"+arg, type=int, required=True)
    a = p.parse_args(argv)
    os.umask(0o077)
    if a.verb == "_owned":
        try:
            return child_main(a)
        except ERRORS:
            return 4
    stop = [False]
    def handle(_, __):
        stop[0] = True
    for s in (signal.SIGINT, signal.SIGTERM):
        signal.signal(s, handle)
    supervisor = None
    try:
        need(.1 <= a.poll_seconds <= 120 and 1 <= a.recovery_seconds <= 86400
             and all(issha(v) for v in (a.goal_id,a.project_id,a.plan_sha256)), "exact_local_supervisor_scope_required")
        directory = ext.outside(a.control_directory, a.state)
        grant_out = ext.outside(ext.outside(a.recovery_grant_out, a.state), directory)
        need(not os.path.lexists(grant_out), "fresh_recovery_grant_file_required")
        a.recovery_grant_out = grant_out
        a.parent_key_file = None
        key = ext.parent_secret(a)
        os.close(a.parent_key_fd)
        with ext.private_dir(directory) as fd:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            need(not os.listdir(fd), "new_supervisor_directory_required_no_cold_rearm")
            supervisor = Supervisor(a,key,directory,fd,stop)
            return supervisor.run()
    except ERRORS as e:
        emit(report("denied", reason=core._code(e, "local_supervisor_scope_or_lease_unconfirmed")))
        return 4
    finally:
        child = supervisor.child if supervisor is not None else None
        if child is not None and child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=3)


if __name__ == "__main__":
    raise SystemExit(cli())
