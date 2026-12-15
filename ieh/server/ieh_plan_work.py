"""Editable, owner-reviewed Plan handoff to the already active external worker.

This is a retained-room adapter, not a Dot/Codex registration. The trusted
root supplies verified room/owner events. Only the original external worker
with its grant and current claim ticket can pull the bounded plan.
"""
from __future__ import annotations

import argparse
import hmac
import os
from pathlib import Path
import secrets
import select
import subprocess
import sys
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import ieh_parent6_external as external
import ieh_plan_draft as draft
import ieh_plan_dot_root as room
import ieh_plan_room_binding as bind
import ieh_plan_repository as repo
import ieh_plan_work_ledger as ledger
import ieh_plan_work_recipe as recipe
from ieh_plan_apply import _read_local, _write_local
from ieh_support import IEHError, canonical, exact, issha, loads, sha, small

SCHEMA = "ieh.plan-external-work/v1"
PICKER_SCHEMA = "ieh.plan-external-work/owner-picker-v2"
SOURCE = "external_pull_plan"
CONFIG = "ieh-plan-work-binding.json"
HANDOFF = "ieh-plan-work-handoff.json"
FRAMES = "ieh-plan-work-frames.json"
STOP = "ieh-plan-work-stop.json"
WORKER_BUDGET = 6
INPUT_LIMIT = 24 * 1024
CONTRACT_FIELDS = ("operation", "scope_sha256", "intent_sha256", "approved_at_ms", "expires_ms")
no_effect = {"native_host_connected": False, "new_task_created": False, "woke_workstation": False,
             "goal_operation_settled": False, "project_files_changed": False, "external_api_called": False}
need = bind.need


def _absolute(path):
    need(path.is_absolute() and ".." not in path.parts and path.resolve() == path,
         "plan_work_exact_absolute_private_path_required")
    return path


def _separate(*paths):
    paths = [p for p in paths if p is not None]
    need(all(x != y and x not in y.parents and y not in x.parents
             for i, x in enumerate(paths) for y in paths[:i]),
         "plan_work_goal_plan_catalog_credentials_must_be_separate")


def _cap(secret):
    need(issha(secret), "plan_work_trusted_room_authority_required")
    return sha(canonical([SCHEMA, "trusted-room", secret]))


def _intent(scope, plan, pins, catalog=None):
    data = {"schema": SCHEMA, "work": scope, "recipe": plan, "pins": pins}
    if repo.is_catalog(catalog):
        data["repository"] = catalog
    return sha(canonical(data))


def timed(cfg):
    return cfg["schema"] == PICKER_SCHEMA


def _display(cfg):
    w, plan = cfg["scope"], cfg["recipe"]
    if repo.is_catalog(cfg["catalog"]):
        lines = repo.review_lines(cfg["catalog"], plan)
        if timed(cfg):
            lines += ["仅本人点选有效：送达后 10 分钟内点选，点选后 5 分钟内核实，核实交接后另有 5 分钟执行。"]
    else:
        lines = recipe.review_lines(plan, cfg["pins"]) + [
            "批准只冻结交接，不启动或唤醒工位。只读指定内容，另记 Plan 回执，不改项目和现用，不结算或续派原目标轮。"]
    return {
        "title": plan["title"],
        "goal": (f'{plan["objective"]}。外置工位 {w["seat"]} 在当前目标 {w["goal_id"][:12]} '
                 f'的原轮 {w["round"]}（{w["work_operation_id"][:12]}）主动领取。'
                 f'范围摘要 {cfg["intent_sha256"]}。'),
        "steps": [{"seat": w["seat"], "text": t} for t in lines],
    }


def _snapshot(fd, shown):
    return {"plan_id": shown["plan_id"], "revision_sha256": shown["revision_sha256"],
            "review_sha256": sha(canonical(shown)), "plan_scope_sha256": bind.draft_scope(fd, shown["plan_id"]),
            "draft": shown}


def _create_room(fd, room_id, owner, shown):
    return {"room_id": room_id, "owner_id": owner, "snapshot": _snapshot(fd, shown),
            "created_ms": bind.clock_ms(), "ack": None}


