"""Versioned successor-work admission on the unchanged external Goal ledger.

The original receipt and the overall Goal are immutable. A successor only
authorizes local work; it does not claim, start, or launch an actor.
"""
from __future__ import annotations

import copy
from contextlib import contextmanager
import json
import re

from ieh_parent6_external import canonical, rule_spec, sha
from ieh_parent6_external_state import Parent6ExternalState, SOURCE, _canonical
from ieh_parent6_state import StateError, _DIGEST, _GOAL_ID, _ID, _OP_ID, _id, _need, _positive

WORK_SCHEMA = "ieh.parent6-successor-work/v1"
WORK_ID = re.compile(r"[a-z][a-z0-9._-]{0,95}")
WORK_MAX = 66_560
_WORKS = "ieh_external_successor_works"
_LINKS = "ieh_external_successor_links"
_GATES = "ieh_external_successor_write_gates"
_VERDICTS = "ieh_external_successor_verdicts"

_SQL = (
    f"""CREATE TABLE IF NOT EXISTS {_WORKS} (
        goal_id TEXT NOT NULL REFERENCES ieh_external_goals(goal_id),
        work_id TEXT NOT NULL, project_id TEXT NOT NULL,
        goal_text_sha256 TEXT NOT NULL, work_sha256 TEXT NOT NULL, text_sha256 TEXT NOT NULL,
        acceptance_sha256 TEXT NOT NULL, semantic_acceptance_sha256 TEXT NOT NULL, work_json TEXT NOT NULL,
        after_operation_id TEXT NOT NULL UNIQUE REFERENCES operations(operation_id),
        first_operation_id TEXT NOT NULL UNIQUE REFERENCES operations(operation_id),
        verdict_evidence_sha256 TEXT NOT NULL,
        PRIMARY KEY(goal_id, work_id), UNIQUE(goal_id, work_sha256), UNIQUE(goal_id, text_sha256))""",
    f"""CREATE TABLE IF NOT EXISTS {_LINKS} (
        operation_id TEXT PRIMARY KEY REFERENCES operations(operation_id),
        goal_id TEXT NOT NULL, work_id TEXT NOT NULL,
        FOREIGN KEY(goal_id, work_id) REFERENCES {_WORKS}(goal_id, work_id))""",
    f"""CREATE TABLE IF NOT EXISTS {_VERDICTS} (
        operation_id TEXT PRIMARY KEY REFERENCES ieh_external_results(operation_id),
        work_sha256 TEXT NOT NULL, acceptance_sha256 TEXT NOT NULL, terminal_receipt_id TEXT NOT NULL,
        submission_sha256 TEXT NOT NULL, verdict TEXT NOT NULL, verdict_evidence_sha256 TEXT NOT NULL)""",
    f"""CREATE TABLE IF NOT EXISTS {_GATES} (
        operation_id TEXT PRIMARY KEY REFERENCES operations(operation_id),
        purpose TEXT NOT NULL CHECK(purpose IN ('claim','receipt','offer')))""",
    f"""CREATE TRIGGER IF NOT EXISTS ieh_successor_claim_gate BEFORE UPDATE OF dispatch_state ON operations
        WHEN NEW.dispatch_state='ATTEMPTED' AND OLD.dispatch_state!='ATTEMPTED'
          AND EXISTS(SELECT 1 FROM {_LINKS} WHERE operation_id=OLD.operation_id)
          AND NOT EXISTS(SELECT 1 FROM {_GATES} WHERE operation_id=OLD.operation_id AND purpose='claim')
        BEGIN SELECT RAISE(ABORT,'successor_protocol_required'); END""",
    f"""CREATE TRIGGER IF NOT EXISTS ieh_successor_receipt_gate BEFORE INSERT ON receipts
        WHEN EXISTS(SELECT 1 FROM {_LINKS} WHERE operation_id=NEW.operation_id)
          AND NOT EXISTS(SELECT 1 FROM {_GATES} WHERE operation_id=NEW.operation_id AND purpose='receipt')
        BEGIN SELECT RAISE(ABORT,'successor_protocol_required'); END""",
    f"""CREATE TRIGGER IF NOT EXISTS ieh_successor_result_gate BEFORE INSERT ON ieh_external_results
        WHEN EXISTS(SELECT 1 FROM {_LINKS} WHERE operation_id=NEW.operation_id)
          AND NOT EXISTS(SELECT 1 FROM {_GATES} WHERE operation_id=NEW.operation_id AND purpose='receipt')
        BEGIN SELECT RAISE(ABORT,'successor_protocol_required'); END""",
    f"""CREATE TRIGGER IF NOT EXISTS ieh_successor_offer_gate BEFORE INSERT ON operations
        WHEN (EXISTS(SELECT 1 FROM {_LINKS} WHERE operation_id=NEW.after_operation_id)
           OR EXISTS(SELECT 1 FROM ieh_external_results
                     WHERE operation_id=NEW.after_operation_id AND verdict='MET'))
          AND NOT EXISTS(SELECT 1 FROM {_GATES} WHERE operation_id=NEW.after_operation_id
                          AND purpose IN ('offer','receipt'))
        BEGIN SELECT RAISE(ABORT,'successor_protocol_required'); END""",
)


