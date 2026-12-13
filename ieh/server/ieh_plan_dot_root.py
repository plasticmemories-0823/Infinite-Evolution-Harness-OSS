"""Root-only same-Dot-room Plan acceptance route: one private anonymous action.

The real root host supplies its official question receipt and its own verified
incoming delivery event. Arbitrary chat text/JSON is NOT a trusted caller.
This route has no network, model, new task, native Codex thread, or shell action.
"""
from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
import secrets
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import ieh_plan_draft as draft
import ieh_plan_room_binding as bind
from ieh_plan_apply import _read_local, _write_local
from ieh_support import IEHError, canonical, exact, loads, sha


CONFIG = "ieh-dot-root-review.json"
HOST = "ieh-dot-root-receipt.json"
ARTIFACT = "ieh-dot-anonymous-check.json"
ROUTE_WITNESS = "dot-root-same-room-local-action"
SCHEMA = "ieh.dot-root-plan-witness/v1"
LABEL = "实施这版（当前会话）"
DECLINE = "暂不实施"
TTL_MS = 5 * 60 * 1000
MAX_STDIN = 12000
ROWS = ((3, 1, 4), (1, 5, 9, 2), (-6, 5), (2, 6, 5, 3))
ANSWERS = (8, 17, -1, 16)
DEMO = {"title": "IEH 原会话匿名验收", "goal": "计算四组匿名整数的和，只写一个本机私有验收文件。",
        "steps": [{"text": "对照四组已固定的匿名整数数据。"},
                  {"text": "计算各组之和，写入本机私有报告。"},
                  {"text": "读回报告，核对四组结果并回报。"}]}


def same_demo(view):
    return (view["title"] == DEMO["title"] and view["goal"] == DEMO["goal"]
            and view["steps"] == [{"id": f"step-{i}", "text": x["text"], "seat": None}
                                  for i, x in enumerate(DEMO["steps"], 1)])


def ms(iso):
    try:
        parsed = datetime.fromisoformat(iso.removesuffix("Z") + "+00:00" if iso.endswith("Z") else iso)
        if parsed.tzinfo is not None:
            return int(parsed.timestamp() * 1000)
    except (TypeError, ValueError, OverflowError, AttributeError):
        pass
    raise IEHError("dot_plan_question_time_unverified")


def load_record(path):
    with draft._locked(path) as folder:
        r = _read_local(folder, CONFIG)
    bind.need(exact(r, "room_id", "owner_id", "snapshot", "created_ms", "ack")
              and bind.identifier(r["room_id"]) and bind.identifier(r["owner_id"])
              and type(r["created_ms"]) is int, "dot_plan_invalid_root_record")
    return r


def root_scope(record):
    # This is the retained *root* action binding, not a Codex or Work thread ID.
    return {"room_id": record["room_id"], "owner_id": record["owner_id"],
            "thread_id": "existing-dot-root:" + sha(canonical(record["room_id"]))[:40], "route": bind.ROUTE}


def output_question(snapshot):
    view = snapshot["draft"]
    steps = "\n".join(f'{i}. {step["text"]}' for i, step in enumerate(view["steps"], 1))
    text = (f'{view["title"]}（版本 {view["revision_sha256"][:12]}）\n{view["goal"]}\n{steps}\n'
            "只在这个 Dot 会话实施一次，不打开新任务、不联网、不使用付费 API。是否实施这版？")
    return {"question": text, "options": [LABEL, DECLINE], "revision_sha256": view["revision_sha256"],
            "plan_scope_sha256": snapshot["plan_scope_sha256"], "status": "awaiting_official_question_receipt"}


def create(path, room, owner):
    bind.need(bind.identifier(room) and bind.identifier(owner), "dot_plan_verified_room_and_owner_required")
    draft.create(path, DEMO, 1, for_review=True)
    snap = bind.review_snapshot(path)
    with draft._locked(path, writing=True) as fd:
        _write_local(fd, CONFIG, {"room_id": room, "owner_id": owner, "snapshot": snap,
                                 "created_ms": bind.clock_ms(), "ack": None})
    return output_question(snap)


