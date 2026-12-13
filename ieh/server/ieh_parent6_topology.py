"""Default IEH topology: root -> seat 6 -> seats 1..5.

The CLI prepares a private plan only. Native work requires a trusted in-process
host bridge, which this package neither installs nor loads from user input.
"""
from __future__ import annotations

import fcntl
from contextlib import contextmanager
from dataclasses import dataclass
import os
from secrets import token_hex
import stat

from ieh_help import HelpError, _private_state
from ieh_support import (
    EFFORTS, MODEL, SEAT_DUTIES, SEAT_ROLES, IEHError, canonical, exact, issha,
    loads, read, settings, sha, valid_selection,
)


SCHEMA = "ieh.parent6-init/v1"
ROOT_SEAT6_COMMUNICATION_POLICY = "explicit_user_visible_relay_only"
CHAT0_PROGRESS_POLICY = "read_only_progress"
_NAME = "ieh-parent6-init.json"
_LOCK = "ieh-parent6-init.lock"
_LIMIT = 16_384
_ORDER = (6, 1, 2, 3, 4, 5)
_PARENT = {6: "root", **dict.fromkeys(range(1, 6), 6)}
_FLAGS = os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK


@dataclass(frozen=True, slots=True)
class SeatObservation:
    seat: int
    instance: str               # stable, unique, authenticated host instance
    parent: str                 # exact instance, not a name or display label
    model: str | None
    effort: str | None
    phase: str                  # "established" or "pending_init", not work status
    operation_id: str | None = None
    fork_turns: str | None = None


@dataclass(frozen=True, slots=True)
class HostObservation:
    init_id: str
    scope: str                  # stable environment + authorization binding
    root: str
    actor: str                  # authenticated identity from current invocation
    seats: tuple[SeatObservation, ...]
    complete: bool = True        # authoritative presence/absence at this observation


def _selection(model, effort):
    if not valid_selection(model, effort):
        raise IEHError("init_model_and_effort_required")
    return {"model": model, "effort": effort}


def _packaged_selection(*, effort=None):
    """Use the same requested profile as Plan, without implying host support."""
    defaults = settings(None)
    return _selection(defaults["requested_model"], defaults["requested_effort"] if effort is None else effort)


def _choose(config, model, effort):
    """Resolve overrides only. A bare init must check saved state before defaults."""
    if model is not None:
        # A model alone cannot safely inherit the packaged effort.
        return _selection(model, effort)
    if config is not None:
        raw = loads(read(config, 8192, "configuration_invalid", private=True), 8192, "configuration_invalid")
        configured = _selection(raw.get("requested_model"), raw.get("requested_effort"))
        # Never repair a partial private profile or silently switch its model.
        return configured if effort is None else _selection(configured["model"], effort)
    if effort is not None:
        return _packaged_selection(effort=effort)
    return None


def _scope(fd):
    st = os.fstat(fd)
    return sha(canonical([st.st_dev, st.st_ino]))


def _fingerprint(ref):
    return sha(b"ieh/parent6/host-instance/v1\x00" + ref.encode("ascii"))


def _ref(value):
    return type(value) is str and 1 <= len(value) <= 300 and all(33 <= ord(c) <= 126 for c in value)


def _private_file(fd):
    st = os.fstat(fd)
    if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o077
            or st.st_nlink != 1):
        raise IEHError("init_private_state_unavailable")


@contextmanager
def _directory(path, *, create=False):
    if path is None:
        raise IEHError("state_not_configured")
    try:
        with _private_state(path, create=create) as fd:
            yield fd
    except HelpError as exc:
        raise IEHError("init_private_state_unavailable") from exc


@contextmanager
def _lock(fd):
    lock = os.open(_LOCK, os.O_CREAT | os.O_RDWR | _FLAGS, 0o600, dir_fd=fd)
    try:
        _private_file(lock)
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield
    finally:
        os.close(lock)


def _new(fd, selection):
    return {
        "schema": SCHEMA,
        "init_id": token_hex(32),
        "volume": _scope(fd),
        "selection": selection,
        "host_scope": None,
        "host_root": None,
        "seats": {str(seat): {"reserved": False, "instance": None} for seat in _ORDER},
    }


def _has_record(fd):
    # A name-only probe avoids creating a lock when init has never run.
    # Read and validate the inode under the same lock used by writers: an
    # unlocked old inode can lose its final link during an atomic replace.
    try:
        os.stat(_NAME, dir_fd=fd, follow_symlinks=False)
        return True
    except FileNotFoundError:
        return False


