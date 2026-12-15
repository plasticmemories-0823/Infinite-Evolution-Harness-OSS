"""External, exact-scope parent-6 work queue on the local IEH Goal ledger.

Workers pull their own work. This code neither calls Dot collaboration nor
launches a host or a job. Put production workers behind a narrow, authenticated
service with a separate OS identity. Direct users of the same uid can access
the same database; bearer checks are not an OS sandbox.
"""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import hmac
import json
import secrets

from ieh_parent6_state import (
    Parent6State,
    StateError,
    _ACTIVE_OP,
    _AUTH,
    _DIGEST,
    _GOAL_ID,
    _ID,
    _OP_ID,
    _authority_hash,
    _clock_ms,
    _id,
    _need,
    _positive,
)

RULES_SCHEMA = "ieh.parent6-external-rules/v1"
VIEW_SCHEMA = "ieh.parent6-external-view/v1"
RECEIPT_SCHEMA = "ieh.parent6-external-receipt/v1"
VERDICT_SCHEMA = "ieh.parent6-external-verdict/v1"
SOURCE = "external_pull"
_SCHEMA_VERSION = 1
_ONLY_IN_THIS_TRANSACTION = object()
_WORKER_KINDS = frozenset(("STARTED", "PROGRESS", "RETRYABLE_FAILED", "FAILED"))
_SCHEMA = (
    """CREATE TABLE ieh_external_meta (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), schema_version INTEGER NOT NULL
    )""",
    """CREATE TABLE ieh_external_goals (
        goal_id TEXT PRIMARY KEY NOT NULL REFERENCES goals(goal_id),
        project_id TEXT NOT NULL, goal_text_sha256 TEXT NOT NULL,
        parent_start_evidence_sha256 TEXT,
        rules_json TEXT, rules_sha256 TEXT,
        CHECK((rules_json IS NULL) = (rules_sha256 IS NULL))
    )""",
    """CREATE TABLE ieh_external_grants (
        goal_id TEXT NOT NULL REFERENCES ieh_external_goals(goal_id),
        seat INTEGER NOT NULL CHECK(seat BETWEEN 1 AND 5),
        generation INTEGER NOT NULL CHECK(generation > 0),
        worker_id TEXT NOT NULL, binding_id TEXT NOT NULL,
        token_hash BLOB UNIQUE NOT NULL, continuation_rule_sha256 TEXT,
        grant_status TEXT NOT NULL CHECK(grant_status IN ('ACTIVE','REVOKED')),
        issued_at_ms INTEGER NOT NULL, revoked_at_ms INTEGER,
        PRIMARY KEY(goal_id, seat, generation)
    )""",
    """CREATE UNIQUE INDEX ieh_external_active_seat
       ON ieh_external_grants(goal_id, seat) WHERE grant_status='ACTIVE'""",
    """CREATE UNIQUE INDEX ieh_external_active_worker
       ON ieh_external_grants(goal_id, worker_id) WHERE grant_status='ACTIVE'""",
    """CREATE TABLE ieh_external_offers (
        operation_id TEXT PRIMARY KEY NOT NULL REFERENCES operations(operation_id),
        goal_id TEXT NOT NULL, seat INTEGER NOT NULL, generation INTEGER NOT NULL,
        continuation_rule_sha256 TEXT, claim_ticket_hash BLOB UNIQUE,
        FOREIGN KEY(goal_id, seat, generation) REFERENCES ieh_external_grants(goal_id, seat, generation)
    )""",
    """CREATE TABLE ieh_external_receipts (
        goal_id TEXT NOT NULL, receipt_id TEXT NOT NULL,
        operation_id TEXT NOT NULL REFERENCES ieh_external_offers(operation_id),
        PRIMARY KEY(goal_id, receipt_id),
        FOREIGN KEY(goal_id, receipt_id) REFERENCES receipts(goal_id, receipt_id)
    )""",
    """CREATE TABLE ieh_external_results (
        operation_id TEXT PRIMARY KEY NOT NULL REFERENCES ieh_external_offers(operation_id),
        goal_id TEXT NOT NULL, seat INTEGER NOT NULL,
        submission_sha256 TEXT NOT NULL, terminal_receipt_id TEXT NOT NULL,
        rule_sha256 TEXT, verdict TEXT NOT NULL CHECK(verdict IN ('MET','UNMET','UNEVALUATED')),
        verdict_evidence_sha256 TEXT, needs_parent_review INTEGER NOT NULL CHECK(needs_parent_review IN (0,1)),
        next_operation_id TEXT REFERENCES ieh_external_offers(operation_id),
        FOREIGN KEY(goal_id, terminal_receipt_id) REFERENCES ieh_external_receipts(goal_id, receipt_id)
    )""",
    """CREATE INDEX ieh_external_repeated_failure
       ON ieh_external_results(goal_id, seat, rule_sha256, verdict, verdict_evidence_sha256)""",
)


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _secret(value, domain, error):
    _id(value, _AUTH, error)
    return hashlib.sha256(domain + b"\0" + value.encode("ascii")).digest()


def _worker_digest(value):
    return _secret(value, b"ieh.external.worker/v1", "invalid_worker_grant")


def _ticket_digest(value):
    return _secret(value, b"ieh.external.ticket/v1", "invalid_claim_ticket")


def _canonical(value, *, max_bytes, error):
    """Freeze by value, not a caller's mutable object or a pathname."""
    try:
        if type(value) is not dict:
            raise ValueError
        raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                         allow_nan=False).encode("ascii")
    except (OverflowError, ValueError, TypeError, RecursionError):
        raise StateError(error) from None
    _need(len(raw) <= max_bytes, error)
    decoded = json.loads(raw)
    # Reject JSON coercions (e.g. from integers used as object keys).
    _need(type(decoded) is dict and decoded == value, error)
    return raw, decoded


