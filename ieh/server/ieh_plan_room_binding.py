"""Prepare a once-only Plan handoff *inside* a trusted existing-room host.

No host, CLI, message parser, process or network client is registered here.
The caller's host port is a trusted code boundary, not a user-input schema.
"""
from __future__ import annotations

from copy import deepcopy
import os
import re
import time

from ieh_plan_apply import _read_local, _write_local
from ieh_plan_draft import _locked, _read_state, _view
from ieh_support import IEHError, canonical, exact, issha, sha, small


FILE = "ieh-plan-room-binding.json"
SCHEMA = "ieh.plan-existing-room/v1"
CHOICE = "implement-shown-revision-in-this-room"
ROUTE = "retained-room-no-extra-task-or-charge"
MAX_OFFER_MS = 10 * 60 * 1000
# Only new, explicitly versioned repository reviews use independent clocks.
PICKER_MS = 10 * 60 * 1000
VERIFY_MS = 5 * 60 * 1000
WORK_MS = 5 * 60 * 1000
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z", re.ASCII)
SCOPE = ("room_id", "owner_id", "thread_id", "route")
OFFER = ("card_id", "plan_id", "revision_sha256", "review_sha256", "plan_scope_sha256", "shown_ms", "expires_ms")
SELECTION = ("room_id", "actor_id", "reply_to", "message_id", "choice", "received_ms", "still_actionable")
TERMINAL = ("completed", "failed", "interrupted")


def need(condition, reason):
    if not condition:
        raise IEHError(reason)


def identifier(value):
    return type(value) is str and ID.fullmatch(value) is not None


def clock_ms():
    return time.time_ns() // 1_000_000


def draft_scope(folder, plan_id):
    st = os.fstat(folder)
    return sha(canonical({"schema": SCHEMA, "plan_id": plan_id, "owner": st.st_uid,
                          "device": st.st_dev, "inode": st.st_ino}))


def same_offer(folder, draft, offer):
    need(draft_scope(folder, draft["plan_id"]) == offer["plan_scope_sha256"], "plan_room_original_review_scope_required")
    return (draft["plan_id"] == offer["plan_id"] and draft["revision_sha256"] == offer["revision_sha256"]
            and draft["status"] == "awaiting_confirmation"
            and sha(canonical(draft)) == offer["review_sha256"])


def source_scope(port, room):
    # The port must obtain this from a registered host/workspace, not from Plan
    # text or a normalised JSON block typed by the approving user.
    if port is None:
        return None
    scope = port.existing_room_scope(room)
    if scope is None:
        return None
    need(exact(scope, *SCOPE) and all(identifier(scope[k]) for k in SCOPE[:-1])
         and scope["room_id"] == room and scope["route"] == ROUTE, "plan_room_unverified_destination")
    return deepcopy(scope)


def read(folder, scope):
    record = _read_local(folder, FILE, missing=True)
    if record is None:
        return None
    directory = os.fstat(folder)
    need(exact(record, "scope", "directory", "offer", "operation", "events") and record["scope"] == scope
         and record["directory"] == [directory.st_dev, directory.st_ino], "plan_room_scope_moved_or_changed")
    need(exact(record["offer"], *OFFER) and type(record["events"]) is list and len(record["events"]) <= 2,
         "plan_room_invalid_record")
    need(record["operation"] is not None or not record["events"], "plan_room_invalid_record")
    if record["operation"] is not None:
        old = record["operation"]
        common = ("id", "choice_message_id", "reserved_ms")
        timed = exact(old, *common, "owner_clicked_at_ms")
        need((exact(old, *common) or timed) and issha(old["id"])
             and identifier(old["choice_message_id"]) and type(old["reserved_ms"]) is int
             and old["id"] == operation_id(scope, record["offer"], old["choice_message_id"]),
             "plan_room_invalid_record")
        if timed:
            shown = record["offer"]["shown_ms"]
            clicked = old["owner_clicked_at_ms"]
            need(type(shown) is int and record["offer"]["expires_ms"] == shown + PICKER_MS
                 and small(clicked, shown, shown + PICKER_MS - 1)
                 and small(old["reserved_ms"], clicked, clicked + VERIFY_MS - 1),
                 "plan_room_invalid_picker_timing")
        verified_events(record, record["events"])
    return record


def active(folder):
    doc = _read_state(folder)
    return _view(doc, doc["revisions"][-1])


