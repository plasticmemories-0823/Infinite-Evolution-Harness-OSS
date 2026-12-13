"""Local durable consumer of the IEH Goal JSONL channel. No network or model route."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import select
import subprocess
import sys
import time

from ieh_goal_loop import control, receipt
from ieh_modes import State
from ieh_provider_ledger import (ACTIVE, BLOCKED, FIXTURE, FLOW, Ledger, identity, require,
                                 scope_matches, validate_reconciliation, validate_request)
from ieh_support import IEHError, ROOT, canonical, exact, loads

_SCRIPT = ROOT / "server" / "ieh_main.py"
_CALLBACK = ROOT / "server" / "ieh_provider_fixture.py"
_ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
_FRAME_BYTES = 220_000
_IO_SECONDS = 6
_CALLBACK_SECONDS = 4


def parser(outer):
    cmds = outer.add_parser("goal-provider", help="Arm or run a fixed local provider, not a Dot or model")
    cmds.add_argument("--ledger", type=Path, required=True, help="Separate private provider journal directory")
    modes = cmds.add_subparsers(dest="provider_action", required=True)
    arm = modes.add_parser("arm", help="Grant one bounded fixture callback scope; starts nothing")
    arm.add_argument("--fixture", choices=(FIXTURE,), required=True)
    arm.add_argument("--goal", required=True)
    arm.add_argument("--worker", required=True)
    arm.add_argument("--seconds", type=int, required=True)
    arm.add_argument("--max-callbacks", type=int, required=True)
    modes.add_parser("run", help="Drive the armed offline fixture to an actual Goal result")
    modes.add_parser("reconcile", help="Inspect one previously claimed operation; never dispatches fresh work")
    modes.add_parser("status")
    modes.add_parser("revoke", help="Stop local fixture authority; does not control the operating system or model")


def _process(script, argv, *, stdout, pass_fds=()):
    return subprocess.Popen([sys.executable, "-I", "-B", str(script), *argv],
                            stdin=subprocess.PIPE, stdout=stdout,
                            stderr=subprocess.DEVNULL, close_fds=True, pass_fds=pass_fds, cwd="/", env=_ENV)


def _finish_owned(proc):
    for stream in (proc.stdin, proc.stdout):
        if stream:
            stream.close()
    if proc.poll() is None:
        try:
            proc.wait(timeout=0.25)
        except subprocess.TimeoutExpired:
            proc.kill()  # only the known local child started for this connection/callback
            proc.wait(timeout=2)


class Pipe:
    def __init__(self, proc, check):
        self._check = check
        self._wfd, self._rfd = proc.stdin.fileno(), proc.stdout.fileno()
        self._buf = bytearray()
        os.set_blocking(self._wfd, False)
        os.set_blocking(self._rfd, False)

    def put(self, value):
        data = memoryview(canonical(value) + b"\n")
        require(len(data) <= _FRAME_BYTES, "fixture_frame_too_large")
        end = time.monotonic() + _IO_SECONDS
        while data:
            self._check()
            require(time.monotonic() < end, "fixture_transport_timeout")
            if select.select([], [self._wfd], [], 0.05)[1]:
                try:
                    data = data[os.write(self._wfd, data):]
                except BlockingIOError:
                    pass
                except BrokenPipeError:
                    raise IEHError("fixture_channel_closed_unconfirmed") from None

    def get(self):
        end = time.monotonic() + _IO_SECONDS
        while True:
            self._check()
            pos = self._buf.find(b"\n")
            if pos >= 0:
                raw = bytes(self._buf[:pos])
                del self._buf[:pos+1]
                return loads(raw, _FRAME_BYTES, "invalid_fixture_frame")
            require(len(self._buf) <= _FRAME_BYTES, "fixture_frame_too_large")
            require(time.monotonic() < end, "fixture_transport_timeout")
            if select.select([self._rfd], [], [], 0.05)[0]:
                try:
                    piece = os.read(self._rfd, 8192)
                except BlockingIOError:
                    continue
                require(bool(piece), "fixture_channel_closed_unconfirmed")
                self._buf.extend(piece)


class Client:
    """Reusable provider journal/handshake; fixed local launcher in this distribution."""
    def __init__(self, controller, ledger, *, observe=None):
        self.controller = controller
        self.ledger = ledger
        self.observe = observe or (lambda _stage: None)
        self.grant = ledger.grant()
        self.id = self.grant["id"]
        self.scope = self.grant["scope"]
        self.worker = self.scope["worker"]

    def _live(self):
        require(self.ledger.grant()["id"] == self.id, "fixture_grant_changed")

    def _controller(self):
        c = control(self.controller, "status")
        require(scope_matches(self.scope, identity(self.controller), c), "fixture_controller_scope_changed")
        return c

    def _current_request(self, item):
        self._live()
        v = self._controller()
        require(v["status"] == "waiting_reply" and v["claimed"] is True
                and v["operation_id"] == item["operation_id"] and v["round"] == item["number"],
                "fixture_controller_not_accepting_operation")

    @contextmanager
    def _channel(self, hello):
        self._live()
        self._controller()
        proc = _process(_SCRIPT, ["--state", str(self.controller.root), "goal-loop", "channel",
                                  "--worker", self.worker], stdout=subprocess.PIPE)
        try:
            pipe = Pipe(proc, self._live)
            pipe.put(hello)
            yield pipe
        finally:
            _finish_owned(proc)

    def _invoke(self, request):
        self._current_request(request)
        # Only this shipped pure program may run. Candidate data is stdin, never argv,
        # shell command, path to executable code, inherited account or network secret.
        child_lease, owner_lease = os.pipe2(os.O_CLOEXEC)
        proc = None
        try:
            proc = _process(_CALLBACK, [str(self.ledger.state.root), self.id, str(child_lease)],
                            stdout=subprocess.DEVNULL, pass_fds=(child_lease,))
            os.close(child_lease)
            child_lease = None
            end = time.monotonic() + _CALLBACK_SECONDS
            data = canonical(request)
            while True:
                self._current_request(request)
                require(time.monotonic() < end, "fixture_callback_timeout_unconfirmed")
                try:
                    proc.communicate(input=data, timeout=0.05)
                    break
                except subprocess.TimeoutExpired:
                    data = None  # Python continues the existing input, no second process.
            require(proc.returncode == 0, "fixture_callback_unconfirmed")
        finally:
            os.close(owner_lease)
            if child_lease is not None:
                os.close(child_lease)
            if proc is not None:
                _finish_owned(proc)

    def _acknowledge(self, observed):
        self._controller()
        self.ledger.acknowledge(observed)

    def _send_existing(self, pipe, item):
        require(item["stage"] == "result_saved", "fixture_no_existing_result_never_reexecute")
        self._current_request(item)
        pipe.put({"type": "result", "operation_id": item["operation_id"], "result": item["result"]})

    def _reconcile(self, item):
        self.observe("starting_result_only_reconciliation")
        with self._channel({"type": "recover", "operation_id": item["operation_id"]}) as link:
            frame = link.get()
            if exact(frame, "type", "status") and frame["type"] == "stop" and frame["status"] in BLOCKED:
                return self._stopped(frame["status"])
            if exact(frame, "type", "operation") and frame["type"] == "reconcile":
                validate_reconciliation(frame["operation"], item, self.scope)
                if item["stage"] != "result_saved":
                    return {"status": "unconfirmed", "reason": "no_existing_fixture_result_never_reexecute"}
                self._send_existing(link, item)
                frame = link.get()
            require(exact(frame, "type", "receipt") and frame["type"] == "receipt",
                    "fixture_reconciliation_receipt_unavailable")
            self._acknowledge(frame["receipt"])
            return {"status": "reconciled", "reason": "existing_receipt_without_callback"}

    def _stopped(self, status):
        require(status in BLOCKED | {"completed", "in_flight"}, "invalid_fixture_stop")
        if status == "in_flight":
            return {"status": "unconfirmed", "reason": "controller_has_claim_without_local_acceptance"}
        observed = self._controller()["status"]
        require(status == observed, "fixture_stop_not_confirmed")
        return {"status": status, "reason": "controller_" + status}

    def run(self, reconcile_only=False):
        with self.ledger.lease():
            self._controller()
            if item := self.ledger.pending():
                recovered = self._reconcile(item)
                if reconcile_only or recovered["status"] != "reconciled":
                    return self.summary(recovered)
            elif reconcile_only:
                return self.summary({"status": "no_pending", "reason": "result_lookup_only"})
            if self._controller()["status"] in ACTIVE and self.ledger.remaining() == 0:
                return self.summary(self._callback_limit())
            outcome = self._drive()
            return self.summary(outcome)

    @staticmethod
    def _callback_limit():
        return {"status": "provider_budget_limited", "reason": "fixture_callback_limit"}

    def _drive(self):
        with self._channel({"type": "ready", "flow": FLOW}) as link:
            while True:
                frame = link.get()
                if exact(frame, "type", "status") and frame["type"] == "stop":
                    return self._stopped(frame["status"])
                require(exact(frame, "type", "request") and frame["type"] == "request",
                        "fixture_expected_new_request")
                req = frame["request"]
                validate_request(self.grant, req)
                self._current_request(req)
                self.ledger.reserve(req)
                self.observe("provider_accepted")
                self._invoke(req)
                item = self.ledger.pending()
                self.observe("fixture_result_saved")
                self._send_existing(link, item)
                frame = link.get()
                if exact(frame, "type", "status") and frame["type"] == "stop" and frame["status"] in BLOCKED:
                    return self._stopped(frame["status"])
                if exact(frame, "type", "receipt") and frame["type"] == "receipt":
                    self._acknowledge(frame["receipt"])
                    return {"status": "reconciled", "reason": "receipt_only_no_next_dispatch"}
                require(exact(frame, "type", "number", "operation_id", "status") and frame["type"] == "commit"
                        and frame["operation_id"] == req["operation_id"] and frame["number"] == req["number"]
                        and frame["status"] in {"queued", "budget_limited", "completed"},
                        "fixture_unexpected_commit")
                self.observe("controller_committed")
                actual = receipt(self.controller, self.worker, req["operation_id"])
                self._acknowledge(actual)
                if frame["status"] == "queued":
                    if actual["goal_status"] in BLOCKED:
                        return self._stopped(actual["goal_status"])
                    require(actual["goal_status"] == "queued", "fixture_continuation_state_changed")
                    if self.ledger.remaining() == 0:
                        return self._callback_limit()
                    self.observe("provider_acknowledged")
                    link.put({"type": "continue", "operation_id": item["operation_id"]})
                else:
                    return self._stopped(frame["status"])

    def summary(self, outcome):
        return {**self.ledger.status(), **outcome, "controller_status": self._controller()["status"]}


def execute(controller, args):
    ledger = Ledger(State(args.ledger))
    scoped = identity(controller)
    require(scoped != identity(ledger.state), "controller_and_fixture_ledger_must_be_separate")
    mode = args.provider_action
    if mode == "arm":
        return {"status": "armed", **ledger.arm(scoped, control(controller, "status"), args.goal,
                args.worker, args.fixture, args.seconds, args.max_callbacks)}
    if mode in {"status", "revoke"}:
        # Both are read/control for this provider only, not the controller or signed-in platform.
        require(ledger.matches(scoped, control(controller, "status")), "fixture_controller_scope_changed")
        return ledger.status() if mode == "status" else {"status": "revoked", **ledger.revoke()}
    client = Client(controller, ledger)
    try:
        return client.run(reconcile_only=mode == "reconcile")
    except IEHError as e:
        # A missing or ambiguous callback/receipt is never automatically replayed.
        return client.summary({"status": "unconfirmed", "reason": e.code})