def _current(fd, secret=None):
    cfg = _read_local(fd, CONFIG)
    extra = ("parent6_review",) if "parent6_review" in cfg else ()
    need(exact(cfg, "schema", "goal_path", "scope", "catalog", "recipe", "pins", "intent_sha256", "authority_sha256", *extra)
         and cfg["schema"] in (SCHEMA, PICKER_SCHEMA) and ledger.valid_scope(cfg["scope"]) and issha(cfg["authority_sha256"])
         and type(cfg["goal_path"]) is str, "plan_work_binding_unavailable")
    if secret is not None:
        need(hmac.compare_digest(cfg["authority_sha256"], _cap(secret)), "plan_work_trusted_room_authority_required")
    c = cfg["catalog"]
    need(c is None or repo.valid_catalog(c) or (exact(c, "path", "device", "inode", "allowed") and type(c["path"]) is str
         and type(c["allowed"]) is list and len(c["allowed"]) <= recipe.MAX_INPUTS
         and all(recipe.name_ok(x) for x in c["allowed"])), "plan_work_binding_unavailable")
    need(not timed(cfg) or repo.is_catalog(c), "plan_work_repository_picker_schema_required")
    need(recipe.clean_recipe(cfg["recipe"], c["allowed"] if c else []) == cfg["recipe"]
         and recipe.valid_pins(cfg["pins"], cfg["recipe"])
         and repo.is_catalog(c) == repo.is_plan(cfg["recipe"])
         and cfg["intent_sha256"] == _intent(cfg["scope"], cfg["recipe"], cfg["pins"], c),
         "plan_work_binding_unavailable")
    rec = _read_local(fd, room.CONFIG)
    shown = bind.active(fd)
    described = {k: shown[k] for k in ("title", "goal")}
    described["steps"] = [{"text": s["text"], "seat": s["seat"]} for s in shown["steps"]]
    need(exact(rec, "room_id", "owner_id", "snapshot", "created_ms", "ack")
         and bind.identifier(rec["room_id"]) and bind.identifier(rec["owner_id"])
         and rec["snapshot"] == _snapshot(fd, shown) and described == _display(cfg)
         and shown["status"] == "awaiting_confirmation", "plan_work_exact_display_changed")
    if extra:
        review = cfg["parent6_review"]
        need(exact(review, "plan_path", "room_id", "owner_id", "revision_sha256", "seal")
             and type(review["plan_path"]) is str and Path(review["plan_path"]).is_absolute()
             and os.path.samestat(Path(review["plan_path"]).lstat(), os.fstat(fd))
             and review["room_id"] == rec["room_id"] and review["owner_id"] == rec["owner_id"]
             and review["revision_sha256"] == rec["snapshot"]["revision_sha256"]
             and issha(review["seal"]), "plan_work_parent6_review_unverified")
    return cfg, rec


def _review_fields(cfg, review):
    return [review["plan_path"], review["room_id"], review["owner_id"], review["revision_sha256"],
            cfg["authority_sha256"], cfg["intent_sha256"]]


def _parent_review(cfg, path, room_id, owner, revision, authority):
    review = dict(plan_path=str(path), room_id=room_id, owner_id=owner, revision_sha256=revision)
    review["seal"] = ledger.parent6_review(Path(cfg["goal_path"]), cfg["scope"],
                                           _review_fields(cfg, review), authority=authority)
    return {**cfg, "parent6_review": review}


def _scope_live(cfg):
    review = cfg.get("parent6_review")
    need(type(review) is dict, "plan_work_parent6_review_required")
    ledger.parent6_review(Path(cfg["goal_path"]), cfg["scope"], _review_fields(cfg, review), seal=review["seal"])


def _repository_ready(cfg):
    if repo.is_catalog(cfg["catalog"]):
        need(repo.prepare(cfg["catalog"], cfg["recipe"])[0] == cfg["pins"],
             "plan_repo_approved_input_changed")


def _repository_offer(fd, cfg, rec, item):
    if repo.is_catalog(cfg["catalog"]):
        # Lazy import: the relay uses this module for private Plan operations.
        import ieh_plan_room_relay as relay
        need(relay._display_observed(relay._prepared(fd, rec), item), "plan_repo_sealed_room_offer_required")


def _configured(cfg, value):
    c = cfg["catalog"]
    plan = recipe.clean_recipe(value, c["allowed"] if c else [])
    pins, _ = recipe.prepare_inputs(c, plan)
    return {**cfg, "recipe": plan, "pins": pins, "intent_sha256": _intent(cfg["scope"], plan, pins, c)}


def create(path, *, external_state, goal_id, seat, operation, room_id, owner, secret, document, catalog_dir, allowed,
           repository=None, expect_head=None, worktree_parent=None, parent_authority=None):
    need(issha(parent_authority) and parent_authority != secret, "plan_work_separate_parent6_authority_required")
    need(bind.identifier(room_id) and bind.identifier(owner) and issha(goal_id)
         and seat in external.CHILDREN and external.isop(operation), "plan_work_verified_scope_required")
    path, goal_path = _absolute(path), _absolute(external_state)
    catalog_dir = _absolute(catalog_dir) if catalog_dir is not None else None
    repository = _absolute(repository) if repository is not None else None
    worktree_parent = _absolute(worktree_parent) if worktree_parent is not None else None
    _separate(path, goal_path, catalog_dir, repository, worktree_parent)
    with external.private_dir(path.parent):
        pass
    pin = ledger.public_pin(goal_path, seat, goal_id, operation, parent_authority=parent_authority)
    if any(x is not None for x in (repository, expect_head, worktree_parent)):
        need(catalog_dir is None, "plan_repo_separate_catalog_required")
        catalog = repo.catalog(repository, expect_head, worktree_parent, allowed)
    else:
        catalog = recipe.check_catalog(catalog_dir, allowed)
    schema = PICKER_SCHEMA if repo.is_catalog(catalog) else SCHEMA
    cfg = _configured({"schema": schema, "scope": pin, "goal_path": str(goal_path),
                       "catalog": catalog, "authority_sha256": _cap(secret)}, document)
    shown = draft.create(path, _display(cfg), 6, for_review=True)
    with draft._locked(path, writing=True) as fd:
        cfg = _parent_review(cfg, path, room_id, owner, shown["revision_sha256"], parent_authority)
        _write_local(fd, CONFIG, cfg)
        rec = _create_room(fd, room_id, owner, shown)
        _write_local(fd, room.CONFIG, rec)
    return _card(rec, cfg)