def _load(fd):
    try:
        record = os.open(_NAME, os.O_RDONLY | _FLAGS, dir_fd=fd)
    except FileNotFoundError:
        return None
    with os.fdopen(record, "rb") as stream:
        _private_file(stream.fileno())
        data = loads(stream.read(_LIMIT + 1), _LIMIT, "init_state_invalid")
    if not (exact(data, "schema", "init_id", "volume", "selection", "host_scope", "host_root", "seats")
            and data["schema"] == SCHEMA and issha(data["init_id"]) and data["volume"] == _scope(fd)
            and exact(data["selection"], "model", "effort")
            and exact(data["seats"], *(str(seat) for seat in _ORDER))):
        raise IEHError("init_state_invalid_or_volume_changed")
    pick = data["selection"]
    _selection(pick["model"], pick["effort"])
    if not ((data["host_scope"] is None and data["host_root"] is None)
            or (issha(data["host_scope"]) and issha(data["host_root"]))):
        raise IEHError("init_state_invalid")
    for seat in data["seats"].values():
        if not (exact(seat, "reserved", "instance") and type(seat["reserved"]) is bool
                and (seat["instance"] is None or issha(seat["instance"]))
                and (data["host_root"] is not None or (seat["instance"] is None and not seat["reserved"]))):
            raise IEHError("init_state_invalid")
    return data


def _write(fd, data):
    tmp = f".{_NAME}.{token_hex(8)}"
    handle = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _FLAGS, 0o600, dir_fd=fd)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(canonical(data) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, _NAME, src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)
    finally:
        try:
            os.unlink(tmp, dir_fd=fd)
        except FileNotFoundError:
            pass


def _preset(seat):
    # Descriptive only: never change a binding, operation ID or host observation.
    return {"seat": seat, "parent": _PARENT[seat], "role": SEAT_ROLES[seat], "duty": SEAT_DUTIES[seat]}


def _request(data, seat):
    model, effort = (data["selection"][key] for key in ("model", "effort"))
    return {
        **_preset(seat),
        "role_basis": "preset_only",
        "operation_id": sha(canonical([SCHEMA, data["init_id"], seat, model, effort])),
        "spawn_args": {"task_name": f"seat{seat}", "model": model, "reasoning_effort": effort, "fork_turns": "none"},
    }


def _view(data, reason="host_unavailable"):
    return {
        "schema": SCHEMA,
        "status": "blocked",
        "reason": reason,
        "topology": [_preset(seat) for seat in _ORDER],
        "role_basis": "preset_only",
        "local_initialized": data is not None,
        "selection": data["selection"] if data else None,
        "init_id": data["init_id"] if data else None,
        "root_handoff_preview": _request(data, 6) if data else None,
        "chat0": {
            "code": 0,
            "actor": "dot_chat",
            "policy": CHAT0_PROGRESS_POLICY,
            "is_workstation": False,
            "spawn": False,
            "receipt_source": "authorized_structured_receipts",
            "may_contact_workstations": False,
            "may_wake_workstations": False,
            "may_cancel_workstations": False,
            "may_dispatch_workstations": False,
            "unconfirmed_status": "无法确认",
            "native_routing_connected_by_init": False,
        },
        "root_seat6_communication": {
            "policy": ROOT_SEAT6_COMMUNICATION_POLICY,
            "requires_explicit_user_request": True,
            "requires_verified_user_conversation": True,
            "background_message_allowed": False,
            "status_receipt_is_user_message": False,
            "platform_enforced": False,
        },
        "host_started": False,
        "handoff_permitted": False,
    }


def initialize(path, *, config=None, model=None, effort=None):
    """Record current selection and topology; never dispatch a native action."""
    selection = _choose(config, model, effort)
    with _directory(path, create=True) as fd:
        with _lock(fd):
            data = _load(fd)
            if data is None:
                # Resolve fresh defaults only after checking the v1 record under lock.
                data = _new(fd, _packaged_selection() if selection is None else selection)
                _write(fd, data)
            elif selection is not None and data["selection"] != selection:
                return _view(data, "init_selection_conflict")
            return _view(data)


