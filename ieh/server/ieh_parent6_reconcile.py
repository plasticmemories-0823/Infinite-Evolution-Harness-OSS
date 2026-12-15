"""Recheck exact external receipts and artifacts without dispatching work.

A ledger MET without the corresponding published bytes, or bytes without
a matching receipt chain, cannot settle a Goal. No ledger migration.
"""
from __future__ import annotations

from pathlib import Path

import ieh_parent6_external as external
from ieh_goal_user_entry import desired_directory, read_desired_bytes
from ieh_parent6_external_status import _worker as project_worker
from ieh_parent6_status import FRAME_TTL_MS
from ieh_parent6_state import RECEIPT_SCHEMA, StateError, _need, _private_state_path, _wire_hash
from ieh_parent6_successor import Parent6SuccessorState


def _chain(tx, op, now):
    """Rebuild each normalized frame and check its external registration."""
    error = "external_receipt_chain_unverified"
    attempted = op["dispatch_attempted_at_ms"]
    _need(external.positive(attempted) and external.positive(op["authorized_at_ms"])
          and op["authorized_at_ms"] <= attempted <= now and op["dispatch_state"] == "ATTEMPTED"
          and op["request_id"] == op["dispatch_request_id"], error)
    rows = tx.execute("""SELECT r.*, e.operation_id AS registered FROM receipts AS r
                       LEFT JOIN ieh_external_receipts AS e USING (goal_id,receipt_id)
                       WHERE r.operation_id=? ORDER BY r.sequence""", (op["operation_id"],))
    last, stamp = None, attempted
    for seq, row in enumerate(rows, 1):
        frame = dict(schema=RECEIPT_SCHEMA, seat=op["seat"], binding_id=op["binding_id"], round=op["round"])
        frame.update({k: row[k] for k in ("goal_id", "operation_id", "receipt_id", "sequence", "kind",
                                          "source", "evidence_sha256", "observed_at_ms")})
        _need(row["registered"] == op["operation_id"] and row["goal_id"] == op["goal_id"]
              and row["source"] == "manual_relay" and row["sequence"] == seq
              and row["kind"] in (("STARTED",) if seq == 1 else ("PROGRESS", "SUCCEEDED"))
              and (last is None or last["kind"] != "SUCCEEDED")
              and external.digest(row["evidence_sha256"]) and external.ident(row["receipt_id"])
              and external.positive(row["observed_at_ms"]) and external.positive(row["received_at_ms"])
              and stamp <= row["observed_at_ms"] <= row["received_at_ms"] <= now
              and row["frame_sha256"] == _wire_hash(frame), error)
        last, stamp = row, row["observed_at_ms"]
    _need(last is not None, error)
    if op["status"] == "STARTED":
        _need(last["kind"] in ("STARTED", "PROGRESS") and op["terminal_at_ms"] is None, error)
    else:
        _need(last["kind"] == op["terminal_kind"] == "SUCCEEDED" and stamp == op["terminal_at_ms"], error)
    return last


