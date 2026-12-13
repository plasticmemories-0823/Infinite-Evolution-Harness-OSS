"""Single-workspace, offline first-run identity ledger.

The CLI serializes mutations with .connect.lock. Record who is allowed to
perform the next operation *before* doing it. After an interruption replay
only that same intent, checking the external protocol for actual results.
The ledger contains no grants or keys. Paths describe an operator-reported
topology, not authentication of a native host or authorization for real work.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import secrets

from ieh_connect import CHILDREN, FLAGS, directory, identity, need, private, read_config
from ieh_support import IEHError, canonical, exact, issha, loads, sha, small

_FILE = "connect-ledger.json"
_SCHEMA = "ieh.connect-ledger/v1"
_LIMIT = 16384
_BAD = "connect_ledger_invalid"
_MISMATCH = "connect_probe_mismatch"
_FIELDS = ("goal_id", "project_id", "rules_sha256")
_PROGRESS = ("unclaimed", "claimed", "started", "verified_met")


def _read(folder):
    try:
        fd = os.open(_FILE, os.O_RDONLY | FLAGS, dir_fd=folder)
    except FileNotFoundError:
        return None
    except OSError:
        raise IEHError(_BAD) from None
    with os.fdopen(fd, "rb") as stream:
        a = os.fstat(fd)
        need(private(a) and 0 < a.st_size <= _LIMIT, _BAD)
        raw = stream.read(_LIMIT + 1)
        b = os.fstat(fd)
        need(private(b) and a.st_size == b.st_size == len(raw)
             and a.st_mtime_ns == b.st_mtime_ns and a.st_ctime_ns == b.st_ctime_ns
             and os.path.samestat(b, os.stat(_FILE, dir_fd=folder, follow_symlinks=False)), _BAD)
    saved = loads(raw, _LIMIT, _BAD)
    # Detect torn records and accidental changes. Not a signature or an
    # additional trust boundary against someone with the same Unix account.
    checksum = saved.pop("checksum", None)
    need(checksum == sha(canonical(saved)), _BAD)
    return saved


def _write(folder, data):
    raw = canonical(dict(data, checksum=sha(canonical(data)))) + b"\n"
    need(len(raw) <= _LIMIT, _BAD)
    tmp = ".ledger-new-" + secrets.token_hex(16)
    fd = os.open(tmp, FLAGS | os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=folder)
    try:
        with os.fdopen(fd, "wb") as stream:
            need(private(os.fstat(fd)), _BAD)
            stream.write(raw)
            stream.flush()
            os.fsync(fd)
        os.replace(tmp, _FILE, src_dir_fd=folder, dst_dir_fd=folder)
        os.fsync(folder)
    finally:
        try:
            os.unlink(tmp, dir_fd=folder)
        except FileNotFoundError:
            pass


def _probe(action, *args, **kwargs):
    import ieh_connect_probe as api
    return {"setup": api.setup, "observe": api.observe,
            "verify": api.verify, "join": api.join}[action](*args, **kwargs)


def _row(row, number, slot, scope, error):
    need(exact(row, "agent", "seat", "binding_id", "operation_id", "round", "state",
               "submission_sha256", "verdict_evidence_sha256")
         and small(row["seat"], number, number) and row["agent"] == slot["agent"]
         and small(row["round"], 1, 1) and row["state"] in _PROGRESS
         and type(row["operation_id"]) is str and re.fullmatch("[0-9a-f]{32}", row["operation_id"])
         and (slot["joining"] or row["state"] == "unclaimed"), error)
    binding = dict(scope, seat=number, agent=slot["agent"])
    need(row["binding_id"] == sha(canonical(["ieh.connect-binding/v1", binding])), error)
    for key in ("submission_sha256", "verdict_evidence_sha256"):
        need(issha(row[key]) if row["state"] == "verified_met" else row[key] is None, error)
    before = slot["entry"]
    if before is not None:
        need(before["operation_id"] == row["operation_id"]
             and _PROGRESS.index(before["state"]) <= _PROGRESS.index(row["state"])
             and (before["state"] != "verified_met" or before == row), error)


def _agents(data):
    return {int(key): slot["agent"] for key, slot in data["workers"].items()}


def _base(data):
    return dict(data["external"] or {}, parent=data["parent"], connection_id=data["connection_id"])


def _complete(data):
    return len(data["workers"]) == len(CHILDREN) and all(
        s["entry"] and s["entry"]["state"] == "verified_met" for s in data["workers"].values())


def _validate(data, config):
    need(exact(data, "schema", "connection_id", "scope", "parent", "workers", "external",
               "review", "accepted") and data["schema"] == _SCHEMA, _BAD)
    need(data["connection_id"] == config["connection_id"] and data["scope"] == config["workspace_sha256"],
         "connect_scope_mismatch")
    owner = data["parent"]
    need(identity(owner) == owner and type(data["workers"]) is dict
         and set(data["workers"]) <= {str(n) for n in CHILDREN}, _BAD)
    ext = data["external"]
    need(ext is None or (exact(ext, *_FIELDS) and all(issha(v) for v in ext.values())), _BAD)
    ops = set()
    for key, slot in data["workers"].items():
        need(exact(slot, "agent", "joining", "entry") and identity(slot["agent"], owner) == slot["agent"]
             and type(slot["joining"]) is bool, _BAD)
        row = slot["entry"]
        if row is None:
            need(not slot["joining"], _BAD)
            continue
        need(ext is not None, _BAD)
        _row(row, int(key), slot, _base(data), _BAD)
        need(row["operation_id"] not in ops, _BAD)
        ops.add(row["operation_id"])
    need(len(set(_agents(data).values())) == len(data["workers"]), _BAD)
    need(type(data["accepted"]) is bool
         and ((data["review"] is None and not data["accepted"])
              or (issha(data["review"]) and _complete(data))), _BAD)


def _view(data, accepted=False):
    slots = data["workers"] if data else {}
    ready = data is not None and data["external"] is not None
    workers, pending = [], []
    for number in CHILDREN:
        slot = slots.get(str(number))
        state = "unbound"
        if slot:
            state = slot["entry"]["state"] if slot["entry"] else "binding"
        workers.append(dict(seat=number, status=state, agent=slot["agent"] if slot else None))
        if state != "verified_met":
            pending.append(number)
    if not ready:
        status = "parent_pending" if data else "prepared"
    elif pending:
        status = "waiting"
    else:
        status = "external_verified" if accepted else "ready_to_verify"
    return dict(status=status, external_verified_count=int(ready) + len(workers) - len(pending),
                parent=data["parent"] if data else None, parent_ready=ready,
                workers=workers, pending_seats=pending, native_host_connected=False,
                accepted_evidence_verified=accepted, identity_source="operator_reported")


class _Ledger:
    def __init__(self, path, folder, config):
        self.path = path
        self.folder = folder
        self.config = config
        self._check_scope()
        self.data = _read(folder)
        if self.data is None:
            # Never adopt a stray external goal, even if a ledger disappeared.
            try:
                os.stat("probe", dir_fd=folder, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise IEHError(_BAD)
        else:
            _validate(self.data, config)
        self._previous = canonical(self.data)

    def _check_scope(self):
        with directory(self.path) as current:
            need(os.path.samestat(os.fstat(self.folder), os.fstat(current))
                 and read_config(current, self.path) == self.config, "connect_scope_mismatch")

    def _save(self):
        _validate(self.data, self.config)
        now = canonical(self.data)
        if self._previous == now:
            return
        self._check_scope()
        need(canonical(_read(self.folder)) == self._previous, _BAD)
        _write(self.folder, self.data)
        self._previous = now

    def _apply(self, action, *args, **kwargs):
        """Check scope, monotonic progress and exactly the authorized seats."""
        data = self.data
        self._check_scope()
        report = _probe(action, self.path, data["connection_id"], data["parent"], *args, **kwargs)
        self._check_scope()
        need(exact(report, *_FIELDS, "parent", "connection_id", "goal_status", "goal_epoch",
                   "workers", "accepted_evidence_verified", "reconciliation_sha256")
             and all(report[k] == v for k, v in _base(data).items())
             and all(issha(report[k]) for k in _FIELDS)
             and type(report["workers"]) is list and len(report["workers"]) <= len(CHILDREN),
             _MISMATCH)
        if data["external"] is None:
            need(action == "setup", _MISMATCH)
            data["external"] = {k: report[k] for k in _FIELDS}
        child = action == "join"
        assigned = _agents(data)
        seen = set()
        for row in report["workers"]:
            need(type(row) is dict and small(row.get("seat"), 1, 5), _MISMATCH)
            n = row["seat"]
            need(n in assigned and n not in seen and (not child or n == args[0]), _MISMATCH)
            seen.add(n)
            slot = data["workers"][str(n)]
            _row(row, n, slot, _base(data), _MISMATCH)
            # Interrupted reservations become joinable only on a complete
            # same-parent setup response, never by observing partial enrollment.
            if slot["entry"] is not None or action == "setup":
                slot["entry"] = dict(row)
        required = {n for n in assigned if data["workers"][str(n)]["entry"] is not None}
        if child:
            need(seen == {args[0]}, _MISMATCH)
        elif action == "setup":
            need(seen == set(assigned), _MISMATCH)
        else:
            need(required <= seen, _MISMATCH)

        accepted = report["goal_status"] == "ACCEPTED"
        epoch = 2 if accepted else 1
        proof = report["reconciliation_sha256"]
        need(report["goal_status"] in ("ACTIVE", "ACCEPTED") and small(report["goal_epoch"], epoch, epoch)
             and report["accepted_evidence_verified"] is (accepted and not child)
             and (not data["accepted"] or accepted)
             and (not accepted or data["review"] is not None), _MISMATCH)
        if child or accepted or not _complete(data):
            need(proof is None, _MISMATCH)
        else:
            need(issha(proof) and data["review"] in (None, proof), _MISMATCH)
        if accepted and not child:
            data["accepted"] = True
        _validate(data, self.config)
        return proof

    def parent(self, agent, bindings):
        owner = identity(agent)
        need(type(bindings) is dict and all(small(n, 1, 5) for n in bindings), "connect_binding_conflict")
        if self.data is None:
            self.data = dict(schema=_SCHEMA, scope=self.config["workspace_sha256"],
                             connection_id=self.config["connection_id"], parent=owner,
                             workers={}, external=None, review=None, accepted=False)
        data = self.data
        need(owner == data["parent"], "connect_parent_conflict")
        roster = _agents(data)
        for number, value in bindings.items():
            worker = identity(value, owner)
            need(number not in roster or roster[number] == worker, "connect_binding_conflict")
            roster[number] = worker
        need(len(set(roster.values())) == len(roster), "connect_agent_conflict")

        # On re-entry prove the original goal still exists before asking
        # setup to extend it. A missing probe is never silently recreated.
        if data["external"] is not None:
            self._apply("observe")
        for n, worker in roster.items():
            data["workers"].setdefault(str(n), dict(agent=worker, joining=False, entry=None))
        if data["external"] is None or any(x["entry"] is None for x in data["workers"].values()):
            self._save()
            self._apply("setup", bindings=roster)
        self._save()
        return _view(data, data["accepted"])

    def join(self, parent, seat, agent):
        owner = identity(parent)
        worker = identity(agent, owner)
        data = self.data
        need(data is not None, "connect_parent_required")
        need(data["parent"] == owner, "connect_parent_conflict")
        need(small(seat, 1, 5) and str(seat) in data["workers"], "connect_binding_required")
        slot = data["workers"][str(seat)]
        need(slot["agent"] == worker, "connect_agent_conflict")
        need(slot["entry"] is not None, "connect_parent_pending")
        slot["joining"] = True
        self._save()
        # Never observe/verify with a parent credential in the worker path.
        self._apply("join", seat, worker, expected_operation=slot["entry"]["operation_id"])
        self._save()
        return _view(data)

    def check(self, verify):
        data = self.data
        if not data or data["external"] is None:
            return _view(data)
        proof = self._apply("observe")
        if verify:
            if proof is not None:
                data["review"] = proof
                self._save()
                self._apply("verify", expected_proof=proof)
                need(data["accepted"], _MISMATCH)
            self._save()
        return _view(data, data["accepted"])


def dispatch(action: str, workspace: Path, config: dict, *,
             agent=None, parent=None, seat=None, bindings=None) -> dict:
    """Run under ieh-connect's exclusive workspace lock (shared for status)."""
    try:
        path = Path(workspace)
        need(path.anchor == "/" and len(path.parts) > 1 and ".." not in path.parts,
             "connect_workspace_invalid")
        with directory(path) as folder:
            ledger = _Ledger(path, folder, config)
            if action == "parent" and parent is None and seat is None:
                return ledger.parent(agent, {} if bindings is None else bindings)
            if action == "join" and bindings is None:
                return ledger.join(parent, seat, agent)
            if action in ("status", "verify") and (agent, parent, seat, bindings) == (None,) * 4:
                return ledger.check(action == "verify")
            raise IEHError("connect_agent_invalid")
    except IEHError:
        raise
    except (OSError, TypeError, ValueError, KeyError, OverflowError):
        raise IEHError("connect_state_unavailable") from None