def _valid_observation(obs, init_id):
    if not (type(obs) is HostObservation and obs.init_id == init_id and obs.complete is True
            and all(_ref(ref) for ref in (obs.scope, obs.root, obs.actor))
            and type(obs.seats) is tuple and len(obs.seats) <= 6):
        return False
    seats, instances = set(), {obs.root}
    for seat in obs.seats:
        if not (type(seat) is SeatObservation and type(seat.seat) is int and seat.seat in _PARENT
                and seat.seat not in seats and _ref(seat.parent) and _ref(seat.instance)
                and seat.instance not in instances and seat.phase in ("established", "pending_init")
                and (seat.model is None or (type(seat.model) is str and bool(MODEL.fullmatch(seat.model))))
                and (seat.effort is None or seat.effort in EFFORTS)
                and (seat.operation_id is None or issha(seat.operation_id))
                and seat.fork_turns in (None, "none", "all")):
            return False
        seats.add(seat.seat)
        instances.add(seat.instance)
    return True


def _seat_phase(data, seat, seen, parent):
    entry = data["seats"][str(seat)]
    if parent is None:
        return "parent_not_verified"
    if seen is None:
        if entry["instance"] is not None:
            return "previous_instance_unconfirmed"
        return "launch_unconfirmed" if entry["reserved"] else "missing"
    if seen.parent != parent:
        return "parent_conflict"
    if seen.model is None or seen.effort is None:
        return "configuration_unconfirmed"
    if (seen.model, seen.effort) != (data["selection"]["model"], data["selection"]["effort"]):
        return "configuration_conflict"
    instance = _fingerprint(seen.instance)
    if entry["instance"] is not None and entry["instance"] != instance:
        return "instance_conflict"
    if seen.fork_turns is None:
        return "fork_context_unconfirmed"
    if seen.fork_turns != "none":
        return "fork_context_conflict"
    if seen.phase == "pending_init":
        return "pending_init"
    if (entry["reserved"] and entry["instance"] is None
            and seen.operation_id != _request(data, seat)["operation_id"]):
        return "launch_unconfirmed"
    entry["instance"] = instance
    return "verified"


def reconcile_host(path, observer, *, reserve=False):
    """Contract for an authenticated, already authorized host bridge.

    'observer(init_id)' must acquire a fresh inventory from the official host,
    verify user permission, current role and actual instance/configuration, and
    return HostObservation or None. Never use input text, saved replies or labels
    as authority. The CLI provides no observer. This returns at most one
    committed handoff: it never calls spawn and never reissues unknown work.
    """
    with _directory(path) as fd:
        if fd is None or not _has_record(fd):
            return _view(None, "model_selection_required")
        with _lock(fd):
            data = _load(fd)
            if data is None:
                return _view(None, "model_selection_required")
            try:
                obs = observer(data["init_id"]) if observer is not None else None
            except (IEHError, OSError, RuntimeError):
                return _view(data)
            if obs is None:
                return _view(data)
            if not _valid_observation(obs, data["init_id"]):
                return _view(data, "host_observation_unverified")
            before = canonical(data)
            host_scope, host_root = _fingerprint(obs.scope), _fingerprint(obs.root)
            if data["host_scope"] is not None and (data["host_scope"], data["host_root"]) != (host_scope, host_root):
                return _view(data, "host_scope_conflict")
            seen = {entry.seat: entry for entry in obs.seats}
            phases = {6: _seat_phase(data, 6, seen.get(6), obs.root)}
            parent6 = seen[6].instance if phases[6] == "verified" else None
            if obs.actor == obs.root:
                actor, candidates = "root", (6,)
            elif parent6 is not None and obs.actor == parent6:
                actor, candidates = "seat6", tuple(range(1, 6))
            else:
                return _view(data, "init_parent_authority_unverified")
            data["host_scope"], data["host_root"] = host_scope, host_root
            for seat in range(1, 6):
                phases[seat] = _seat_phase(data, seat, seen.get(seat), parent6)

            handoff = None
            if reserve is True:
                for seat in candidates:
                    if phases[seat] == "missing":
                        handoff = {
                            **_request(data, seat),
                            "init_id": data["init_id"],
                            "host_scope_sha256": host_scope,
                            "parent_instance_sha256": _fingerprint(obs.actor),
                        }
                        data["seats"][str(seat)]["reserved"] = True
                        phases[seat] = "launch_unconfirmed"
                        break
            if canonical(data) != before:
                _write(fd, data)
            done = all(p == "verified" for p in phases.values())
            result = _view(data)
            # This is a topology snapshot/reservation, not a work-start event.
            result.pop("reason")
            result.update(
                status="topology_verified" if done else ("handoff_reserved" if handoff else "awaiting_host_evidence"),
                observed_actor=actor,
                observed_seats=[{"seat": seat, "status": phases[seat]} for seat in _ORDER],
                handoff_permitted=handoff is not None,
                handoff=handoff,
            )
            return result