def _card(rec, cfg):
    return {**room.output_question(rec["snapshot"]), "intent_sha256": cfg["intent_sha256"],
            "goal_id": cfg["scope"]["goal_id"], "seat": cfg["scope"]["seat"],
            "work_operation_id": cfg["scope"]["work_operation_id"], **no_effect}


def show(path, secret):
    with draft._locked(_absolute(path)) as fd:
        cfg, rec = _current(fd, secret)
        _scope_live(cfg)
        return _card(rec, cfg)


def revise(path, secret, revision, document, *, parent_authority=None):
    need(issha(parent_authority) and parent_authority != secret, "plan_work_separate_parent6_authority_required")
    with draft._locked(_absolute(path), writing=True) as fd:
        cfg, rec = _current(fd, secret)
        _scope_live(cfg)
        old = bind.read(fd, room.root_scope(rec))
        need(old is None or old["operation"] is None, "plan_work_reserved_must_not_repeat_or_revise")
        history = draft._read_state(fd)
        draft._active(history, revision)
        if repo.is_catalog(cfg["catalog"]):
            cfg = {**cfg, "schema": PICKER_SCHEMA}
        changed = _configured(cfg, document)
        entry = draft._append(history, _display(changed), True)
        shown = draft._view(history, entry)
        changed = _parent_review(changed, path, rec["room_id"], rec["owner_id"],
                                 shown["revision_sha256"], parent_authority)
        draft._write(fd, history)
        _write_local(fd, CONFIG, changed)
        rec = _create_room(fd, rec["room_id"], rec["owner_id"], shown)
        _write_local(fd, room.CONFIG, rec)
        return _card(rec, changed)


def _stopped(fd, rec):
    stop = _read_local(fd, STOP, missing=True)
    return stop is not None and rec["ack"] is not None and stop == {
        "revision_sha256": rec["snapshot"]["revision_sha256"], "card_id": rec["ack"]["message_id"]}


class RootWorkPort(room.BoundRootPort):
    def __init__(self, path, record, cfg, selection):
        super().__init__(path, record, selection)
        self.cfg = cfg

    def start_existing_once(self, scope, operation, shown, approved):
        # It is the room helper's once-only handoff callback, not worker start.
        # No dispatch, Goal write or network. Repository preflight only reads.
        if (approved["card_id"] != self.selection["reply_to"] or approved["choice_message_id"] != self.selection["message_id"]
                or approved["review_sha256"] != sha(canonical(shown)) or bind.clock_ms() >= approved["not_after_ms"]):
            return False
        with draft._directory(self.path, False) as fd:
            cfg, r = _current(fd)
            if cfg != self.cfg or r != self.record or _stopped(fd, r) or _read_local(fd, HANDOFF, missing=True) is not None:
                return False
            _scope_live(cfg)
            _repository_offer(fd, cfg, r, bind.read(fd, room.root_scope(r)))
            _repository_ready(cfg)
            instant = bind.clock_ms()
            if instant >= approved["not_after_ms"]:
                return False
            handoff = {"operation": operation, "scope_sha256": sha(canonical(cfg["scope"])),
                       "intent_sha256": cfg["intent_sha256"], "approved_at_ms": instant,
                       "expires_ms": approved["not_after_ms"]}
            if timed(cfg):
                # One fixed dispatch window, issued only after all checks. The
                # handoff is never re-issued on duplicate owner events or polls.
                clicked = self.selection["received_ms"]
                if not (clicked <= instant < clicked + bind.VERIFY_MS == approved["not_after_ms"]):
                    return False
                handoff.update(owner_clicked_at_ms=clicked, expires_ms=instant + bind.WORK_MS)
            _write_local(fd, HANDOFF, handoff)
        return True

    def lookup_existing_events(self, scope, operation):
        return None  # In this route the exact live Goal receipts are the only witness.


def register(path, secret, packet):
    with draft._locked(_absolute(path)) as fd:
        cfg, _ = _current(fd, secret)
        _scope_live(cfg)
        need(not repo.is_catalog(cfg["catalog"]), "plan_repo_use_verified_room_relay")
    room.register(path, packet)
    return read_status(path)


