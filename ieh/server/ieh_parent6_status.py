"""Private, read-only projection of the parent-6 Goal state ledger.

The ledger (not a web request or a worker's free-form reply) authenticates receipts.
This module never binds, dispatches, renews, recovers, revises, or writes a Goal.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import time

SCHEMA = "ieh.parent6-status/v1"
_LEDGER_SCHEMA = "ieh.parent6-state/v1"
SEATS = (6, 1, 2, 3, 4, 5)
FRAME_TTL_MS = 3_000
EVIDENCE_TTL_MS = 15_000
_GOAL = re.compile(r"(?:[a-f0-9]{24}|[a-f0-9]{64})")
_DIGEST = re.compile(r"[a-f0-9]{64}")
_OP = re.compile(r"[a-f0-9]{32}")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+~-]{0,191}")
_SOURCES = frozenset(("host", "manual_relay"))
_TERMINAL = frozenset(("SUCCEEDED", "RETRYABLE_FAILED", "FAILED"))
_DATE_MAX = 8_640_000_000_000_000
_SQLITE_MAX = 9_223_372_036_854_775_807


def _matches(value, pattern):
    return type(value) is str and pattern.fullmatch(value) is not None


def _int(value, start=1, end=_SQLITE_MAX):
    return type(value) is int and start <= value <= end


def _clock(now_ms):
    now = time.time_ns() // 1_000_000 if now_ms is None else now_ms
    if not _int(now, end=_DATE_MAX - FRAME_TTL_MS):
        raise ValueError("invalid status clock")
    return now


def _unknown(seat, reason):
    return {
        "seat": seat, "status": "unknown", "reason": reason,
        "valid_until_ms": None, "started_at_ms": None, "receipt": None,
    }


def _frame(goal_id, now, reason):
    return {
        "schema": SCHEMA, "goal_id": goal_id,
        "observed_at_ms": now, "valid_until_ms": now + FRAME_TTL_MS,
        "seats": [_unknown(seat, reason) for seat in SEATS],
    }


def _on(op, key, allowed):
    value = op.get(key)
    return type(value) is str and value in allowed


def _worker(row, seat, goal_id, epoch, now, frame_until):
    if row is None:
        return _unknown(seat, "missing")
    binding = row.get("binding_id")
    expected_parent = None if seat == 6 else 6
    parent = row.get("parent_seat")
    if parent != expected_parent or (parent is not None and type(parent) is not int):
        return _unknown(seat, "scope_mismatch")

    op = row.get("operation")
    if binding is None and op is None:
        return _unknown(seat, "unauthorized")
    bound = row.get("bound_at_ms")
    if not _matches(binding, _ID) or not _int(bound, end=now):
        return _unknown(seat, "scope_mismatch")
    if op is None:
        # A local binding record alone does not prove a worker is online or at rest.
        return _unknown(seat, "missing")
    if (type(op) is not dict or op.get("goal_id") != goal_id
            or type(op.get("seat")) is not int or op["seat"] != seat
            or op.get("binding_id") != binding
            or type(op.get("goal_epoch")) is not int or op["goal_epoch"] != epoch
            or not _int(op.get("round")) or not _int(row.get("last_round")) or op["round"] != row["last_round"]
            or not _matches(op.get("operation_id"), _OP)):
        return _unknown(seat, "scope_mismatch")
    if not _int(op.get("authorized_at_ms"), start=bound, end=now):
        return _unknown(seat, "scope_mismatch")

    phase = op.get("status")
    authorization = op.get("authorization")
    if op.get("needs_reconciliation") is True:
        return _unknown(seat, "awaiting_reconciliation")
    if phase == "AUTHORIZED" and authorization == "GRANTED":
        # Both a queued op and an attempted/claimed dispatch are not a STARTED.
        return _unknown(seat, "awaiting_start")
    if (phase == "STARTED" and authorization == "GRANTED"):
        status = "working"
    elif _on(op, "status", _TERMINAL) and authorization == "CLOSED":
        # The op is already settled; the current-state ledger contains no newer op.
        status = "idle"
    else:
        return _unknown(seat, "unauthorized")

    if op.get("dispatch_state") != "ATTEMPTED":
        return _unknown(seat, "scope_mismatch")
    first = op.get("started_at_ms")
    start_id = op.get("started_receipt_id")
    start_hash = op.get("started_evidence_sha256")
    latest = op.get("last_observed_at_ms")
    received = op.get("last_received_at_ms")
    receipt_id = op.get("last_receipt_id")
    receipt_hash = op.get("last_evidence_sha256")
    kind = op.get("last_kind")
    seq = op.get("last_sequence")
    src = op.get("last_source")
    if (not _on(op, "last_source", _SOURCES) or op.get("started_source") != src
            or not _matches(start_id, _ID) or not _matches(start_hash, _DIGEST)
            or type(op.get("started_sequence")) is not int or op["started_sequence"] != 1
            or not _int(first, start=op["authorized_at_ms"], end=now)
            or not _int(latest, start=first, end=now)
            or not _int(received, start=latest, end=now)
            or not _int(seq) or not _matches(receipt_id, _ID)
            or not _matches(receipt_hash, _DIGEST)):
        return _unknown(seat, "missing")
    if status == "working":
        if kind == "STARTED":
            if seq != 1 or receipt_id != start_id or receipt_hash != start_hash or latest != first:
                return _unknown(seat, "scope_mismatch")
        elif kind != "PROGRESS" or seq < 2 or receipt_id == start_id:
            return _unknown(seat, "scope_mismatch")
    elif (kind != phase or seq < 2 or receipt_id == start_id
            or op.get("terminal_kind") != kind or op.get("terminal_source") != src
            or op.get("terminal_at_ms") != latest
            or op.get("terminal_receipt_id") != receipt_id
            or op.get("terminal_evidence_sha256") != receipt_hash):
        return _unknown(seat, "scope_mismatch")

    # Use the verified observation, not polling/read time or receipt arrival time.
    until = min(frame_until, latest + EVIDENCE_TTL_MS)
    if now >= until:
        return _unknown(seat, "expired")
    # Raw receipt IDs are producer-defined and can contain host/thread identifiers.
    # Present a stable, scope-specific reference rather than that private identifier.
    material = "\0".join(("ieh.parent6-status/v1", goal_id, op["operation_id"], receipt_id))
    receipt_ref = "r-" + hashlib.sha256(material.encode("ascii")).hexdigest()[:32]
    return {
        "seat": seat, "status": status, "reason": "started" if status == "working" else "settled",
        "valid_until_ms": until, "started_at_ms": first if status == "working" else None,
        "receipt": {
            "receipt_ref": receipt_ref, "operation_id": op["operation_id"],
            "round": str(op["round"]), "sequence": str(seq), "kind": kind, "at_ms": latest,
            "source": src,
        },
    }


def project_snapshot(snapshot, goal_id, *, now_ms=None, source_online=True, offline_seats=()):
    """Accept only the trusted local ledger's current snapshot for the chosen Goal.

    Optional offline flags come from the host's connection monitor, not a frontend
    request. A successful DB read by itself gives no workstation liveness.
    """
    if not _matches(goal_id, _GOAL):
        raise ValueError("expected a parent-6 Goal ID")
    now = _clock(now_ms)
    if source_online is not True:
        return _frame(goal_id, now, "offline")
    result = _frame(goal_id, now, "missing")
    if snapshot is None:
        return result
    if (type(snapshot) is not dict or snapshot.get("schema") != _LEDGER_SCHEMA or snapshot.get("goal_id") != goal_id
            or type(snapshot.get("parent_seat")) is not int or snapshot["parent_seat"] != 6
            or snapshot.get("child_seats") != [1, 2, 3, 4, 5]
            or not all(type(seat) is int for seat in snapshot["child_seats"])
            or not _int(snapshot.get("goal_epoch"))
            or type(snapshot.get("workers")) is not list):
        return _frame(goal_id, now, "scope_mismatch")
    if snapshot.get("status") != "ACTIVE":
        return _frame(goal_id, now, "unauthorized")
    by_seat = {}
    for row in snapshot["workers"]:
        if type(row) is not dict:
            return _frame(goal_id, now, "scope_mismatch")
        seat = row.get("seat")
        if type(seat) is not int or seat not in SEATS or seat in by_seat:
            return _frame(goal_id, now, "scope_mismatch")
        by_seat[seat] = row
    result["seats"] = [
        _unknown(seat, "offline") if seat in offline_seats else
        _worker(by_seat.get(seat), seat, goal_id, snapshot["goal_epoch"], now, result["valid_until_ms"])
        for seat in SEATS
    ]
    return result


def read_status(reader, goal_id, *, now_ms=None, source_online=True, offline_seats=()):
    """Read through a trusted snapshot port (for the real DB use read_state_file)."""
    if not _matches(goal_id, _GOAL):
        raise ValueError("expected a parent-6 Goal ID")
    if source_online is not True:
        return project_snapshot(None, goal_id, now_ms=now_ms, source_online=False)
    try:
        snapshot = reader.snapshot(goal_id)
    except (OSError, sqlite3.Error, ValueError, LookupError) as exc:
        if getattr(exc, "code", None) == "goal_not_found":
            return _frame(goal_id, _clock(now_ms), "unauthorized")
        return project_snapshot(None, goal_id, now_ms=now_ms, source_online=False)
    return project_snapshot(snapshot, goal_id, now_ms=now_ms, offline_seats=offline_seats)


def read_state_file(path, goal_id, *, now_ms=None, source_online=True, offline_seats=()):
    """Open a private state database using the ledger's read-only mode."""
    if not _matches(goal_id, _GOAL):
        raise ValueError("expected a parent-6 Goal ID")
    if source_online is not True:
        return project_snapshot(None, goal_id, now_ms=now_ms, source_online=False)
    try:
        from ieh_parent6_state import Parent6State
        reader = Parent6State(path, read_only=True)
    except (ImportError, OSError, sqlite3.Error, ValueError, LookupError):
        return project_snapshot(None, goal_id, now_ms=now_ms, source_online=False)
    return read_status(reader, goal_id, now_ms=now_ms, offline_seats=offline_seats)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Read this Goal's private parent-6 worker state")
    parser.add_argument("--database", required=True)
    parser.add_argument("--goal-id", required=True)
    args = parser.parse_args(argv)
    if not _matches(args.goal_id, _GOAL):
        parser.error("expected a parent-6 Goal ID")
    print(json.dumps(read_state_file(args.database, args.goal_id), ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