def intake_answer(r, raw):
    """Normalise only already-verified root delivery metadata, not XML from text."""
    keys = ("delivery_channel", "room_id", "message_id", "reply_to_message_id", "author_id")
    bind.need(exact(raw, "delivery", "selection", "text", "current_and_unwithdrawn") and r["ack"] is not None,
              "dot_plan_exact_current_owner_reply_required")
    origin, sel = raw["delivery"], raw["selection"]
    confirmed = ((sel is None and raw["text"] == LABEL)
                 or (exact(sel, "index", "label") and type(sel["index"]) is int and sel["index"] == 0
                     and sel["label"] == LABEL and raw["text"] == LABEL))
    bind.need(exact(origin, *keys) and origin["delivery_channel"] == "chatgpt"
              and origin["room_id"] == r["room_id"] and origin["author_id"] == r["owner_id"]
              and origin["reply_to_message_id"] == r["ack"]["message_id"] and bind.identifier(origin["message_id"])
              and confirmed and raw["current_and_unwithdrawn"] is True, "dot_plan_exact_current_owner_reply_required")
    return {"room_id": origin["room_id"], "actor_id": origin["author_id"], "reply_to": origin["reply_to_message_id"],
            "message_id": origin["message_id"], "choice": bind.CHOICE, "received_ms": bind.clock_ms(),
            "still_actionable": True}


class BoundRootPort:
    """Fixed local action invoked only by the already-verified Dot root."""
    def __init__(self, path, record, selection=None, *, offer_ms=TTL_MS):
        self.path, self.record, self.selection = path, record, selection
        self.offer_ms = offer_ms

    def existing_room_scope(self, room):
        return root_scope(self.record) if room == self.record["room_id"] else None

    def read_presented_plan(self, scope, card):
        ack = self.record["ack"]
        if ack is None or ack["message_id"] != card:
            return None
        snapshot = {k: v for k, v in self.record["snapshot"].items() if k != "draft"}
        return {**snapshot, "card_id": card, "shown_ms": ack["shown_ms"], "expires_ms": ack["shown_ms"] + self.offer_ms}

    def read_owner_choice(self, scope, card, message):
        return self.selection

    def start_existing_once(self, scope, operation, plan, approved):
        ready = (self.selection is not None and approved["card_id"] == self.selection["reply_to"]
                 and approved["choice_message_id"] == self.selection["message_id"]
                 and approved["review_sha256"] == sha(canonical(plan)) and same_demo(plan)
                 and bind.clock_ms() < approved["not_after_ms"])
        if not ready:
            return False
        # The generic implementation owns the plan lock for this short callback.
        # Open the same inode without re-entering that lock.
        with draft._directory(self.path, False) as folder:
            bind.need(bind.draft_scope(folder, plan["plan_id"]) == self.record["snapshot"]["plan_scope_sha256"],
                      "dot_plan_original_directory_required")
            if _read_local(folder, HOST, missing=True) is not None or _read_local(folder, ARTIFACT, missing=True) is not None:
                return False
            turn_id = "local-root-action-" + secrets.token_hex(16)
            started = {**operation, "turn_id": turn_id, "phase": "started", "result": None}
            _write_local(folder, HOST, {"schema": SCHEMA, "events": [started]})
            result = {"operation_id": operation["operation_id"], "rows": [
                {"ordinal": i, "sum": sum(numbers)} for i, numbers in enumerate(ROWS, 1)]}
            _write_local(folder, ARTIFACT, result)
            independently_checked = seen_result(folder, operation["operation_id"])
            terminal = {**started, "phase": "completed", "result": independently_checked}
            _write_local(folder, HOST, {"schema": SCHEMA, "events": [started, terminal]})
        return True

    def lookup_existing_events(self, scope, operation):
        with draft._directory(self.path, False) as folder:
            h = _read_local(folder, HOST, missing=True)
            if h is None:
                return None
            bind.need(exact(h, "schema", "events") and h["schema"] == SCHEMA
                      and type(h["events"]) is list and len(h["events"]) in (1, 2), "dot_plan_bad_host_receipt")
            if len(h["events"]) == 2:
                bind.need(h["events"][-1]["result"] == seen_result(folder, operation["operation_id"]),
                          "dot_plan_independent_artifact_mismatch")
            return h["events"]