def approve(path, secret, packet, *, via_relay=False, clicked_at_ms=None):
    p = _absolute(path)
    with draft._locked(p) as fd:
        cfg, rec = _current(fd, secret)
        need(exact(packet, "revision_sha256", "verified_reply")
             and packet["revision_sha256"] == rec["snapshot"]["revision_sha256"] and not _stopped(fd, rec),
             "plan_work_approval_not_for_current_unwithdrawn_revision")
        _scope_live(cfg)
        if repo.is_catalog(cfg["catalog"]):
            need(via_relay is True and timed(cfg), "plan_repo_use_verified_room_relay")
            item, _ = _read_handoff(fd, cfg, rec)
            _repository_offer(fd, cfg, rec, item)
            if item["operation"] is None:
                _repository_ready(cfg)
    selected = room.intake_answer(rec, packet["verified_reply"])
    if timed(cfg):
        need(type(clicked_at_ms) is int and packet["verified_reply"]["selection"] is not None,
             "plan_repo_verified_picker_required")
        selected["received_ms"] = clicked_at_ms
    bind.apply_owner_reply(p, RootWorkPort(p, rec, cfg, selected), room_id=rec["room_id"],
                           card_id=selected["reply_to"], message_id=selected["message_id"],
                           verified_picker=timed(cfg))
    return read_status(p)


def withdraw(path, secret, packet):
    with draft._locked(_absolute(path), writing=True) as fd:
        cfg, r = _current(fd, secret)
        _scope_live(cfg)
        need(exact(packet, "revision_sha256", "verified_reply") and
             packet["revision_sha256"] == r["snapshot"]["revision_sha256"], "plan_work_withdrawal_not_current")
        reply = packet["verified_reply"]
        need(exact(reply, "delivery", "selection", "text", "current_and_unwithdrawn")
             and reply["text"] == room.DECLINE and (reply["selection"] is None or
                 (exact(reply["selection"], "index", "label") and type(reply["selection"]["index"]) is int
                  and reply["selection"] == {"index": 1, "label": room.DECLINE})), "plan_work_exact_owner_decline_required")
        # Reuse the same strict room/author/card checks, then persist a fence.
        choice = room.intake_answer(r, {**reply, "text": room.LABEL,
                                       "selection": None if reply["selection"] is None else {"index": 0, "label": room.LABEL}})
        need(choice["message_id"] != choice["reply_to"], "plan_work_exact_owner_decline_required")
        if not _stopped(fd, r):
            _write_local(fd, STOP, {"revision_sha256": packet["revision_sha256"], "card_id": choice["reply_to"]})
    return read_status(path)


def _read_handoff(fd, cfg, rec):
    item = None if rec["ack"] is None else bind.read(fd, room.root_scope(rec))
    h = _read_local(fd, HANDOFF, missing=True)
    if item is not None:
        need(item["offer"]["card_id"] == rec["ack"]["message_id"]
             and bind.same_offer(fd, rec["snapshot"]["draft"], item["offer"]), "plan_work_review_not_current")
        if timed(cfg):
            offer = item["offer"]
            need(offer["shown_ms"] == rec["ack"]["shown_ms"]
                 and offer["expires_ms"] == offer["shown_ms"] + bind.PICKER_MS
                 and (item["operation"] is None or "owner_clicked_at_ms" in item["operation"]),
                 "plan_work_picker_window_mismatch")
    if h is not None:
        extra = ("owner_clicked_at_ms",) if timed(cfg) else ()
        need(exact(h, *CONTRACT_FIELDS, *extra) and item is not None and item["operation"] is not None
             and h["operation"] == bind.expected_receipt(item)
             and h["intent_sha256"] == cfg["intent_sha256"] and h["scope_sha256"] == sha(canonical(cfg["scope"]))
             and type(h["expires_ms"]) is int and type(h["approved_at_ms"]) is int,
             "plan_work_unverified_handoff")
        if timed(cfg):
            clicked = item["operation"]["owner_clicked_at_ms"]
            need(type(h["owner_clicked_at_ms"]) is int and h["owner_clicked_at_ms"] == clicked
                 and small(h["approved_at_ms"], item["operation"]["reserved_ms"], clicked + bind.VERIFY_MS - 1)
                 and h["expires_ms"] == h["approved_at_ms"] + bind.WORK_MS,
                 "plan_work_unverified_picker_timing")
        else:
            need(h["expires_ms"] == item["offer"]["expires_ms"]
                 and small(h["approved_at_ms"], item["operation"]["reserved_ms"], h["expires_ms"] - 1),
                 "plan_work_unverified_handoff")
    return item, h


