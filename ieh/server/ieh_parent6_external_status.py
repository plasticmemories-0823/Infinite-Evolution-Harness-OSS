"""Read external scope, live receipts and expired receipt history without writing."""
from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from ieh_parent6_status import EVIDENCE_TTL_MS, FRAME_TTL_MS, SCHEMA as STATUS_SCHEMA, SEATS

SOURCE = "external_pull"
EXTERNAL_VIEW_SCHEMA = "ieh.parent6-external-view/v1"
DB_NAME = "ieh-parent6-external.sqlite3"
_SHA = re.compile(r"[0-9a-f]{64}")
_OPERATION = re.compile(r"[0-9a-f]{32}")
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+~-]{0,191}")
_TERMINAL = ("SUCCEEDED", "RETRYABLE_FAILED", "FAILED")
_GOAL_PHASES = ("ACTIVE", "PAUSED", "CANCELLED", "ACCEPTED")
_OFFLINE_ERRNOS = {errno.ENOENT, errno.EACCES, errno.EPERM, errno.ENODEV, errno.ENOTCONN, errno.ESTALE}
_MAX_COUNTER = (1 << 63) - 1
_MAX_TIME = 8_640_000_000_000_000


def _valid(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None


def _int(value, *, begin=1, end=_MAX_COUNTER):
    return type(value) is int and begin <= value <= end


def _now(now_ms):
    now = time.time_ns() // 1_000_000 if now_ms is None else now_ms
    if not _int(now, end=_MAX_TIME - FRAME_TTL_MS):
        raise ValueError("invalid status clock")
    return now


def _unknown(seat, reason):
    return {
        "seat": seat, "status": "unknown", "reason": reason, "receipt": None,
        "valid_until_ms": None, "started_at_ms": None,
    }


def _frame(goal_id, now, reason, *, availability=None, goal_phase=None):
    frame = {
        "schema": STATUS_SCHEMA, "goal_id": goal_id, "observed_at_ms": now,
        "valid_until_ms": now + FRAME_TTL_MS, "seats": [_unknown(seat, reason) for seat in SEATS],
    }
    if availability is not None:
        frame["external_context"] = {"availability": availability, "goal_phase": goal_phase}
    return frame


def _worker(row, *, seat, project_id, goal_id, rules_digest, epoch, now, frame_until, trusted_history=False):
    if row is None:
        return _unknown(seat, "missing")
    if type(row.get("seat")) is not int or row["seat"] != seat or row.get("parent_seat") != (None if seat == 6 else 6):
        return _unknown(seat, "scope_mismatch")
    if row.get("grant_status") != "ACTIVE":
        # The parent can coordinate in this lane without being an enrolled worker.
        return _unknown(seat, "unauthorized")

    op = row.get("operation")
    binding = row.get("binding_id")
    bound = row.get("bound_at_ms")
    if op is None:
        return _unknown(seat, "missing")
    if (type(op) is not dict or op.get("origin") != SOURCE or op.get("project_id") != project_id
            or op.get("goal_id") != goal_id or op.get("goal_text_sha256") != goal_id
            or op.get("continuation_rule_sha256") != rules_digest
            or not _int(row.get("worker_generation")) or not _int(op.get("worker_generation"))
            or op["worker_generation"] != row["worker_generation"]
            or type(op.get("seat")) is not int or op["seat"] != seat
            or not _valid(_TOKEN, binding) or op.get("binding_id") != binding
            or not _int(bound, end=now)
            or not _int(op.get("goal_epoch")) or op["goal_epoch"] != epoch
            or not _int(op.get("round")) or not _int(row.get("last_round")) or op["round"] != row["last_round"]
            or not _valid(_OPERATION, op.get("operation_id"))):
        return _unknown(seat, "scope_mismatch")

    if op.get("needs_reconciliation") is True:
        return _unknown(seat, "awaiting_reconciliation")
    phase, authority = op.get("status"), op.get("authorization")
    if phase == "AUTHORIZED" and authority == "GRANTED":
        return _unknown(seat, "awaiting_start")
    if phase == "STARTED" and authority == "GRANTED":
        status, reason = "working", "started"
    elif phase in _TERMINAL and authority == "CLOSED":
        status, reason = "idle", "settled"
    else:
        return _unknown(seat, "unauthorized")
    if op.get("dispatch_state") != "ATTEMPTED" or op.get("needs_reconciliation") is not False:
        return _unknown(seat, "scope_mismatch")
    authorized = op.get("authorized_at_ms")
    attempted = op.get("dispatch_attempted_at_ms")
    started = op.get("started_at_ms")
    stamp = op.get("last_observed_at_ms")
    arrival = op.get("last_received_at_ms")
    start_id, last_id = op.get("started_receipt_id"), op.get("last_receipt_id")
    start_hash, last_hash = op.get("started_evidence_sha256"), op.get("last_evidence_sha256")
    kind, seq = op.get("last_kind"), op.get("last_sequence")

    if (op.get("started_source") != SOURCE or op.get("last_source") != SOURCE
            or not _valid(_TOKEN, start_id) or not _valid(_TOKEN, last_id)
            or not _valid(_SHA, start_hash) or not _valid(_SHA, last_hash)
            or not _int(authorized, begin=bound, end=now)
            or not _int(attempted, begin=authorized, end=now)
            or not _int(started, begin=attempted, end=now)
            or not _int(stamp, begin=started, end=now)
            or not _int(arrival, begin=stamp, end=now)
            or not _int(op.get("started_sequence"), end=1) or not _int(seq)):
        return _unknown(seat, "missing")
    if status == "working":
        if kind == "STARTED":
            if (seq, last_id, last_hash, stamp) != (1, start_id, start_hash, started):
                return _unknown(seat, "scope_mismatch")
        elif kind != "PROGRESS" or seq < 2 or last_id == start_id:
            return _unknown(seat, "scope_mismatch")
    elif (kind != phase or seq < 2 or last_id == start_id
            or (op.get("terminal_kind"), op.get("terminal_source"), op.get("terminal_at_ms"),
                op.get("terminal_receipt_id"), op.get("terminal_evidence_sha256"))
            != (kind, SOURCE, stamp, last_id, last_hash)):
        return _unknown(seat, "scope_mismatch")
    until = min(frame_until, stamp + EVIDENCE_TTL_MS)
    if now >= until:
        # The chain above can be authentic without giving current liveness.
        # Preserve only a bounded description, not a second kind of receipt.
        old = _unknown(seat, "expired")
        if trusted_history:
            old["historical"] = {"kind": kind, "round": str(op["round"]), "at_ms": stamp}
        return old

    # Producer IDs may contain private labels; these are only opaque stable refs.
    material = "\0".join((EXTERNAL_VIEW_SCHEMA, project_id, goal_id, op["operation_id"], last_id))
    ref = "r-" + hashlib.sha256(material.encode("ascii")).hexdigest()[:32]
    return {
        "seat": seat, "status": status, "reason": reason, "valid_until_ms": until,
        "started_at_ms": started if status == "working" else None,
        "receipt": {
            "receipt_ref": ref, "operation_id": op["operation_id"], "round": str(op["round"]),
            "sequence": str(seq), "at_ms": stamp, "kind": kind, "source": SOURCE,
        },
    }


def project_external_snapshot(snapshot, goal_id, *, project_id, now_ms=None, source_online=True, offline_seats=()):
    """Project the host's supplied view without asserting that its owner mount was verified.

    The application's live scope reader is separate. A dict supplied here
    cannot establish current owner/volume identity or export historical rows.
    """
    if not _valid(_SHA, goal_id):
        raise ValueError("expected the current saved Goal SHA-256")
    return _project_snapshot(snapshot, goal_id, project_id=project_id, now=_now(now_ms),
                             source_online=source_online, offline_seats=offline_seats, owner_mount_verified=False)


def _project_snapshot(snapshot, goal_id, *, project_id, now, source_online=True, offline_seats=(),
                      owner_mount_verified):
    if source_online is not True:
        return _frame(goal_id, now, "offline", availability="unavailable")
    if not _valid(_SHA if owner_mount_verified else _TOKEN, project_id):
        return _frame(goal_id, now, "unauthorized", availability="unverified")
    if snapshot is None:
        return _frame(goal_id, now, "missing", availability="unavailable")
    if (type(snapshot) is not dict or snapshot.get("schema") != EXTERNAL_VIEW_SCHEMA or snapshot.get("origin") != SOURCE
            or snapshot.get("goal_id") != goal_id or snapshot.get("goal_text_sha256") != goal_id
            or snapshot.get("project_id") != project_id or "rules_sha256" not in snapshot
            or (not _valid(_SHA, snapshot["rules_sha256"])
                and not (owner_mount_verified and snapshot["rules_sha256"] is None))
            or type(snapshot.get("parent_seat")) is not int or snapshot["parent_seat"] != 6
            or snapshot.get("child_seats") != [1, 2, 3, 4, 5]
            or not all(type(n) is int for n in snapshot["child_seats"])
            or not _int(snapshot.get("goal_epoch")) or type(snapshot.get("workers")) is not list
            or snapshot.get("status") not in _GOAL_PHASES):
        return _frame(goal_id, now, "scope_mismatch", availability="unverified")
    rows = {}
    for row in snapshot["workers"]:
        seat = row.get("seat") if type(row) is dict else None
        if type(seat) is not int or seat not in SEATS or seat in rows:
            return _frame(goal_id, now, "scope_mismatch", availability="unverified")
        rows[seat] = row
    if owner_mount_verified and (set(rows) != set(SEATS) or
                                 any(row.get("parent_seat") != (None if seat == 6 else 6)
                                     for seat, row in rows.items())):
        return _frame(goal_id, now, "scope_mismatch", availability="unverified")
    phase = snapshot["status"]
    # Paused/closed Goals may be authenticated routes, never live seats.
    result = _frame(goal_id, now, "missing" if phase == "ACTIVE" else "unauthorized",
                    availability="available" if owner_mount_verified else None,
                    goal_phase=phase if owner_mount_verified else None)
    if phase != "ACTIVE" or snapshot["rules_sha256"] is None:
        return result
    result["seats"] = [
        _unknown(seat, "offline") if seat in offline_seats else
        _worker(rows.get(seat), seat=seat, project_id=project_id, goal_id=goal_id,
                rules_digest=snapshot["rules_sha256"], epoch=snapshot["goal_epoch"], now=now,
                frame_until=result["valid_until_ms"], trusted_history=owner_mount_verified)
        for seat in SEATS
    ]
    return result

def _project_for(path, goal_id):
    """Same volume-derived scope as the external launcher; reject a copied lane."""
    if path.resolve(strict=True) != path:
        return None
    token = path.lstat()
    if not (stat.S_ISDIR(token.st_mode) and stat.S_IMODE(token.st_mode) == 0o700
            and token.st_uid == os.geteuid()):
        return None
    material = json.dumps(["ieh-parent6-external-project/v1", goal_id, token.st_dev, token.st_ino],
                          ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    return hashlib.sha256(material).hexdigest()


def _file_identity(path):
    state = path.lstat()
    return state.st_dev, state.st_ino


def _private_database_identity(path):
    state = path.lstat()
    if not (stat.S_ISREG(state.st_mode) and stat.S_IMODE(state.st_mode) == 0o600
            and state.st_uid == os.geteuid() and state.st_nlink == 1):
        return None
    return state.st_dev, state.st_ino


def read_external_status(state_dir, goal_id, *, project_id, now_ms=None):
    """One exact, owner-local, private validation before any available status."""
    if not _valid(_SHA, goal_id):
        raise ValueError("expected the current saved Goal SHA-256")

    def unavailable(reason):
        return _frame(goal_id, _now(now_ms), reason, availability="unavailable")

    def unverified(reason):
        return _frame(goal_id, _now(now_ms), reason, availability="unverified")

    if project_id not in (None, "") and not _valid(_SHA, project_id):
        return unverified("unauthorized")
    if state_dir is None or state_dir == "":
        return unavailable("missing")
    path = Path(state_dir) if isinstance(state_dir, (str, Path)) else None
    if not _valid(_SHA, project_id) or path is None or not path.is_absolute() or ".." in path.parts:
        return unverified("unauthorized")
    try:
        # A configured path is not an alternate-Goal selector. Do not open
        # it until this owner's current saved Goal matches the exact request.
        from ieh_goal_user_entry import show_goal
        if show_goal().get("goal_text_sha256") != goal_id:
            return unverified("unauthorized")
        if _project_for(path, goal_id) != project_id:
            return unverified("scope_mismatch")
        from ieh_parent6_external_state import Parent6ExternalState
        database = path / DB_NAME
        identity = _private_database_identity(database)
        if identity is None:
            return unverified("scope_mismatch")
        source = Parent6ExternalState(database, read_only=True)
        snapshot = source.read_view(goal_id, project_id=project_id)
        if _project_for(path, goal_id) != project_id or _private_database_identity(database) != identity:
            return unverified("scope_mismatch")
        if show_goal().get("goal_text_sha256") != goal_id:
            return unverified("unauthorized")
    except ImportError:
        return unavailable("offline")
    except OSError as error:
        return unavailable("offline") if error.errno in _OFFLINE_ERRNOS else unverified("scope_mismatch")
    except (sqlite3.Error, ValueError, LookupError, RuntimeError) as error:
        # Do not turn a corrupt DB, a mismatch, or another account into
        # mounted status. Busy/unreadable is not evidence either.
        code = getattr(error, "code", None)
        if code in ("state_temporarily_busy", "state_path_unavailable"):
            return unavailable("offline")
        return unverified("scope_mismatch")
    return _project_snapshot(snapshot, goal_id, project_id=project_id, now=_now(now_ms), owner_mount_verified=True)

def main(argv=None):
    parser = argparse.ArgumentParser(allow_abbrev=False, description="Read the current external Goal's verified status")
    parser.add_argument("--state", required=True, help="the configured private external runner state directory")
    parser.add_argument("--goal-id", required=True, help="assert the current saved Goal SHA-256")
    parser.add_argument("--project-id", required=True, help="the configured external runner's exact project ID")
    args = parser.parse_args(argv)
    if not _valid(_SHA, args.goal_id):
        parser.error("expected the current saved Goal SHA-256")
    print(json.dumps(read_external_status(args.state, args.goal_id, project_id=args.project_id),
                     ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