class ReconciledParent6State(Parent6SuccessorState):
    """Strict file-backed adapter for the external CLI and parent scheduler."""

    def __init__(self, path, **kwargs):
        super().__init__(path, **kwargs)
        self._path, self._identity = Path(path), self._base._identity
        self._directory = self._path.parent

    def _worker_scope(self, tx, goal_id, **kwargs):
        # A separately authorized worker HOME may have no owner directory.
        # A different or missing Goal inside an existing directory is not a
        # valid fallback. Check on each transaction, including after stdin.
        with desired_directory(create=False) as directory:
            if directory is not None:
                raw = read_desired_bytes(directory)
                _need(raw is not None and external.sha(raw) == goal_id, "saved_goal_changed")
        result = super()._worker_scope(tx, goal_id, **kwargs)
        _need(external.sha(result[1]["goal_text"].encode("utf-8")) == goal_id, "external_goal_digest_mismatch")
        return result

    @staticmethod
    def _activity(tx, route, goal, row, now):
        info = {"active_work_confirmed": False, "valid_until_ms": None}
        if goal["status"] != "ACTIVE":
            return dict(info, activity_reason="goal_not_active")
        projected = project_worker(row, seat=row["seat"], project_id=route["project_id"], goal_id=goal["goal_id"],
                                   rules_digest=route["rules_sha256"], epoch=goal["goal_epoch"],
                                   now=now, frame_until=now + FRAME_TTL_MS)
        info["activity_reason"] = projected["reason"]
        if projected["status"] == "working":
            try:
                _chain(tx, row["operation"], now)
            except StateError as exc:
                info["activity_reason"] = exc.code
            else:
                info.update(active_work_confirmed=True, valid_until_ms=projected["valid_until_ms"])
        return info

    def status_view(self, goal_id, *, project_id, parent_authority):
        """Keep the durable ledger status distinct from current activity."""
        with self._base._tx() as tx:
            route, goal = self._owner(tx, goal_id, project_id, parent_authority)
            view = self._view(tx, route, admin=True)
            now = self._base._now()
            for row in view["workers"]:
                if row["seat"] in external.CHILDREN:
                    row["activity"] = self._activity(tx, route, goal, row, now)
            self._check_scope(route, goal)
            return view

    def worker_status(self, goal_id, **kwargs):
        with self._base._tx() as tx:
            poll = self._joined(tx).poll(goal_id, **kwargs)
            route = self._route(tx, goal_id, kwargs["project_id"])
            row = dict(self._base._worker(tx, goal_id, kwargs["seat"]), parent_seat=6,
                       operation=poll["operation"], grant_status="ACTIVE", worker_generation=poll["worker_generation"])
            return poll, self._activity(tx, route, poll, row, self._base._now())

    def _receipt_met(self, tx, route, predecessor, seat, epoch, binding, grant, evidence):
        # Shared by offer-successor, explicit review and final acceptance.
        op = super()._receipt_met(tx, route, predecessor, seat, epoch, binding, grant, evidence)
        _need(external.digest(evidence) and grant["continuation_rule_sha256"] == route["rules_sha256"]
              and grant["binding_id"] == binding and grant["grant_status"] == "ACTIVE"
              and external.positive(grant["issued_at_ms"]) and external.positive(op["authorized_at_ms"])
              and grant["issued_at_ms"] <= op["authorized_at_ms"], "external_receipt_chain_unverified")
        result = self._result(tx, predecessor)
        self._check_published_result(tx, route, op, result)
        return op

    def _verify_review_artifact(self, tx, route, goal, previous, result):
        self._check_scope(route, goal)
        linked = self._linked(tx, previous["operation_id"])
        if linked is not None:
            self._verified_work(linked, route)
            self._work_verdict(tx, previous["operation_id"], linked, result)
        self._check_published_result(tx, route, previous, result)
        self._check_scope(route, goal)

    def _check_published_result(self, tx, route, op, result):
        predecessor = op["operation_id"]
        last = _chain(tx, op, self._base._now())
        body_sha = last["evidence_sha256"]
        _need((last["receipt_id"], body_sha) == (result["terminal_receipt_id"], result["submission_sha256"])
              and last["receipt_id"] ==
                  "external-result-" + external.sha((predecessor + "/" + body_sha).encode("ascii")),
              "external_receipt_chain_unverified")
        try:
            raw = external.read_file(external._spool_path(self._directory, predecessor, body_sha), external.MAX_RESULT)
            _need(external.sha(raw) == body_sha, "external_committed_artifacts_unverified")
            submission = external.loads(raw, external.MAX_RESULT, "invalid_artifact_submission")
            rules = self._rules_view(route)
            _need(external.sha(external.canonical(rules)) == route["rules_sha256"], "external_rules_unverified")
            linked = self._linked(tx, predecessor)
            if linked is not None:
                rules = self._verified_work(linked, route)["acceptance"]
            _need(external.canonical(submission) == raw and
                  external.evaluate(rules, submission) == {
                      "verdict": result["verdict"], "evidence_sha256": result["verdict_evidence_sha256"]},
                  "external_committed_artifacts_unverified")
        except FileNotFoundError:
            raise StateError("committed_artifacts_not_published") from None
        except StateError:
            raise
        except (OSError, ValueError, TypeError, external.IEHError):
            raise StateError("external_committed_artifacts_unverified") from None


    def _check_scope(self, route, goal):
        goal_id = goal["goal_id"]
        _need(external.saved_goal()[0] == goal_id == route["goal_text_sha256"]
              == external.sha(goal["goal_text"].encode("utf-8")), "saved_goal_changed")
        _need(_private_state_path(self._path, create=False)[1] == self._identity, "state_file_replaced")
        _need(external._project_identity(self._directory, goal_id) == route["project_id"],
              "external_project_mismatch")

    def _inspect(self, tx, route, goal, *, strict=False):
        self._check_scope(route, goal)
        view = self._view(tx, route, admin=True)
        now = self._base._now()
        verified, pending, workers = [], [], []
        # Acceptance advances the Goal epoch exactly once. Its anchor is
        # historical evidence, not a current START, on subsequent reads.
        accepted = goal["status"] == "ACCEPTED"
        epoch = goal["goal_epoch"] - int(accepted)
        anchor_matches = False
        for seat in external.CHILDREN:
            row = external._row(view, seat)
            op, grant = row["operation"], row["grant"]
            active = row["grant_status"] == "ACTIVE"
            info = {"seat": seat, "active_work_confirmed": False, "valid_until_ms": None,
                    "operation_id": None, "round": None, "operation_epoch": None}
            workers.append(info)
            if op is None:
                info["state"] = "missing_operation" if active or row["last_round"] else "not_enrolled"
                if active or row["last_round"]:
                    pending.append(seat)
                continue
            info.update(operation_id=op["operation_id"], round=op["round"], operation_epoch=op["goal_epoch"])
            if grant is None:
                info["state"] = "missing_grant"
            elif op["needs_reconciliation"] or (not active and op["status"] in ("AUTHORIZED", "STARTED")):
                info["state"] = "reconcile_only"
            elif not active:
                info["state"] = "revoked"
                continue
            elif op["status"] == "SUCCEEDED" and op["verdict"] == "MET":
                try:
                    self._receipt_met(tx, route, op["operation_id"], seat, op["goal_epoch"],
                                      row["binding_id"], grant, op["verdict_evidence_sha256"])
                except StateError as exc:
                    if strict:
                        raise
                    info.update(state="evidence_unconfirmed", reason=exc.code)
                else:
                    if op["goal_epoch"] != epoch:
                        info["state"] = "historical_met_only"
                    else:
                        info["state"] = "verified_met"
                        verified.append([seat, grant["generation"], row["binding_id"], op["round"],
                                         op["operation_id"], op["terminal_receipt_id"], op["terminal_evidence_sha256"],
                                         op["verdict_evidence_sha256"], op.get("work")])
                        if (seat, op["operation_id"], op["terminal_receipt_id"]) == (
                                goal["acceptance_seat"], goal["acceptance_operation_id"], goal["acceptance_receipt_id"]):
                            anchor_matches = True
                        continue
            elif op["status"] == "STARTED":
                activity = self._activity(tx, route, goal, row, now)
                if activity["active_work_confirmed"]:
                    info.update(state="working", active_work_confirmed=True, valid_until_ms=activity["valid_until_ms"])
                else:
                    info.update(state="reconcile_only", reason=activity["activity_reason"])
            elif (op["status"] == "AUTHORIZED" and op["dispatch_state"] == "UNCLAIMED"
                  and op["goal_epoch"] == epoch and goal["status"] == "ACTIVE"):
                info["state"] = "unclaimed"
            elif op["status"] == "SUCCEEDED" and op["verdict"] == "UNMET":
                info.update(state="unmet", needs_parent_review=op["needs_parent_review"],
                            review_verdict_sha256=op["verdict_evidence_sha256"])
            else:
                info["state"] = "not_verified"
            pending.append(seat)
        self._check_scope(route, goal)
        complete = bool(verified) and not pending
        ready = complete and goal["status"] == "ACTIVE"
        proof = _wire_hash(["ieh.parent6-reconciliation/v1", goal["goal_id"], route["project_id"],
                            epoch, route["rules_sha256"], verified]) if ready else None
        return dict(goal_id=goal["goal_id"], project_id=route["project_id"], goal_epoch=goal["goal_epoch"],
                    goal_status=goal["status"], checked_at_ms=now, workers=workers, pending_seats=pending,
                    parent_acceptance_ready=ready, reconciliation_sha256=proof, redispatch_authorized=False,
                    accepted_evidence_verified=accepted and complete and anchor_matches)

    def reconcile(self, goal_id, *, project_id, parent_authority, expected_epoch):
        """Exact, read-only parent audit. It never fences or settles an operation."""
        with self._base._tx() as tx:
            route, goal = self._owner(tx, goal_id, project_id, parent_authority)
            _need(external.positive(expected_epoch) and expected_epoch == goal["goal_epoch"], "stale_goal_epoch")
            return self._inspect(tx, route, goal)

    def accept(self, goal_id, *, project_id, parent_authority, seat, reconciliation_sha256=None, **kwargs):
        self._kid(seat)
        with self._base._tx(write=True) as tx:
            _, goal = self._owner(tx, goal_id, project_id, parent_authority)
            grant = self._grant(tx, goal_id, seat)
            _need(goal["status"] == "ACTIVE" and grant is not None and grant["grant_status"] == "ACTIVE",
                  "active_acceptance_anchor_required")
            # Check the optional all-seat digest and commit in this same
            # BEGIN IMMEDIATE. No caller-supplied snapshot is trusted.
            joined = self._joined(tx)
            joined._expected_review = reconciliation_sha256
            return Parent6SuccessorState.accept(joined, goal_id, project_id=project_id,
                       parent_authority=parent_authority, seat=seat, **kwargs)

    def _global_gate(self, tx, route, goal):
        super()._global_gate(tx, route, goal)
        report = self._inspect(tx, route, goal, strict=True)
        _need(report["parent_acceptance_ready"], "external_global_acceptance_pending")
        _need(self._expected_review is None or self._expected_review == report["reconciliation_sha256"],
              "reconciliation_digest_mismatch")