def _read_frames(fd, h, cfg):
    store = _read_local(fd, FRAMES, missing=True)
    if store is None:
        return []
    need(exact(store, "frames"), "plan_work_invalid_frame_store")
    frames = store["frames"]
    need(type(frames) is list and 1 <= len(frames) <= 3 and h is not None, "plan_work_invalid_frame_store")
    op = h["operation"]
    previous = h["approved_at_ms"]
    tag = frames[0].get("worker_tag") if type(frames[0]) is dict else None
    for i, f in enumerate(frames):
        extra = ("worktree",) if i == 2 and repo.is_catalog(cfg["catalog"]) else ()
        need(exact(f, "operation_id", "revision_sha256", "intent_sha256", "scope_sha256", "kind", "at_ms",
                   "worker_tag", "witness_sha256", "rows", *extra) and issha(tag) and f["worker_tag"] == tag
             and f["operation_id"] == op["operation_id"] and f["revision_sha256"] == op["revision_sha256"]
             and f["intent_sha256"] == h["intent_sha256"] and f["scope_sha256"] == h["scope_sha256"]
             and small(f["at_ms"], previous, h["expires_ms"] - 1) and issha(f["witness_sha256"]),
             "plan_work_invalid_frame_store")
        if i < 2:
            need(f["kind"] == ("CLAIMED", "STARTED")[i] and f["rows"] is None, "plan_work_invalid_frame_store")
        else:
            need(f["kind"] in ("COMPLETED", "FAILED") and
                 recipe.good_results(cfg["recipe"], cfg["pins"], f["rows"]) and
                 (f["kind"] == "COMPLETED") == recipe.checks_passed(f["rows"]), "plan_work_invalid_frame_store")
            if extra:
                need(repo.valid_evidence(f["worktree"], cfg["catalog"], cfg["pins"]),
                     "plan_repo_invalid_worktree_receipt")
        previous = f["at_ms"]
    return frames


def read_status(path, expected_revision_sha256=None):
    """Pin a private current plan, show only verified exact receipts; never write."""
    with draft._locked(_absolute(path)) as fd:
        cfg, rec = _current(fd)
        w = cfg["scope"]
        rev = rec["snapshot"]["revision_sha256"]
        need(expected_revision_sha256 in (None, rev), "plan_work_status_revision_changed")
        item, handoff = _read_handoff(fd, cfg, rec)
        frames = _read_frames(fd, handoff, cfg)
        out = {"schema": SCHEMA, "source": SOURCE, "status": "awaiting_visible_card",
               "revision_sha256": rev, "intent_sha256": cfg["intent_sha256"], "goal_id": w["goal_id"],
               "project_id": w["project_id"], "seat": w["seat"], "work_operation_id": w["work_operation_id"],
               "claim_observed": False, "start_observed": False, "terminal_observed": False,
               "receipt_count": 0, "replay_authorized": False,
               "parent6_review": "bound" if "parent6_review" in cfg else "legacy_read_only", **no_effect}
        if repo.is_catalog(cfg["catalog"]):
            out.update(repository_plan=True, base_head=cfg["catalog"]["head"], branch=cfg["catalog"]["branch"],
                       isolated_worktree_edited=None if frames else False, source_checkout_modified=False,
                       requires_reconciliation=bool(frames))
        if item is not None and timed(cfg):
            out.update(owner_picker_required=True, displayed_at_ms=item["offer"]["shown_ms"],
                       owner_click_expires_ms=item["offer"]["expires_ms"])
            if handoff is not None:
                out.update(owner_clicked_at_ms=handoff["owner_clicked_at_ms"],
                           verified_at_ms=handoff["approved_at_ms"],
                           handoff_expires_ms=handoff["expires_ms"])
        if item is not None and item["operation"] is not None:
            out["operation_id"] = item["operation"]["id"]
        try:
            if frames:
                # A receipt is an observed historical fact, not a live grant.
                # The exact bound operation can finish or yield to a successor
                # before status is read. Verify its original receipt prefix in
                # the same saved Goal and ledger, never the new round's state.
                anchors = ledger.receipt_prefix(Path(cfg["goal_path"]), w, frames)
            else:
                # A waiting phase must still describe an actionable scope.
                _scope_live(cfg)
                anchors = []
        except (OSError, ValueError, IEHError):
            if "repository_plan" in out:
                out["requires_reconciliation"] = "operation_id" in out
            return {**out, "status": "reconcile_only" if "operation_id" in out else "scope_unavailable"}
        stopped = _stopped(fd, rec)
        if "operation_id" in out:
            state = "reconcile_only"
            if stopped:
                state = "withdrawn" if not frames and handoff is not None else "reconcile_only"
            elif handoff is not None and not frames:
                state = "approved_waiting_original_worker" if bind.clock_ms() < handoff["expires_ms"] else "expired"
            out.update(status=state, claim_observed=len(anchors) >= 1, start_observed=len(anchors) >= 2,
                       terminal_observed=len(anchors) == 3, receipt_count=len(anchors))
            if len(anchors) >= 2:
                out["started_at_ms"] = anchors[1]["observed_at_ms"]
            if len(anchors) == 3:
                terminal = frames[2]
                out.update(status="completed" if terminal["kind"] == "COMPLETED" else "failed",
                           terminal_at_ms=anchors[2]["observed_at_ms"],
                           result_sha256=sha(canonical(terminal["rows"])),
                           receipt_sha256=[x["evidence_sha256"] for x in anchors])
                if "worktree" in terminal:
                    a = terminal["worktree"]
                    out.update(isolated_worktree_edited=True, diff_sha256=a["diff_sha256"],
                               edited_files=a["edited_files"], worktree_verified_at_completion=True)
        elif item is not None:
            now, limit = bind.clock_ms(), item["offer"]["expires_ms"]
            out["status"] = ("withdrawn" if stopped else "awaiting_owner_choice" if now < limit else
                             "verifying_owner_event" if timed(cfg) and now < limit + bind.VERIFY_MS else "expired")
        if "repository_plan" in out:
            out["requires_reconciliation"] = out["status"] == "reconcile_only"
        return out


