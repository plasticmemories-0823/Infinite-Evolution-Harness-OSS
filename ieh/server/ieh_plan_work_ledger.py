"""Narrow Plan evidence port onto the existing exact external Goal ledger.

A Plan observation is PROGRESS on the already running Goal operation, NOT an
authorization, second dispatch, STARTED, settlement or renewal of that Goal.
This adapter uses the v1 external ledger transaction helpers to bind a receipt
atomically to the live grant, the original claim ticket and its last sequence.
"""
import hmac
from pathlib import Path

import ieh_parent6_external as external
from ieh_parent6_external_state import Parent6ExternalState, StateError
from ieh_support import exact, issha, sha, canonical

SCOPE = ("goal_id", "project_id", "goal_epoch", "seat", "binding_id",
         "worker_generation", "work_operation_id", "round", "work_started_sha256", "ledger_device", "ledger_inode")
SOURCE = external.SOURCE


def valid_scope(s):
    return (exact(s, *SCOPE) and all(issha(s[k]) for k in ("goal_id", "project_id", "work_started_sha256"))
            and type(s["seat"]) is int and s["seat"] in external.CHILDREN
            and external.ident(s["binding_id"]) and external.isop(s["work_operation_id"])
            and all(external.positive(s[k]) for k in ("goal_epoch", "worker_generation", "round", "ledger_inode"))
            and type(s["ledger_device"]) is int and s["ledger_device"] >= 0)


def saved(goal):
    external.need(external.saved_goal()[0] == goal, "plan_work_saved_goal_changed")


def volume(path, goal):
    external.need(path.is_absolute() and ".." not in path.parts, "plan_work_absolute_goal_volume_required")
    return external._project_identity(path, goal)


def _pin(project, status, epoch, seat, binding, generation, grant_status, op, identity):
    external.need(status == "ACTIVE" and grant_status == "ACTIVE" and type(op) is dict
                  and op["status"] == "STARTED" and op["authorization"] == "GRANTED"
                  and op["dispatch_state"] == "ATTEMPTED" and op["origin"] == SOURCE
                  and op["started_source"] == SOURCE and op["started_sequence"] == 1
                  and op["last_source"] == SOURCE and op["goal_epoch"] == epoch and op["seat"] == seat
                  and op["binding_id"] == binding and op["worker_generation"] == generation
                  and op["project_id"] == project and op["goal_text_sha256"] == op["goal_id"],
                  "plan_work_existing_started_goal_round_required")
    scope = {"goal_id": op["goal_id"], "project_id": project, "goal_epoch": epoch, "seat": seat,
             "binding_id": binding, "worker_generation": generation, "work_operation_id": op["operation_id"],
             "round": op["round"], "work_started_sha256": op["started_evidence_sha256"],
             "ledger_device": identity[0], "ledger_inode": identity[1]}
    external.need(valid_scope(scope), "plan_work_existing_started_goal_round_required")
    return scope


def public_pin(path, seat, goal, operation, *, parent_authority=None):
    saved(goal)
    project = volume(path, goal)
    db = Parent6ExternalState(path / external.DB, read_only=True)
    if parent_authority is None:
        view = db.read_view(goal, project_id=project)
    else:
        with db._base._tx() as tx:
            route, _ = db._owner(tx, goal, project, parent_authority)
            view = db._view(tx, route, admin=False)
    row = external._row(view, seat)
    scope = _pin(project, view["status"], view["goal_epoch"], seat, row["binding_id"], row["worker_generation"],
                 row["grant_status"], row["operation"], db._base._identity)
    external.need(scope["goal_id"] == goal and scope["work_operation_id"] == operation,
                  "plan_work_original_goal_operation_changed")
    saved(goal)
    return scope


def live(path, scope):
    external.need(public_pin(path, scope["seat"], scope["goal_id"], scope["work_operation_id"]) == scope,
                  "plan_work_original_goal_scope_changed")


