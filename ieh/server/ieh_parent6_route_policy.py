"""IEH-only Dot/Parent-6 boundary. No platform-private channel is controlled here."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from contextlib import contextmanager
import json
import os
from pathlib import Path
import stat
import time

from ieh_parent6_continue import CHILDREN, canonical, digest, ident, positive, sha

ROOT_SEAT6_COMMUNICATION_POLICY = "explicit_user_visible_relay_only"
SCHEMA = "ieh.parent6-owner-relay/v1"
MONITOR = "ieh.parent6-structured-monitor/v1"
MAX_RELAY_BYTES = 16 * 1024
FRESH_MS = 5 * 60 * 1000
DOT, SIX = "dot", "seat6"
FORWARD, REPLY = "explicit_owner_forward", "corresponding_reply"
FLAGS = os.O_NOFOLLOW | os.O_CLOEXEC


@dataclass(frozen=True)
class RelayRef:
    goal_id: str
    route_id: str
    source: str
    target: str
    kind: str
    conversation_ref: str
    owner_message_ref: str
    payload_sha256: str
    source_binding_ref: str
    target_binding_ref: str
    reply_to_route_id: str | None = None


@dataclass(frozen=True)
class RelayRequest:
    ref: RelayRef
    payload: bytes


@dataclass(frozen=True)
class VerifiedRelay:
    """Only the enrolled owner conversation verifier may issue this value."""
    ref: RelayRef
    expires_at_ms: int


@dataclass(frozen=True)
class DeliveredRelay:
    ref: RelayRef
    message_ref: str


def _shape(request):
    if type(request) is not RelayRequest or type(request.ref) is not RelayRef:
        return False
    r = request.ref
    if not (digest(r.goal_id) and digest(r.payload_sha256) and all(ident(x) for x in
            (r.route_id, r.conversation_ref, r.owner_message_ref, r.source_binding_ref,
             r.target_binding_ref)) and r.source_binding_ref != r.target_binding_ref
            and type(request.payload) is bytes and 0 < len(request.payload) <= MAX_RELAY_BYTES
            and sha(request.payload) == r.payload_sha256):
        return False
    try:
        if not request.payload.decode("utf-8").strip():
            return False
    except UnicodeError:
        return False
    if (r.source, r.target, r.kind) == (DOT, SIX, FORWARD):
        return r.reply_to_route_id is None
    if (r.source, r.target, r.kind) == (SIX, DOT, REPLY):
        return ident(r.reply_to_route_id) and r.reply_to_route_id != r.route_id
    return False


def _key(kind, value):
    return kind + "-" + sha(canonical(value))


def _scope(ref, *, reverse=False):
    bindings = (ref.target_binding_ref, ref.source_binding_ref) if reverse else (
        ref.source_binding_ref, ref.target_binding_ref)
    return sha(canonical([ref.goal_id, ref.conversation_ref, ref.owner_message_ref, *bindings]))


class RelayClaims:
    """Durable, digest-only single use. A crash/timeout never releases the claim.

    Use an explicit existing 0700 owner directory on storage that supports
    O_EXCL/fsync. No paths are supplied by message data.
    """

    def __init__(self, directory):
        self.directory = Path(directory)
        if not self.directory.is_absolute() or ".." in self.directory.parts:
            raise ValueError("exact_private_relay_directory_required")

    @contextmanager
    def _dir(self):
        dirs = os.O_RDONLY | os.O_DIRECTORY | FLAGS
        fd = os.open("/", dirs)
        try:
            for part in self.directory.parts[1:]:
                leaf = os.open(part, dirs, dir_fd=fd)
                os.close(fd)
                fd = leaf
            info = os.fstat(fd)
            if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise ValueError("private_relay_directory_required")
            yield fd
        finally:
            os.close(fd)

    @staticmethod
    def _new(fd, name, value):
        try:
            d = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | FLAGS, 0o600, dir_fd=fd)
        except FileExistsError:
            return False
        with os.fdopen(d, "wb") as out:
            out.write(canonical(value))
            out.flush()
            os.fsync(out.fileno())
        os.fsync(fd)
        return True

    @staticmethod
    def _read(fd, name):
        try:
            d = os.open(name, os.O_RDONLY | os.O_NONBLOCK | FLAGS, dir_fd=fd)
        except FileNotFoundError:
            return None
        with os.fdopen(d, "rb") as inp:
            info = os.fstat(inp.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600
                    or not 0 < info.st_size <= 1024):
                raise ValueError("invalid_relay_claim")
            raw = inp.read(1025)
        if len(raw) != info.st_size:
            raise ValueError("incomplete_relay_claim")
        return json.loads(raw)

    def claim(self, ref):
        with self._dir() as fd:
            if ref.kind == REPLY:
                prior = self._read(fd, _key("delivered", ref.reply_to_route_id))
                if (type(prior) is not dict or prior.get("kind") != FORWARD
                        or prior.get("scope_sha256") != _scope(ref, reverse=True)):
                    return "missing_exact_forward_delivery"
                once = _key("reply-once", ref.reply_to_route_id)
            else:
                once = _key("forward-once", [_scope(ref), ref.payload_sha256])
            v = {"ref_sha256": sha(canonical(asdict(ref)))}
            if not self._new(fd, _key("claimed", ref.route_id), v):
                return "route_already_claimed"
            if not self._new(fd, once, v):
                return "owner_action_already_claimed"
        return "claimed"

    def mark_delivered(self, ref, message_ref):
        with self._dir() as fd:
            claim = self._read(fd, _key("claimed", ref.route_id))
            if claim != {"ref_sha256": sha(canonical(asdict(ref)))}:
                return False
            return self._new(fd, _key("delivered", ref.route_id), {
                "kind": ref.kind, "scope_sha256": _scope(ref),
                "delivery_sha256": sha(canonical(message_ref)),
            })


class RelayPolicy:
    """Send only through a trusted owner-visible route, never a private sender.

    The embedding must verify owner identity, the actual conversation, and the
    owner's explicit exact forwarding request (or its corresponding reply).
    Setting visible=True or constructing VerifiedRelay at the call site is not
    proof: the enrolled verifier must independently validate the underlying
    host evidence. No such adapter is enabled by the standalone IEH CLI.
    """

    def __init__(self, claims, *, verify=None, deliver=None, clock_ms=None):
        self.claims, self.verify, self.deliver = claims, verify, deliver
        self.clock_ms = clock_ms or (lambda: time.time_ns() // 1_000_000)

    def relay(self, request, *, proof=None):
        def outcome(status, *, delivered=False):
            return {"schema": SCHEMA, "policy": ROOT_SEAT6_COMMUNICATION_POLICY,
                    "status": status, "delivered": delivered, "platform_enforced": False}

        if not callable(self.verify) or not callable(self.deliver) or self.claims is None:
            return outcome("trusted_owner_visible_route_unavailable")
        if not _shape(request):
            return outcome("relay_request_denied")
        ref = request.ref
        try:
            authorization = self.verify(ref, proof)
            now = self.clock_ms()
            if (type(authorization) is not VerifiedRelay or type(authorization.ref) is not RelayRef
                    or authorization.ref != ref
                    or not positive(authorization.expires_at_ms) or not positive(now)
                    or not now < authorization.expires_at_ms <= now + FRESH_MS):
                return outcome("owner_forward_or_reply_unverified")
            claim = self.claims.claim(ref)
            if claim != "claimed":
                return outcome(claim)
        except (OSError, ValueError, RuntimeError):
            return outcome("owner_route_not_claimable")
        if self.clock_ms() >= authorization.expires_at_ms:
            return outcome("authorization_expired_before_delivery")
        try:
            receipt = self.deliver(ref, request.payload)
            if (type(receipt) is not DeliveredRelay or type(receipt.ref) is not RelayRef or receipt.ref != ref
                    or not ident(receipt.message_ref)
                    or not self.claims.mark_delivered(ref, receipt.message_ref)):
                return outcome("delivery_unconfirmed_do_not_replay")
        except (OSError, ValueError, RuntimeError):
            return outcome("delivery_unconfirmed_do_not_replay")
        return outcome("owner_visible_delivery_recorded", delivered=True)


MONITOR_FIELDS = {
    "schema", "goal_id", "parent_seat", "child_seat", "binding_sha256", "operation_sha256",
    "receipt_sha256", "sequence", "kind", "evidence_sha256", "observed_at_ms",
}
MONITOR_KINDS = {"STARTED", "PROGRESS", "SUCCEEDED", "RETRYABLE_FAILED", "FAILED", "FENCED"}


def check_monitor_receipt(frame, *, proof=None, verify=None):
    """Strict shape plus a trusted verification check; never a chat grant."""
    if not (callable(verify) and type(frame) is dict and set(frame) == MONITOR_FIELDS
            and frame["schema"] == MONITOR and type(frame["parent_seat"]) is int
            and frame["parent_seat"] == 6 and type(frame["child_seat"]) is int
            and frame["child_seat"] in CHILDREN and type(frame["kind"]) is str
            and frame["kind"] in MONITOR_KINDS and positive(frame["sequence"])
            and positive(frame["observed_at_ms"])
            and all(digest(frame[k]) for k in ("goal_id", "binding_sha256", "operation_sha256",
                                              "receipt_sha256", "evidence_sha256"))):
        return False
    try:
        return verify(dict(frame), proof) is True
    except (OSError, ValueError, RuntimeError):
        return False