def _table(tx):
    return tx.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?", (_WORKS,)).fetchone() is not None


def _normalized_text(text):
    try:
        _need(type(text) is str and 1 <= len(text.encode("utf-8")) <= 2048
              and all(ord(c) >= 32 or c in "\n\t" for c in text) and "\x7f" not in text,
              "invalid_successor_work_text")
    except UnicodeError:
        raise StateError("invalid_successor_work_text") from None
    normalized = " ".join(text.casefold().split())
    _need(bool(normalized), "invalid_successor_work_text")
    return normalized


def _rule_meaning(rules, goal_text):
    spec = rule_spec(rules, goal_text)
    checks = sorted({canonical({k:v for k,v in check.items() if k != "id"}).decode("ascii")
                     for check in spec["checks"]})
    artifacts = spec["artifacts"]
    return sha(canonical([sorted(artifacts), checks]))


def work_spec(work, *, goal_id, project_id, goal_text_sha256):
    raw, wf = _canonical(work, max_bytes=WORK_MAX, error="invalid_successor_work")
    _need(set(wf) == {"schema","work_id","text","acceptance"} and wf["schema"] == WORK_SCHEMA,
          "invalid_successor_work")
    _id(wf["work_id"], WORK_ID, "invalid_successor_work_id")
    normalized = _normalized_text(wf["text"])
    meaning = _rule_meaning(wf["acceptance"], wf["text"])
    a = sha(canonical(wf["acceptance"]))
    w = sha(canonical([WORK_SCHEMA, goal_id, project_id, goal_text_sha256, wf]))
    return raw.decode("ascii"), wf, w, sha(normalized.encode("utf-8")), a, meaning


def work_identity(work, *, goal_id, project_id):
    """Normalize the same authorizable work text and acceptance without I/O."""
    _id(goal_id, _DIGEST, "invalid_goal_id")
    _id(project_id, _DIGEST, "invalid_project_id")
    _, wf, work_sha, text_sha, acceptance_sha, _ = work_spec(
        work, goal_id=goal_id, project_id=project_id, goal_text_sha256=goal_id)
    return {"work_id":wf["work_id"],"work_sha256":work_sha,"text_sha256":text_sha,
            "acceptance_sha256":acceptance_sha}


def _work_ref(row):
    return {k: row[k] for k in ("work_id", "work_sha256", "acceptance_sha256")}