def verify_worktree(path, secret, revision, operation):
    """A fresh readback, not a new claim. Never execute projects or reapply."""
    p = _absolute(path)
    with draft._locked(p) as fd:
        cfg, rec = _current(fd, secret)
        state = read_status(p, expected_revision_sha256=revision)
        need(repo.is_catalog(cfg["catalog"]) and state["terminal_observed"]
             and state["operation_id"] == operation, "plan_repo_exact_terminal_required")
        item, h = _read_handoff(fd, cfg, rec)
        _repository_offer(fd, cfg, rec, item)
        historical = _read_frames(fd, h, cfg)[2]["worktree"]
        need(repo.verify(cfg["catalog"], cfg["pins"], historical) == historical, "plan_repo_output_changed")
    return {**state, "worktree_verified_now": True}


def _frame(h, worker_tag, kind, at_ms, witness, rows=None):
    return {"operation_id": h["operation"]["operation_id"], "revision_sha256": h["operation"]["revision_sha256"],
            "scope_sha256": h["scope_sha256"], "intent_sha256": h["intent_sha256"], "kind": kind, "at_ms": at_ms,
            "worker_tag": worker_tag, "witness_sha256": witness, "rows": rows}


def _book(fd, cfg, h, auth, previous, frame):
    # Persist intent first. A crash before/after the external commit cannot
    # generate another authorized worker execution.
    need(frame["at_ms"] < h["expires_ms"], "plan_work_handoff_expired")
    _write_local(fd, FRAMES, {"frames": [*previous, frame]})
    return ledger.append(Path(cfg["goal_path"]), cfg["scope"], *auth, frame, h["expires_ms"])


def _work_guard(fd, expected, *, follow=False):
    cfg, rec = _current(fd)
    _scope_live(cfg)
    item, h = _read_handoff(fd, cfg, rec)
    need(not repo.is_catalog(cfg["catalog"]) or timed(cfg), "plan_repo_new_owner_picker_required")
    need(h is not None and item is not None and h["operation"]["operation_id"] == expected
         and not _stopped(fd, rec) and h["approved_at_ms"] <= bind.clock_ms() < h["expires_ms"],
         "plan_work_current_approval_required")
    _repository_offer(fd, cfg, rec, item)
    frames = _read_frames(fd, h, cfg)
    need(follow or not frames, "plan_work_already_claimed_reconcile_only")
    return cfg, h, frames


class Pipe:
    def __init__(self, child, deadline):
        self.child, self.deadline, self.buf = child, deadline, b""

    def wait(self, read, write):
        rem = self.deadline - time.monotonic()
        if rem <= 0:
            raise TimeoutError
        found = select.select(read, write, [], rem)
        if not found[0] and not found[1]:
            raise TimeoutError

    def send(self, obj):
        stream = self.child.stdin.fileno()
        data = memoryview(canonical(obj) + b"\n")
        need(len(data) <= recipe.MAX_PACKET, "plan_work_child_packet_too_large")
        while data:
            self.wait([], [stream])
            data = data[os.write(stream, data[:4096]):]

    def event(self):
        fd = self.child.stdout.fileno()
        while b"\n" not in self.buf:
            self.wait([fd], [])
            stream = os.read(fd, 4096)
            need(stream, "plan_work_child_exit_without_receipt")
            self.buf += stream
            need(len(self.buf) <= recipe.MAX_REPORT, "plan_work_child_receipt_over_limit")
        raw, self.buf = self.buf.split(b"\n", 1)
        return loads(raw, recipe.MAX_REPORT, "plan_work_invalid_child_receipt")

    def finish(self):
        result = self.child.wait(timeout=max(.001, self.deadline - time.monotonic()))
        need(result == 0 and not self.buf and not self.child.stdout.read(1), "plan_work_unconfirmed_child_result")


def _observed(packet, seed, job, child, old, start, finish):
    need(exact(packet, "frame", "mac") and issha(packet["mac"])
         and hmac.compare_digest(packet["mac"], recipe.sign(packet["frame"], seed)), "plan_work_unverified_child_receipt")
    f = packet["frame"]
    need(exact(f, "job_sha256", "pid", "network_namespace", "kind", "at_ms", "rows")
         and f["job_sha256"] == recipe.work_digest(job) and type(f["pid"]) is int and f["pid"] == child.pid
         and type(f["network_namespace"]) is str and f["network_namespace"] != old
         and small(f["at_ms"], start["at_ms"] if start else finish, min(bind.clock_ms(), job["expires_ms"] - 1)),
         "plan_work_unverified_child_receipt")
    if start is None:
        need(f["kind"] == "STARTED" and f["rows"] is None, "plan_work_unverified_child_start")
    else:
        need(f["network_namespace"] == start["network_namespace"] and f["kind"] in ("COMPLETED", "FAILED")
             and recipe.good_results(job["recipe"], job["pins"], f["rows"])
             and (f["kind"] == "COMPLETED") == recipe.checks_passed(f["rows"]), "plan_work_unverified_child_terminal")
    return f


