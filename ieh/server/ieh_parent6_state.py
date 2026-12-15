"""Owner-private state for one or more explicitly enrolled parent-6 IEH Goals.

This library neither schedules nor contacts a host. A dispatch claim is a durable
*intent to try*, not delivery or a start. An external host must honor fencing.
Callers may inject a local, trusted receipt verifier; there is no default trust
or public endpoint. The SQLite file and all read access are within an owner-only
directory. The same OS owner is trusted; separate worker processes should go
through the controlling adapter, not be given this file or the parent capability.
"""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import time
import uuid


GOAL_SCHEMA = "ieh.parent6-state/v1"
RECEIPT_SCHEMA = "ieh.parent6-receipt/v1"
RECONCILIATION_SCHEMA = "ieh.parent6-reconciliation/v1"
PARENT_SEAT = 6
CHILD_SEATS = (1, 2, 3, 4, 5)
_ACTIVE_OP = frozenset(("AUTHORIZED", "STARTED"))
_TERMINAL = frozenset(("SUCCEEDED", "RETRYABLE_FAILED", "FAILED"))
_KINDS = _TERMINAL | {"STARTED", "PROGRESS"}
_SOURCES = frozenset(("host", "manual_relay", "fixture"))
_FENCED = frozenset(("EXACT_NOT_FOUND_AND_FENCED", "EXACT_TERMINAL_AND_FENCED"))
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+~-]{0,191}")
_GOAL_ID = re.compile(r"(?:[0-9a-f]{24}|[0-9a-f]{64})")
_OP_ID = re.compile(r"[0-9a-f]{32}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_AUTH = re.compile(r"[\x21-\x7e]{32,256}")
_SQLITE_INT_MAX = (1 << 63) - 1  # numeric storage limit; no Goal-level round budget
_APPLICATION = 0x49454836  # IEH6, never adopt a foreign database
_VERSION = 2
_SCHEMA = (
    """CREATE TABLE goals (
        goal_id TEXT PRIMARY KEY NOT NULL,
        goal_text TEXT NOT NULL, goal_text_sha256 TEXT NOT NULL,
        parent_authority_hash BLOB NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('ACTIVE','PAUSED','CANCELLED','ACCEPTED')),
        goal_epoch INTEGER NOT NULL CHECK(goal_epoch > 0), control_reason TEXT,
        acceptance_seat INTEGER, acceptance_operation_id TEXT, acceptance_receipt_id TEXT,
        created_at_ms INTEGER NOT NULL, updated_at_ms INTEGER NOT NULL
    )""",
    """CREATE TABLE workers (
        goal_id TEXT NOT NULL REFERENCES goals(goal_id),
        seat INTEGER NOT NULL CHECK(seat BETWEEN 1 AND 6),
        binding_id TEXT, bound_at_ms INTEGER, last_round INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(goal_id, seat)
    )""",
    """CREATE TABLE bindings (
        goal_id TEXT NOT NULL, seat INTEGER NOT NULL, binding_id TEXT NOT NULL,
        previous_binding_id TEXT, bound_at_ms INTEGER NOT NULL,
        PRIMARY KEY(goal_id, binding_id), UNIQUE(goal_id, seat, binding_id),
        FOREIGN KEY(goal_id, seat) REFERENCES workers(goal_id, seat)
    )""",
    """CREATE TABLE operations (
        goal_id TEXT NOT NULL, seat INTEGER NOT NULL, binding_id TEXT NOT NULL,
        round INTEGER NOT NULL CHECK(round > 0), operation_id TEXT UNIQUE NOT NULL,
        request_id TEXT NOT NULL, after_operation_id TEXT REFERENCES operations(operation_id),
        goal_epoch INTEGER NOT NULL, authorized_at_ms INTEGER NOT NULL,
        status TEXT NOT NULL CHECK(status IN
            ('AUTHORIZED','STARTED','SUCCEEDED','RETRYABLE_FAILED','FAILED','INTERRUPTED','CANCELLED')),
        authorization TEXT NOT NULL CHECK(authorization IN ('GRANTED','CLOSED','REVOKED')),
        dispatch_state TEXT NOT NULL CHECK(dispatch_state IN ('UNCLAIMED','ATTEMPTED')),
        dispatch_request_id TEXT, dispatch_attempted_at_ms INTEGER,
        terminal_kind TEXT, terminal_at_ms INTEGER,
        PRIMARY KEY(goal_id, seat, round),
        FOREIGN KEY(goal_id, seat, binding_id) REFERENCES bindings(goal_id, seat, binding_id)
    )""",
    """CREATE TABLE requests (
        goal_id TEXT NOT NULL REFERENCES goals(goal_id), request_id TEXT NOT NULL,
        request_hash TEXT NOT NULL, operation_id TEXT NOT NULL REFERENCES operations(operation_id),
        PRIMARY KEY(goal_id, request_id)
    )""",
    """CREATE TABLE receipts (
        goal_id TEXT NOT NULL REFERENCES goals(goal_id), receipt_id TEXT NOT NULL,
        operation_id TEXT NOT NULL REFERENCES operations(operation_id),
        sequence INTEGER NOT NULL CHECK(sequence > 0), kind TEXT NOT NULL,
        source TEXT NOT NULL, frame_sha256 TEXT NOT NULL, evidence_sha256 TEXT NOT NULL,
        observed_at_ms INTEGER NOT NULL, received_at_ms INTEGER NOT NULL,
        PRIMARY KEY(goal_id, receipt_id), UNIQUE(operation_id, sequence)
    )""",
    """CREATE TABLE reconciliations (
        goal_id TEXT NOT NULL REFERENCES goals(goal_id), receipt_id TEXT NOT NULL,
        operation_id TEXT NOT NULL UNIQUE REFERENCES operations(operation_id),
        result TEXT NOT NULL, source TEXT NOT NULL, frame_sha256 TEXT NOT NULL,
        evidence_sha256 TEXT NOT NULL, observed_at_ms INTEGER NOT NULL, received_at_ms INTEGER NOT NULL,
        PRIMARY KEY(goal_id, receipt_id)
    )""",
)


class StateError(ValueError):
    """Fail-closed refusal. The code never contains a token, Goal text or proof."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _need(condition, code):
    if not condition:
        raise StateError(code)


def _id(value, pattern, code):
    _need(type(value) is str and pattern.fullmatch(value) is not None, code)


def _positive(value, code):
    _need(type(value) is int and 0 < value <= _SQLITE_INT_MAX, code)


def _seat_id(seat):
    _need(type(seat) is int and 1 <= seat <= PARENT_SEAT, "invalid_seat")


def _clean_text(value, *, max_bytes, code):
    _need(type(value) is str and bool(value.strip()) and "\0" not in value, code)
    try:
        raw = value.encode("utf-8")
    except UnicodeError:
        raise StateError(code) from None
    _need(len(raw) <= max_bytes, code)
    return raw


def _wire_hash(obj):
    wire = json.dumps(obj, sort_keys=True, ensure_ascii=True, separators=(",", ":"),
                      allow_nan=False).encode("ascii")
    return hashlib.sha256(wire).hexdigest()


def _authority_hash(goal_id, authority):
    _id(authority, _AUTH, "parent_authority_required")
    return hashlib.sha256(b"ieh.parent6.owner/v1\0" + goal_id.encode("ascii")
                          + b"\0" + authority.encode("ascii")).digest()


def _clock_ms():
    return time.time_ns() // 1_000_000


def _private_state_path(path, *, create):
    """Existing private parent, new file mode 0600; no discovery or migration."""
    try:
        p = Path(path).absolute()
        parent = p.parent
        directory = parent.lstat()
        _need(parent.resolve(strict=True) == parent and stat.S_ISDIR(directory.st_mode)
              and directory.st_uid == os.geteuid() and stat.S_IMODE(directory.st_mode) == 0o700,
              "state_directory_not_private")
        if create:
            try:
                fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC,
                             0o600)
            except FileExistsError:
                pass
            else:
                os.close(fd)
        st = p.lstat()
    except (TypeError, ValueError, RuntimeError, OSError) as exc:
        if isinstance(exc, StateError):
            raise
        raise StateError("state_path_unavailable") from None
    _need(stat.S_ISREG(st.st_mode) and st.st_uid == os.geteuid()
          and stat.S_IMODE(st.st_mode) == 0o600 and st.st_nlink == 1, "state_file_not_private")
    return p, (st.st_dev, st.st_ino)


class Parent6State:
    """SQLite-backed exact-operation ledger. Instances share transactions safely.

    receipt_verifier(exact_normalized_frame, proof) must return literally True
    from the trusted adapter after verifying arbitrary proof against this exact
    frame (including source and observed time). A custom verifier must have
    no write side effects and enforce independent transport provenance. A value
    such as source='host' alone is not evidence. Historical snapshots are not
    liveness signals; viewers must independently enforce observation freshness.
    """

    def __init__(self, path, *, receipt_verifier=None, clock_ms=_clock_ms, read_only=False):
        _need(receipt_verifier is None or callable(receipt_verifier), "invalid_receipt_verifier")
        _need(callable(clock_ms) and type(read_only) is bool, "invalid_state_options")
        self.path, self._identity = _private_state_path(path, create=not read_only)
        self.read_only = read_only
        self._clock_ms = clock_ms
        self._verifier = receipt_verifier
        with self._tx(write=not read_only, bootstrap=True) as tx:
            if not self._compatible(tx):
                _need(not read_only and tx.execute("PRAGMA application_id").fetchone()[0] == 0
                      and tx.execute("PRAGMA user_version").fetchone()[0] == 0
                      and not tx.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone(),
                      "state_schema_mismatch")
                for statement in _SCHEMA:
                    tx.execute(statement)
                tx.execute(f"PRAGMA application_id={_APPLICATION}")
                tx.execute(f"PRAGMA user_version={_VERSION}")

    @staticmethod
    def _compatible(tx):
        return (tx.execute("PRAGMA application_id").fetchone()[0] == _APPLICATION
                and tx.execute("PRAGMA user_version").fetchone()[0] == _VERSION)

    @contextmanager
    def _tx(self, *, write=False, bootstrap=False):
        _need(not write or not self.read_only, "state_read_only")
        p, identity = _private_state_path(self.path, create=False)
        _need(identity == self._identity, "state_file_replaced")
        db = None
        try:
            db = sqlite3.connect(p.as_uri() + ("?mode=rw" if write else "?mode=ro"),
                                 uri=True, timeout=10, isolation_level=None)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            if not write:
                db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if not bootstrap:
                _need(self._compatible(db), "state_schema_mismatch")
            yield db
            db.commit()
        except sqlite3.OperationalError as exc:
            code = getattr(exc, "sqlite_errorcode", 0) & 0xff
            if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise StateError("state_temporarily_busy") from None
            raise StateError("state_database_unavailable") from None
        except sqlite3.DatabaseError:
            raise StateError("state_database_unavailable") from None
        finally:
            if db is not None:
                db.close()  # rolls back an uncommitted transaction on any error

    def _require_standalone_writer(self, tx, goal_id):
        if tx.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='ieh_external_goals'").fetchone():
            _need(tx.execute("SELECT 1 FROM ieh_external_goals WHERE goal_id=?", (goal_id,)).fetchone() is None,
                  "governed_external_workflow_required")

    def _now(self):
        now = self._clock_ms()
        _positive(now, "invalid_state_time")
        return now

    @staticmethod
    def _goal(tx, goal_id):
        row = tx.execute("SELECT * FROM goals WHERE goal_id=?", (goal_id,)).fetchone()
        _need(row is not None, "goal_not_found")
        return row

    @classmethod
    def _owner(cls, tx, goal_id, parent_authority):
        supplied = _authority_hash(goal_id, parent_authority)
        goal = cls._goal(tx, goal_id)
        _need(hmac.compare_digest(supplied, goal["parent_authority_hash"]), "parent_authority_denied")
        return goal

    @staticmethod
    def _worker(tx, goal_id, seat):
        return tx.execute("SELECT * FROM workers WHERE goal_id=? AND seat=?", (goal_id, seat)).fetchone()

    @staticmethod
    def _latest(tx, worker):
        if worker["last_round"] == 0:
            return None
        row = tx.execute("SELECT * FROM operations WHERE goal_id=? AND seat=? AND round=?",
                         (worker["goal_id"], worker["seat"], worker["last_round"])).fetchone()
        _need(row is not None, "state_round_missing")
        return row

    @staticmethod
    def _last_receipt(tx, operation_id):
        return tx.execute("SELECT * FROM receipts WHERE operation_id=? ORDER BY sequence DESC LIMIT 1",
                          (operation_id,)).fetchone()

    @staticmethod
    def _fenced(tx, operation_id):
        return tx.execute("SELECT * FROM reconciliations WHERE operation_id=?", (operation_id,)).fetchone()

    @classmethod
    def _needs_reconciliation(cls, tx, row, *, fenced=None):
        if row["dispatch_state"] != "ATTEMPTED" or row["status"] not in {"AUTHORIZED", "INTERRUPTED", "CANCELLED"}:
            return False
        return fenced is None and cls._fenced(tx, row["operation_id"]) is None

    @classmethod
    def _operation(cls, tx, row, disposition=None):
        record = dict(row)
        rid = record["operation_id"]
        started = tx.execute("SELECT * FROM receipts WHERE operation_id=? AND sequence=1", (rid,)).fetchone()
        last = cls._last_receipt(tx, rid)
        terminal = last if last is not None and last["kind"] in _TERMINAL else None
        fenced = cls._fenced(tx, rid)

        def get(receipt, key):
            return None if receipt is None else receipt[key]

        record.update(
            started_receipt_id=get(started, "receipt_id"),
            started_sequence=get(started, "sequence"),
            started_at_ms=get(started, "observed_at_ms"),
            started_evidence_sha256=get(started, "evidence_sha256"),
            started_source=get(started, "source"),
            last_receipt_id=get(last, "receipt_id"),
            last_sequence=get(last, "sequence"),
            last_kind=get(last, "kind"),
            last_observed_at_ms=get(last, "observed_at_ms"),
            last_received_at_ms=get(last, "received_at_ms"),
            last_evidence_sha256=get(last, "evidence_sha256"),
            last_source=get(last, "source"),
            terminal_receipt_id=get(terminal, "receipt_id"),
            terminal_evidence_sha256=get(terminal, "evidence_sha256"),
            terminal_source=get(terminal, "source"),
            needs_reconciliation=cls._needs_reconciliation(tx, row, fenced=fenced),
            reconciliation_receipt_id=get(fenced, "receipt_id"),
            reconciliation_result=get(fenced, "result"),
            reconciliation_evidence_sha256=get(fenced, "evidence_sha256"),
            reconciliation_source=get(fenced, "source"),
            reconciled_at_ms=get(fenced, "observed_at_ms"),
        )
        if disposition is not None:
            record["disposition"] = disposition
        return record

    @classmethod
    def _worker_view(cls, tx, worker):
        latest = cls._latest(tx, worker)
        return {
            "seat": worker["seat"],
            "parent_seat": None if worker["seat"] == PARENT_SEAT else PARENT_SEAT,
            "binding_id": worker["binding_id"],
            "bound_at_ms": worker["bound_at_ms"],
            "last_round": worker["last_round"],
            "next_round": worker["last_round"] + 1,
            "operation": None if latest is None else cls._operation(tx, latest),
        }

    @classmethod
    def _snapshot(cls, tx, goal_id):
        goal = dict(cls._goal(tx, goal_id))
        del goal["parent_authority_hash"]
        workers = tx.execute("SELECT * FROM workers WHERE goal_id=? ORDER BY seat", (goal_id,)).fetchall()
        _need([row["seat"] for row in workers] == [*CHILD_SEATS, PARENT_SEAT], "state_seats_missing")
        return dict(goal, schema=GOAL_SCHEMA, parent_seat=PARENT_SEAT, child_seats=list(CHILD_SEATS),
                    workers=[cls._worker_view(tx, worker) for worker in workers])

    def initialize(self, goal_id, goal_text, *, parent_authority):
        """Explicit enrollment only. A repeated identical enrollment does not reset state."""
        _id(goal_id, _GOAL_ID, "invalid_goal_id")
        raw = _clean_text(goal_text, max_bytes=65_536, code="invalid_goal_text")
        authority = _authority_hash(goal_id, parent_authority)
        with self._tx(write=True) as tx:
            self._require_standalone_writer(tx, goal_id)
            existing = tx.execute("SELECT * FROM goals WHERE goal_id=?", (goal_id,)).fetchone()
            if existing is not None:
                _need(hmac.compare_digest(authority, existing["parent_authority_hash"]),
                      "parent_authority_denied")
                _need(existing["goal_text"] == goal_text, "goal_text_conflict")
                return self._snapshot(tx, goal_id)
            now = self._now()
            tx.execute("""INSERT INTO goals (goal_id,goal_text,goal_text_sha256,parent_authority_hash,
                       status,goal_epoch,created_at_ms,updated_at_ms)
                       VALUES (?,?,?,?,'ACTIVE',1,?,?)""",
                       (goal_id, goal_text, hashlib.sha256(raw).hexdigest(), authority, now, now))
            tx.executemany("INSERT INTO workers (goal_id,seat) VALUES (?,?)",
                           [(goal_id, seat) for seat in (*CHILD_SEATS, PARENT_SEAT)])
            return self._snapshot(tx, goal_id)

    def snapshot(self, goal_id):
        _id(goal_id, _GOAL_ID, "invalid_goal_id")
        with self._tx() as tx:
            return self._snapshot(tx, goal_id)

    def bind_worker(self, goal_id, *, seat, binding_id, parent_authority, previous_binding_id=None):
        """Exact owner enrollment or compare-and-set rebind; never relabel an old round."""
        _id(goal_id, _GOAL_ID, "invalid_goal_id")
        _seat_id(seat)
        _id(binding_id, _ID, "invalid_binding_id")
        if previous_binding_id is not None:
            _id(previous_binding_id, _ID, "invalid_binding_id")
        with self._tx(write=True) as tx:
            self._require_standalone_writer(tx, goal_id)
            goal = self._owner(tx, goal_id, parent_authority)
            worker = self._worker(tx, goal_id, seat)
            current = worker["binding_id"]
            found = tx.execute("SELECT * FROM bindings WHERE goal_id=? AND binding_id=?",
                               (goal_id, binding_id)).fetchone()
            if current == binding_id:
                _need(found is not None and (previous_binding_id is None
                      or found["previous_binding_id"] == previous_binding_id), "binding_compare_failed")
                return self._worker_view(tx, worker)
            _need(goal["status"] in {"ACTIVE", "PAUSED"}, "goal_closed")
            _need(current == previous_binding_id, "binding_compare_failed")
            _need(found is None, "binding_id_previously_used")
            last = self._latest(tx, worker)
            _need(last is None or last["status"] not in _ACTIVE_OP, "binding_has_live_operation")
            _need(last is None or not self._needs_reconciliation(tx, last), "operation_needs_reconciliation")
            now = self._now()
            tx.execute("""INSERT INTO bindings (goal_id,seat,binding_id,previous_binding_id,bound_at_ms)
                          VALUES (?,?,?,?,?)""", (goal_id, seat, binding_id, current, now))
            tx.execute("UPDATE workers SET binding_id=?,bound_at_ms=? WHERE goal_id=? AND seat=?",
                       (binding_id, now, goal_id, seat))
            return self._worker_view(tx, self._worker(tx, goal_id, seat))

    @staticmethod
    def _epoch(goal, expected_epoch):
        if expected_epoch is not None:
            _positive(expected_epoch, "invalid_goal_epoch")
            _need(goal["goal_epoch"] == expected_epoch, "stale_goal_epoch")

    def authorize_round(self, goal_id, *, seat, binding_id, expected_round, request_id,
                        parent_authority, expected_epoch=None, after_operation_id=None):
        """Authorize at most one operation per round. CAS fences automatic continuations."""
        _id(goal_id, _GOAL_ID, "invalid_goal_id")
        _seat_id(seat)
        _id(binding_id, _ID, "invalid_binding_id")
        _id(request_id, _ID, "invalid_request_id")
        _positive(expected_round, "invalid_round")
        if expected_epoch is not None:
            _positive(expected_epoch, "invalid_goal_epoch")
        if after_operation_id is not None:
            _id(after_operation_id, _OP_ID, "invalid_after_operation_id")
        req_hash = _wire_hash([goal_id, seat, binding_id, expected_round, expected_epoch, after_operation_id])
        with self._tx(write=True) as tx:
            self._require_standalone_writer(tx, goal_id)
            goal = self._owner(tx, goal_id, parent_authority)
            req = tx.execute("SELECT * FROM requests WHERE goal_id=? AND request_id=?",
                             (goal_id, request_id)).fetchone()
            if req is not None:
                _need(req["request_hash"] == req_hash, "request_id_conflict")
                row = tx.execute("SELECT * FROM operations WHERE operation_id=?", (req["operation_id"],)).fetchone()
                return self._operation(tx, row, "replayed")  # not permission to re-dispatch
            _need(goal["status"] == "ACTIVE", "goal_not_active")
            self._epoch(goal, expected_epoch)
            worker = self._worker(tx, goal_id, seat)
            _need(worker["binding_id"] == binding_id, "worker_binding_mismatch")
            last = self._latest(tx, worker)
            number = worker["last_round"]
            existing = (last is not None and last["status"] in _ACTIVE_OP and
                        number == expected_round and last["goal_epoch"] == goal["goal_epoch"] and
                        last["binding_id"] == binding_id)
            previous = last["after_operation_id"] if existing else (last["operation_id"] if last else None)
            _need(after_operation_id is None or previous == after_operation_id, "stale_previous_operation")
            if existing:
                row, disposition = last, "existing"
            else:
                _need(expected_round == number + 1, "stale_round")
                _need(last is None or last["status"] not in _ACTIVE_OP, "round_in_flight")
                _need(last is None or not self._needs_reconciliation(tx, last), "operation_needs_reconciliation")
                operation_id = uuid.uuid4().hex
                now = self._now()
                _need(now >= worker["bound_at_ms"] and now >= goal["updated_at_ms"]
                      and (last is None or now >= last["terminal_at_ms"]), "state_time_regressed")
                tx.execute("""INSERT INTO operations (goal_id,seat,binding_id,round,operation_id,request_id,
                           after_operation_id,goal_epoch,authorized_at_ms,status,authorization,dispatch_state)
                           VALUES (?,?,?,?,?,?,?,?,?,'AUTHORIZED','GRANTED','UNCLAIMED')""",
                           (goal_id, seat, binding_id, expected_round, operation_id, request_id, previous,
                            goal["goal_epoch"], now))
                tx.execute("UPDATE workers SET last_round=? WHERE goal_id=? AND seat=?",
                           (expected_round, goal_id, seat))
                row, disposition = self._latest(tx, self._worker(tx, goal_id, seat)), "created"
            tx.execute("INSERT INTO requests VALUES (?,?,?,?)",
                       (goal_id, request_id, req_hash, row["operation_id"]))
            return self._operation(tx, row, disposition)

    @classmethod
    def _exact_current(cls, tx, goal, seat, binding_id, round, operation_id):
        _need(goal["status"] == "ACTIVE", "goal_not_active")
        worker = cls._worker(tx, goal["goal_id"], seat)
        _need(worker["binding_id"] == binding_id, "worker_binding_mismatch")
        row = cls._latest(tx, worker)
        _need(row is not None and row["binding_id"] == binding_id and row["round"] == round
              and row["operation_id"] == operation_id and row["goal_epoch"] == goal["goal_epoch"],
              "stale_or_wrong_operation")
        return row

    @staticmethod
    def _scope(goal_id, seat, binding_id, round, operation_id):
        _id(goal_id, _GOAL_ID, "invalid_goal_id")
        _seat_id(seat)
        _id(binding_id, _ID, "invalid_binding_id")
        _positive(round, "invalid_round")
        _id(operation_id, _OP_ID, "invalid_operation_id")

    def claim_dispatch(self, goal_id, *, seat, binding_id, round, operation_id, request_id,
                       parent_authority, expected_epoch=None):
        """Atomically claim one attempt. ATTEMPTED is crash-pessimistic, never auto-rearmed."""
        self._scope(goal_id, seat, binding_id, round, operation_id)
        _id(request_id, _ID, "invalid_request_id")
        with self._tx(write=True) as tx:
            self._require_standalone_writer(tx, goal_id)
            goal = self._owner(tx, goal_id, parent_authority)
            self._epoch(goal, expected_epoch)
            row = self._exact_current(tx, goal, seat, binding_id, round, operation_id)
            _need(row["request_id"] == request_id, "dispatch_request_mismatch")
            if row["dispatch_state"] == "ATTEMPTED":
                return self._operation(tx, row, "already_attempted")
            _need(row["status"] == "AUTHORIZED" and row["authorization"] == "GRANTED",
                  "operation_not_dispatchable")
            now = self._now()
            _need(now >= row["authorized_at_ms"], "state_time_regressed")
            tx.execute("""UPDATE operations SET dispatch_state='ATTEMPTED',
                       dispatch_request_id=?,dispatch_attempted_at_ms=? WHERE operation_id=?""",
                       (request_id, now, operation_id))
            return self._operation(tx, self._latest(tx, self._worker(tx, goal_id, seat)), "claimed")

    def record_receipt(self, goal_id, *, seat, binding_id, round, operation_id, receipt_id,
                       sequence, kind, evidence_sha256, observed_at_ms, proof=None, source="host"):
        """Apply only exact, ordered, verified observations; rejected frames do not mutate state."""
        self._scope(goal_id, seat, binding_id, round, operation_id)
        _id(receipt_id, _ID, "invalid_receipt_id")
        _positive(sequence, "invalid_receipt_sequence")
        _need(type(kind) is str and kind in _KINDS, "invalid_receipt_kind")
        _need(type(source) is str and source in _SOURCES, "invalid_receipt_source")
        _id(evidence_sha256, _DIGEST, "invalid_evidence_sha256")
        _positive(observed_at_ms, "invalid_observed_at_ms")
        frame = dict(schema=RECEIPT_SCHEMA, goal_id=goal_id, seat=seat, binding_id=binding_id,
                     round=round, operation_id=operation_id, receipt_id=receipt_id, sequence=sequence,
                     kind=kind, source=source, evidence_sha256=evidence_sha256, observed_at_ms=observed_at_ms)
        self._verify(frame, proof)
        frame_hash = _wire_hash(frame)
        with self._tx(write=True) as tx:
            self._require_standalone_writer(tx, goal_id)
            goal = self._goal(tx, goal_id)
            row = self._exact_current(tx, goal, seat, binding_id, round, operation_id)
            already = tx.execute("SELECT * FROM receipts WHERE goal_id=? AND receipt_id=?",
                                 (goal_id, receipt_id)).fetchone()
            if already is not None:
                _need(already["frame_sha256"] == frame_hash, "receipt_id_conflict")
                return self._operation(tx, row, "replayed")
            _need(row["status"] in _ACTIVE_OP and row["authorization"] == "GRANTED",
                  "receipt_operation_closed")
            _need(row["dispatch_state"] == "ATTEMPTED", "receipt_requires_dispatch_claim")
            _need(not tx.execute("SELECT 1 FROM reconciliations WHERE goal_id=? AND receipt_id=?",
                                 (goal_id, receipt_id)).fetchone(), "receipt_id_conflict")
            last = self._last_receipt(tx, operation_id)
            _need(sequence == (1 if last is None else last["sequence"] + 1), "stale_or_out_of_order_receipt")
            now = self._now()
            minimum = row["dispatch_attempted_at_ms"] if last is None else last["observed_at_ms"]
            _need(minimum <= observed_at_ms <= now, "stale_or_future_observation")
            if kind == "STARTED":
                _need(last is None and row["status"] == "AUTHORIZED", "invalid_start_transition")
            else:
                _need(last is not None and row["status"] == "STARTED", "receipt_requires_verified_start")
                _need(last["source"] == source, "receipt_source_changed")
            tx.execute("""INSERT INTO receipts (goal_id,receipt_id,operation_id,sequence,kind,source,
                       frame_sha256,evidence_sha256,observed_at_ms,received_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                       (goal_id, receipt_id, operation_id, sequence, kind, source, frame_hash,
                        evidence_sha256, observed_at_ms, now))
            if kind == "STARTED":
                tx.execute("UPDATE operations SET status='STARTED' WHERE operation_id=?", (operation_id,))
            elif kind in _TERMINAL:
                tx.execute("""UPDATE operations SET status=?,authorization='CLOSED',terminal_kind=?,
                           terminal_at_ms=? WHERE operation_id=?""", (kind, kind, observed_at_ms, operation_id))
            return self._operation(tx, self._latest(tx, self._worker(tx, goal_id, seat)), "applied")

    def _verify(self, frame, proof):
        _need(not self.read_only, "state_read_only")
        verified = False
        if self._verifier is not None:
            try:
                verified = self._verifier(dict(frame), proof) is True
            except Exception:
                pass
        _need(verified, "receipt_unverified")

    def record_reconciliation(self, goal_id, *, seat, binding_id, round, operation_id, receipt_id,
                              result, evidence_sha256, observed_at_ms, proof=None, source="host"):
        """Clear an uncertain attempt only with verified exact-op host fencing.

        NOT_FOUND alone is never enough: a delayed send must also be prevented.
        This API cannot grant dispatch, accept the Goal, or manufacture STARTED.
        Host proof of the fence must be verified independently by the adapter.
        """
        self._scope(goal_id, seat, binding_id, round, operation_id)
        _id(receipt_id, _ID, "invalid_receipt_id")
        _id(evidence_sha256, _DIGEST, "invalid_evidence_sha256")
        _positive(observed_at_ms, "invalid_observed_at_ms")
        _need(type(source) is str and source in {"host", "fixture"}, "invalid_reconciliation_source")
        _need(type(result) is str and result in _FENCED, "exact_dispatch_fence_required")
        frame = dict(schema=RECONCILIATION_SCHEMA, goal_id=goal_id, seat=seat, binding_id=binding_id,
                     round=round, operation_id=operation_id, receipt_id=receipt_id, result=result,
                     source=source, observed_at_ms=observed_at_ms, evidence_sha256=evidence_sha256)
        self._verify(frame, proof)
        frame_hash = _wire_hash(frame)
        with self._tx(write=True) as tx:
            self._require_standalone_writer(tx, goal_id)
            goal = self._goal(tx, goal_id)
            _need(goal["status"] in {"ACTIVE", "PAUSED"}, "goal_closed")
            worker = self._worker(tx, goal_id, seat)
            row = self._latest(tx, worker)
            _need(worker["binding_id"] == binding_id and row is not None and row["binding_id"] == binding_id
                  and row["round"] == round and row["operation_id"] == operation_id,
                  "stale_or_wrong_operation")
            already = self._fenced(tx, operation_id)
            if already is not None:
                _need(already["frame_sha256"] == frame_hash, "reconciliation_conflict")
                return self._operation(tx, row, "replayed")
            _need(self._needs_reconciliation(tx, row), "operation_not_pending_reconciliation")
            _need(not tx.execute("SELECT 1 FROM receipts WHERE goal_id=? AND receipt_id=?",
                                 (goal_id, receipt_id)).fetchone()
                  and not tx.execute("SELECT 1 FROM reconciliations WHERE goal_id=? AND receipt_id=?",
                                     (goal_id, receipt_id)).fetchone(), "receipt_id_conflict")
            last = self._last_receipt(tx, operation_id)
            _need(last is None or result == "EXACT_TERMINAL_AND_FENCED", "not_found_conflicts_with_start_evidence")
            _need(last is None or (last["source"] == "fixture") == (source == "fixture"),
                  "receipt_source_changed")
            now = self._now()
            minimum = max(row["dispatch_attempted_at_ms"], row["terminal_at_ms"] or 0,
                          0 if last is None else last["observed_at_ms"])
            _need(minimum <= observed_at_ms <= now, "stale_or_future_observation")
            tx.execute("""INSERT INTO reconciliations (goal_id,receipt_id,operation_id,result,source,
                          frame_sha256,evidence_sha256,observed_at_ms,received_at_ms) VALUES (?,?,?,?,?,?,?,?,?)""",
                       (goal_id, receipt_id, operation_id, result, source, frame_hash, evidence_sha256,
                        observed_at_ms, now))
            if row["status"] == "AUTHORIZED":
                tx.execute("""UPDATE operations SET status='INTERRUPTED',authorization='REVOKED',
                           terminal_kind='INTERRUPTED',terminal_at_ms=? WHERE operation_id=?""",
                           (observed_at_ms, operation_id))
            return self._operation(tx, self._latest(tx, worker), "applied")

    def _control(self, goal_id, *, parent_authority, reason, target, expected_epoch=None,
                 seat=None, after_operation_id=None, terminal_receipt_id=None):
        _id(goal_id, _GOAL_ID, "invalid_goal_id")
        _clean_text(reason, max_bytes=2_048, code="invalid_control_reason")
        if expected_epoch is not None:
            _positive(expected_epoch, "invalid_goal_epoch")
        scoped = seat is not None or after_operation_id is not None or terminal_receipt_id is not None
        if scoped:
            _need(target == "ACCEPTED" and expected_epoch is not None, "acceptance_epoch_required")
            _seat_id(seat)
            _id(after_operation_id, _OP_ID, "invalid_after_operation_id")
            if terminal_receipt_id is not None:
                _id(terminal_receipt_id, _ID, "invalid_receipt_id")
        allowed_from = {
            "ACTIVE": {"PAUSED"}, "PAUSED": {"ACTIVE"},
            "CANCELLED": {"ACTIVE", "PAUSED"}, "ACCEPTED": {"ACTIVE", "PAUSED"},
        }
        with self._tx(write=True) as tx:
            self._require_standalone_writer(tx, goal_id)
            goal = self._owner(tx, goal_id, parent_authority)
            if goal["status"] == target:
                if expected_epoch is not None:
                    _need(goal["goal_epoch"] == expected_epoch + 1, "stale_goal_epoch")
                if scoped:
                    _need(goal["acceptance_seat"] == seat and goal["acceptance_operation_id"] == after_operation_id
                          and (terminal_receipt_id is None or goal["acceptance_receipt_id"] == terminal_receipt_id),
                          "acceptance_scope_conflict")
                return self._snapshot(tx, goal_id)
            _need(goal["status"] in allowed_from[target], "invalid_goal_control_transition")
            self._epoch(goal, expected_epoch)
            if scoped:
                worker = self._worker(tx, goal_id, seat)
                row = self._latest(tx, worker)
                _need(goal["status"] == "ACTIVE" and row is not None and row["status"] == "SUCCEEDED"
                      and row["authorization"] == "CLOSED" and row["goal_epoch"] == goal["goal_epoch"]
                      and row["binding_id"] == worker["binding_id"] and row["operation_id"] == after_operation_id,
                      "stale_or_unverified_acceptance")
                last = self._last_receipt(tx, after_operation_id)
                _need(last is not None and last["kind"] == "SUCCEEDED"
                      and (terminal_receipt_id is None or last["receipt_id"] == terminal_receipt_id),
                      "stale_or_unverified_acceptance")
                terminal_receipt_id = last["receipt_id"]
            now = self._now()
            _need(now >= goal["updated_at_ms"], "state_time_regressed")
            _positive(goal["goal_epoch"] + 1, "goal_epoch_storage_limit")
            tx.execute("""UPDATE goals SET status=?,goal_epoch=goal_epoch+1,control_reason=?,
                       acceptance_seat=?,acceptance_operation_id=?,acceptance_receipt_id=?,updated_at_ms=?
                       WHERE goal_id=?""",
                       (target, reason, seat, after_operation_id, terminal_receipt_id, now, goal_id))
            if target != "ACTIVE":
                terminal = "INTERRUPTED" if target == "PAUSED" else "CANCELLED"
                tx.execute("""UPDATE operations SET status=?,authorization='REVOKED',terminal_kind=?,terminal_at_ms=?
                           WHERE goal_id=? AND status IN ('AUTHORIZED','STARTED')""",
                           (terminal, terminal, now, goal_id))
            return self._snapshot(tx, goal_id)

    def pause(self, goal_id, *, parent_authority, reason="parent paused", expected_epoch=None):
        return self._control(goal_id, parent_authority=parent_authority, reason=reason,
                             target="PAUSED", expected_epoch=expected_epoch)

    def resume(self, goal_id, *, parent_authority, reason="parent resumed", expected_epoch=None):
        return self._control(goal_id, parent_authority=parent_authority, reason=reason,
                             target="ACTIVE", expected_epoch=expected_epoch)

    def cancel(self, goal_id, *, parent_authority, reason="parent cancelled", expected_epoch=None):
        return self._control(goal_id, parent_authority=parent_authority, reason=reason,
                             target="CANCELLED", expected_epoch=expected_epoch)

    def accept(self, goal_id, *, parent_authority, reason="parent accepted", expected_epoch=None,
               seat=None, after_operation_id=None, terminal_receipt_id=None):
        """Explicit parent acceptance, optionally CAS-bound to the current successful op."""
        return self._control(goal_id, parent_authority=parent_authority, reason=reason, target="ACCEPTED",
                             expected_epoch=expected_epoch, seat=seat,
                             after_operation_id=after_operation_id, terminal_receipt_id=terminal_receipt_id)
