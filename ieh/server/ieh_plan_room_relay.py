"""Thin, fail-closed relay from a trusted existing Dot room to external Plan.

It does not send a card, read messages, start a worker or register a host.
Only the trusted root holding the Plan capability can relay verified facts.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import ieh_parent6_external as external
import ieh_plan_dot_root as room
import ieh_plan_draft as draft
import ieh_plan_room_binding as bind
import ieh_plan_work as work
from ieh_plan_apply import _read_local, _write_local
from ieh_support import IEHError, canonical, exact, issha, loads, sha, small

SCHEMA = "ieh.plan-room-relay/v1"
FILE = "ieh-plan-room-relay.json"
CHANNEL = "chatgpt"
ROUTE = ("delivery_channel", "room_id", "message_id")
RECORD = ("channel", "room_id", "message_id", "author_id", "reply_to_message_id",
          "created_at", "text", "selection", "unchanged_and_visible")
NO_EFFECT = {"native_host_connected": False, "message_sent": False,
             "message_read_by_relay": False, "worker_started_by_relay": False,
             "new_task_created": False}
need = bind.need


def _current(fd, revision, secret=None):
    cfg, rec = work._current(fd, secret)
    need(issha(revision) and rec["snapshot"]["revision_sha256"] == revision,
         "plan_relay_exact_current_revision_required")
    return cfg, rec


def _question(rec):
    card = room.output_question(rec["snapshot"])
    return {"destination": {"room_id": rec["room_id"]}, "question": card["question"], "options": card["options"]}


def _ticket(rec, instant):
    # No raw room ID, author ID or question is duplicated in the relay journal.
    context = sha(canonical([rec["snapshot"]["plan_scope_sha256"], rec["owner_id"], _question(rec)]))
    core = {"schema": SCHEMA, "revision_sha256": rec["snapshot"]["revision_sha256"],
            "presentation_context_sha256": context, "prepared_at_ms": instant}
    return {**core, "presentation_sha256": sha(canonical(core)), "accepted_offer_sha256": None,
            "canonical_reply_ref_sha256": None}


def _prepared(fd, rec):
    saved = _read_local(fd, FILE, missing=True)
    if saved is None:
        return None
    need(exact(saved, "schema", "revision_sha256", "presentation_context_sha256",
               "prepared_at_ms", "presentation_sha256", "accepted_offer_sha256", "canonical_reply_ref_sha256")
         and saved["schema"] == SCHEMA and issha(saved["revision_sha256"])
         and issha(saved["presentation_sha256"]) and issha(saved["presentation_context_sha256"])
         and (saved["accepted_offer_sha256"] is None or issha(saved["accepted_offer_sha256"]))
         and (saved["canonical_reply_ref_sha256"] is None or
              (issha(saved["accepted_offer_sha256"]) and issha(saved["canonical_reply_ref_sha256"])))
         and small(saved["prepared_at_ms"], 1, bind.clock_ms()), "plan_relay_invalid_presentation_record")
    if saved["revision_sha256"] != rec["snapshot"]["revision_sha256"]:
        return None
    need({**saved, "accepted_offer_sha256": None, "canonical_reply_ref_sha256": None}
         == _ticket(rec, saved["prepared_at_ms"]), "plan_relay_presentation_scope_changed")
    return saved


def _sealed(prepared, offer):
    return sha(canonical([SCHEMA, "visible-offer", prepared["presentation_sha256"], offer["offer"]]))


def _display_observed(prepared, item):
    return (prepared is not None and item is not None
            and prepared["accepted_offer_sha256"] == _sealed(prepared, item))


def prepare(path, revision, secret, verified_room):
    """Reserve one exact question for the host; never publish it here."""
    p = work._absolute(path)
    with draft._locked(p, writing=True) as fd:
        cfg, rec = _current(fd, revision, secret)
        need(verified_room == {"channel": CHANNEL, "room_id": rec["room_id"],
                               "owner_id": rec["owner_id"], "direct_owner_room": True}
             and verified_room["direct_owner_room"] is True, "plan_relay_verified_private_owner_room_required")
        work._scope_live(cfg)
        work._repository_ready(cfg)
        need(rec["ack"] is None, "plan_relay_current_card_already_registered")
        need(_prepared(fd, rec) is None, "plan_relay_question_already_prepared_do_not_resend")
        prepared = _ticket(rec, bind.clock_ms())
        _write_local(fd, FILE, prepared)
        return {"schema": SCHEMA, "phase": "prepared_not_displayed",
                "revision_sha256": revision, "presentation_sha256": prepared["presentation_sha256"],
                "question_args": _question(rec), **NO_EFFECT}


def _ref_ok(value):
    return type(value) is str and 0 < len(value) <= 512 and value.isprintable()


def _ref_digest(marker, ref):
    return sha(canonical([SCHEMA, "bound-canonical-reply-reference", marker, ref]))


def _confirm_display(rec, prepared, packet, *, offer_ms):
    keys = ("presentation_sha256", "submitted_question", "receipt")
    need(prepared is not None and (exact(packet, *keys) or exact(packet, *keys, "verified_card_context"))
         and packet["presentation_sha256"] == prepared["presentation_sha256"]
         and packet["submitted_question"] == _question(rec), "plan_relay_exact_submitted_question_required")
    a = packet["receipt"]
    need(exact(a, "channel", "room_id", "message_id", "created_at", "status")
         and a["channel"] == CHANNEL and a["room_id"] == rec["room_id"] and a["status"] == "accepted"
         and bind.identifier(a["message_id"]), "plan_relay_accepted_same_room_card_required")
    now, seen = bind.clock_ms(), room.ms(a["created_at"])
    need(prepared["prepared_at_ms"] <= seen <= now < seen + offer_ms
         and seen < prepared["prepared_at_ms"] + room.TTL_MS, "plan_relay_card_outside_current_window")
    shown = {"message_id": a["message_id"], "shown_ms": seen}
    need(rec["ack"] in (None, shown), "plan_relay_other_card_already_registered")
    ref = None
    if "verified_card_context" in packet:
        ctx = packet["verified_card_context"]
        need(exact(ctx, "accepted_card_message_id", "canonical_reply_reference")
             and ctx["accepted_card_message_id"] == a["message_id"] and _ref_ok(ctx["canonical_reply_reference"]),
             "plan_relay_exact_current_card_reference_required")
        ref = ctx["canonical_reply_reference"]
    return shown, ref


def register(path, revision, secret, packet):
    """Bind only an exact, verified accepted send. No work on display."""
    p = work._absolute(path)
    with draft._locked(p) as fd:
        cfg, rec = _current(fd, revision, secret)
        work._scope_live(cfg)
        prepared = _prepared(fd, rec)
        offer_ms = bind.PICKER_MS if work.timed(cfg) else room.TTL_MS
        need(not work.repo.is_catalog(cfg["catalog"]) or work.timed(cfg), "plan_repo_new_owner_picker_required")
        ack, ref = _confirm_display(rec, prepared, packet, offer_ms=offer_ms)
    current = {**rec, "ack": ack}
    # Bind/validate the actual visible offer *before* persisting its ACK. An
    # old/mismatched card must not poison the new revision with a false ACK.
    port = room.BoundRootPort(p, current, offer_ms=offer_ms)
    bind.bind_visible_offer(p, port, room_id=rec["room_id"], card_id=ack["message_id"])
    with draft._locked(p, writing=True) as fd:
        cfg, latest = _current(fd, revision, secret)
        work._scope_live(cfg)
        live = _prepared(fd, latest)
        need(latest in (rec, current) and live is not None
             and live["presentation_sha256"] == prepared["presentation_sha256"], "plan_relay_review_changed_before_ack")
        offer = bind.read(fd, room.root_scope(current))
        need(offer is not None and bind.same_offer(fd, current["snapshot"]["draft"], offer["offer"])
             and offer["offer"]["card_id"] == ack["message_id"]
             and offer["offer"]["shown_ms"] == ack["shown_ms"], "plan_relay_exact_card_not_bound")
        marker = _sealed(live, offer)
        need(live["accepted_offer_sha256"] in (None, marker), "plan_relay_conflicting_display_receipt")
        ref_sha = live["canonical_reply_ref_sha256"]
        if ref is not None:
            actual = _ref_digest(marker, ref)
            need(ref_sha in (None, actual), "plan_relay_conflicting_card_reply_reference")
            ref_sha = actual
        if latest["ack"] is None:
            _write_local(fd, room.CONFIG, current)
        sealed = {**live, "accepted_offer_sha256": marker, "canonical_reply_ref_sha256": ref_sha}
        if sealed != live:
            _write_local(fd, FILE, sealed)
    return status(p, revision)


def _read_args(rec, delivery):
    ack = rec["ack"]
    need(ack is not None and exact(delivery, *ROUTE) and delivery["delivery_channel"] == CHANNEL
         and delivery["room_id"] == rec["room_id"] and bind.identifier(delivery["message_id"])
         and delivery["message_id"] != ack["message_id"], "plan_relay_current_same_room_message_required")
    return {"room_id": rec["room_id"], "message_id": delivery["message_id"], "before": 0, "after": 0}


def _lookup(fd, cfg, rec, delivery):
    prepared = _prepared(fd, rec)
    offer, handoff = work._read_handoff(fd, cfg, rec)
    need(not work.repo.is_catalog(cfg["catalog"]) or work.timed(cfg), "plan_repo_new_owner_picker_required")
    need(_display_observed(prepared, offer), "plan_relay_current_live_card_required")
    limit = offer["offer"]["expires_ms"]
    if work.timed(cfg):
        # Waiting after click expiry only admits readback of an earlier
        # event, never a new grant. Preserve the ability to withdraw it.
        limit = (handoff["expires_ms"] if handoff is not None else limit + bind.VERIFY_MS)
    need(offer["offer"]["shown_ms"] <= bind.clock_ms() < limit,
         "plan_relay_current_live_card_required")
    args = _read_args(rec, delivery)
    digest = sha(canonical([SCHEMA, prepared["presentation_sha256"], offer["offer"], args]))
    return {"read_args": args, "lookup_sha256": digest}


def lookup(path, revision, secret, delivery):
    """For the current incoming event only; never searches or reads history."""
    with draft._locked(work._absolute(path)) as fd:
        cfg, rec = _current(fd, revision, secret)
        work._scope_live(cfg)
        return {"schema": SCHEMA, "phase": "exact_current_message_verification_needed",
                "revision_sha256": revision, **_lookup(fd, cfg, rec, delivery), **NO_EFFECT}


def _decision(rec, lookup_result, packet, *, picker=False, revoke_until=None):
    need(packet["lookup_sha256"] == lookup_result["lookup_sha256"], "plan_relay_exact_lookup_required")
    found = packet["observed"]
    need(exact(found, "message", "before", "after", "partial") and found["partial"] is False
         and found["before"] == [] and found["after"] == [], "plan_relay_exact_one_message_receipt_required")
    observed = found["message"]
    need(exact(observed, *RECORD) and observed["unchanged_and_visible"] is True,
         "plan_relay_current_message_data_incomplete")
    need(observed["channel"] == CHANNEL and observed["room_id"] == rec["room_id"]
         and observed["message_id"] == lookup_result["read_args"]["message_id"]
         and observed["author_id"] == rec["owner_id"]
         and observed["reply_to_message_id"] == rec["ack"]["message_id"],
         "plan_relay_same_owner_room_and_card_required")
    t = room.ms(observed["created_at"])
    shown = rec["ack"]["shown_ms"]
    now = bind.clock_ms()
    labels = (room.LABEL, room.DECLINE)
    text, selection = observed["text"], observed["selection"]
    if picker:
        need(selection is not None, "plan_repo_verified_picker_required")
        if text == room.DECLINE and revoke_until is not None:
            need(shown <= t <= now < revoke_until, "plan_relay_late_withdrawal")
        else:
            need(shown <= t < shown + bind.PICKER_MS and t <= now < t + bind.VERIFY_MS,
                 "plan_relay_choice_outside_current_window")
    else:
        need(shown <= t <= now < shown + room.TTL_MS, "plan_relay_choice_outside_current_window")
    need(text in labels and (selection is None or (exact(selection, "index", "label")
         and type(selection["index"]) is int and selection == {"index": labels.index(text), "label": text})),
         "plan_relay_explicit_current_card_choice_required")
    if text == room.LABEL:
        need(packet["current_and_unwithdrawn"] is True, "plan_relay_current_unwithdrawn_approval_not_verified")
    else:
        # A verified explicit same-card decline is a fence, never approval.
        need(type(packet["current_and_unwithdrawn"]) is bool, "plan_relay_current_decline_not_verified")
    verified = {"delivery": {"delivery_channel": CHANNEL, "room_id": observed["room_id"],
                "message_id": observed["message_id"], "reply_to_message_id": observed["reply_to_message_id"],
                "author_id": observed["author_id"]}, "selection": selection, "text": text,
                "current_and_unwithdrawn": True}
    return text, {"revision_sha256": rec["snapshot"]["revision_sha256"], "verified_reply": verified}


def _chatgpt_record(rec, prepared, request, packet, *, picker=False):
    """Use only fields verified in exact read_messages data.

    Where the connector provides no stable original-card mapping, or the root
    cannot verify live/unmodified owner intent, this route is unavailable.
    """
    props = packet["verified_context"]
    need(exact(props, "unchanged_and_visible", "current_and_unwithdrawn")
         and props["unchanged_and_visible"] is True, "plan_relay_current_source_facts_missing")
    need(issha(prepared["canonical_reply_ref_sha256"]), "plan_relay_canonical_current_card_reference_required")
    result = packet["read_result"]
    need(type(result) is dict and {"room_id", "message", "before", "after", "partial"} <= result.keys()
         and result["room_id"] == rec["room_id"] and result["partial"] is False
         and result["before"] == [] and result["after"] == [], "plan_relay_exact_one_message_receipt_required")
    raw = result["message"]
    need(type(raw) is dict and {"channel", "author", "author_id", "message_id", "reply_to_id",
                               "sent_at", "content", "deleted_at"} <= raw.keys()
         and raw["author"] == "user" and raw["author_id"] == rec["owner_id"] and raw["channel"] == CHANNEL
         and raw["message_id"] == request["read_args"]["message_id"] and raw["deleted_at"] is None
         and type(raw["sent_at"]) is str and type(raw["content"]) is str,
         "plan_relay_current_message_data_incomplete")
    # The connector returns a canonical parent reference, not necessarily the
    # bare accepted-message ID. DO NOT derive one from the other or permit a
    # match against either. The trusted host must obtain their linkage.
    need(_ref_ok(raw["reply_to_id"]) and _ref_digest(prepared["accepted_offer_sha256"], raw["reply_to_id"])
         == prepared["canonical_reply_ref_sha256"], "plan_relay_same_owner_room_and_card_required")
    selection = None
    if picker:
        index = raw.get("selection")
        need(type(index) is int and index in (0, 1), "plan_repo_verified_picker_required")
        selection = {"index": index, "label": (room.LABEL, room.DECLINE)[index]}
    return {"delivery": packet["delivery"], "lookup_sha256": packet["lookup_sha256"],
            "current_and_unwithdrawn": props["current_and_unwithdrawn"],
            "observed": {"before": [], "after": [], "partial": False, "message": {
                "channel": raw["channel"], "room_id": result["room_id"], "author_id": raw["author_id"],
                "message_id": raw["message_id"], "reply_to_message_id": rec["ack"]["message_id"],
                "created_at": raw["sent_at"], "text": raw["content"], "selection": selection,
                "unchanged_and_visible": props["unchanged_and_visible"],
            }}}


def _invalidate(fd, cfg, rec, delivery, request, packet):
    """Fence a verified changed/deleted *earlier approval*, never a new one."""
    need(work.timed(cfg) and exact(packet, "delivery", "lookup_sha256", "reason")
         and packet["reason"] in ("deleted", "withdrawn", "edited", "superseded")
         and packet["lookup_sha256"] == request["lookup_sha256"],
         "plan_relay_exact_invalidation_required")
    item, h = work._read_handoff(fd, cfg, rec)
    need(h is not None and item["operation"]["choice_message_id"] == delivery["message_id"],
         "plan_relay_prior_approval_required")
    frames = work._read_frames(fd, h, cfg)
    need(len(frames) < 3, "plan_relay_terminal_reconcile_only")
    if not work._stopped(fd, rec):
        _write_local(fd, work.STOP, {"revision_sha256": rec["snapshot"]["revision_sha256"],
                                    "card_id": rec["ack"]["message_id"]})


def invalidate(path, revision, secret, packet):
    """A trusted root can close an exact outstanding handoff after re-reading it."""
    p = work._absolute(path)
    with draft._locked(p, writing=True) as fd:
        cfg, rec = _current(fd, revision, secret)
        work._scope_live(cfg)
        need(exact(packet, "delivery", "lookup_sha256", "reason"), "plan_relay_exact_invalidation_required")
        request = _lookup(fd, cfg, rec, packet["delivery"])
        _invalidate(fd, cfg, rec, packet["delivery"], request, packet)
    return status(p, revision)


def _negative_readback(rec, prepared, request, packet, chatgpt):
    """Reject a changed original decision and fence a pending run if matched."""
    key = "read_result" if chatgpt else "observed"
    row = packet[key]
    if not (type(row) is dict and row.get("partial") is False and row.get("before") == []
            and row.get("after") == [] and type(row.get("message")) is dict):
        return None
    m = row["message"]
    if not (m.get("channel") == CHANNEL and m.get("author_id") == rec["owner_id"]
            and m.get("message_id") == request["read_args"]["message_id"]):
        return None
    if chatgpt:
        ctx = packet["verified_context"]
        ref = m.get("reply_to_id")
        if not (type(ctx) is dict and row.get("room_id") == rec["room_id"] and m.get("author") == "user"
                and _ref_ok(ref) and _ref_digest(prepared["accepted_offer_sha256"], ref)
                == prepared["canonical_reply_ref_sha256"]):
            return None
        if m.get("deleted_at") is not None:
            return "deleted"
        visible = ctx.get("unchanged_and_visible")
        current = ctx.get("current_and_unwithdrawn")
    else:
        if m.get("room_id") != rec["room_id"] or m.get("reply_to_message_id") != rec["ack"]["message_id"]:
            return None
        visible, current = m.get("unchanged_and_visible"), packet.get("current_and_unwithdrawn")
    return "edited" if visible is False else "withdrawn" if current is False else None


def receive(path, revision, secret, packet, *, chatgpt_readback=False):
    """Translate checked event facts into a once-only handoff, never a launch."""
    p = work._absolute(path)
    with draft._locked(p, writing=True) as fd:
        cfg, rec = _current(fd, revision, secret)
        work._scope_live(cfg)
        fields = (("delivery", "lookup_sha256", "read_result", "verified_context") if chatgpt_readback else
                  ("delivery", "lookup_sha256", "observed", "current_and_unwithdrawn"))
        need(exact(packet, *fields), "plan_relay_exact_verified_delivery_required")
        found = _lookup(fd, cfg, rec, packet["delivery"])
        picker = work.timed(cfg)
        item, handoff = work._read_handoff(fd, cfg, rec)
        if picker and handoff is not None and item["operation"]["choice_message_id"] == packet["delivery"]["message_id"]:
            reason = _negative_readback(rec, _prepared(fd, rec), found, packet, chatgpt_readback)
            if reason:
                invalid = {k: packet[k] for k in ("delivery", "lookup_sha256")}
                _invalidate(fd, cfg, rec, packet["delivery"], found, {**invalid, "reason": reason})
                raise IEHError("plan_relay_prior_approval_invalidated")
        if chatgpt_readback:
            packet = _chatgpt_record(rec, _prepared(fd, rec), found, packet, picker=picker)
        choice, forwarded = _decision(rec, found, packet, picker=picker,
                                      revoke_until=handoff["expires_ms"] if handoff else None)
        clicked = room.ms(packet["observed"]["message"]["created_at"]) if picker else None
    if choice == room.LABEL:
        work.approve(p, secret, forwarded, via_relay=True, clicked_at_ms=clicked)
    else:
        work.withdraw(p, secret, forwarded)
    return status(p, revision)


def status(path, revision):
    """Redacted, read-only phases; claims and starts come only from the Goal ledger."""
    p = work._absolute(path)
    with draft._locked(p) as fd:
        cfg, rec = _current(fd, revision)
        ready = _prepared(fd, rec)
        item, handoff = work._read_handoff(fd, cfg, rec)
        s = work.read_status(p, expected_revision_sha256=revision)
        display = _display_observed(ready, item)
        approval = display and handoff is not None
    if item is not None and not display:
        return {"schema": SCHEMA, "source": s["source"], "phase": "display_not_verified_by_this_relay",
                "revision_sha256": revision, "display_observed": False, "approval_recorded": False,
                "claim_observed": False, "start_observed": False, "terminal_observed": False, "receipt_count": 0,
                **NO_EFFECT}
    state = s["status"]
    if state == "awaiting_visible_card":
        phase = "prepared_not_displayed" if ready else "not_prepared"
    elif state == "awaiting_owner_choice":
        phase = "displayed_waiting_owner"
    elif state == "reconcile_only" and s["start_observed"]:
        phase = "started_terminal_unconfirmed"
    elif state == "reconcile_only" and s["claim_observed"]:
        phase = "claimed_start_unconfirmed"
    else:
        phase = state
    return {"schema": SCHEMA, "source": s["source"], "phase": phase, "revision_sha256": revision,
            "display_observed": display, "approval_recorded": approval,
            "claim_observed": s["claim_observed"], "start_observed": s["start_observed"],
            "terminal_observed": s["terminal_observed"], "receipt_count": s["receipt_count"],
            **{k: s[k] for k in ("operation_id", "work_operation_id", "started_at_ms", "terminal_at_ms",
                                 "repository_plan", "base_head", "branch", "diff_sha256", "edited_files",
                                 "isolated_worktree_edited", "worktree_verified_at_completion",
                                 "requires_reconciliation", "owner_picker_required", "displayed_at_ms",
                                 "owner_click_expires_ms", "owner_clicked_at_ms", "verified_at_ms",
                                 "handoff_expires_ms") if k in s},
            **NO_EFFECT}


def main():
    cli = argparse.ArgumentParser(prog="ieh-plan-room-relay", description=__doc__, allow_abbrev=False)
    cli.add_argument("--plan-state", required=True, type=Path)
    cli.add_argument("--expect", required=True, help="full sha256 of the single current Plan revision")
    cli.add_argument("--host-fd", type=int, help="trusted root's inherited private capability")
    actions = cli.add_subparsers(dest="action", required=True)
    for action in ("prepare", "register", "lookup-decision", "receive", "receive-chatgpt", "invalidate", "status"):
        actions.add_parser(action, allow_abbrev=False)
    args = cli.parse_args()
    try:
        if args.action == "status":
            out = status(args.plan_state, args.expect)
        else:
            need(args.host_fd is not None, "plan_relay_trusted_host_fd_required")
            secret = external._bounded_fd(args.host_fd, 65).decode("ascii").removesuffix("\n")
            work._cap(secret)
            packet = loads(sys.stdin.buffer.read(work.INPUT_LIMIT + 1), work.INPUT_LIMIT, "plan_relay_invalid_packet")
            if args.action == "receive-chatgpt":
                out = receive(args.plan_state, args.expect, secret, packet, chatgpt_readback=True)
            else:
                fn = {"prepare": prepare, "register": register, "lookup-decision": lookup,
                      "receive": receive, "invalidate": invalidate}[args.action]
                out = fn(args.plan_state, args.expect, secret, packet)
        code = 0
    except (IEHError, OSError, ValueError) as exc:
        reason = str(exc) if isinstance(exc, (IEHError, external.ExternalError, work.ledger.StateError)) else ""
        if not reason or not all(c in "abcdefghijklmnopqrstuvwxyz_0123456789" for c in reason):
            reason = "plan_relay_source_or_scope_unavailable"
        out = {"schema": SCHEMA, "phase": "denied_or_unconfirmed", "reason": reason, **NO_EFFECT}
        code = 4
    print(canonical(out).decode("ascii"))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