class Parent6SuccessorState(Parent6ExternalState):
    """A narrow extension sharing parent auth, worker capabilities and SQLite CAS.

    Compatibility triggers refuse old binaries' writes to v2 items. A gate
    row exists only inside the same write transaction as a revalidated action.
    This is a compatibility fence, not an OS sandbox against the same UID.
    """
    def _joined(self, tx):
        result = copy.copy(self)
        result._base = self._batch(tx)
        result._joined_tx = tx
        return result

    @staticmethod
    def _linked(tx, operation_id):
        if not _table(tx):
            return None
        return tx.execute(f"""SELECT work.* FROM {_LINKS} AS link
                           JOIN {_WORKS} AS work USING (goal_id,work_id)
                           WHERE link.operation_id=?""", (operation_id,)).fetchone()

    @staticmethod
    def _verified_work(row, route):
        _need(row["goal_id"] == route["goal_id"] and row["project_id"] == route["project_id"]
              and row["goal_text_sha256"] == route["goal_text_sha256"], "successor_work_scope_mismatch")
        raw, wf, work_sha, text_sha, rules_sha, meaning = work_spec(json.loads(row["work_json"]),
                goal_id=route["goal_id"], project_id=route["project_id"], goal_text_sha256=route["goal_text_sha256"])
        _need((raw, wf["work_id"], work_sha, text_sha, rules_sha, meaning) ==
              tuple(row[k] for k in ("work_json","work_id","work_sha256","text_sha256","acceptance_sha256",
                                     "semantic_acceptance_sha256")), "successor_work_digest_mismatch")
        return wf

    @contextmanager
    def _gate(self, tx, operation_id, purpose, *, verified_met=False):
        linked = operation_id is not None and (verified_met or self._linked(tx, operation_id) is not None)
        if linked:
            tx.execute(f"INSERT INTO {_GATES} VALUES (?,?)", (operation_id, purpose))
        try:
            yield
        finally:
            if linked:
                tx.execute(f"DELETE FROM {_GATES} WHERE operation_id=?", (operation_id,))

    def _op_view(self, tx, route, row, disposition=None):
        out = super()._op_view(tx, route, row, disposition)
        if out is not None and (record := self._linked(tx, out["operation_id"])) is not None:
            self._verified_work(record, route)
            out["work"] = _work_ref(record)
        return out

    @staticmethod
    def _work_verdict(tx, op, record, result):
        found = tx.execute(f"SELECT * FROM {_VERDICTS} WHERE operation_id=?", (op,)).fetchone()
        _need(found is not None and tuple(found) ==
              (op,record["work_sha256"],record["acceptance_sha256"],result["terminal_receipt_id"],
               result["submission_sha256"],result["verdict"],result["verdict_evidence_sha256"]),
              "successor_predecessor_acceptance_unverified")
        return found

    def _receipt_met(self, tx, route, predecessor, seat, epoch, binding, grant, evidence):
        op = self._row(tx, predecessor)
        offer = self._offer(tx, predecessor)
        rec = self._result(tx, predecessor)
        _need(op is not None and offer is not None and rec is not None
              and (op["goal_id"],op["seat"],op["goal_epoch"],op["binding_id"]) ==
                  (route["goal_id"],seat,epoch,binding)
              and (offer["goal_id"],offer["seat"],offer["generation"],offer["continuation_rule_sha256"]) ==
                  (route["goal_id"],seat,grant["generation"],route["rules_sha256"])
              and type(offer["claim_ticket_hash"]) is bytes and len(offer["claim_ticket_hash"])==32
              and op["status"] == "SUCCEEDED" and op["authorization"] == "CLOSED"
              and op["dispatch_state"] == "ATTEMPTED"
              and (rec["goal_id"],rec["seat"]) == (route["goal_id"],seat)
              and rec["rule_sha256"] == route["rules_sha256"] and rec["verdict"] == "MET"
              and rec["verdict_evidence_sha256"] == evidence and rec["next_operation_id"] is None
              and rec["needs_parent_review"] == 0, "successor_predecessor_met_required")
        linked = self._linked(tx,predecessor)
        if linked is not None:
            self._verified_work(linked,route)
            self._work_verdict(tx,predecessor,linked,rec)
        projected = self._op_view(tx, route, op)
        _need(projected["terminal_kind"] == "SUCCEEDED" and projected["last_kind"] == "SUCCEEDED"
              and projected["started_source"] == SOURCE and projected["last_source"] == SOURCE
              and projected["terminal_source"] == SOURCE and projected["started_sequence"] == 1
              and type(projected["last_sequence"]) is int and projected["last_sequence"] >= 2
              and projected["last_receipt_id"] == projected["terminal_receipt_id"] == rec["terminal_receipt_id"]
              and projected["last_evidence_sha256"] == projected["terminal_evidence_sha256"] == rec["submission_sha256"]
              and _DIGEST.fullmatch(rec["submission_sha256"]) is not None
              and projected["needs_reconciliation"] is False, "successor_predecessor_receipt_unverified")
        return op

    def offer_successor(self, goal_id, *, project_id, seat, binding_id, expected_epoch, after_operation_id,
                        verdict_evidence_sha256, work, parent_authority):
        """CAS: one parent-authorized distinct work item after an exact MET."""
        self._kid(seat)
        _id(goal_id, _DIGEST, "invalid_goal_id")
        _id(project_id, _DIGEST, "invalid_project_id")
        _id(binding_id, _ID, "invalid_binding_id")
        _id(after_operation_id, _OP_ID, "invalid_after_operation_id")
        _id(verdict_evidence_sha256, _DIGEST, "invalid_external_verdict_evidence")
        _positive(expected_epoch, "expected_successor_epoch_required")
        with self._base._tx(write=True) as tx:
            route, goal = self._owner(tx, goal_id, project_id, parent_authority)
            _need(goal["status"] == "ACTIVE" and route["rules_sha256"] is not None, "goal_not_active")
            self._base._epoch(goal, expected_epoch)
            grant = self._grant(tx, goal_id, seat)
            worker = self._base._worker(tx, goal_id, seat)
            _need(grant is not None and grant["grant_status"] == "ACTIVE"
                  and grant["binding_id"] == worker["binding_id"] == binding_id
                  and grant["continuation_rule_sha256"] == route["rules_sha256"], "worker_grant_denied")
            op = self._receipt_met(tx, route, after_operation_id, seat, expected_epoch, binding_id,
                                   grant, verdict_evidence_sha256)
            raw, wf, work_sha, text_sha, rules_sha, meaning = work_spec(work,
                goal_id=goal_id, project_id=project_id, goal_text_sha256=goal["goal_text_sha256"])
            if _table(tx):
                prior = tx.execute(f"SELECT * FROM {_WORKS} WHERE after_operation_id=?",
                                   (after_operation_id,)).fetchone()
                if prior is not None:
                    self._verified_work(prior, route)
                    _need(prior["work_sha256"] == work_sha and prior["verdict_evidence_sha256"] == verdict_evidence_sha256,
                          "successor_predecessor_already_used")
                    existing = self._op_view(tx, route, self._row(tx, prior["first_operation_id"]), "replayed")
                    _need(existing is not None and existing.get("work") == _work_ref(prior),
                          "successor_replay_record_unverified")
                    return {"disposition":"replayed","operation":existing,"work":_work_ref(prior)}
                used = tx.execute(f"""SELECT 1 FROM {_WORKS} WHERE goal_id=? AND
                                   (work_id=? OR text_sha256=? OR work_sha256=?)""",
                                  (goal_id,wf["work_id"],text_sha,work_sha)).fetchone()
                _need(used is None, "successor_work_already_used")
            latest = self._base._latest(tx, worker)
            _need(latest is not None and latest["operation_id"] == after_operation_id, "stale_previous_operation")
            old = self._linked(tx, after_operation_id)
            old_text_sha = sha(_normalized_text(goal["goal_text"]).encode("utf-8"))
            old_meaning = _rule_meaning(self._rules_view(route), goal["goal_text"])
            if old is not None:
                self._verified_work(old, route)
                old_meaning = old["semantic_acceptance_sha256"]
            _need(text_sha != old_text_sha and meaning != old_meaning, "successor_distinct_text_and_acceptance_required")
            for ddl in _SQL:
                tx.execute(ddl)
            rid = "external-successor-" + sha(canonical([goal_id,project_id,seat,binding_id,expected_epoch,
                                                       after_operation_id,verdict_evidence_sha256,work_sha]))
            with self._gate(tx, after_operation_id, "offer", verified_met=True):
                new = self._batch(tx).authorize_round(goal_id, seat=seat, binding_id=binding_id,
                         expected_round=op["round"]+1, request_id=rid, parent_authority=parent_authority,
                         expected_epoch=expected_epoch, after_operation_id=after_operation_id)
                _need(new["disposition"] == "created", "successor_request_conflict")
                Parent6ExternalState._register_offer(self, tx, route, grant, new)
            tx.execute(f"""INSERT INTO {_WORKS} (goal_id,work_id,project_id,goal_text_sha256,work_sha256,text_sha256,
                        acceptance_sha256,semantic_acceptance_sha256,work_json,after_operation_id,first_operation_id,
                        verdict_evidence_sha256) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (goal_id,wf["work_id"],project_id,goal["goal_text_sha256"],work_sha,text_sha,rules_sha,meaning,
                        raw,after_operation_id,new["operation_id"],verdict_evidence_sha256))
            tx.execute(f"INSERT INTO {_LINKS} VALUES (?,?,?)", (new["operation_id"],goal_id,wf["work_id"]))
            out = self._op_view(tx, route, self._row(tx,new["operation_id"]), "created")
            return {"disposition":"created","operation":out,"work":out["work"]}

    def used_work(self, goal_id, *, project_id):
        with self._base._tx() as tx:
            route = self._route(tx, goal_id, project_id)
            _need(self._base._goal(tx, goal_id)["goal_text_sha256"] == route["goal_text_sha256"],
                  "external_goal_digest_mismatch")
            if not _table(tx):
                return []
            found = tx.execute(f"SELECT * FROM {_WORKS} WHERE goal_id=? ORDER BY work_id", (goal_id,)).fetchall()
            for r in found:
                self._verified_work(r, route)
            return [dict(_work_ref(r),text_sha256=r["text_sha256"]) for r in found]

    def poll(self, goal_id, **kwargs):
        with self._base._tx() as tx:
            ret = Parent6ExternalState.poll(self._joined(tx), goal_id, **kwargs)
            op = ret.get("operation")
            if op is not None and (row := self._linked(tx, op["operation_id"])) is not None:
                route = self._route(tx, goal_id, kwargs["project_id"])
                wf = self._verified_work(row, route)
                ret.update(rules=wf["acceptance"], rules_sha256=row["acceptance_sha256"],
                           continuation_rule_sha256=row["acceptance_sha256"],
                           work={**_work_ref(row), "text": wf["text"]})
            return ret

    def _register_offer(self, tx, route, grant, op):
        ret = Parent6ExternalState._register_offer(self, tx, route, grant, op)
        if op["disposition"] == "created" and (old := self._linked(tx, op.get("after_operation_id"))) is not None:
            self._verified_work(old, route)
            tx.execute(f"INSERT INTO {_LINKS} VALUES (?,?,?)", (op["operation_id"],route["goal_id"],old["work_id"]))
            return self._op_view(tx, route, self._row(tx, op["operation_id"]), "created")
        return ret

    def _gated(self, method, purpose, goal_id, operation_id, kwargs):
        with self._base._tx(write=True) as tx:
            joined = self._joined(tx)
            with self._gate(tx, operation_id, purpose):
                return method(joined, goal_id, operation_id=operation_id, **kwargs)

    def claim(self, goal_id, *, operation_id, **kwargs):
        return self._gated(Parent6ExternalState.claim, "claim", goal_id, operation_id, kwargs)

    def record_worker_receipt(self, goal_id, *, operation_id, **kwargs):
        return self._gated(Parent6ExternalState.record_worker_receipt, "receipt", goal_id, operation_id, kwargs)

    def submit_worker_result(self, goal_id, *, operation_id, **kwargs):
        with self._base._tx(write=True) as tx:
            joined = self._joined(tx)
            linked = self._linked(tx,operation_id)
            with self._gate(tx,operation_id,"receipt"):
                out = Parent6ExternalState.submit_worker_result(joined,goal_id,operation_id=operation_id,**kwargs)
            if linked is not None:
                result = self._result(tx,operation_id)
                if out["disposition"] == "applied":
                    measured = getattr(joined,"_work_measurement",None)
                    _need(measured == (operation_id,linked["work_sha256"],linked["acceptance_sha256"],
                                       result["terminal_receipt_id"],result["submission_sha256"],
                                       result["verdict"],result["verdict_evidence_sha256"])
                          and result["verdict_evidence_sha256"] is not None,
                          "successor_work_acceptance_not_measured")
                    tx.execute(f"INSERT INTO {_VERDICTS} VALUES (?,?,?,?,?,?,?)",measured)
                self._work_verdict(tx,operation_id,linked,result)
            return out

    def _evaluate_submission(self, route, goal, grant, row, receipt_id, submission_sha, value, proof):
        tx = self._joined_tx
        record = self._linked(tx, row["operation_id"])
        if record is not None:
            wf = self._verified_work(record, route)
            old = tx.execute(f"""SELECT 1 FROM ieh_external_results AS r
                    LEFT JOIN {_LINKS} AS l ON l.operation_id=r.operation_id
                    WHERE r.goal_id=? AND r.seat=? AND r.submission_sha256=?
                      AND (l.work_id IS NULL OR l.work_id!=?) LIMIT 1""",
                    (row["goal_id"],row["seat"],submission_sha,record["work_id"])).fetchone()
            _need(old is None, "successor_submission_reuses_other_work")
            route = dict(route, rules_json=canonical(wf["acceptance"]).decode("ascii"),
                         rules_sha256=record["acceptance_sha256"])
        verdict, evidence = super()._evaluate_submission(route,goal,grant,row,receipt_id,submission_sha,value,proof)
        if record is not None:
            self._work_measurement = (row["operation_id"],record["work_sha256"],record["acceptance_sha256"],
                                      receipt_id,submission_sha,verdict,evidence)
        return verdict,evidence

    def offer_round(self, goal_id, *, after_operation_id=None, **kwargs):
        with self._base._tx(write=True) as tx:
            self._owner(tx, goal_id, kwargs["project_id"], kwargs["parent_authority"])
            joined = self._joined(tx)
            if after_operation_id is None:
                worker = self._base._worker(tx, goal_id, kwargs["seat"])
                origin = self._base._latest(tx, worker)
            else:
                origin = self._row(tx, after_operation_id)
            if origin is not None and origin["goal_id"] == goal_id:
                verdict = self._result(tx, origin["operation_id"])
                _need(verdict is None or verdict["verdict"] != "MET", "previous_attempt_not_safe_to_replace")
            with self._gate(tx, after_operation_id, "offer"):
                return Parent6ExternalState.offer_round(joined, goal_id, after_operation_id=after_operation_id, **kwargs)