def review_snapshot(plan_path):
    """The host captures this at display time and does not rebuild it on approval."""
    with _locked(plan_path) as folder:
        shown = active(folder)
        need(shown["status"] == "awaiting_confirmation", "plan_room_revision_not_presented")
        return {"plan_id": shown["plan_id"], "revision_sha256": shown["revision_sha256"],
                "review_sha256": sha(canonical(shown)), "plan_scope_sha256": draft_scope(folder, shown["plan_id"]),
                "draft": shown}


def operation_id(scope, offer, message_id):
    return sha(canonical({"schema": SCHEMA, "scope": scope, "offer": offer, "choice_message_id": message_id}))


def projection(record=None, state=None, *, invoked=False, ack_uncertain=False):
    value = {"schema": SCHEMA, "status": state, "reserved": False, "start_invoked_now": invoked,
             "start_observed": False, "redispatch_enabled": False, "new_chat_requested": False,
             "charge_requested": False}
    if record is None:
        return value
    if record["operation"]:
        value.update(operation_id=record["operation"]["id"], reserved=True,
                     status=state or ("start_observed_no_terminal" if record["events"] else "reconcile_only"),
                     start_observed=bool(record["events"]))
        if len(record["events"]) == 2:
            value.update(status=record["events"][-1]["phase"], exact_result=deepcopy(record["events"][-1]["result"]))
    if ack_uncertain:
        value["delivery_ack_uncertain"] = True
    return value


def bind_visible_offer(plan_path, port, *, room_id, card_id):
    """Pin a visible review; no work or authority is created here.

    The port must match the actual displayed review bytes and reported
    outgoing message ID (not infer that a generated message was sent).
    """
    if (scope := source_scope(port, room_id)) is None:
        return projection(state="host_unavailable")
    offer = port.read_presented_plan(deepcopy(scope), card_id)
    now = clock_ms()
    need(exact(offer, *OFFER) and identifier(card_id) and offer["card_id"] == card_id and identifier(offer["plan_id"])
         and issha(offer["revision_sha256"]) and issha(offer["review_sha256"]) and issha(offer["plan_scope_sha256"])
         and small(offer["shown_ms"], 1, now) and small(offer["expires_ms"], now + 1, offer["shown_ms"] + MAX_OFFER_MS),
         "plan_room_missing_exact_live_visible_review")
    with _locked(plan_path, writing=True) as folder:
        need(same_offer(folder, active(folder), offer), "plan_room_revision_stale_or_not_presented")
        old = read(folder, scope)
        if old is not None:
            if old["offer"] == offer:
                return projection(old, state=None if old["operation"] else "awaiting_owner_choice")
            need(old["operation"] is None, "plan_room_prior_operation_must_be_reconciled")
            need(old["offer"]["card_id"] != card_id and old["offer"]["shown_ms"] <= offer["shown_ms"],
                 "plan_room_review_not_new")
        st = os.fstat(folder)
        record = {"scope": scope, "directory": [st.st_dev, st.st_ino], "offer": offer, "operation": None, "events": []}
        _write_local(folder, FILE, record)
    return projection(state="awaiting_owner_choice")


def expected_receipt(record):
    scope, offer = record["scope"], record["offer"]
    return {"operation_id": record["operation"]["id"], "room_id": scope["room_id"], "thread_id": scope["thread_id"],
            "plan_id": offer["plan_id"], "revision_sha256": offer["revision_sha256"]}


def verified_events(record, events):
    expected = expected_receipt(record)
    need(type(events) is list and len(events) <= 2, "plan_room_unverified_host_receipt")
    previous_turn = None
    for i, event in enumerate(events):
        need(exact(event, *expected, "turn_id", "phase", "result") and all(event[k] == v for k, v in expected.items())
             and identifier(event["turn_id"]) and (i == 0 or event["turn_id"] == previous_turn)
             and ((i == 0 and event["phase"] == "started" and event["result"] is None)
                  or (i == 1 and event["phase"] in TERMINAL and valid_result(event["result"]))),
             "plan_room_unverified_host_receipt")
        previous_turn = event["turn_id"]


def valid_result(result):
    return (exact(result, "summary", "artifact_sha256") and type(result["summary"]) is str
            and 0 < len(canonical(result["summary"])) <= 2600 and issha(result["artifact_sha256"]))