def work(path, expected, token_file, claim_file):
    p = _absolute(path)
    with draft._locked(p, writing=True) as fd:
        cfg, h, frames = _work_guard(fd, expected)
        goal = Path(cfg["goal_path"])
        c = cfg["catalog"]
        resources = Path(c["path"]) if c else None
        token_path, claim_path = _absolute(token_file), _absolute(claim_file)
        # Do not let the recipe catalog/Plan directory double as bearer storage.
        for path in (token_path, claim_path):
            _separate(p, resources, Path(c["parent"]) if repo.is_catalog(c) else None, path.parent)
        _scope_live(cfg)
        auth = ledger.worker_token(goal, cfg["scope"], token_path, claim_path)
        tag = secrets.token_hex(32)
        mark = _frame(h, tag, "CLAIMED", bind.clock_ms(), sha(canonical([h["operation"], h["scope_sha256"], tag])))
        # Invalid/revoked or wrong exact-ticket credentials fail before any
        # pending state is written (and are checked atomically again on append).
        ledger.check_worker(goal, cfg["scope"], *auth)
        pins, inputs = recipe.prepare_inputs(cfg["catalog"], cfg["recipe"])
        need(pins == cfg["pins"], "plan_work_approved_input_changed_no_execution")
        _book(fd, cfg, h, auth, frames, mark)
    job = {"operation_id": h["operation"]["operation_id"], "revision_sha256": h["operation"]["revision_sha256"],
           "intent_sha256": h["intent_sha256"], "scope_sha256": h["scope_sha256"], "expires_ms": h["expires_ms"],
           "recipe": cfg["recipe"], "pins": cfg["pins"]}
    seed, ns = secrets.token_hex(32), recipe.netns()
    before = bind.clock_ms()
    need(before < h["expires_ms"], "plan_work_handoff_expired")
    # Executable path, command, cwd and environment are entirely host-owned.
    cmd = ["/usr/bin/unshare", "-Urn", "--", sys.executable, "-I", "-B",
           str(Path(recipe.__file__).resolve()), "_isolated_worker"]
    with draft._locked(p, writing=True) as fd:
        live_cfg, live_h, seen_frames = _work_guard(fd, expected, follow=True)
        need(live_cfg == cfg and live_h == h and seen_frames == [mark], "plan_work_claim_state_changed")
        _repository_ready(cfg)
        ledger.check_worker(goal, cfg["scope"], *auth)
        child = subprocess.Popen(cmd, cwd="/", env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 close_fds=True)
    with child:
        pipe = Pipe(child, time.monotonic() + min(WORKER_BUDGET, (h["expires_ms"] - before) / 1000))
        try:
            pipe.send({"job": job, "seed": seed, "parent_netns": ns})
            started = pipe.event()
            seen = _observed(started, seed, job, child, ns, None, before)
            with draft._locked(p, writing=True) as fd:
                live_cfg, live_h, seen_frames = _work_guard(fd, expected, follow=True)
                need(live_cfg == cfg and live_h == h and seen_frames == [mark], "plan_work_claim_state_changed")
                start = _frame(h, tag, "STARTED", seen["at_ms"], sha(canonical(started)))
                _book(fd, cfg, h, auth, [mark], start)
                ledger.check_worker(goal, cfg["scope"], *auth)
                need(bind.clock_ms() < h["expires_ms"], "plan_work_handoff_expired")
                pipe.send({"inputs": inputs})
            observed = pipe.event()
            receipt = _observed(observed, seed, job, child, ns, seen, before)
            pipe.finish()
            with draft._locked(p, writing=True) as fd:
                live_cfg, live_h, seen_frames = _work_guard(fd, expected, follow=True)
                need(live_cfg == cfg and live_h == h and seen_frames == [mark, start], "plan_work_claim_state_changed")
                final = _frame(h, tag, receipt["kind"], receipt["at_ms"], sha(canonical(observed)), receipt["rows"])
                if repo.is_catalog(c):
                    # The child computed only digests. Check live authority
                    # again before the sole write to a fresh private checkout.
                    ledger.check_worker(goal, cfg["scope"], *auth)
                    artifact = repo.materialize(c, cfg["recipe"], cfg["pins"], h["expires_ms"],
                                                lambda: ledger.check_worker(goal, cfg["scope"], *auth))
                    need(repo.verify(c, cfg["pins"], artifact) == artifact, "plan_repo_output_changed")
                    final.update(worktree=artifact, at_ms=bind.clock_ms())
                _book(fd, cfg, h, auth, [mark, start], final)
        finally:
            if child.poll() is None:
                child.kill()
    out = read_status(p)
    return {**out, "executed_by_original_worker": out["terminal_observed"],
            **({"result": receipt["rows"]} if out["terminal_observed"] else {})}