def _rules(raw_rules):
    if raw_rules is None:
        return None, None
    raw, value = _canonical(raw_rules, max_bytes=65_536, error="invalid_external_rules")
    _need(set(value) == {"schema", "artifacts", "checks"} and value["schema"] == RULES_SCHEMA
          and type(value["artifacts"]) in (list, dict) and type(value["checks"]) in (list, dict),
          "invalid_external_rules")
    return raw.decode("ascii"), _digest(raw)


class _AtomicLedger(Parent6State):
    """Run existing transition rules inside the extension's single transaction.

    The private branch spends an already verified worker admission only for
    its one exact claim. Only the enrolled parent authorizes a new round.
    """

    def __init__(self, base, tx, *, allowed_goal=None, verifier=None):
        self._clock_ms = base._clock_ms
        self._verifier = verifier
        self.read_only = False
        self._conn = tx
        self._allowed_goal = allowed_goal

    @contextmanager
    def _tx(self, *, write=False, bootstrap=False):
        _need(not bootstrap, "external_internal_bootstrap_refused")
        yield self._conn

    def _require_standalone_writer(self, tx, goal_id):
        # Every public external transition has already authenticated and
        # bound its route in this same transaction (initialize enrolls it).
        _need(tx is self._conn, "external_internal_scope_mismatch")

    def _owner(self, tx, goal_id, parent_authority):
        if parent_authority is _ONLY_IN_THIS_TRANSACTION:
            _need(tx is self._conn and self._allowed_goal == goal_id, "external_internal_scope_mismatch")
            return self._goal(tx, goal_id)
        return Parent6State._owner(tx, goal_id, parent_authority)

    def authorize_round(self, goal_id, *, parent_authority, **scope):
        _need(parent_authority is not _ONLY_IN_THIS_TRANSACTION, "worker_cannot_authorize_round")
        return super().authorize_round(goal_id, parent_authority=parent_authority, **scope)