def apply_owner_reply(plan_path, port, *, room_id, card_id, message_id, verified_picker=False):
    """Consume an authenticated same-room, same-card owner choice once.

    The host port verifies provenance/currentness and alone starts the
    implementation. It must never open a new task or interpret the payload as
    shell commands, must meet its own confirmations, and must return promptly.
    """
    if (scope := source_scope(port, room_id)) is None:
        return projection(state="host_unavailable")
    if not identifier(card_id) or not identifier(message_id):
        raise IEHError("plan_room_invalid_message_reference")
    event = port.read_owner_choice(deepcopy(scope), card_id, message_id)
    with _locked(plan_path, writing=True) as folder:
        record = read(folder, scope)
        need(record is not None and record["offer"]["card_id"] == card_id, "plan_room_no_matching_review_card")
        offer = record["offer"]
        draft = active(folder)
        need(same_offer(folder, draft, offer), "plan_room_revision_stale_or_not_presented")
        need(exact(event, *SELECTION) and event["room_id"] == room_id and event["actor_id"] == scope["owner_id"]
             and event["reply_to"] == card_id and event["message_id"] == message_id and message_id != card_id
             and event["choice"] == CHOICE and event["still_actionable"] is True
             and small(event["received_ms"], offer["shown_ms"], min(clock_ms(), offer["expires_ms"] - 1)),
             "plan_room_no_exact_owner_choice")
        existing = record["operation"]
        if existing is not None:
            need(not verified_picker and existing["choice_message_id"] == message_id, "plan_room_already_reserved")
            return projection(record)
        now = clock_ms()
        clicked = event["received_ms"]
        if verified_picker:
            need(offer["expires_ms"] == offer["shown_ms"] + PICKER_MS, "plan_room_new_picker_offer_required")
        # A verified pre-deadline click may reach the relay late. Its bound
        # never moves on retries; a legacy review keeps the original deadline.
        limit = clicked + VERIFY_MS if verified_picker else offer["expires_ms"]
        need(clicked <= now < limit, "plan_room_choice_expired")
        record["operation"] = {"id": operation_id(scope, offer, message_id),
                               "choice_message_id": message_id, "reserved_ms": now}
        if verified_picker:
            record["operation"]["owner_clicked_at_ms"] = clicked
        _write_local(folder, FILE, record)
        if clock_ms() >= limit:
            return {**projection(record), "reason": "choice_expired_after_reservation_no_launch"}
        # Enter only one bounded host call, keeping this exact revision locked.
        # A failure even before receipt must reconcile, never attempt another send.
        approved = {"card_id": card_id, "choice_message_id": message_id, "review_sha256": offer["review_sha256"],
                    "not_after_ms": limit}
        try:
            accepted = port.start_existing_once(deepcopy(scope), expected_receipt(record), deepcopy(draft), approved)
        except (OSError, TimeoutError):
            return projection(record, invoked=True, ack_uncertain=True)
        if accepted is False:
            return {**projection(record, invoked=True), "reason": "host_refused_before_dispatch"}
        return projection(record, invoked=True)


def room_progress(plan_path, port, *, room_id, card_id):
    """Recover the operation ID and last witnessed state without dispatch."""
    if (scope := source_scope(port, room_id)) is None:
        return projection(state="host_unavailable")
    with _locked(plan_path) as folder:
        record = read(folder, scope)
        need(record is not None and record["offer"]["card_id"] == card_id, "plan_room_no_matching_review_card")
        return projection(record, state=None if record["operation"] else "awaiting_owner_choice")


def reconcile_existing(plan_path, port, *, room_id, card_id, operation):
    """Read only attested events for the previously reserved exact operation."""
    if (scope := source_scope(port, room_id)) is None:
        return projection(state="host_unavailable")
    with _locked(plan_path, writing=True) as folder:
        record = read(folder, scope)
        need(record is not None and record["offer"]["card_id"] == card_id and record["operation"] is not None
             and record["operation"]["id"] == operation, "plan_room_no_original_operation")
        # There is no dispatch in this path, even when the host has no receipt.
        events = port.lookup_existing_events(deepcopy(scope), expected_receipt(record))
        if events is None:
            return projection(record)
        verified_events(record, events)
        need(events[:len(record["events"])] == record["events"], "plan_room_conflicting_or_missing_receipt")
        if events != record["events"]:
            record["events"] = deepcopy(events)
            _write_local(folder, FILE, record)
        return projection(record)
