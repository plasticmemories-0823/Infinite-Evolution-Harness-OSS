"""Official Codex App Server read-only bridge for a prospective IEH Parent 6 binding.

A real protocol handshake is not an authorized thread enrollment or admission
fence. This module implements neither a model turn nor a background scheduler.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import selectors
import stat
import subprocess
import sys
import tempfile
import time
import uuid

if __name__ == "__main__":
    # The shell launcher uses Python isolated mode. Only trust packaged imports.
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from ieh_parent6_continue import CHILDREN, Operation, canonical, digest, ident, positive, sha

SCHEMA = "ieh.parent6-app-server-readonly/v1"
SIGNAL = "ieh.parent6-app-server-lifecycle/v1"
DEFAULT_CODEX = "/opt/codex/bin/codex"
UNSHARE = "/usr/bin/unshare"
MAX_FRAME = 1 << 20
PROBE_SECONDS = 8
NOTICE_LIMIT = 96
EVENTS = frozenset(("turn/started", "turn/completed"))
TERMINALS = frozenset(("completed", "failed", "interrupted"))
READ_METHODS = frozenset(("thread/loaded/list", "thread/read", "thread/goal/get"))


class ProtocolRefused(ValueError):
    pass


def require(ok, code):
    if not ok:
        raise ProtocolRefused(code)


def _object(pairs):
    out = {}
    for key, value in pairs:
        require(key not in out, "duplicate_jsonrpc_key")
        out[key] = value
    return out


def _not_json(_):
    raise ProtocolRefused("invalid_jsonrpc_constant")


def decode_frame(raw):
    require(type(raw) is bytes and 0 < len(raw) <= MAX_FRAME, "invalid_jsonrpc_frame_size")
    try:
        frame = json.loads(raw.decode("utf-8"), object_pairs_hook=_object, parse_constant=_not_json)
    except (ValueError, RecursionError):
        raise ProtocolRefused("invalid_jsonrpc_frame") from None
    require(type(frame) is dict and frame.get("jsonrpc", "2.0") == "2.0", "invalid_jsonrpc_envelope")
    return frame


class ReadOnlyStdio:
    """An exclusive stdio pipe to the fresh App Server process that we own."""

    def __init__(self, process, *, probe_thread_id=None):
        self.process = process
        self._probe_thread_id = probe_thread_id
        self.buffer = bytearray()
        self.seq = 0
        self.state = "NEW"
        self.notifications = []

    def _send(self, frame):
        require(self.process.stdin is not None, "server_pipe_unavailable")
        self.process.stdin.write(canonical(frame) + b"\n")
        self.process.stdin.flush()

    def _frame(self, deadline):
        require(self.process.stdout is not None, "server_pipe_unavailable")
        with selectors.DefaultSelector() as selector:
            selector.register(self.process.stdout, selectors.EVENT_READ)
            while True:
                boundary = self.buffer.find(b"\n")
                if boundary >= 0:
                    raw = bytes(self.buffer[:boundary])
                    del self.buffer[:boundary+1]
                    return decode_frame(raw)
                remaining = deadline - time.monotonic()
                require(0 < remaining and len(self.buffer) <= MAX_FRAME, "server_frame_timeout_or_size")
                require(bool(selector.select(remaining)), "server_protocol_timeout")
                data = os.read(self.process.stdout.fileno(), 64 * 1024)
                require(bool(data), "server_closed_protocol_pipe")
                self.buffer.extend(data)

    def _request(self, method, params):
        require((self.state == "NEW" and method == "initialize")
                or (self.state == "READY" and method in READ_METHODS),
                "model_or_unapproved_rpc_denied")
        require(type(params) is dict, "invalid_request_params")
        if method == "thread/loaded/list":
            require(not params, "metadata_probe_params_not_exact")
        elif method in ("thread/read", "thread/goal/get"):
            expected = {"threadId": self._probe_thread_id}
            if method == "thread/read":
                expected["includeTurns"] = False
            require(self._probe_thread_id is not None and params == expected
                    and ("includeTurns" not in params or params["includeTurns"] is False),
                    "only_fresh_synthetic_thread_allowed")
        self.seq += 1
        index = self.seq
        deadline = time.monotonic() + PROBE_SECONDS
        self._send({"id": index, "method": method, "params": params})
        for _ in range(NOTICE_LIMIT):
            frame = self._frame(deadline)
            if type(frame.get("method")) is str:
                # Do not answer server requests; this probe is not a tool or
                # approval client. Only remember notification method labels.
                require("id" not in frame, "server_requested_action_not_authorized")
                require(len(self.notifications) < NOTICE_LIMIT, "too_many_server_notifications")
                if frame["method"] in ("remoteControl/status/changed", "configWarning"):
                    self.notifications.append(frame["method"])
                continue
            require(type(frame.get("id")) is int and frame["id"] == index
                    and ("result" in frame) != ("error" in frame), "unmatched_rpc_response")
            return frame
        raise ProtocolRefused("too_many_server_notifications")

    def initialize(self, *, expected_codex_home):
        # No attestation, experimental, or automatic OAuth/browser authorization.
        f = self._request("initialize", {
            "clientInfo": {"name": "ieh_parent6_readonly", "version": "1.0"},
            "capabilities": {"experimentalApi": False, "explicitGatewayOauth": True},
        })
        data = f.get("result")
        require(type(data) is dict and data.get("codexHome") == str(expected_codex_home)
                and data.get("platformFamily") == "unix" and data.get("platformOs") == "linux"
                and type(data.get("userAgent")) is str and bool(data["userAgent"]),
                "unexpected_or_unisolated_app_server")
        self._send({"method": "initialized", "params": {}})
        self.state = "READY"
        return data["userAgent"]

    def loaded_empty(self):
        f = self._request("thread/loaded/list", {})
        d = f.get("result")
        return type(d) is dict and d.get("data") == []

    def synthetic_missing_thread(self, method, thread_id):
        require(method in ("thread/read", "thread/goal/get"), "not_a_probe_method")
        arg = {"threadId": thread_id}
        if method == "thread/read":
            arg["includeTurns"] = False
        f = self._request(method, arg)
        err = f.get("error")
        require(type(err) is dict and type(err.get("code")) is int and type(err.get("message")) is str,
                "synthetic_thread_not_rejected")
        s = err["message"].lower()
        absent = any(v in s for v in ("not found", "no rollout", "unknown thread", "not loaded", "no thread"))
        return err["code"], absent


def _safe_executable(binary):
    p = Path(binary)
    require(p.is_absolute() and p.resolve(strict=True) == p and p.is_file(), "exact_executable_required")
    info = p.stat()
    require(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) & 0o022 == 0
            and os.access(p, os.X_OK), "unsafe_executable_path")
    return str(p)


def real_probe(*, codex=DEFAULT_CODEX, enable_goals=False, expected_binary_sha256=None):
    """No credentials/history inherited; empty work dir; no network or model."""
    require(codex == DEFAULT_CODEX or digest(expected_binary_sha256),
            "alternate_codex_binary_must_be_independently_pinned")
    binary, unshare = _safe_executable(codex), _safe_executable(UNSHARE)
    if expected_binary_sha256 is not None:
        require(digest(expected_binary_sha256), "invalid_binary_sha256")
        binary_digest = hashlib.sha256()
        with open(binary, "rb") as f:
            for block in iter(lambda: f.read(64 * 1024), b""):
                binary_digest.update(block)
        require(binary_digest.hexdigest() == expected_binary_sha256, "codex_binary_pin_mismatch")
    with tempfile.TemporaryDirectory(prefix="ieh-parent6-app-server-", dir="/tmp") as scope:
        root = Path(scope)
        tmp, home, cwd = (root / x for x in ("tmp", "home", "empty"))
        codex_home = home / ".codex"
        for d in (tmp, home, cwd, codex_home):
            d.mkdir(mode=0o700)
        clean = {"PATH": "/usr/bin:/bin", "HOME": str(home), "CODEX_HOME": str(codex_home),
                 "LANG": "C.UTF-8", "TMPDIR": str(tmp)}
        command = [unshare, "--user", "--map-root-user", "--net", "--", binary,
                   "app-server", "--listen", "stdio://"]
        if enable_goals:
            command += ["--enable", "goals"]
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, cwd=cwd, env=clean, bufsize=0,
                              close_fds=True) as process:
            try:
                unknown = str(uuid.uuid4())
                stream = ReadOnlyStdio(process, probe_thread_id=unknown)
                user_agent = stream.initialize(expected_codex_home=codex_home)
                require(stream.loaded_empty(), "isolated_app_server_not_empty")
                read_error, read_absent = stream.synthetic_missing_thread("thread/read", unknown)
                goal_error, goal_absent = stream.synthetic_missing_thread("thread/goal/get", unknown)
                require(read_absent, "metadata_only_read_not_confirmed")
                process.stdin.close()
                require(process.wait(timeout=PROBE_SECONDS) == 0, "app_server_exit_unsuccessful")
                # The initialized userAgent contains this anonymous client label
                # and version info. Export a digest, never the raw header/path.
                return {"schema": SCHEMA, "status": "isolated_official_protocol_ready",
                        "server_user_agent_sha256": sha(user_agent.encode("utf-8")),
                        "binary_source": "environment_supplied_codex" if codex == DEFAULT_CODEX
                                         else "independently_pinned_alternate",
                        "handshake_verified": True, "isolated_no_loaded_threads": True,
                        "synthetic_metadata_read_error": read_error,
                        "synthetic_goal_get_error": goal_error,
                        "goal_get_recognized_for_absent_thread": goal_absent and goal_error != -32601,
                        "goals_flag_this_process_only": bool(enable_goals),
                        "real_notification_methods": sorted(set(stream.notifications)),
                        "real_worker_thread_verified": False, "admission_fence_verified": False,
                        "send_enabled": False, "history_requested": False,
                        "any_model_or_session_started": False, "native_dot_runtime_connected": False}
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=PROBE_SECONDS)


@dataclass(frozen=True)
class TurnLink:
    """A prospective link verified by the original authorized App Server receiver."""

    operation_identity: tuple
    connection_id: str
    connection_epoch: str
    rpc_id: int | str
    thread_id: str
    turn_id: str

    @property
    def channel(self):
        return self.connection_id, self.connection_epoch

    @property
    def turn_key(self):
        return (*self.channel, self.thread_id, self.turn_id)


@dataclass
class _Bound:
    link: TurnLink
    stage: int = 0
    frame_no: int = 0


class AuthorizedTurnObserver:
    """Fanout from a verified first-party receiver; not a second private reader.

    verify_link(op, link, ack, proof) must independently check the current
    authorized user/receiver, the actual native thread and outgoing RPC, and its
    direct reply on this live transport generation. verify_frame(link, n, frame,
    proof) must validate the actual data from that same live connection and
    bind its monotonic receiver sequence. No public config supplies either one.
    The observer discards raw body fields and does not write to Parent6State.
    Use one serial observer per owner receiver.
    """

    def __init__(self, *, verify_link=None, verify_frame=None, clock_ms=None):
        self.verify_link, self.verify_frame = verify_link, verify_frame
        self.clock_ms = clock_ms or (lambda: time.time_ns() // 1_000_000)
        self._bound = {}
        self._retired_channels = set()

    def attach(self, op, link, ack, *, proof=None):
        """Link only an already authorized exact outbound RPC ACK, never start."""
        require(callable(self.verify_link) and callable(self.verify_frame), "trusted_receiver_not_connected")
        require(type(op) is Operation and digest(op.goal_id) and type(op.seat) is int and op.seat in CHILDREN
                and all(ident(x) for x in (op.binding_id, op.operation_id, op.request_id))
                and positive(op.round) and positive(op.goal_epoch)
                and type(link) is TurnLink and link.operation_identity == op.identity
                and all(ident(x) for x in (*link.channel, link.thread_id, link.turn_id))
                and (positive(link.rpc_id) or ident(link.rpc_id))
                and link.channel not in self._retired_channels, "invalid_native_turn_link")
        result = ack.get("result") if type(ack) is dict else None
        turn = result.get("turn") if type(result) is dict else None
        require(type(turn) is dict and turn.get("id") == link.turn_id and "error" not in ack
                and "method" not in ack and type(ack.get("id")) is type(link.rpc_id)
                and ack["id"] == link.rpc_id, "missing_exact_turn_start_ack")
        try:
            ok = self.verify_link(op, link, ack, proof) is True
        except (OSError, ValueError, RuntimeError):
            ok = False
        require(ok, "official_outbound_rpc_link_unverified")
        key = (op.goal_id, op.seat)
        previous = self._bound.get(key)
        if previous is not None and previous.link == link:
            return "already_linked"  # never clear lifecycle state on ACK replay
        require(previous is None or (previous.stage == 2 and
                                     op.round > previous.link.operation_identity[4]),
                "turn_binding_already_active")
        require(not any(v.link.turn_key == link.turn_key for v in self._bound.values()),
                "native_turn_conflicts_with_another_operation")
        self._bound[key] = _Bound(link)
        return "linked_ack_not_started"

    def detach(self, connection_id, connection_epoch):
        """Detach on disconnect. Never infer terminal or authorize a resend."""
        channel = connection_id, connection_epoch
        require(all(ident(x) for x in channel), "invalid_connection_epoch")
        self._retired_channels.add(channel)
        keys = [k for k, v in self._bound.items() if v.link.channel == channel]
        for k in keys:
            del self._bound[k]
        return len(keys)

    def consume_before_ack(self, link, frames):
        """An owning receiver may buffer only its prospective live notifications
        while the ACK is in flight, then feed their original order after attach.
        This is not a replay from stored conversation history.
        """
        require(type(link) is TurnLink and type(frames) is tuple and len(frames) <= NOTICE_LIMIT
                and any(v.link == link for v in self._bound.values()), "invalid_owned_pre_ack_batch")
        seen, seq = [], 0
        for packet in frames:
            require(type(packet) is tuple and len(packet) == 3 and positive(packet[0])
                    and packet[0] > seq, "invalid_owned_pre_ack_batch")
            seq = packet[0]
        for n, frame, proof in frames:
            args = frame.get("params") if type(frame) is dict else None
            turn = args.get("turn") if type(args) is dict else None
            if type(turn) is not dict or (args.get("threadId"), turn.get("id")) != (link.thread_id, link.turn_id):
                continue
            event = self.consume(*link.channel, n, frame, proof=proof)
            if event is not None:
                seen.append(event)
        return seen

    def consume(self, connection_id, connection_epoch, frame_no, frame, *, proof=None):
        """Accept only a genuine STARTED then terminal on the exact turn."""
        if (not callable(self.verify_frame) or not positive(frame_no) or type(frame) is not dict
                or "id" in frame or type(frame.get("method")) is not str or frame["method"] not in EVENTS
                or frame.get("jsonrpc", "2.0") != "2.0"):
            return None
        args = frame.get("params")
        turn = args.get("turn") if type(args) is dict else None
        if type(turn) is not dict:
            return None
        key = (connection_id, connection_epoch, args.get("threadId"), turn.get("id"))
        item = next((a for a in self._bound.values() if a.link.turn_key == key), None)
        if item is None or frame_no <= item.frame_no or item.stage == 2:
            return None
        try:
            authentic = self.verify_frame(item.link, frame_no, frame, proof) is True
        except (OSError, ValueError, RuntimeError):
            authentic = False
        if not authentic:
            return None
        # An authentic out-of-order frame must not later be replayed as fresh.
        item.frame_no = frame_no
        native = turn.get("status")
        if frame["method"] == "turn/started":
            if item.stage != 0 or native != "inProgress":
                return None
            kind, sequence = "STARTED", 1
        else:
            if item.stage != 1 or type(native) is not str or native not in TERMINALS:
                return None
            kind, sequence = "TERMINAL_OBSERVED", 2
        now = self.clock_ms()
        if not positive(now):
            return None
        item.stage, item.frame_no = sequence, frame_no
        link = item.link
        goal, seat, binding, epoch, round_number, operation, request_id = link.operation_identity
        structure = {"schema": SIGNAL, "source": "codex_app_server", "goal_id": goal,
                     "seat": seat, "binding_sha256": sha(binding.encode()), "goal_epoch": epoch,
                     "round": round_number, "operation_id": operation, "request_id": request_id,
                     "thread_sha256": sha(link.thread_id.encode()), "turn_sha256": sha(link.turn_id.encode()),
                     "connection_epoch_sha256": sha(link.connection_epoch.encode()),
                     "receiver_sequence": frame_no, "sequence": sequence,
                     "kind": kind, "native_turn_status": native, "observed_at_ms": now,
                     "goal_satisfied": False, "runtime_authority": False}
        structure["evidence_sha256"] = sha(canonical(structure))
        return structure


def cli(argv=None):
    ap = argparse.ArgumentParser(prog="ieh-parent6-app-server", allow_abbrev=False)
    ap.add_argument("action", choices=("probe",))
    ap.add_argument("--codex", default=DEFAULT_CODEX, help="the authorized installed Codex executable")
    ap.add_argument("--expected-binary-sha256", help="independent provenance pin required for an alternate binary")
    ap.add_argument("--enable-goals", action="store_true", help="enable Goals only in the throwaway process")
    a = ap.parse_args(argv)
    try:
        report = real_probe(codex=a.codex, enable_goals=a.enable_goals,
                            expected_binary_sha256=a.expected_binary_sha256)
        rc = 0
    except (ProtocolRefused, OSError, subprocess.SubprocessError) as e:
        report = {"schema": SCHEMA, "status": "official_protocol_unavailable",
                  "reason": str(e) if type(e) is ProtocolRefused else type(e).__name__,
                  "send_enabled": False, "native_dot_runtime_connected": False}
        rc = 2
    print(json.dumps(report, sort_keys=True))
    return rc


if __name__ == "__main__":
    raise SystemExit(cli())