def seen_result(folder, operation):
    stored = _read_local(folder, ARTIFACT)
    expected = [{"ordinal": i, "sum": total} for i, total in enumerate(ANSWERS, 1)]
    bind.need(exact(stored, "operation_id", "rows") and stored["operation_id"] == operation
              and canonical(stored["rows"]) == canonical(expected), "dot_plan_independent_artifact_mismatch")
    return {"summary": "已计算并读回核验四组匿名整数之和。", "artifact_sha256": sha(canonical(stored))}


def register(path, packet):
    """Pin the real ask_question acceptance and the exact submitted options."""
    record = load_record(path)
    bind.need(exact(packet, "receipt", "sent_question"), "dot_plan_exact_official_question_receipt_required")
    a = packet["receipt"]
    shown_question = output_question(record["snapshot"])
    bind.need(packet["sent_question"] == {"question": shown_question["question"], "options": shown_question["options"]},
              "dot_plan_visible_content_not_the_current_review")
    bind.need(exact(a, "channel", "room_id", "message_id", "created_at", "status") and a["channel"] == "chatgpt"
              and a["room_id"] == record["room_id"] and a["status"] == "accepted" and bind.identifier(a["message_id"]),
              "dot_plan_exact_official_question_receipt_required")
    shown = ms(a["created_at"])
    now = bind.clock_ms()
    bind.need(record["created_ms"] - 1000 <= shown <= now < shown + TTL_MS,
              "dot_plan_question_outside_fresh_window")
    ack = {"message_id": a["message_id"], "shown_ms": shown}
    with draft._locked(path, writing=True) as fd:
        latest = _read_local(fd, CONFIG)
        bind.need(latest == record or latest == {**record, "ack": ack}, "dot_plan_conflicting_official_question")
        bind.need(latest["ack"] in (None, ack), "dot_plan_conflicting_official_question")
        record = {**latest, "ack": ack}
        if latest["ack"] is None:
            _write_local(fd, CONFIG, record)
    return bind.bind_visible_offer(path, BoundRootPort(path, record), room_id=record["room_id"], card_id=ack["message_id"])


def progress(path):
    record = load_record(path)
    bind.need(record["ack"] is not None, "dot_plan_official_question_not_registered")
    port = BoundRootPort(path, record)
    room, card = record["room_id"], record["ack"]["message_id"]
    view = bind.room_progress(path, port, room_id=room, card_id=card)
    if view["reserved"]:
        view = bind.reconcile_existing(path, port, room_id=room, card_id=card, operation=view["operation_id"])
    return root_result(view)


def root_result(view):
    return {**view, "route_witness": ROUTE_WITNESS, "new_task_created": False,
            "external_api_called": False, "native_codex_or_work_proven": False}


def apply(path, verified_reply):
    r = load_record(path)
    selected = intake_answer(r, verified_reply)
    port = BoundRootPort(path, r, selected)
    view = bind.apply_owner_reply(path, port, room_id=r["room_id"], card_id=selected["reply_to"],
                                  message_id=selected["message_id"])
    report = progress(path) if view["reserved"] else root_result(view)
    return {**report, "start_invoked_now": view["start_invoked_now"]}


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--plan-state", type=Path, required=True)
    sub = p.add_subparsers(dest="action", required=True)
    prep = sub.add_parser("draft")
    prep.add_argument("--room", required=True)
    prep.add_argument("--owner", required=True)
    sub.add_parser("register")
    sub.add_parser("apply")
    sub.add_parser("progress")
    arg = p.parse_args()
    try:
        if arg.action == "draft":
            result = create(arg.plan_state, arg.room, arg.owner)
        elif arg.action == "progress":
            result = progress(arg.plan_state)
        else:
            data = loads(sys.stdin.buffer.read(MAX_STDIN + 1), MAX_STDIN, "dot_plan_bad_private_host_input")
            result = (register if arg.action == "register" else apply)(arg.plan_state, data)
        code = 0
    except IEHError as exc:
        result, code = {"schema": SCHEMA, "status": "blocked", "reason": exc.code}, 4
    except (OSError, TypeError, ValueError, KeyError, OverflowError):
        result, code = {"schema": SCHEMA, "status": "blocked", "reason": "dot_plan_private_state_unavailable"}, 4
    sys.stdout.buffer.write(canonical(result) + b"\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