def parent6_review(path, scope, review, *, authority=None, seal=None):
    """Issue or validate one exact Plan definition under the enrolled Parent 6.

    The Plan's different room capability cannot issue this signature. This
    application boundary assumes the existing private volume/trusted process.
    """
    external.need(valid_scope(scope) and (authority is None) != (seal is None),
                  "plan_work_parent6_review_required")
    goal_id, seat = scope["goal_id"], scope["seat"]
    saved(goal_id)
    project = volume(path, goal_id)
    external.need(project == scope["project_id"], "plan_work_original_goal_volume_changed")
    db = Parent6ExternalState(path / external.DB, read_only=True)
    with db._base._tx() as tx:
        if authority is not None:
            route, goal = db._owner(tx, goal_id, project, authority)
        else:
            route, goal = db._route(tx, goal_id, project), db._base._goal(tx, goal_id)
        worker = db._base._worker(tx, goal_id, seat)
        grant = db._grant(tx, goal_id, seat)
        current = db._op_view(tx, route, db._base._latest(tx,worker))
        external.need(grant is not None and _pin(project, goal["status"], goal["goal_epoch"], seat,
                      worker["binding_id"], grant["generation"], grant["grant_status"], current,
                      db._base._identity) == scope, "plan_work_original_goal_scope_changed")
        proof = hmac.digest(goal["parent_authority_hash"],
                           canonical(["ieh.plan-parent6-review/v1", scope, review]), "sha256").hex()
        if seal is not None:
            external.need(issha(seal) and hmac.compare_digest(seal, proof), "plan_work_parent6_review_unverified")
    saved(goal_id)
    return proof


def worker_token(path, scope, token_file, claim_file):
    token_file = external.outside(token_file, path)
    claim_file = external.outside(claim_file, path)
    external.need(token_file != claim_file, "plan_work_separate_worker_claim_record_required")
    token = external.valid_token(external.loads(external.read_file(token_file, external.MAX_SECRET),
                                                 external.MAX_SECRET, "invalid_worker_grant_file"))
    external.need(all(token[k] == scope[k] for k in ("goal_id", "project_id", "seat", "binding_id")),
                  "plan_work_original_worker_grant_required")
    ticket = external.get_ticket(claim_file, token, scope["work_operation_id"])
    external.need(ticket["goal_epoch"] == scope["goal_epoch"] and ticket["round"] == scope["round"],
                  "plan_work_original_worker_claim_required")
    return token, ticket


def key(frame):
    return "plan-work-" + sha(canonical([frame["operation_id"], frame["kind"]]))


def _worker_row(db, tx, scope, token, ticket):
    route, goal, worker, grant = db._worker_scope(tx, **external.args_for(token))
    row, offer = db._check_offer(tx, goal, grant, scope["work_operation_id"], scope["round"],
                                 scope["goal_epoch"], worker=worker)
    db._ticket(offer, ticket["claim_ticket"])
    op = db._op_view(tx, route, row)
    got = _pin(route["project_id"], goal["status"], goal["goal_epoch"], grant["seat"], grant["binding_id"],
               grant["generation"], grant["grant_status"], op, db._base._identity)
    external.need(got == scope, "plan_work_original_goal_scope_changed")
    return route, goal, grant, row, op


def check_worker(path, scope, token, ticket):
    saved(scope["goal_id"])
    external.need(volume(path, scope["goal_id"]) == scope["project_id"], "plan_work_goal_volume_changed")
    db = Parent6ExternalState(path / external.DB, read_only=True)
    with db._base._tx() as tx:
        _worker_row(db, tx, scope, token, ticket)
    saved(scope["goal_id"])


