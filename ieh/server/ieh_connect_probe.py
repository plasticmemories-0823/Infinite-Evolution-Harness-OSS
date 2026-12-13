"""One private, installation-only parent-6 round trip.

The enclosing connect command owns the workspace lock and validates reported
host identities.  This layer never provisions a host or imports a user's Goal.
Only the parent can grant a predeclared seat or settle the five receipts.  A
join handles one pre-existing grant; it has no parent credential or dispatcher.
"""
from __future__ import annotations

import functools
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys

import ieh_parent6_external as ext
from ieh_support import IEHError, canonical, loads, sha


_BIN = Path(__file__).resolve().parents[1] / "bin"
_SEG = r"[A-Za-z0-9_][A-Za-z0-9_-]{0,63}"
_RECEIPT = "connection.json"
_EPOCH = {"ACTIVE": 1, "ACCEPTED": 2}


def _require(ok, code="protocol_failed"):
    if not ok:
        raise IEHError("connect_probe_" + code)


def _public(fn):
    @functools.wraps(fn)
    def checked(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except IEHError as exc:
            if re.fullmatch(r"connect_probe_[a-z_]{1,48}", exc.code):
                raise
            raise IEHError("connect_probe_evidence_invalid") from None
        except (OSError, ValueError, TypeError, OverflowError, KeyError, subprocess.SubprocessError):
            # No child stderr, paths, token values or user-controlled strings.
            raise IEHError("connect_probe_unsafe_path") from None
    return checked


def _dir(p, *, create=False):
    if create:
        with ext.private_dir(p.parent) as d:
            try:
                os.mkdir(p.name, 0o700, dir_fd=d)
                os.fsync(d)
            except FileExistsError:
                pass
    with ext.private_dir(p) as d:
        return os.listdir(d)


def _exists(p):
    # Treat dangling links as present: the actual private reader rejects them.
    with ext.private_dir(p.parent) as d:
        try:
            os.stat(p.name, dir_fd=d, follow_symlinks=False)
        except FileNotFoundError:
            return False
    return True


def _read(p):
    return loads(ext.read_file(p, 8192), 8192, "connect_probe_evidence_invalid")


def _pin(p, obj, *, create=False):
    raw = canonical(obj)
    if create and not _exists(p):
        ext._atomic(p, raw)
    _require(ext.read_file(p, 8192) == raw, "scope_mismatch")


def _run(home, tool, *args, body=None):
    # No inherited credentials, ambient Goal path, model settings or hooks.
    env = {"HOME": str(home), "LANG": "C.UTF-8", "TMPDIR": str(home),
           "PATH": str(Path(sys.executable).resolve().parent) + ":/usr/bin:/bin",
           "CODEX_HOME": str(home / "codex"), "XDG_CONFIG_HOME": str(home / "config"),
           "IEH_OFFLINE": "1"}
    try:
        child = subprocess.run([str(_BIN / tool), *map(str, args)], cwd=home, env=env,
                               input=b"" if body is None else canonical(body),
                               capture_output=True, timeout=20, check=False)
    except (OSError, subprocess.SubprocessError):
        raise IEHError("connect_probe_reconcile_required") from None
    _require(child.returncode == 0, "reconcile_required")
    data = loads(child.stdout, 128 * 1024, "connect_probe_protocol_failed")
    if tool == "ieh-parent6-external":
        _require(data.get("schema") == ext.SCHEMA and data.get("source") == ext.SOURCE
                 and data.get("native_host_connected") is False and data.get("background_wake") is False)
    return data


def _seat(parent, seat, agent):
    _require(type(seat) is int and seat in ext.CHILDREN and type(agent) is str
             and re.fullmatch(re.escape(parent) + "/" + _SEG, agent), "binding_mismatch")


def _phase(op):
    _require(type(op) is dict and ext.isop(op.get("operation_id"))
             and op.get("goal_epoch") == op.get("round") == 1 and not op.get("work"),
             "reconcile_required")
    status, attempted = op["status"], op["dispatch_state"]
    if status == "AUTHORIZED" and op["authorization"] == "GRANTED":
        if attempted == "UNCLAIMED":
            return "unclaimed"
        if attempted == "ATTEMPTED":
            return "claimed"
    _require(attempted == "ATTEMPTED" and op["started_source"] == ext.SOURCE,
             "reconcile_required")
    if status == "STARTED" and op["authorization"] == "GRANTED":
        return "started"
    _require(status == "SUCCEEDED" and op["terminal_kind"] == "SUCCEEDED"
             and op["terminal_source"] == ext.SOURCE and op["authorization"] == "CLOSED"
             and op["needs_reconciliation"] is False, "evidence_invalid")
    return "terminal"


class _Probe:
    def __init__(self, workspace, connection_id, parent):
        _require(ext.digest(connection_id) and type(parent) is str
                 and re.fullmatch("root/" + _SEG, parent), "scope_mismatch")
        workspace = Path(workspace)
        _require(workspace.anchor == "/" and ".." not in workspace.parts, "unsafe_path")
        self.root = workspace / "probe"
        self.home, self.state = self.root / "home", self.root / "state"
        self.owner = self.root / "owner"
        self.base = {"connection_id": connection_id, "parent": parent}
        self.text = ("IEH external connection check only; no work authorization.\n"
                     + connection_id + "\n" + parent)
        self.base["goal_id"] = sha(self.text.encode("ascii"))
        self.echo = dict(self.base, schema="ieh.connect-echo/v1", source=ext.SOURCE,
                         native_host_connected=False, work_authorized=False)
        self.rules = {"schema": ext.RULES, "artifacts": [_RECEIPT], "checks": [
            {"id": k, "kind": "json-equals", "pointer": "/" + k, "value": v, "artifact": _RECEIPT}
            for k, v in self.echo.items()]}
        self.base["rules_sha256"] = sha(canonical(self.rules))

    def _database(self, *, optional=False):
        names = _dir(self.state)
        _require(set(names) <= {ext.DB, ext.SPOOL}, "reconcile_required")
        if ext.SPOOL in names:
            with ext.private_dir(self.state / ext.SPOOL):
                pass
        if optional and not names:
            return False
        with ext.private_dir(self.state) as d:
            _require(ext.DB in names, "reconcile_required")
            st = os.stat(ext.DB, dir_fd=d, follow_symlinks=False)
            _require(ext.priv_regular(st), "unsafe_path")
        return sha(canonical(["ieh.connect-db/v1", st.st_dev, st.st_ino]))

    def _parent(self, *args):
        return _run(self.home, "ieh-parent6-external", "--state", self.state,
                    "--parent-key-file", self.owner / "key", *args)

    def _child(self, seat, *args, body=None):
        folder = self.root / str(seat)
        return _run(self.home, "ieh-parent6-external", "--state", self.state,
                    "--token-file", folder / "grant.json", "--claim-file", folder / "claim.json",
                    *args, body=body)

    def open(self, *, create=False):
        # Persist the immutable intent before the first external operation.
        intent = self.root / "intent.json"
        ready = self.root / "ready.json"
        if not _exists(self.root):
            _require(create, "not_ready")
            _dir(self.root, create=True)
        names = _dir(self.root)
        if not names and create:
            _pin(intent, self.base, create=True)
        _require(_exists(intent), "not_ready")
        _pin(intent, self.base)
        fresh = not _exists(ready)
        _require(create or not fresh, "not_ready")
        for directory in (self.home, self.state):
            _dir(directory, create=fresh)
        self.base["project_id"] = ext._project_identity(self.state, self.base["goal_id"])
        goal = self.home / ".ieh-goal" / "goal.txt"
        if fresh:
            _dir(self.owner, create=True)
            key = self.owner / "key"
            rules = self.owner / "rules.json"
            db = self._database(optional=True)
            if not db:
                _require(not any(str(n) in names for n in ext.CHILDREN), "reconcile_required")
                if not _exists(key):
                    ext._atomic(key, secrets.token_hex(32).encode("ascii"))
                _pin(rules, self.rules, create=True)
                saved = _run(self.home, "ieh-goal", self.text)
                _require(saved.get("goal_text_sha256") == self.base["goal_id"]
                         and saved.get("started") is False)
                reply = self._parent("setup", "--rules", rules)
                _require(reply["status"] == "setup_ready" and reply["goal_id"] == self.base["goal_id"]
                         and reply["project_id"] == self.base["project_id"]
                         and reply["rules_sha256"] == self.base["rules_sha256"])
            self._parent_status()
        _require(ext.read_file(goal, 2048) == self.text.encode("ascii"), "scope_mismatch")
        anchor = dict(self.base, database_sha256=self._database())
        _pin(ready, anchor, create=fresh)
        return self

    def _parent_status(self):
        _pin(self.owner / "rules.json", self.rules)
        status = self._parent("status")
        _require(status["status"] == "parent_status"
                 and all(status[k] == self.base[k] for k in ("goal_id", "project_id", "rules_sha256"))
                 and _EPOCH.get(status["goal_status"]) == status["goal_epoch"], "scope_mismatch")
        _require([x["seat"] for x in status["workers"]] == list(ext.CHILDREN))
        return status

    def _binding(self, seat, agent):
        _seat(self.base["parent"], seat, agent)
        identity = dict(self.base, seat=seat, agent=agent)
        return dict(identity, binding_id=sha(canonical(["ieh.connect-binding/v1", identity])))

    def _grant(self, binding):
        folder = self.root / str(binding["seat"])
        _pin(folder / "intent.json", binding)
        token = ext.valid_token(_read(folder / "grant.json"))
        _require(token["worker_id"] == binding["agent"] and all(
            token[k] == binding[k] for k in ("seat", "binding_id", "goal_id", "project_id")),
            "binding_mismatch")
        return token

    def _worker_status(self, binding):
        result = self._child(binding["seat"], "status")
        _require(result["status"] == "worker_status" and result["seat"] == binding["seat"]
                 and result["goal_id"] == self.base["goal_id"] and result["goal_status"] in _EPOCH
                 and result["rules_sha256"] == self.base["rules_sha256"], "scope_mismatch")
        _phase(result["operation"])
        return result["goal_status"], result["operation"]

    def enroll(self, bindings):
        status = self._parent_status()
        assignments = {}
        # Reject changing/omitting a prior identity before granting any new slot.
        for row in status["workers"]:
            seat, old = row["seat"], row["operation"]
            folder = self.root / str(seat)
            present = _exists(folder)
            if old is not None or present:
                _require(seat in bindings, "binding_mismatch")
            if seat not in bindings:
                continue
            identity = self._binding(seat, bindings[seat])
            if present:
                _dir(folder)
                if _exists(folder / "intent.json"):
                    _pin(folder / "intent.json", identity)
                else:
                    _require(not _dir(folder), "binding_mismatch")
                if _exists(folder / "grant.json"):
                    self._grant(identity)
            if old is not None:
                self._grant(identity)
                _phase(old)
                if _exists(folder / "operation.json"):
                    _pin(folder / "operation.json", dict(identity, operation_id=old["operation_id"]))
                else:
                    _require(_phase(old) == "unclaimed", "reconcile_required")
            else:
                _require(status["goal_status"] == "ACTIVE" and (not present or not any(
                    _exists(folder / file) for file in ("operation.json", "claim.json", "claim.json.lock"))),
                    "reconcile_required")
            assignments[seat] = (folder, identity, old)
        if any(op is not None for _, _, op in assignments.values()) and any(
                op is None for _, _, op in assignments.values()):
            self.observe()  # Do not expand a roster whose prior receipts failed audit.
        for seat, (folder, identity, op) in assignments.items():
            if op is None:
                _dir(folder, create=True)
                _pin(folder / "intent.json", identity, create=True)
                reply = self._parent("assign", "--seat", seat, "--worker", identity["agent"],
                                     "--binding", identity["binding_id"], "--token-out", folder / "grant.json")
                op = reply["operation"]
                _require(reply["status"] == "worker_granted" and reply["seat"] == seat
                         and reply["token_written"] is True and _phase(op) == "unclaimed")
                self._grant(identity)
            _pin(folder / "operation.json", dict(identity, operation_id=op["operation_id"]), create=True)

    def _body(self, binding, operation):
        echo = dict(self.echo, **binding, operation_id=operation, round=1, operation_epoch=1)
        return {"reply": "External probe receipt only.",
                "artifacts": {_RECEIPT: canonical(echo).decode("ascii")}}

    def _row(self, binding, op):
        seat, operation = binding["seat"], op["operation_id"]
        phase = _phase(op)
        row = {"seat": seat, "agent": binding["agent"], "binding_id": binding["binding_id"],
               "operation_id": operation, "round": 1, "state": phase,
               "submission_sha256": None, "verdict_evidence_sha256": None}
        if phase == "terminal":
            result = self._child(seat, "result", "--operation", operation, "--round", 1, "--artifacts")
            body = self._body(binding, operation)
            evidence = ext.evaluate(self.rules, body)
            digest = sha(canonical(body))
            _require(result["status"] == "result" and result["operation_id"] == operation
                     and result["operation"] == op and result["round"] == 1
                     and result["verdict"] == evidence["verdict"] == "MET"
                     and result["verdict_evidence_sha256"] == evidence["evidence_sha256"]
                     and result["submission_sha256"] == digest and canonical(result["submission"]) == canonical(body),
                     "evidence_invalid")
            row.update(state="verified_met", submission_sha256=digest,
                       verdict_evidence_sha256=evidence["evidence_sha256"])
        return row

    def join(self, seat, agent, expected_operation):
        identity = self._binding(seat, agent)
        folder = self.root / str(seat)
        _require(_exists(folder) and _exists(folder / "operation.json"), "unregistered")
        token = self._grant(identity)
        goal, op = self._worker_status(identity)
        operation = op["operation_id"]
        _require(expected_operation is None or (ext.isop(expected_operation)
                 and operation == expected_operation), "scope_mismatch")
        _pin(folder / "operation.json", dict(identity, operation_id=operation))
        phase = _phase(op)
        if phase != "terminal":
            _require(goal == "ACTIVE", "reconcile_required")
            claim = folder / "claim.json"
            if phase == "unclaimed":
                _require(not _exists(claim), "reconcile_required")
                result = self._child(seat, "claim", "--expect-operation", operation)
                request = result.get("request")
                _require(result["status"] == "claimed" and type(request) is dict
                         and all(request[k] == identity[k] for k in ("seat", "goal_id", "project_id", "rules_sha256"))
                         and request["goal"] == self.text and request["round"] == 1
                         and request["operation_id"] == operation and request["checks"] == self.rules["checks"]
                         and request["artifacts"] == [_RECEIPT], "reconcile_required")
                phase = "claimed"
            # A prepared-only reservation is ambiguous. Never issue a new claim.
            _require(_exists(claim), "reconcile_required")
            ticket = ext.valid_ticket(_read(claim), token, operation)
            _require(ticket["phase"] == "claimed" and ticket["goal_epoch"] == ticket["round"] == 1,
                     "reconcile_required")
            if phase == "claimed":
                result = self._child(seat, "started", "--operation", operation)
                _require(result["status"] == "started" and result["operation"]["operation_id"] == operation
                         and _phase(result["operation"]) == "started", "reconcile_required")
            body = self._body(identity, operation)
            reply = self._child(seat, "submit", "--operation", operation, "--result", "-", body=body)
            _require(reply["status"] == "submission_recorded" and reply["verdict"] == "MET"
                     and reply["submission_sha256"] == sha(canonical(body)), "reconcile_required")
            goal, op = self._worker_status(identity)
            _require(op["operation_id"] == operation and _phase(op) == "terminal", "reconcile_required")
        return dict(self.base, goal_status=goal, goal_epoch=_EPOCH[goal], workers=[self._row(identity, op)],
                    reconciliation_sha256=None, accepted_evidence_verified=False)

    def observe(self):
        status = self._parent_status()
        goal, epoch = status["goal_status"], status["goal_epoch"]
        review = self._parent("reconcile", "--goal-id", self.base["goal_id"],
                              "--project-id", self.base["project_id"], "--expected-epoch", epoch)
        _require(review["status"] == "reconciliation_observed" and review["redispatch_authorized"] is False
                 and all(review[k] == status[k] for k in ("goal_id", "project_id", "goal_status", "goal_epoch"))
                 and [r["seat"] for r in review["workers"]] == list(ext.CHILDREN), "reconcile_required")
        workers = []
        for row, audit in zip(status["workers"], review["workers"]):
            seat, op = row["seat"], row["operation"]
            folder = self.root / str(seat)
            if op is None:
                _require(audit["state"] in ("not_enrolled", "missing_operation")
                         and not (_exists(folder) and _exists(folder / "operation.json")), "reconcile_required")
                continue
            identity = self._binding(seat, _read(folder / "intent.json")["agent"])
            self._grant(identity)
            # For terminal rows, 'result' below already verifies this exact
            # grant, binding, round, operation and the committed bytes.
            if _phase(op) != "terminal":
                _require(self._worker_status(identity) == (goal, op), "binding_mismatch")
            if _exists(folder / "operation.json"):
                _pin(folder / "operation.json", dict(identity, operation_id=op["operation_id"]))
            else:
                _require(_phase(op) == "unclaimed", "reconcile_required")
            _require(audit["operation_id"] == op["operation_id"] and audit["operation_epoch"] == 1
                     and audit["round"] == 1, "reconcile_required")
            mapped = {"unclaimed": ("unclaimed",), "claimed": ("reconcile_only",),
                      "started": ("working", "reconcile_only"), "terminal": ("verified_met",)}
            _require(audit["state"] in mapped[_phase(op)], "evidence_invalid")
            workers.append(self._row(identity, op))
        _require(len(set(r["agent"] for r in workers)) == len(workers), "binding_mismatch")
        complete = len(workers) == 5 and all(w["state"] == "verified_met" for w in workers)
        accepted = goal == "ACCEPTED"
        _require(review["accepted_evidence_verified"] is accepted
                 and (not accepted or complete), "evidence_invalid")
        proof = review["reconciliation_sha256"] if complete and not accepted else None
        if complete and not accepted:
            _require(ext.digest(proof) and review["parent_acceptance_ready"] is True, "evidence_invalid")
        return dict(self.base, goal_status=goal, goal_epoch=epoch, workers=workers,
                    reconciliation_sha256=proof, accepted_evidence_verified=accepted)


@_public
def setup(workspace: Path, connection_id: str, parent: str, bindings=None) -> dict:
    """Parent only. The caller supplies the cumulative, pre-registered roster."""
    bindings = {} if bindings is None else bindings
    _require(type(bindings) is dict and len(bindings) <= 5, "binding_mismatch")
    runtime = _Probe(workspace, connection_id, parent)
    for seat, agent in bindings.items():
        _seat(parent, seat, agent)
    _require(len(set(bindings.values())) == len(bindings), "binding_mismatch")
    runtime.open(create=True)
    runtime.enroll(bindings)
    return runtime.observe()


@_public
def join(workspace: Path, connection_id: str, parent: str, seat: int, agent: str,
         *, expected_operation=None) -> dict:
    """Return only this seat's receipt. Never access the parent key."""
    return _Probe(workspace, connection_id, parent).open().join(seat, agent, expected_operation)


@_public
def observe(workspace: Path, connection_id: str, parent: str) -> dict:
    """Parent-only, read-only audit; never dispatch, grant, or accept here."""
    return _Probe(workspace, connection_id, parent).open().observe()


@_public
def verify(workspace: Path, connection_id: str, parent: str, *, expected_proof=None) -> dict:
    runtime = _Probe(workspace, connection_id, parent).open()
    report = runtime.observe()
    proof = report["reconciliation_sha256"]
    if expected_proof is not None and report["goal_status"] != "ACCEPTED":
        _require(ext.digest(expected_proof) and proof == expected_proof, "scope_mismatch")
    if proof is None:
        return report
    anchor = report["workers"][-1]
    result = runtime._parent("accept", "--seat", anchor["seat"], "--operation", anchor["operation_id"],
                             "--reconciliation-sha256", proof)
    _require(result["status"] == "goal_accepted", "reconcile_required")
    checked = runtime.observe()
    _require(checked["accepted_evidence_verified"], "evidence_invalid")
    return checked
