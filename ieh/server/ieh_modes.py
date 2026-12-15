"""Persistent, bounded mode and attempt state for the local IEH harness.

This module schedules no external work and executes no command. Its caller
must keep start/stop operations behind the explicitly authorized local CLI.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import time
from ieh_support import EDGE_IDS


class ModeError(RuntimeError):
    """A safe local mode or admission decision, without sensitive input."""


@dataclass(frozen=True, slots=True)
class Ticket:
    epoch: int
    nonce: str
    candidate_sha256: str


_TRACKS = frozenset({"math", "format", "ui", "backend", "receipt-timing", *EDGE_IDS})
_USER_GATES = frozenset({"clear", "input", "approval"})
_MAX_SECONDS = 3600
_MAX_CHECKS = 32
_MAX_ATTEMPTS = 16
_MAX_HOST_STARTS = 4
_MAX_TURN_SECONDS = 30
_LOCAL_TURN_TRACKS = frozenset(("math", "format"))
_TURN_STATES = frozenset(("requested", "claimed", "checkpoint_written", "revoked", "expired", "unconfirmed"))
_MAX_STORED = 128
_MAX_STATE_BYTES = 2 * 1024 * 1024
_MAX_EVIDENCE_BYTES = 12 * 1024
_SHA256 = re.compile(r"[a-f0-9]{64}\Z")
_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}\Z")
_NAME = "ieh-modes.json"
_LOCK = "ieh-modes.lock"
_ABORT_CODES = frozenset({
    "evidence_rejected", "evaluation_unavailable", "evaluation_failed", "evaluation_timeout",
    "boundary_unavailable", "deadline_exceeded", "cancelled", "revoked",
})


def _digest(value) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise ModeError("Candidate is not a valid SHA-256 digest")
    return value


def _limit(value, ceiling: int, what: str) -> int:
    if type(value) is not int or not 1 <= value <= ceiling:
        raise ModeError(f"Invalid {what} budget")
    return value


def _default_training(epoch=0) -> dict:
    return {"status": "off", "epoch": epoch, "max_attempts": 0, "attempts": 0,
            "seconds": 0, "deadline_wall": 0, "deadline_mono": 0, "boot": "",
            "pending": {}}


def _default() -> dict:
    return {"schema": 1, "goal": None, "training": _default_training(), "accepted": {}, "host": None, "turn_request": None}


def potential_host(data, goal, now, state):
    grant = data.get("host")
    return bool(grant and grant["goal_generation"] == goal["goal_generation"]
                and grant["status"] == "armed" and state._remaining(grant, now) > 0)


def _regular(fd: int) -> None:
    s = os.fstat(fd)
    if not stat.S_ISREG(s.st_mode) or s.st_uid != os.geteuid() or s.st_mode & 0o077 or s.st_nlink != 1:
        raise ModeError("Unsafe private mode record")


def _json(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, ensure_ascii=True, allow_nan=False,
                      separators=(",", ":")).encode("ascii")


def _evidence_copy(evidence):
    # The runner may submit only a small structured machine receipt. Never
    # persist evaluator prose, commands, stdout, paths, or input payloads here.
    def checked(value, depth=0):
        if depth > 8:
            raise ModeError("Invalid accepted evidence")
        if value is None or type(value) is bool:
            return value
        if type(value) is int and abs(value) <= (1 << 53) - 1:
            return value
        if type(value) is float and math.isfinite(value):
            return value
        if type(value) is str and (_LABEL.fullmatch(value) or value == "dwb.training.receipt-timing/v1"):
            return value
        if type(value) is list and len(value) <= 32:
            return [checked(v, depth + 1) for v in value]
        if type(value) is dict and len(value) <= 24:
            if any(not isinstance(k, str) or not _LABEL.fullmatch(k) for k in value):
                raise ModeError("Invalid accepted evidence field")
            return {k: checked(v, depth + 1) for k, v in value.items()}
        raise ModeError("Invalid accepted evidence")
    if type(evidence) is not dict:
        raise ModeError("Invalid accepted evidence")
    evidence = checked(evidence)
    if len(_json(evidence)) > _MAX_EVIDENCE_BYTES:
        raise ModeError("Accepted evidence exceeds limit")
    return evidence


class State:
    def __init__(self, root: Path, *, create: bool = True):
        self.root = Path(root).absolute()
        try:
            if create:
                self.root.mkdir(mode=0o700, exist_ok=True)
            with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as boot:
                self._boot = boot.read(128).strip()
            if re.fullmatch(r"[a-f0-9-]{36}", self._boot) is None:
                raise ModeError("Could not establish a stable local timing domain")
            fd = self._open_root()
            os.close(fd)
        except OSError:
            raise ModeError("Private mode state unavailable") from None

    def _open_root(self) -> int:
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        st = os.fstat(fd)
        if st.st_uid != os.geteuid() or st.st_mode & 0o077:
            os.close(fd)
            raise ModeError("Mode state directory must be owned and private")
        try:
            os.stat("ieh-parent6-external.sqlite3", dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            return fd
        except BaseException:
            os.close(fd)
            raise
        os.close(fd)
        raise ModeError("External Parent 6 state requires its governed router")

    @staticmethod
    def _read(root: int):
        try:
            fd = os.open(_NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=root)
        except FileNotFoundError:
            return _default()
        with os.fdopen(fd, "rb") as file:
            _regular(file.fileno())
            raw = file.read(_MAX_STATE_BYTES + 1)
        if len(raw) > _MAX_STATE_BYTES:
            raise ModeError("Private mode state exceeds limit")
        try:
            data = json.loads(raw)
            old_keys = {"schema", "goal", "training", "accepted"}
            if (type(data) is not dict or not old_keys <= set(data) <= old_keys | {"host", "turn_request"} or
                    ("host" in data and data["host"] is not None and type(data["host"]) is not dict) or
                    ("turn_request" in data and data["turn_request"] is not None and type(data["turn_request"]) is not dict) or
                    data.get("schema") != 1 or type(data["training"]) is not dict or
                    type(data["accepted"]) is not dict or
                    (data["goal"] is not None and type(data["goal"]) is not dict)):
                raise ValueError()
            return data
        except (ValueError, TypeError, RecursionError):
            raise ModeError("Invalid private mode state") from None

    @staticmethod
    def _write(root: int, value: bytes):
        if len(value) > _MAX_STATE_BYTES:
            raise ModeError("Private mode state exceeds limit")
        tmp = ".modes-" + secrets.token_hex(12)
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                         0o600, dir_fd=root)
            with os.fdopen(fd, "wb") as file:
                file.write(value)
                file.flush()
                os.fsync(file.fileno())
            os.replace(tmp, _NAME, src_dir_fd=root, dst_dir_fd=root)
            os.fsync(root)
        finally:
            try:
                os.unlink(tmp, dir_fd=root)
            except FileNotFoundError:
                pass

    def _clock(self):
        return time.time(), time.monotonic()

    def _start_deadline(self, seconds, now):
        return {"seconds": seconds, "deadline_wall": now[0] + seconds,
                "deadline_mono": now[1] + seconds, "boot": self._boot}

    def _remaining(self, item, now) -> float:
        if item["boot"] != self._boot:
            return 0
        return max(0, min(item["deadline_wall"] - now[0], item["deadline_mono"] - now[1]))

    def _settle(self, data, now):
        goal = data["goal"]
        if goal:
            # .01 goals remain valid with no user gate and epoch zero.
            gate = goal.setdefault("user_gate", "clear")
            epoch = goal.setdefault("gate_epoch", 0)
            if not isinstance(gate, str) or gate not in _USER_GATES or type(epoch) is not int or epoch < 0:
                raise ModeError("Invalid private goal gate")
            if goal["status"] in {"running", "paused"} and self._remaining(goal, now) <= 0:
                goal["status"] = "expired"
        tr = data["training"]
        if tr["status"] == "running":
            if self._remaining(tr, now) <= 0:
                tr["status"] = "expired"
                tr["epoch"] += 1
                tr["pending"].clear()
            elif tr["attempts"] == tr["max_attempts"] and not tr["pending"]:
                tr["status"] = "exhausted"
        # A .02 state never gains a host grant merely from being opened.
        grant = data.setdefault("host", None)
        if grant:
            claimed_start = grant.setdefault("claimed_start", 0)
            if (type(claimed_start) is not int or
                    not isinstance(grant["grant_id"], str) or not re.fullmatch(r"[a-f0-9]{48}", grant["grant_id"]) or
                    not isinstance(grant["goal_generation"], str) or not re.fullmatch(r"[a-f0-9]{24}", grant["goal_generation"]) or
                    grant["status"] not in {"armed", "revoked", "expired"} or
                    type(grant["starts"]) is not int or type(grant["max_starts"]) is not int or
                    not 0 <= claimed_start <= grant["starts"] <= grant["max_starts"] <= _MAX_HOST_STARTS or grant["max_starts"] < 1):
                raise ModeError("Invalid private host authority")
            if grant["status"] == "armed" and self._remaining(grant, now) <= 0:
                grant["status"] = "expired"
        request = data.setdefault("turn_request", None)
        if request:
            if (not isinstance(request.get("id"), str) or not re.fullmatch(r"[a-f0-9]{48}", request["id"]) or
                    request.get("status") not in _TURN_STATES or request.get("track") not in _LOCAL_TURN_TRACKS or
                    type(request.get("before")) is not int or not 0 <= request["before"] < 3 or
                    type(request.get("epoch")) is not int or request["epoch"] < 0 or
                    not isinstance(request.get("generation"), str)
                    or not re.fullmatch(r"[a-f0-9]{24}", request["generation"])):
                raise ModeError("Invalid private turn request")
            if request["status"] in {"requested", "claimed"}:
                if self._remaining(request, now) <= 0:
                    request["status"] = "expired"
                elif not self._turn_matches(request, goal) or (
                        goal["status"] != "running" or goal["user_gate"] != "clear" or
                        goal["checks"] != request["before"] or potential_host(data, goal, now, self)):
                    request["status"] = "revoked"

    @contextmanager
    def _locked(self):
        try:
            root = self._open_root()
            try:
                fd = os.open(_LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                             0o600, dir_fd=root)
                try:
                    _regular(fd)
                    fcntl.flock(fd, fcntl.LOCK_EX)
                    data = self._read(root)
                    initial = _json(data)
                    now = self._clock()
                    self._settle(data, now)
                    settled = _json(data)
                    try:
                        yield data, now
                    except BaseException:
                        # An operation which raises must not publish partial
                        # mutations; persist only independent expiry updates.
                        if settled != initial:
                            self._write(root, settled)
                        raise
                    else:
                        updated = _json(data)
                        if updated != initial:
                            self._write(root, updated)
                finally:
                    os.close(fd)
            finally:
                os.close(root)
        except (OSError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
            raise ModeError("Private mode state unavailable or invalid") from None

    @contextmanager
    def _observed(self):
        # The writer atomically replaces a complete bounded JSON record.
        # Readers need neither a lock file nor any durable expiry update.
        try:
            root = self._open_root()
            try:
                data = self._read(root)
                now = self._clock()
                self._settle(data, now)
            finally:
                os.close(root)
        except (OSError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
            raise ModeError("Private mode state unavailable or invalid") from None
        yield data, now

    def _goal_view(self, item, now):
        if item is None:
            return None
        remaining = math.ceil(self._remaining(item, now)) if item["status"] in {"running", "paused"} else 0
        return {**{k: item[k] for k in ("track", "status", "max_checks", "checks", "seconds", "last_checkpoint",
                    "candidate_sha256", "goal_generation", "user_gate", "gate_epoch")},
                "checkpoints": list(item["checkpoints"]), "remaining_seconds": remaining}

    def _training_view(self, item, now):
        remaining = math.ceil(self._remaining(item, now)) if item["status"] == "running" else 0
        return {**{k: item[k] for k in ("status", "epoch", "attempts", "max_attempts", "seconds")},
                "in_flight": len(item["pending"]), "remaining_seconds": remaining}

    def status(self, *, read_only=False) -> dict:
        with (self._observed() if read_only else self._locked()) as (data, now):
            return {"goal": self._goal_view(data["goal"], now),
                    "training": self._training_view(data["training"], now)}

    def create_goal(self, track, max_checks=None, seconds=None, candidate_sha256=None) -> dict:
        if not isinstance(track, str) or track not in _TRACKS:
            raise ModeError("Unknown goal track")
        if max_checks is not None:
            max_checks = _limit(max_checks, _MAX_CHECKS, "check")
        seconds = _limit(seconds, _MAX_SECONDS, "time")
        if candidate_sha256 is not None:
            candidate_sha256 = _digest(candidate_sha256)
        with self._locked() as (data, now):
            if data["goal"] and data["goal"]["status"] in {"running", "paused"}:
                raise ModeError("Current goal must finish or be cancelled")
            goal = {"track": track, "status": "running", "max_checks": max_checks,
                    "checks": 0, "last_checkpoint": None, "checkpoints": [],
                    "candidate_sha256": candidate_sha256, "goal_generation": secrets.token_hex(12),
                    "user_gate": "clear", "gate_epoch": 0, **self._start_deadline(seconds, now)}
            data["goal"] = goal
            return self._goal_view(goal, now)

    @staticmethod
    def _check_goal_gate(goal, gate_epoch):
        if goal["user_gate"] != "clear":
            raise ModeError("Goal is waiting for a user gate")
        if gate_epoch is not None and (type(gate_epoch) is not int or gate_epoch != goal["gate_epoch"]):
            raise ModeError("Goal gate authorization is stale")

    def goal_wait(self, kind) -> dict:
        """Record the operator's user gate without resuming or advancing a goal."""
        if not isinstance(kind, str) or kind not in _USER_GATES:
            raise ModeError("Unknown goal gate")
        with self._locked() as (data, now):
            goal = data["goal"]
            if (not goal or goal["status"] not in {"running", "paused", "budget_limited"} or
                    self._remaining(goal, now) <= 0):
                raise ModeError("No controllable goal gate")
            if kind != goal["user_gate"]:
                goal["user_gate"] = kind
                goal["gate_epoch"] += 1
            return self._goal_view(goal, now)

    def checkpoint(self, label, goal_generation=None, gate_epoch=None, host_id=None, host_start=None,
                   turn_request=None, observation_sha256=None) -> dict:
        if not isinstance(label, str) or _LABEL.fullmatch(label) is None:
            raise ModeError("Checkpoint requires a short technical label")
        with self._locked() as (data, now):
            goal = data["goal"]
            if (goal is None or goal["status"] != "running" or
                    (goal["max_checks"] is not None and goal["checks"] >= goal["max_checks"]) or
                    (goal_generation is not None and goal["goal_generation"] != goal_generation)):
                raise ModeError("Goal cannot record another checkpoint")
            self._check_goal_gate(goal, gate_epoch)
            if host_id is not None or host_start is not None:
                self._verify_host(data, now, host_id, terminal=False, require_start=True, start=host_start)
            request = None
            if turn_request is not None:
                request = self._verify_turn_request(data, now, turn_request)
                if host_id is not None or not isinstance(observation_sha256, str) or not _SHA256.fullmatch(observation_sha256):
                    raise ModeError("No trusted checkpoint proof for requested turn")
            goal["checks"] += 1
            goal["last_checkpoint"] = label
            if request is not None:
                request.update(status="checkpoint_written", checkpoint=label, observation_sha256=observation_sha256)
            goal["checkpoints"].append(label)
            goal["checkpoints"] = goal["checkpoints"][-64:]
            if goal["max_checks"] is not None and goal["checks"] == goal["max_checks"]:
                goal["status"] = "budget_limited"
            return self._goal_view(goal, now)

    def goal_control(self, action) -> dict:
        if not isinstance(action, str) or action not in {"pause", "resume", "cancel"}:
            raise ModeError("Unknown goal control")
        with self._locked() as (data, now):
            goal = data["goal"]
            if not goal or goal["status"] not in {"running", "paused"}:
                raise ModeError("No controllable goal")
            target = {"pause": "paused", "resume": "running", "cancel": "cancelled"}[action]
            if action == "resume":
                self._check_goal_gate(goal, None)
            if target != goal["status"]:
                goal["status"] = target
                goal["gate_epoch"] += 1
            return self._goal_view(goal, now)

    def goal_verdict(self, state, goal_generation=None, gate_epoch=None, host_id=None, host_start=None,
                     turn_request=None) -> dict:
        """Trusted local goal runner only; the caller verifies qualifying evidence."""
        if not isinstance(state, str) or state not in {"completed", "blocked"}:
            raise ModeError("Unknown goal verdict")
        with self._locked() as (data, now):
            goal = data["goal"]
            if (not goal or goal["status"] not in {"running", "budget_limited"} or
                    (goal_generation is not None and goal["goal_generation"] != goal_generation) or
                    self._remaining(goal, now) <= 0):
                raise ModeError("Goal cannot accept a verdict")
            self._check_goal_gate(goal, gate_epoch)
            if host_id is not None or host_start is not None:
                self._verify_host(data, now, host_id, terminal=True, require_start=True, start=host_start)
            if turn_request is not None:
                receipt = self._verify_turn_request(data, now, turn_request, terminal=True)
                if host_id is not None or state != "completed" or receipt["status"] != "checkpoint_written":
                    raise ModeError("No terminal proof for requested turn")
            if state == "completed" and goal["checks"] < 1:
                raise ModeError("No goal checkpoint evidence")
            goal["status"] = state
            return self._goal_view(goal, now)

    def _host_state(self, data, now, terminal=False) -> str:
        grant = data["host"]
        if grant is None:
            return "off"
        if grant["status"] != "armed":
            return grant["status"]
        goal = data["goal"]
        if not goal or goal["goal_generation"] != grant["goal_generation"] or self._remaining(goal, now) <= 0:
            return "target_ended"
        if goal["status"] == "paused":
            return "paused"
        allowed = {"running", "budget_limited"} if terminal else {"running"}
        if goal["status"] not in allowed:
            return "target_ended"
        if goal["user_gate"] != "clear":
            return "waiting_" + goal["user_gate"]
        if data["training"]["pending"]:
            return "training_in_flight"
        if grant["starts"] >= grant["max_starts"]:
            return "start_limit"
        return "armed"

    def _host_view(self, data, now) -> dict:
        grant = data["host"]
        if grant is None:
            return {"status": "off", "grant_id": None, "goal_generation": None,
                    "starts": 0, "max_starts": 0, "seconds": 0, "remaining_seconds": 0}
        status = self._host_state(data, now)
        remaining = 0
        if status not in {"target_ended", "revoked", "expired"}:
            remaining = math.ceil(min(self._remaining(grant, now), self._remaining(data["goal"], now)))
        return {**{key: grant[key] for key in ("grant_id", "goal_generation", "starts", "max_starts", "seconds")},
                "status": status, "remaining_seconds": remaining}

    def host_status(self, *, read_only=False) -> dict:
        with (self._observed() if read_only else self._locked()) as (data, now):
            return self._host_view(data, now)

    def host_arm(self, seconds, max_starts) -> dict:
        seconds = _limit(seconds, _MAX_SECONDS, "host time")
        max_starts = _limit(max_starts, _MAX_HOST_STARTS, "host start")
        with self._locked() as (data, now):
            goal = data["goal"]
            if not goal or goal["status"] not in {"running", "paused"} or self._remaining(goal, now) <= 0:
                raise ModeError("No active or paused goal for host authority")
            old = data["host"]
            if old and old["goal_generation"] == goal["goal_generation"]:
                raise ModeError("Host authority cannot be renewed for this goal")
            data["host"] = {"status": "armed", "grant_id": secrets.token_hex(24),
                            "goal_generation": goal["goal_generation"], "starts": 0, "claimed_start": 0,
                            "max_starts": max_starts, **self._start_deadline(seconds, now)}
            return self._host_view(data, now)

    def host_revoke(self) -> dict:
        with self._locked() as (data, now):
            grant = data["host"]
            if grant is not None and grant["status"] == "armed":
                grant["status"] = "revoked"
            return self._host_view(data, now)

    def _verify_host(self, data, now, grant_id, *, terminal, require_start, start=None):
        grant = data["host"]
        status = self._host_state(data, now, terminal=terminal)
        capacity_is_not_required = require_start and status == "start_limit"
        if (not isinstance(grant_id, str) or not re.fullmatch(r"[a-f0-9]{48}", grant_id) or
                grant is None or not secrets.compare_digest(grant_id, grant["grant_id"]) or
                (status != "armed" and not capacity_is_not_required) or
                (require_start and grant["starts"] < 1)):
            raise ModeError("Host authority is not available for this operation")
        if start is not None and (type(start) is not int or
                not 1 <= start == grant["starts"] == grant["claimed_start"]):
            raise ModeError("Host start is not the current claimed start")
        return grant

    def host_reserve(self, grant_id) -> int:
        """Reserve one dispatch in the current wall/boot/deadline budget."""
        with self._locked() as (data, now):
            grant = self._verify_host(data, now, grant_id, terminal=False, require_start=False)
            grant["starts"] += 1
            return grant["starts"]

    def host_claim(self, grant_id, start) -> None:
        """Bind the latest reserved ordinal to one hosted supervisor entry."""
        with self._locked() as (data, now):
            grant = self._verify_host(data, now, grant_id, terminal=False, require_start=True)
            if type(start) is not int or not 1 <= start == grant["starts"] or start <= grant["claimed_start"]:
                raise ModeError("Host start is stale or already claimed")
            grant["claimed_start"] = start

    def host_validate(self, grant_id, terminal=False, start=None) -> None:
        if type(terminal) is not bool:
            raise ModeError("Invalid host proof mode")
        with self._locked() as (data, now):
            self._verify_host(data, now, grant_id, terminal=terminal, require_start=True, start=start)

    @staticmethod
    def _turn_matches(request, goal):
        return bool(goal and goal["goal_generation"] == request["generation"]
                    and goal["track"] == request["track"] and goal["gate_epoch"] == request["epoch"])

    def _turn_view(self, request, now):
        if request is None:
            return {"status": "off", "route": "local-fixture"}
        keys = ("id", "status", "generation", "epoch", "track", "before")
        return {**{k:request[k] for k in keys}, "route":"local-fixture",
                "remaining_seconds":math.ceil(self._remaining(request,now))
                       if request["status"] in {"requested","claimed"} else 0,
                "checkpoint":request.get("checkpoint"), "observation_sha256":request.get("observation_sha256"),
                "host_or_model_dispatched":False}

    def turn_status(self):
        with self._locked() as (data, now):
            return self._turn_view(data["turn_request"], now)

    def turn_plan(self):
        with self._locked() as (data, now):
            goal = data["goal"]
            if not goal or goal["track"] not in _LOCAL_TURN_TRACKS:
                return {"status":"no_eligible_local_fixture", "route":"local-fixture"}
            if (goal["status"] != "running" or goal["user_gate"] != "clear" or goal["checks"] >= 3
                    or potential_host(data,goal,now,self) or data["training"]["pending"]):
                return {"status":"waiting_for_local_authority", "route":"local-fixture", "track":goal["track"]}
            return {"status":"requires_explicit_owner_request","route":"local-fixture","track":goal["track"],
                    "next_checkpoint":goal["checks"]+1}

    def turn_arm(self, seconds):
        seconds = _limit(seconds, _MAX_TURN_SECONDS, "turn deadline")
        with self._locked() as (data, now):
            goal = data["goal"]
            if (not goal or goal["track"] not in _LOCAL_TURN_TRACKS or goal["status"] != "running"
                    or goal["checks"] >= 3 or goal["user_gate"] != "clear"
                    or data["training"]["pending"] or potential_host(data,goal,now,self)):
                raise ModeError("No locally available turn is authorized")
            old = data["turn_request"]
            if old and old["generation"] == goal["goal_generation"] and old["before"] >= goal["checks"]:
                raise ModeError("This exact Goal checkpoint already has a request")
            actual = min(seconds,self._remaining(goal,now))
            if actual <= 0:
                raise ModeError("Goal time exhausted")
            request = {"id":secrets.token_hex(24), "status":"requested", "generation":goal["goal_generation"],
                       "epoch":goal["gate_epoch"], "track":goal["track"], "before":goal["checks"],
                       **self._start_deadline(actual,now)}
            data["turn_request"] = request
            return self._turn_view(request,now)

    def _verify_turn_request(self,data,now,request_id,*,unclaimed=False,terminal=False):
        receipt = data["turn_request"]
        goal = data["goal"]
        statuses = {"requested"} if unclaimed else {"claimed"}
        if terminal:
            statuses.add("checkpoint_written")
        if (not isinstance(request_id,str) or not re.fullmatch(r"[a-f0-9]{48}",request_id)
                or receipt is None or not secrets.compare_digest(receipt["id"],request_id)
                or receipt["status"] not in statuses or not self._turn_matches(receipt,goal)
                or self._remaining(receipt,now)<=0 or goal["user_gate"]!="clear"
                or data["training"]["pending"] or potential_host(data,goal,now,self)):
            raise ModeError("Turn request is not authorized")
        if receipt["status"]=="checkpoint_written":
            if goal["checks"]!=receipt["before"]+1 or goal["status"] not in {"running","budget_limited"}:
                raise ModeError("Turn checkpoint no longer matches")
        elif goal["status"]!="running" or goal["checks"]!=receipt["before"]:
            raise ModeError("Turn checkpoint no longer matches")
        return receipt

    def turn_claim(self,request_id):
        with self._locked() as (data,now):
            request = self._verify_turn_request(data,now,request_id,unclaimed=True)
            request["status"] = "claimed"
            return self._turn_view(request,now)

    def turn_validate(self,request_id,*,terminal=False):
        with self._locked() as (data,now):
            self._verify_turn_request(data,now,request_id,terminal=terminal)

    def turn_revoke(self):
        with self._locked() as (data,now):
            old=data["turn_request"]
            if old and old["status"] in ("requested","claimed"):
                old["status"]="revoked"
            return self._turn_view(old,now)

    def turn_finish(self,request_id):
        with self._locked() as (data,now):
            old=data["turn_request"]
            if old and old["id"]==request_id and old["status"]=="claimed":
                old["status"]="unconfirmed"
            return self._turn_view(old,now)

    def start_training(self, max_attempts, seconds) -> dict:
        max_attempts = _limit(max_attempts, _MAX_ATTEMPTS, "attempt")
        seconds = _limit(seconds, _MAX_SECONDS, "time")
        with self._locked() as (data, now):
            old = data["training"]
            if old["status"] == "running":
                raise ModeError("Training is already running")
            tr = _default_training(old["epoch"] + 1)
            tr.update(status="running", max_attempts=max_attempts, **self._start_deadline(seconds, now))
            data["training"] = tr
            return self._training_view(tr, now)

    def stop_training(self, cancel=False) -> dict:
        if type(cancel) is not bool:
            raise ModeError("Invalid training control")
        with self._locked() as (data, now):
            tr = data["training"]
            tr["status"] = "cancelled" if cancel else "off"
            tr["epoch"] += 1
            tr["pending"].clear()
            return self._training_view(tr, now)

    def reserve(self, candidate_sha256) -> Ticket:
        digest = _digest(candidate_sha256)
        with self._locked() as (data, _now):
            tr = data["training"]
            if digest in data["accepted"]:
                raise ModeError("Candidate already has accepted evidence")
            if tr["status"] != "running" or tr["attempts"] >= tr["max_attempts"]:
                raise ModeError("Training disabled, expired or out of attempts")
            if digest in tr["pending"].values():
                raise ModeError("Candidate is already being evaluated")
            if len(data["accepted"]) >= _MAX_STORED:
                raise ModeError("Local evidence storage limit reached")
            nonce = secrets.token_hex(16)
            tr["attempts"] += 1
            tr["pending"][nonce] = digest
            return Ticket(tr["epoch"], nonce, digest)

    @staticmethod
    def _check(data, ticket):
        tr = data["training"]
        if (not isinstance(ticket, Ticket) or type(ticket.epoch) is not int or
                not isinstance(ticket.nonce, str) or re.fullmatch(r"[a-f0-9]{32}", ticket.nonce) is None or
                not isinstance(ticket.candidate_sha256, str) or _SHA256.fullmatch(ticket.candidate_sha256) is None or
                tr["status"] != "running" or ticket.epoch != tr["epoch"] or
                tr["pending"].get(ticket.nonce) != ticket.candidate_sha256):
            raise ModeError("Evaluation ticket was revoked, expired or already used")
        return tr

    def check(self, ticket) -> None:
        with self._locked() as (data, _):
            self._check(data, ticket)

    def finish(self, ticket, evidence):
        """Atomically accept a receipt, or consume a failed attempt with None."""
        if evidence is not None:
            evidence = _evidence_copy(evidence)
        with self._locked() as (data, now):
            tr = self._check(data, ticket)
            if evidence is not None:
                if "candidate_sha256" in evidence and evidence["candidate_sha256"] != ticket.candidate_sha256:
                    raise ModeError("Evidence candidate does not match ticket")
                if len(data["accepted"]) >= _MAX_STORED:
                    raise ModeError("Local evidence storage limit reached")
                if ticket.candidate_sha256 in data["accepted"]:
                    raise ModeError("Candidate already has accepted evidence")
                data["accepted"][ticket.candidate_sha256] = evidence
            tr["pending"].pop(ticket.nonce)
            self._settle(data, now)
            return evidence

    def abort(self, ticket, error_code) -> None:
        """Consume a failed attempt while clearing its outstanding reservation."""
        if not isinstance(error_code, str) or error_code not in _ABORT_CODES:
            raise ModeError("Unknown evaluation failure status")
        self.finish(ticket, None)

    def stored(self, candidate_sha256):
        digest = _digest(candidate_sha256)
        with self._locked() as (data, _):
            return data["accepted"].get(digest)