def append(path, scope, token, ticket, frame, deadline):
    """Called only after durably staging this exact frame, never automatically retried."""
    saved(scope["goal_id"])
    external.need(volume(path, scope["goal_id"]) == scope["project_id"], "plan_work_goal_volume_changed")
    db = external._open(path)
    with db._base._tx(write=True) as tx:
        route, goal, grant, row, op = _worker_row(db, tx, scope, token, ticket)
        now = external.now_ms()
        external.need(frame["at_ms"] <= now < deadline, "plan_work_handoff_expired")
        # Approval/worker time is part of the sidecar frame digest. Store
        # admission time in Goal, serialized with any independent progress.
        external.need(not tx.execute("SELECT 1 FROM receipts WHERE goal_id=? AND receipt_id=?",
                                     (scope["goal_id"], key(frame))).fetchone(),
                      "plan_work_receipt_already_exists_reconcile_only")
        saved(scope["goal_id"])
        external.need(external.now_ms() < deadline, "plan_work_handoff_expired")
        with db._gate(tx, row["operation_id"], "receipt"):
            result = db._record(tx, route, goal, grant, row, receipt_id=key(frame),
                                sequence=op["last_sequence"] + 1, kind="PROGRESS",
                                evidence_sha256=sha(canonical(frame)), observed_at_ms=now, proof=None)
        external.need(result["disposition"] == "applied", "plan_work_no_exact_new_receipt")
    return key(frame)


def receipt_prefix(path, scope, frames):
    """Only the exact bound Plan frames, read-only and in one DB snapshot."""
    saved(scope["goal_id"])
    external.need(volume(path, scope["goal_id"]) == scope["project_id"], "plan_work_goal_volume_changed")
    db = Parent6ExternalState(Path(path) / external.DB, read_only=True)
    external.need(db._base._identity == (scope["ledger_device"], scope["ledger_inode"]),
                  "plan_work_original_goal_ledger_replaced")
    prefix, prior = [], 1
    with db._base._tx() as tx:
        route = db._route(tx, scope["goal_id"], scope["project_id"])
        goal = db._base._goal(tx, scope["goal_id"])
        row = db._row(tx, scope["work_operation_id"])
        offer = db._offer(tx, scope["work_operation_id"])
        external.need(row is not None and offer is not None, "plan_work_goal_receipt_scope_lost")
        op = db._op_view(tx, route, row)
        external.need(op["project_id"] == scope["project_id"] and op["goal_id"] == scope["goal_id"]
                      and goal["goal_text_sha256"] == scope["goal_id"]
                      and op["seat"] == scope["seat"] and op["binding_id"] == scope["binding_id"]
                      and op["round"] == scope["round"] and op["goal_epoch"] == scope["goal_epoch"]
                      and offer["generation"] == scope["worker_generation"]
                      and op["started_source"] == SOURCE and op["started_evidence_sha256"] == scope["work_started_sha256"],
                      "plan_work_goal_receipt_scope_lost")
        for frame in frames:
            rid = key(frame)
            ev = tx.execute("""SELECT r.sequence,r.kind,r.source,r.operation_id,r.evidence_sha256,r.observed_at_ms
                FROM receipts r JOIN ieh_external_receipts e
                ON e.goal_id=r.goal_id AND e.receipt_id=r.receipt_id AND e.operation_id=r.operation_id
                WHERE r.goal_id=? AND r.receipt_id=?""", (scope["goal_id"], rid)).fetchone()
            if ev is None:
                break
            external.need(ev["sequence"] > prior and ev["kind"] == "PROGRESS" and ev["source"] == "manual_relay"
                          and ev["operation_id"] == scope["work_operation_id"]
                          and ev["evidence_sha256"] == sha(canonical(frame))
                          and ev["observed_at_ms"] >= frame["at_ms"], "plan_work_conflicting_goal_receipt")
            prior = ev["sequence"]
            prefix.append({"kind": frame["kind"], "receipt_id": rid, "evidence_sha256": ev["evidence_sha256"],
                           "observed_at_ms": frame["at_ms"], "goal_sequence": prior})
    saved(scope["goal_id"])
    return prefix