def _stdin():
    return loads(sys.stdin.buffer.read(INPUT_LIMIT + 1), INPUT_LIMIT, "plan_work_invalid_packet")


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--plan-state", required=True, type=Path)
    cli.add_argument("--host-fd", type=int, help="trusted room relay's private ephemeral capability, never for the worker")
    s = cli.add_subparsers(dest="action", required=True)
    init = s.add_parser("draft")
    init.add_argument("--parent-key-fd", type=int, help="original independent seat 6 capability, separate from --host-fd")
    init.add_argument("--external-state", required=True, type=Path)
    init.add_argument("--goal-id", required=True)
    init.add_argument("--work-operation", required=True)
    init.add_argument("--seat", required=True, type=int)
    init.add_argument("--room", required=True)
    init.add_argument("--owner", required=True)
    init.add_argument("--catalog-dir", type=Path)
    init.add_argument("--repository", type=Path, help="trusted Git checkout for an isolated repo-replace-literal Plan")
    init.add_argument("--expect-head", help="exact approved source commit, not a branch or prefix")
    init.add_argument("--worktree-parent", type=Path, help="separate owner-private destination for the new worktree")
    init.add_argument("--input", action="append", default=[], help="host-selected logical catalog name")
    rev = s.add_parser("revise")
    rev.add_argument("--expect", required=True)
    rev.add_argument("--parent-key-fd", type=int, help="original independent seat 6 capability, separate from --host-fd")
    for name in ("show", "register", "approve", "withdraw"):
        s.add_parser(name)
    stat = s.add_parser("status")
    stat.add_argument("--expect")
    inspect = s.add_parser("verify-worktree", allow_abbrev=False)
    inspect.add_argument("--expect", required=True)
    inspect.add_argument("--operation", required=True)
    w = s.add_parser("worker-run")
    w.add_argument("--operation", required=True, help="exact retained Plan operation, not the Goal operation")
    w.add_argument("--token-file", required=True, type=Path)
    w.add_argument("--claim-file", required=True, type=Path)
    hold = s.add_parser("worker-wait", allow_abbrev=False)
    hold.add_argument("--expect", required=True, help="full current revision sha256, fixed before display")
    hold.add_argument("--token-file", required=True, type=Path)
    hold.add_argument("--claim-file", required=True, type=Path)
    hold.add_argument("--seconds", type=int, default=1500)
    a = cli.parse_args()
    try:
        if a.action == "status":
            outcome = read_status(a.plan_state, a.expect)
        elif a.action == "worker-run":
            outcome = work(a.plan_state, a.operation, a.token_file, a.claim_file)
        elif a.action == "worker-wait":
            from ieh_plan_worker_wait import wait
            need(a.host_fd is None, "plan_work_separate_worker_authority_required")
            outcome = wait(a.plan_state, a.expect, a.token_file, a.claim_file, a.seconds,
                           ready=lambda row: print(canonical(row).decode("ascii"), file=sys.stderr, flush=True))
        else:
            need(a.host_fd is not None, "plan_work_trusted_room_authority_required")
            salt = external._bounded_fd(a.host_fd, 65).decode("ascii").removesuffix("\n")
            _cap(salt)
            parent = None
            if a.action in ("draft", "revise"):
                need(type(a.parent_key_fd) is int and a.parent_key_fd >= 3
                     and a.parent_key_fd != a.host_fd, "plan_work_separate_parent6_authority_required")
                parent = external.parent_secret(argparse.Namespace(parent_key_fd=a.parent_key_fd, parent_key_file=None))
            if a.action == "draft":
                outcome = create(a.plan_state, external_state=a.external_state, goal_id=a.goal_id, seat=a.seat,
                                 operation=a.work_operation, room_id=a.room, owner=a.owner,
                                 secret=salt, document=_stdin(), catalog_dir=a.catalog_dir, allowed=a.input,
                                 repository=a.repository, expect_head=a.expect_head, worktree_parent=a.worktree_parent,
                                 parent_authority=parent)
            elif a.action == "verify-worktree":
                outcome = verify_worktree(a.plan_state, salt, a.expect, a.operation)
            elif a.action == "revise":
                outcome = revise(a.plan_state, salt, a.expect, _stdin(), parent_authority=parent)
            elif a.action == "show":
                outcome = show(a.plan_state, salt)
            else:
                outcome = {"register": register, "approve": approve, "withdraw": withdraw}[a.action](
                    a.plan_state, salt, _stdin())
        print(canonical(outcome).decode("ascii"))
        if a.action == "worker-wait" and outcome.get("status") not in ("completed", "failed"):
            return 4
        return 0
    except (IEHError, ValueError, OSError, TimeoutError, subprocess.TimeoutExpired) as exc:
        # No raw packet, paths, owner identities or capabilities reach the output.
        code = str(exc) if isinstance(exc, (IEHError, external.ExternalError, ledger.StateError)) else ""
        if not code or not all(c in "abcdefghijklmnopqrstuvwxyz_0123456789" for c in code):
            code = "plan_work_transport_or_observation_unconfirmed"
        print(canonical({"schema": SCHEMA, "status": "denied_or_unconfirmed", "reason": code,
                         "replay_authorized": False, **no_effect}).decode("ascii"))
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