class Parent6ExternalState:
    """A private queue with explicit, revocable, independently scoped worker grants.

    evaluate(frozen_rules, submission) is a trusted server-side, data-only
    function, not supplied by workers. It returns {'verdict': 'MET'|'UNMET',
    'evidence_sha256': hex digest of evaluated evidence}. No evaluator means
    no automatic conclusion or continuation. Evaluators and verifiers must be
    bounded and side-effect free. Application code supplies its own transport.
    """

    def __init__(self, path, *, evaluate=None, receipt_verifier=None, acceptance_verifier=None,
                 reconciliation_verifier=None, clock_ms=_clock_ms, read_only=False):
        for cb in (evaluate, receipt_verifier, acceptance_verifier, reconciliation_verifier):
            _need(cb is None or callable(cb), "invalid_external_verifier")
        self._base = Parent6State(path, clock_ms=clock_ms, read_only=read_only)
        self._evaluate = evaluate
        self._receipt_verifier = receipt_verifier
        self._acceptance_verifier = acceptance_verifier
        self._reconciliation_verifier = reconciliation_verifier
        with self._base._tx(write=not read_only) as tx:
            table = tx.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='ieh_external_meta'").fetchone()
            if table is None:
                _need(not read_only, "external_state_not_initialized")
                for sql in _SCHEMA:
                    tx.execute(sql)
                tx.execute("INSERT INTO ieh_external_meta VALUES (1,?)", (_SCHEMA_VERSION,))
            version = tx.execute("SELECT schema_version FROM ieh_external_meta WHERE singleton=1").fetchone()
            _need(version is not None and version[0] == _SCHEMA_VERSION, "external_schema_mismatch")

    def _batch(self, tx, *, allowed_goal=None, verifier=None):
        return _AtomicLedger(self._base, tx, allowed_goal=allowed_goal, verifier=verifier)

    @staticmethod
    def _route(tx, goal_id, project_id):
        _id(goal_id, _GOAL_ID, "invalid_goal_id")
        _id(project_id, _ID, "invalid_project_id")
        row = tx.execute("SELECT * FROM ieh_external_goals WHERE goal_id=?", (goal_id,)).fetchone()
        _need(row is not None, "external_goal_not_found")
        _need(row["project_id"] == project_id, "external_project_mismatch")
        return row

    def _owner(self, tx, goal_id, project_id, parent_authority):
        route = self._route(tx, goal_id, project_id)
        goal = self._base._owner(tx, goal_id, parent_authority)
        _need(goal["goal_text_sha256"] == route["goal_text_sha256"], "external_goal_digest_mismatch")
        return route, goal

    @staticmethod
    def _kid(seat):
        _need(type(seat) is int and 1 <= seat <= 5, "external_child_seat_required")

    @staticmethod
    def _grant(tx, goal_id, seat):
        return tx.execute("""SELECT * FROM ieh_external_grants WHERE goal_id=? AND seat=?
                           ORDER BY generation DESC LIMIT 1""", (goal_id, seat)).fetchone()

    def _worker_scope(self, tx, goal_id, *, project_id, seat, worker_id, binding_id, worker_grant):
        self._kid(seat)
        _id(worker_id, _ID, "invalid_worker_id")
        _id(binding_id, _ID, "invalid_binding_id")
        token = _worker_digest(worker_grant)
        route = self._route(tx, goal_id, project_id)
        grant = self._grant(tx, goal_id, seat)
        _need(grant is not None and grant["grant_status"] == "ACTIVE"
              and grant["worker_id"] == worker_id and grant["binding_id"] == binding_id
              and hmac.compare_digest(grant["token_hash"], token), "worker_grant_denied")
        goal = self._base._goal(tx, goal_id)
        worker = self._base._worker(tx, goal_id, seat)
        _need(goal["goal_text_sha256"] == route["goal_text_sha256"], "external_goal_digest_mismatch")
        _need(worker["binding_id"] == binding_id, "worker_binding_mismatch")
        return route, goal, worker, grant

    @staticmethod
    def _offer(tx, operation_id):
        return tx.execute("SELECT * FROM ieh_external_offers WHERE operation_id=?", (operation_id,)).fetchone()

    @staticmethod
    def _row(tx, operation_id):
        return tx.execute("SELECT * FROM operations WHERE operation_id=?", (operation_id,)).fetchone()

    @staticmethod
    def _result(tx, operation_id):
        return tx.execute("SELECT * FROM ieh_external_results WHERE operation_id=?", (operation_id,)).fetchone()

    @staticmethod
    def _rules_view(route):
        return None if route["rules_json"] is None else json.loads(route["rules_json"])

    @staticmethod
    def _public_grant(grant):
        return {key: grant[key] for key in ("goal_id", "seat", "generation", "worker_id", "binding_id",
                                            "continuation_rule_sha256", "grant_status", "issued_at_ms",
                                            "revoked_at_ms")}

    @staticmethod
    def _redacted_receipt(tx, op, prefix):
        rid = op.get(f"{prefix}_receipt_id")
        authentic = rid is not None and tx.execute(
            """SELECT 1 FROM ieh_external_receipts WHERE goal_id=? AND operation_id=? AND receipt_id=?""",
            (op["goal_id"], op["operation_id"], rid)).fetchone()
        if authentic:
            op[f"{prefix}_source"] = SOURCE
            return
        keys = {
            "started": ("receipt_id", "sequence", "at_ms", "evidence_sha256", "source"),
            "last": ("receipt_id", "sequence", "kind", "observed_at_ms", "received_at_ms", "evidence_sha256", "source"),
            "terminal": ("receipt_id", "evidence_sha256", "source"),
        }
        for key in keys[prefix]:
            op[f"{prefix}_{key}"] = None

    def _op_view(self, tx, route, row, disposition=None):
        if row is None:
            return None
        offer = self._offer(tx, row["operation_id"])
        if offer is None:
            return None
        op = self._base._operation(tx, row, disposition)
        for prefix in ("started", "last", "terminal"):
            self._redacted_receipt(tx, op, prefix)
        op.update(project_id=route["project_id"], goal_text_sha256=route["goal_text_sha256"],
                  worker_generation=offer["generation"], origin=SOURCE,
                  continuation_rule_sha256=offer["continuation_rule_sha256"])
        if op["reconciliation_source"] is not None:
            op["reconciliation_source"] = "external_fence"
        evidence = self._result(tx, op["operation_id"])
        op.update(verdict=None if evidence is None else evidence["verdict"],
                  verdict_evidence_sha256=None if evidence is None else evidence["verdict_evidence_sha256"],
                  needs_parent_review=False if evidence is None else bool(evidence["needs_parent_review"]))
        return op

    def _view(self, tx, route, *, admin):
        goal = self._base._snapshot(tx, route["goal_id"])
        out = {key: goal[key] for key in ("goal_id", "parent_seat", "child_seats", "goal_epoch", "status",
                                         "created_at_ms", "updated_at_ms", "acceptance_seat",
                                         "acceptance_operation_id", "acceptance_receipt_id")}
        out.update(schema=VIEW_SCHEMA, project_id=route["project_id"], goal_text_sha256=route["goal_text_sha256"],
                   rules_sha256=route["rules_sha256"], origin=SOURCE, workers=[])
        if admin:
            out.update(goal_text=goal["goal_text"], rules=self._rules_view(route),
                       parent_start_evidence_sha256=route["parent_start_evidence_sha256"],
                       control_reason=goal["control_reason"])
        for item in goal["workers"]:
            worker = dict(item)
            op = worker.pop("operation")
            grant = self._grant(tx, route["goal_id"], worker["seat"])
            worker["grant_status"] = "MISSING" if grant is None else grant["grant_status"]
            worker["worker_generation"] = None if grant is None else grant["generation"]
            if admin:
                worker["grant"] = None if grant is None else self._public_grant(grant)
            worker["operation"] = (None if op is None else self._op_view(tx, route, self._row(tx, op["operation_id"])))
            out["workers"].append(worker)
        return out

    def initialize(self, goal_id, goal_text, *, project_id, goal_text_sha256, parent_authority,
                   rules=None, parent_start_evidence_sha256=None):
        _id(goal_id, _GOAL_ID, "invalid_goal_id")
        _id(project_id, _ID, "invalid_project_id")
        _id(goal_text_sha256, _DIGEST, "invalid_goal_text_sha256")
        try:
            _need(type(goal_text) is str and _digest(goal_text.encode("utf-8")) == goal_text_sha256,
                  "external_goal_digest_mismatch")
        except UnicodeError:
            raise StateError("external_goal_digest_mismatch") from None
        if parent_start_evidence_sha256 is not None:
            _id(parent_start_evidence_sha256, _DIGEST, "invalid_parent_start_evidence")
        rules_json, rules_sha = _rules(rules)
        with self._base._tx(write=True) as tx:
            self._batch(tx).initialize(goal_id, goal_text, parent_authority=parent_authority)
            exists = tx.execute("SELECT * FROM ieh_external_goals WHERE goal_id=?", (goal_id,)).fetchone()
            if exists is None:
                _need(self._base._goal(tx, goal_id)["status"] in {"ACTIVE", "PAUSED"}, "goal_closed")
                tx.execute("INSERT INTO ieh_external_goals VALUES (?,?,?,?,?,?)",
                           (goal_id, project_id, goal_text_sha256, parent_start_evidence_sha256, rules_json, rules_sha))
            else:
                route, goal = self._owner(tx, goal_id, project_id, parent_authority)
                first_rules = rules_sha is not None and route["rules_sha256"] is None
                first_evidence = parent_start_evidence_sha256 is not None and route["parent_start_evidence_sha256"] is None
                _need(rules_sha is None or first_rules or route["rules_json"] == rules_json,
                      "external_rules_already_frozen")
                _need(parent_start_evidence_sha256 is None or first_evidence
                      or route["parent_start_evidence_sha256"] == parent_start_evidence_sha256,
                      "external_parent_start_evidence_conflict")
                if first_rules or first_evidence:
                    _need(goal["status"] in {"ACTIVE", "PAUSED"}, "goal_closed")
                    offered = tx.execute("SELECT 1 FROM ieh_external_offers WHERE goal_id=? LIMIT 1", (goal_id,)).fetchone()
                    _need(not offered, "external_scope_already_in_use")
                    tx.execute("""UPDATE ieh_external_goals SET rules_json=coalesce(rules_json,?),
                                  rules_sha256=coalesce(rules_sha256,?),
                                  parent_start_evidence_sha256=coalesce(parent_start_evidence_sha256,?)
                                  WHERE goal_id=?""", (rules_json, rules_sha, parent_start_evidence_sha256, goal_id))
            return self._view(tx, self._route(tx, goal_id, project_id), admin=True)

    def snapshot(self, goal_id, *, project_id, parent_authority):
        with self._base._tx() as tx:
            route, _ = self._owner(tx, goal_id, project_id, parent_authority)
            return self._view(tx, route, admin=True)

    def read_view(self, goal_id, *, project_id):
        """Owner-local redacted view. This method is NOT a network auth boundary."""
        with self._base._tx() as tx:
            route = self._route(tx, goal_id, project_id)
            _need(self._base._goal(tx, goal_id)["goal_text_sha256"] == route["goal_text_sha256"],
                  "external_goal_digest_mismatch")
            return self._view(tx, route, admin=False)

    def grant_worker(self, goal_id, *, project_id, seat, worker_id, binding_id, worker_grant,
                     parent_authority, continuation_rule_sha256=None):
        self._kid(seat)
        _id(worker_id, _ID, "invalid_worker_id")
        _id(binding_id, _ID, "invalid_binding_id")
        token = _worker_digest(worker_grant)
        if continuation_rule_sha256 is not None:
            _id(continuation_rule_sha256, _DIGEST, "invalid_continuation_rule")
        with self._base._tx(write=True) as tx:
            route, goal = self._owner(tx, goal_id, project_id, parent_authority)
            _need(goal["status"] in {"ACTIVE", "PAUSED"}, "goal_closed")
            _need(not hmac.compare_digest(_authority_hash(goal_id, worker_grant), goal["parent_authority_hash"]),
                  "worker_grant_must_not_be_parent_authority")
            _need(continuation_rule_sha256 is None or continuation_rule_sha256 == route["rules_sha256"],
                  "continuation_rule_not_frozen")
            previous = self._grant(tx, goal_id, seat)
            if previous is not None and previous["grant_status"] == "ACTIVE":
                _need(previous["worker_id"] == worker_id and previous["binding_id"] == binding_id
                      and hmac.compare_digest(previous["token_hash"], token), "worker_grant_already_active")
                current_rule = previous["continuation_rule_sha256"]
                if continuation_rule_sha256 is not None and current_rule is None:
                    already_used = tx.execute("""SELECT 1 FROM ieh_external_offers
                                      WHERE goal_id=? AND seat=? AND generation=? LIMIT 1""",
                                      (goal_id, seat, previous["generation"])).fetchone()
                    _need(not already_used, "worker_grant_already_used")
                    tx.execute("""UPDATE ieh_external_grants SET continuation_rule_sha256=?
                               WHERE goal_id=? AND seat=? AND generation=?""",
                               (continuation_rule_sha256, goal_id, seat, previous["generation"]))
                else:
                    _need(continuation_rule_sha256 is None or current_rule == continuation_rule_sha256,
                          "worker_continuation_rule_conflict")
                return self._public_grant(self._grant(tx, goal_id, seat))
            used = tx.execute("SELECT 1 FROM ieh_external_grants WHERE token_hash=?", (token,)).fetchone()
            _need(used is None, "worker_grant_previously_used")
            other = tx.execute("""SELECT 1 FROM ieh_external_grants WHERE goal_id=? AND worker_id=?
                              AND grant_status='ACTIVE'""", (goal_id, worker_id)).fetchone()
            _need(other is None, "worker_already_bound_to_other_seat")
            worker = self._base._worker(tx, goal_id, seat)
            last = self._base._latest(tx, worker)
            _need(last is None or not self._base._needs_reconciliation(tx, last), "operation_needs_reconciliation")
            if previous is not None:
                _need(previous["binding_id"] != binding_id or previous["worker_id"] == worker_id,
                      "new_worker_requires_new_binding")
            current_binding = worker["binding_id"]
            self._batch(tx).bind_worker(goal_id, seat=seat, binding_id=binding_id,
                                       parent_authority=parent_authority,
                                       previous_binding_id=None if current_binding == binding_id else current_binding)
            generation = 1 if previous is None else previous["generation"] + 1
            _positive(generation, "worker_generation_storage_limit")
            tx.execute("""INSERT INTO ieh_external_grants (goal_id,seat,generation,worker_id,binding_id,token_hash,
                         continuation_rule_sha256,grant_status,issued_at_ms) VALUES (?,?,?,?,?,?,?,'ACTIVE',?)""",
                       (goal_id, seat, generation, worker_id, binding_id, token, continuation_rule_sha256,
                        self._base._now()))
            return self._public_grant(self._grant(tx, goal_id, seat))

    def _register_offer(self, tx, route, grant, op):
        record = self._offer(tx, op["operation_id"])
        if op["disposition"] == "created":
            tx.execute("""INSERT INTO ieh_external_offers
                         (operation_id,goal_id,seat,generation,continuation_rule_sha256) VALUES (?,?,?,?,?)""",
                       (op["operation_id"], route["goal_id"], grant["seat"], grant["generation"],
                        grant["continuation_rule_sha256"]))
        else:
            _need(record is not None and record["generation"] == grant["generation"],
                  "operation_not_offered_to_this_worker")
        return self._op_view(tx, route, self._row(tx, op["operation_id"]), op["disposition"])

    def _verify_review_artifact(self, tx, route, goal, previous, result):
        # The file-backed, pinned production adapter supplies this. A bare
        # ledger must not attest that the original worker artifact is present.
        raise StateError("parent6_original_artifact_verifier_unavailable")

    def offer_round(self, goal_id, *, project_id, seat, binding_id, expected_round, request_id,
                    parent_authority, expected_epoch=None, after_operation_id=None,
                    review_verdict_sha256=None):
        self._kid(seat)
        with self._base._tx(write=True) as tx:
            route, goal = self._owner(tx, goal_id, project_id, parent_authority)
            _need(goal["status"] == "ACTIVE", "goal_not_active")
            grant = self._grant(tx, goal_id, seat)
            _need(grant is not None and grant["grant_status"] == "ACTIVE" and grant["binding_id"] == binding_id,
                  "worker_grant_denied")
            worker = self._base._worker(tx, goal_id, seat)
            latest = self._base._latest(tx, worker)
            prior = self._row(tx, after_operation_id) if after_operation_id is not None else latest
            result = self._result(tx, prior["operation_id"]) if prior is not None else None
            reviewed = result is not None and result["verdict"] == "UNMET"
            if reviewed:
                _id(review_verdict_sha256, _DIGEST, "parent6_exact_unmet_review_required")
                projected = self._op_view(tx, route, prior)
                _need(latest is not None and after_operation_id == prior["operation_id"] == latest["operation_id"]
                      and (prior["goal_id"], prior["seat"], prior["binding_id"], prior["goal_epoch"]) ==
                          (goal_id, seat, binding_id, expected_epoch)
                      and expected_epoch == goal["goal_epoch"]
                      and expected_round == prior["round"] + 1
                      and prior["status"] == "SUCCEEDED" and prior["authorization"] == "CLOSED"
                      and prior["dispatch_state"] == "ATTEMPTED"
                      and projected["worker_generation"] == grant["generation"]
                      and projected["needs_reconciliation"] is False
                      and projected["started_source"] == projected["terminal_source"] == SOURCE
                      and result["needs_parent_review"] == 1 and result["next_operation_id"] is None
                      and review_verdict_sha256 == result["verdict_evidence_sha256"],
                      "parent6_exact_unmet_review_required")
                self._verify_review_artifact(tx, route, goal, prior, result)
            else:
                _need(review_verdict_sha256 is None and (result is None or result["verdict"] != "UNEVALUATED"),
                      "parent6_verified_unmet_result_required")
            op = self._batch(tx).authorize_round(goal_id, seat=seat, binding_id=binding_id,
                        expected_round=expected_round, request_id=request_id, parent_authority=parent_authority,
                        expected_epoch=expected_epoch, after_operation_id=after_operation_id)
            offered = self._register_offer(tx, route, grant, op)
            if reviewed:
                _need(op["disposition"] == "created" and op["after_operation_id"] == after_operation_id,
                      "parent6_review_cannot_reauthorize")
                updated = tx.execute("""UPDATE ieh_external_results SET next_operation_id=?,needs_parent_review=0
                       WHERE operation_id=? AND needs_parent_review=1 AND next_operation_id IS NULL
                             AND verdict_evidence_sha256=?""",
                                    (op["operation_id"], after_operation_id, review_verdict_sha256))
                _need(updated.rowcount == 1, "parent6_review_cannot_reauthorize")
            return offered

    def _work_context(self, route, goal, grant):
        return dict(goal_id=goal["goal_id"], project_id=route["project_id"], goal_text=goal["goal_text"],
                    goal_status=goal["status"], goal_text_sha256=route["goal_text_sha256"], goal_epoch=goal["goal_epoch"],
                    status=goal["status"], seat=grant["seat"], worker_id=grant["worker_id"],
                    binding_id=grant["binding_id"], worker_generation=grant["generation"],
                    rules=self._rules_view(route), rules_sha256=route["rules_sha256"],
                    continuation_rule_sha256=grant["continuation_rule_sha256"])

    def poll(self, goal_id, *, project_id, seat, worker_id, binding_id, worker_grant):
        """Look at only this grant's current offer; polling is not dispatch or evidence."""
        with self._base._tx() as tx:
            route, goal, worker, grant = self._worker_scope(tx, goal_id, project_id=project_id, seat=seat,
                                                  worker_id=worker_id, binding_id=binding_id, worker_grant=worker_grant)
            current = self._base._latest(tx, worker)
            op = None
            if current is not None and current["binding_id"] == binding_id:
                offer = self._offer(tx, current["operation_id"])
                if offer is not None and offer["generation"] == grant["generation"]:
                    op = self._op_view(tx, route, current)
            context = self._work_context(route, goal, grant)
            context["operation"] = op
            context["can_claim"] = bool(
                goal["status"] == "ACTIVE" and op is not None and op["goal_epoch"] == goal["goal_epoch"]
                and op["status"] == "AUTHORIZED" and op["authorization"] == "GRANTED"
                and op["dispatch_state"] == "UNCLAIMED"
            )
            return context

    def _check_offer(self, tx, goal, grant, operation_id, round, expected_epoch, *, current=True, worker=None):
        _id(operation_id, _OP_ID, "invalid_operation_id")
        _positive(round, "invalid_round")
        _positive(expected_epoch, "invalid_goal_epoch")
        _need(goal["status"] == "ACTIVE", "goal_not_active")
        self._base._epoch(goal, expected_epoch)
        row = self._row(tx, operation_id)
        offer = self._offer(tx, operation_id)
        _need(row is not None and offer is not None and row["goal_id"] == goal["goal_id"]
              and row["goal_epoch"] == expected_epoch and row["seat"] == grant["seat"]
              and row["round"] == round and row["binding_id"] == grant["binding_id"]
              and offer["generation"] == grant["generation"], "stale_or_wrong_external_operation")
        if current:
            latest = self._base._latest(tx, worker)
            _need(latest is not None and latest["operation_id"] == operation_id, "stale_or_wrong_external_operation")
        return row, offer

    def claim(self, goal_id, *, project_id, seat, worker_id, binding_id, worker_grant, round,
              operation_id, request_id, expected_epoch, claim_ticket=None):
        """One physical work authorization. A duplicate is never permission to rerun."""
        if claim_ticket is None:
            claim_ticket = secrets.token_urlsafe(32)
        ticket = _ticket_digest(claim_ticket)
        _worker_digest(worker_grant)
        _need(not hmac.compare_digest(claim_ticket, worker_grant),
              "claim_ticket_must_not_be_worker_grant")
        with self._base._tx(write=True) as tx:
            route, goal, worker, grant = self._worker_scope(tx, goal_id, project_id=project_id,
                       seat=seat, worker_id=worker_id, binding_id=binding_id, worker_grant=worker_grant)
            _, offer = self._check_offer(tx, goal, grant, operation_id, round, expected_epoch, worker=worker)
            op = self._batch(tx, allowed_goal=goal_id).claim_dispatch(goal_id, seat=seat,
                       binding_id=binding_id, round=round, operation_id=operation_id, request_id=request_id,
                       parent_authority=_ONLY_IN_THIS_TRANSACTION, expected_epoch=expected_epoch)
            context = self._work_context(route, goal, grant)
            if op["disposition"] == "claimed":
                _need(offer["claim_ticket_hash"] is None, "external_claim_already_recorded")
                _need(not tx.execute("SELECT 1 FROM ieh_external_offers WHERE claim_ticket_hash=?",
                                     (ticket,)).fetchone(), "claim_ticket_previously_used")
                tx.execute("UPDATE ieh_external_offers SET claim_ticket_hash=? WHERE operation_id=?",
                           (ticket, operation_id))
                context["claim_ticket"] = claim_ticket
            context.update(self._op_view(tx, route, self._row(tx, operation_id), op["disposition"]))
            return context

    @staticmethod
    def _ticket(offer, claim_ticket):
        actual = _ticket_digest(claim_ticket)
        _need(offer["claim_ticket_hash"] is not None and hmac.compare_digest(offer["claim_ticket_hash"], actual),
              "worker_claim_ticket_denied")

    def _record(self, tx, route, goal, grant, row, *, receipt_id, sequence, kind, evidence_sha256,
                observed_at_ms, proof):
        def verify(frame, assertion):
            if self._receipt_verifier is None:
                # This exact message was already admitted by the scoped worker
                # grant and this operation's unique claim ticket in this tx.
                return True
            wire = dict(frame, schema=RECEIPT_SCHEMA, source=SOURCE, project_id=route["project_id"],
                        worker_id=grant["worker_id"], goal_epoch=goal["goal_epoch"],
                        goal_text_sha256=route["goal_text_sha256"])
            return self._receipt_verifier(wire, assertion) is True

        out = self._batch(tx, verifier=verify).record_receipt(
            goal["goal_id"], seat=row["seat"], binding_id=row["binding_id"], round=row["round"],
            operation_id=row["operation_id"], receipt_id=receipt_id, sequence=sequence, kind=kind,
            evidence_sha256=evidence_sha256, observed_at_ms=observed_at_ms, proof=proof, source="manual_relay")
        if out["disposition"] == "applied":
            tx.execute("INSERT INTO ieh_external_receipts VALUES (?,?,?)",
                       (goal["goal_id"], receipt_id, row["operation_id"]))
        else:
            _need(tx.execute("""SELECT 1 FROM ieh_external_receipts WHERE goal_id=? AND operation_id=? AND receipt_id=?""",
                             (goal["goal_id"], row["operation_id"], receipt_id)).fetchone(),
                  "receipt_not_external")
        return self._op_view(tx, route, self._row(tx, row["operation_id"]), out["disposition"])

    def record_worker_receipt(self, goal_id, *, project_id, seat, worker_id, binding_id, worker_grant, round,
                              operation_id, expected_epoch, claim_ticket, receipt_id, sequence, kind,
                              evidence_sha256, observed_at_ms, proof=None):
        _need(type(kind) is str and kind in _WORKER_KINDS, "external_terminal_requires_result")
        with self._base._tx(write=True) as tx:
            route, goal, worker, grant = self._worker_scope(tx, goal_id, project_id=project_id,
                        seat=seat, worker_id=worker_id, binding_id=binding_id, worker_grant=worker_grant)
            row, offer = self._check_offer(tx, goal, grant, operation_id, round, expected_epoch, worker=worker)
            self._ticket(offer, claim_ticket)
            return self._record(tx, route, goal, grant, row, receipt_id=receipt_id, sequence=sequence, kind=kind,
                                evidence_sha256=evidence_sha256, observed_at_ms=observed_at_ms, proof=proof)

    def _result_view(self, tx, route, op, result, disposition):
        out = self._op_view(tx, route, op)
        if result is None:
            return {
                "operation": out, "submission_sha256": None, "verdict": None,
                "verdict_evidence_sha256": None, "needs_parent_review": False,
                "next_operation": None, "disposition": disposition,
            }
        following = result["next_operation_id"]
        return {
            "operation": out,
            "submission_sha256": result["submission_sha256"],
            "verdict": result["verdict"],
            "verdict_evidence_sha256": result["verdict_evidence_sha256"],
            "needs_parent_review": bool(result["needs_parent_review"]),
            "next_operation": None if following is None else self._op_view(tx, route, self._row(tx, following)),
            "disposition": disposition,
        }

    def _evaluate_submission(self, route, goal, grant, row, receipt_id, submission_sha, value, proof):
        rule_sha = route["rules_sha256"]
        if rule_sha is None or self._evaluate is None:
            return "UNEVALUATED", None
        try:
            evaluated = self._evaluate(self._rules_view(route), value)
        except Exception:
            raise StateError("external_evaluation_failed") from None
        _need(type(evaluated) is dict and set(evaluated) == {"verdict", "evidence_sha256"}
              and type(evaluated["verdict"]) is str and evaluated["verdict"] in {"MET", "UNMET"},
              "invalid_external_verdict")
        evidence = evaluated["evidence_sha256"]
        _id(evidence, _DIGEST, "invalid_external_verdict_evidence")
        if self._acceptance_verifier is not None:
            frame = dict(schema=VERDICT_SCHEMA, goal_id=goal["goal_id"], project_id=route["project_id"],
                         goal_text_sha256=goal["goal_text_sha256"], goal_epoch=goal["goal_epoch"],
                         seat=grant["seat"], worker_id=grant["worker_id"], binding_id=grant["binding_id"],
                         round=row["round"], operation_id=row["operation_id"], rule_sha256=rule_sha,
                         terminal_receipt_id=receipt_id, terminal_evidence_sha256=submission_sha,
                         verdict=evaluated["verdict"], verdict_evidence_sha256=evidence)
            try:
                verified = self._acceptance_verifier(frame, proof) is True
            except Exception:
                verified = False
            _need(verified, "independent_verdict_unverified")
        return evaluated["verdict"], evidence

    def submit_worker_result(self, goal_id, *, project_id, seat, worker_id, binding_id, worker_grant, round,
                             operation_id, expected_epoch, claim_ticket, submission, proof=None):
        """Settle this worker's exact attempt; only the separate parent path can offer work.

        Raw submissions are never written to the database. The caller may keep
        its own clearly scoped artifact store, matched to the returned digest.
        """
        canonical, value = _canonical(submission, max_bytes=262_144, error="invalid_external_submission")
        submission_sha = _digest(canonical)
        with self._base._tx(write=True) as tx:
            route, goal, worker, grant = self._worker_scope(tx, goal_id, project_id=project_id,
                        seat=seat, worker_id=worker_id, binding_id=binding_id, worker_grant=worker_grant)
            row, offer = self._check_offer(tx, goal, grant, operation_id, round, expected_epoch, current=False)
            self._ticket(offer, claim_ticket)
            previous = self._result(tx, operation_id)
            if previous is not None:
                _need(previous["submission_sha256"] == submission_sha, "external_result_conflict")
                return self._result_view(tx, route, row, previous, "replayed")
            now = self._base._now()
            self._check_offer(tx, goal, grant, operation_id, round, expected_epoch, worker=worker)
            current = self._op_view(tx, route, row)
            _need(current["status"] == "STARTED" and current["started_source"] == SOURCE
                  and current["last_source"] == SOURCE, "external_result_requires_started")
            receipt_id = "external-result-" + _digest((operation_id + "/" + submission_sha).encode("ascii"))
            verdict, evidence = self._evaluate_submission(
                route, goal, grant, row, receipt_id, submission_sha, value, proof)
            self._record(tx, route, goal, grant, row, receipt_id=receipt_id,
                         sequence=current["last_sequence"] + 1, kind="SUCCEEDED",
                         evidence_sha256=submission_sha, observed_at_ms=now, proof=proof)
            # A verified result is a report, even when the parent's rules
            # were already pinned. This worker transaction has no offer path.
            tx.execute("""INSERT INTO ieh_external_results
                         (operation_id,goal_id,seat,submission_sha256,terminal_receipt_id,rule_sha256,
                          verdict,verdict_evidence_sha256,needs_parent_review,next_operation_id)
                         VALUES (?,?,?,?,?,?,?,?,?,?)""",
                       (operation_id, goal_id, seat, submission_sha, receipt_id, route["rules_sha256"],
                        verdict, evidence, int(verdict != "MET"), None))
            return self._result_view(tx, route, self._row(tx, operation_id),
                                     self._result(tx, operation_id), "applied")

    def result(self, goal_id, *, project_id, seat, worker_id, binding_id, worker_grant, round, operation_id):
        _id(operation_id, _OP_ID, "invalid_operation_id")
        _positive(round, "invalid_round")
        with self._base._tx() as tx:
            route, _, _, grant = self._worker_scope(tx, goal_id, project_id=project_id,
                         seat=seat, worker_id=worker_id, binding_id=binding_id, worker_grant=worker_grant)
            row = self._row(tx, operation_id)
            offer = self._offer(tx, operation_id)
            _need(row is not None and offer is not None and row["goal_id"] == goal_id
                  and row["seat"] == seat and row["binding_id"] == binding_id and row["round"] == round
                  and offer["generation"] == grant["generation"], "stale_or_wrong_external_operation")
            return self._result_view(tx, route, row, self._result(tx, operation_id), "read")

    def revoke_worker(self, goal_id, *, project_id, seat, binding_id, parent_authority,
                      expected_epoch=None, expected_generation=None):
        self._kid(seat)
        _id(binding_id, _ID, "invalid_binding_id")
        if expected_generation is not None:
            _positive(expected_generation, "invalid_worker_generation")
        with self._base._tx(write=True) as tx:
            route, goal = self._owner(tx, goal_id, project_id, parent_authority)
            self._base._epoch(goal, expected_epoch)
            grant = self._grant(tx, goal_id, seat)
            _need(grant is not None and grant["binding_id"] == binding_id
                  and (expected_generation is None or expected_generation == grant["generation"]),
                  "worker_grant_denied")
            if grant["grant_status"] == "ACTIVE":
                now = self._base._now()
                tx.execute("""UPDATE ieh_external_grants SET grant_status='REVOKED',revoked_at_ms=?
                              WHERE goal_id=? AND seat=? AND generation=?""",
                           (now, goal_id, seat, grant["generation"]))
                latest = self._base._latest(tx, self._base._worker(tx, goal_id, seat))
                if latest is not None and latest["status"] in _ACTIVE_OP and latest["binding_id"] == binding_id:
                    offer = self._offer(tx, latest["operation_id"])
                    if offer is not None and offer["generation"] == grant["generation"]:
                        tx.execute("""UPDATE operations SET status='INTERRUPTED',authorization='REVOKED',
                                      terminal_kind='INTERRUPTED',terminal_at_ms=? WHERE operation_id=?""",
                                   (max(now, latest["authorized_at_ms"], latest["dispatch_attempted_at_ms"] or 0),
                                    latest["operation_id"]))
            return self._public_grant(self._grant(tx, goal_id, seat))

    def _control(self, goal_id, *, project_id, parent_authority, action, expected_epoch, reason):
        with self._base._tx(write=True) as tx:
            route, _ = self._owner(tx, goal_id, project_id, parent_authority)
            method = getattr(self._batch(tx), action)
            method(goal_id, parent_authority=parent_authority, expected_epoch=expected_epoch, reason=reason)
            return self._view(tx, route, admin=True)

    def pause(self, goal_id, *, project_id, parent_authority, expected_epoch=None, reason="parent paused"):
        return self._control(goal_id, project_id=project_id, parent_authority=parent_authority, action="pause",
                             expected_epoch=expected_epoch, reason=reason)

    def resume(self, goal_id, *, project_id, parent_authority, expected_epoch=None, reason="parent resumed"):
        return self._control(goal_id, project_id=project_id, parent_authority=parent_authority, action="resume",
                             expected_epoch=expected_epoch, reason=reason)

    def cancel(self, goal_id, *, project_id, parent_authority, expected_epoch=None, reason="parent cancelled"):
        return self._control(goal_id, project_id=project_id, parent_authority=parent_authority, action="cancel",
                             expected_epoch=expected_epoch, reason=reason)

    def _global_gate(self, tx, route, goal):
        """A single good result cannot silently close any other enrolled work."""
        checked = 0
        for seat in (1, 2, 3, 4, 5):
            worker = self._base._worker(tx, goal["goal_id"], seat)
            current = self._base._latest(tx, worker)
            _need(current is None or not self._base._needs_reconciliation(tx, current),
                  "external_global_acceptance_pending")
            grant = self._grant(tx, goal["goal_id"], seat)
            if grant is None or grant["grant_status"] != "ACTIVE":
                _need(current is None or current["status"] not in _ACTIVE_OP, "external_global_acceptance_pending")
                continue
            checked += 1
            _need(current is not None and current["status"] == "SUCCEEDED"
                  and current["goal_epoch"] == goal["goal_epoch"] and current["binding_id"] == grant["binding_id"],
                  "external_global_acceptance_pending")
            offer = self._offer(tx, current["operation_id"])
            result = self._result(tx, current["operation_id"])
            _need(offer is not None and offer["generation"] == grant["generation"]
                  and result is not None and result["verdict"] == "MET"
                  and result["rule_sha256"] == route["rules_sha256"], "external_global_acceptance_pending")
        _need(checked > 0, "external_global_acceptance_pending")

    def accept(self, goal_id, *, project_id, parent_authority, expected_epoch=None, seat=None, binding_id=None,
               after_operation_id=None, terminal_receipt_id=None, verdict_evidence_sha256=None,
               reason="parent accepted"):
        """Only the parent accepts globally; optional scoped CAS cannot trust raw success claims."""
        scoped = any(x is not None for x in (seat, binding_id, after_operation_id, terminal_receipt_id,
                                             verdict_evidence_sha256))
        if scoped:
            self._kid(seat)
            _positive(expected_epoch, "acceptance_epoch_required")
            _id(after_operation_id, _OP_ID, "invalid_after_operation_id")
            if verdict_evidence_sha256 is not None:
                _id(verdict_evidence_sha256, _DIGEST, "invalid_external_verdict_evidence")
        with self._base._tx(write=True) as tx:
            route, goal = self._owner(tx, goal_id, project_id, parent_authority)
            if scoped:
                worker = self._base._worker(tx, goal_id, seat)
                op = self._base._latest(tx, worker)
                found = self._result(tx, after_operation_id)
                _need(found is not None and found["goal_id"] == goal_id and found["seat"] == seat
                      and found["verdict"] == "MET" and found["rule_sha256"] == route["rules_sha256"]
                      and op is not None and op["operation_id"] == after_operation_id
                      and op["binding_id"] == worker["binding_id"]
                      and (binding_id is None or binding_id == op["binding_id"])
                      and (terminal_receipt_id is None or found["terminal_receipt_id"] == terminal_receipt_id)
                      and (verdict_evidence_sha256 is None or found["verdict_evidence_sha256"] == verdict_evidence_sha256),
                      "external_acceptance_not_verified")
                terminal_receipt_id = found["terminal_receipt_id"]
            if goal["status"] != "ACCEPTED":
                self._global_gate(tx, route, goal)
            self._batch(tx).accept(goal_id, parent_authority=parent_authority, expected_epoch=expected_epoch,
                                   seat=seat, after_operation_id=after_operation_id,
                                   terminal_receipt_id=terminal_receipt_id, reason=reason)
            return self._view(tx, route, admin=True)

    def record_reconciliation(self, goal_id, *, project_id, seat, binding_id, round, operation_id, receipt_id,
                              result, evidence_sha256, observed_at_ms, parent_authority, proof=None, source="host"):
        self._kid(seat)
        with self._base._tx(write=True) as tx:
            route, _ = self._owner(tx, goal_id, project_id, parent_authority)
            row = self._row(tx, operation_id)
            _need(row is not None and row["goal_id"] == goal_id and row["seat"] == seat
                  and self._offer(tx, operation_id) is not None, "stale_or_wrong_external_operation")
            def verify(frame, assertion):
                if self._reconciliation_verifier is None:
                    return False
                return self._reconciliation_verifier(
                    dict(frame, project_id=project_id, goal_text_sha256=route["goal_text_sha256"],
                         origin=SOURCE), assertion) is True
            record = self._batch(tx, verifier=verify).record_reconciliation(
                goal_id, seat=seat, binding_id=binding_id, round=round, operation_id=operation_id,
                receipt_id=receipt_id, result=result, evidence_sha256=evidence_sha256,
                observed_at_ms=observed_at_ms, proof=proof, source=source)
            return self._op_view(tx, route, self._row(tx, operation_id), record["disposition"])
