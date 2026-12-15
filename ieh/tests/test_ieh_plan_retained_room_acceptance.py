"""Independent Plan acceptance at the shipped CLI; no real chat, mocks, or live state."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import unittest

BIN = Path(__file__).resolve().parents[1] / "bin"
ROOM, OWNER = "fixture-original-plan-room", "fixture-room-owner"
IMPLEMENT, DECLINE = "实施这版（当前会话）", "暂不实施"
GOAL = "匿名 Plan 验收：在原工位执行一项固定本地检查"
SEAT = 4


class RetainedRoomFixture(unittest.TestCase):
    def setUp(self):
        outer_ns = os.environ.get("IEH_QA_OUTER_NETNS")
        if outer_ns:
            self.assertNotEqual(outer_ns, os.readlink("/proc/self/ns/net"))
        tmp = TemporaryDirectory(prefix="ieh-retained-room-qa-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home, self.goal_state, self.auth = (self.root / d for d in ("home", "goal", "auth"))
        for path in (self.home, self.goal_state, self.auth):
            path.mkdir(mode=0o700)
        self.plan_state = self.root / "plan"
        self.env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": str(self.home)}
        self.host = secrets.token_hex(32)
        self.parent = self.private("parent", secrets.token_hex(32))
        self.rules = self.private("rules", {
            "schema": "ieh.parent6-external-rules/v1",
            "artifacts": ["minimum.txt"],
            "checks": [{"id": "local-only", "artifact": "minimum.txt", "kind": "text-contains", "value": "ok"}],
        })
        self.goal_id = self.run_cli("ieh-goal", GOAL)["goal_text_sha256"]
        self.assertEqual(self.goal_id, hashlib.sha256(GOAL.encode()).hexdigest())
        self.external("setup", "--rules", self.rules)
        self.grant, self.ticket, self.work_op = self.assign(SEAT)
        self.assertEqual(self.external("claim", grant=self.grant)["status"], "claimed")
        self.assertEqual(self.external("started", "--operation", self.work_op, grant=self.grant)["status"], "started")
        self.db = self.goal_state / "ieh-parent6-external.sqlite3"
        self.assertEqual([(n, kind) for n, kind, _ in self.goal_receipts()], [(1, "STARTED")])

    def private(self, name, value):
        path = self.auth / name
        data = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf-8") as f:
            f.write(data)
        return path

    def run_cli(self, name, *args, packet=None, host=False, expected=0):
        cmd = [str(BIN / name), *map(str, args)]
        fd, parent = None, None
        try:
            if host:
                fd, writer = os.pipe()
                try:
                    os.write(writer, self.host.encode())
                finally:
                    os.close(writer)
                cmd[3:3] = ["--host-fd", str(fd)]
                if name == "ieh-plan-work" and args[2] in ("draft","revise"):
                    parent = os.open(self.parent, os.O_RDONLY)
                    cmd += ["--parent-key-fd", str(parent)]
            out = subprocess.run(cmd, input="" if packet is None else json.dumps(packet, ensure_ascii=False),
                                 capture_output=True, cwd=self.root, env=self.env, text=True,
                                 timeout=25, pass_fds=tuple(i for i in (fd,parent) if i is not None))
        finally:
            for i in (fd,parent):
                if i is not None:
                    os.close(i)
        self.assertNotIn(self.host, out.stdout + out.stderr)
        if expected is not None:
            self.assertEqual(out.returncode, expected, out.stdout + out.stderr)
        data = json.loads(out.stdout)
        if expected is None:
            self.assertEqual(out.returncode, 0 if data["status"] == "completed" else 4)
        return data

    def external(self, action, *args, grant=None):
        return self.run_cli("ieh-parent6-external", "--state", self.goal_state,
                            "--token-file" if grant else "--parent-key-file", grant or self.parent, action, *args)

    def assign(self, seat):
        grant = self.auth / f"seat-{seat}.json"
        result = self.external("assign", "--seat", seat, "--worker", f"fixture-{seat}",
                               "--binding", f"fixture-lane-{seat}", "--token-out", grant)
        return grant, Path(f"{grant}.claim"), result["operation"]["operation_id"]

    def plan(self, action, *args, **kwargs):
        return self.run_cli("ieh-plan-work", "--plan-state", self.plan_state, action, *args, **kwargs)

    def goal_receipts(self):
        with closing(sqlite3.connect(f"{self.db.as_uri()}?mode=ro", uri=True)) as conn:
            return conn.execute("SELECT sequence,kind,evidence_sha256 FROM receipts "
                                "WHERE operation_id=? ORDER BY sequence", (self.work_op,)).fetchall()

    @staticmethod
    def recipe(values):
        return {"title": "匿名本机算数验收", "objective": "只计算呈现的整数总和",
                "steps": [{"action": "sum-integers", "values": values}]}

    def draft(self, values=(6, 1)):
        return self.plan("draft", "--external-state", self.goal_state, "--goal-id", self.goal_id,
                         "--room", ROOM, "--owner", OWNER, "--seat", SEAT, "--work-operation", self.work_op,
                         packet=self.recipe(list(values)), host=True)

    @staticmethod
    def shown(card, preview, *, when=None):
        # These fixture-only packets shape a trusted transport; never use real IDs.
        return {"receipt": {"channel": "chatgpt", "room_id": ROOM, "message_id": card, "status": "accepted",
                            "created_at": when or datetime.now(timezone.utc).isoformat()},
                "sent_question": {"question": preview["question"], "options": preview["options"]}}

    @staticmethod
    def choice(card, revision, *, owner=OWNER, room=ROOM, channel="chatgpt", reply="fixture-yes",
               current=True, decline=False, text=None):
        label = DECLINE if decline else IMPLEMENT
        return {"revision_sha256": revision,
                "verified_reply": {"delivery": {"delivery_channel": channel, "room_id": room,
                                                "message_id": reply, "reply_to_message_id": card, "author_id": owner},
                                   "selection": {"index": 1 if decline else 0, "label": label},
                                   "text": label if text is None else text, "current_and_unwithdrawn": current}}

    def run_worker(self, operation, grant=None, ticket=None, expected=0):
        return self.plan("worker-run", "--operation", operation, "--token-file", grant or self.grant,
                         "--claim-file", ticket or self.ticket, expected=expected)

    def state(self, revision, *, phase, claims=0):
        state = self.plan("status", "--expect", revision)
        self.assertEqual((state["status"], state["receipt_count"]), (phase, claims))
        self.assertEqual([state["claim_observed"], state["start_observed"], state["terminal_observed"]],
                         [claims >= n for n in (1, 2, 3)])
        self.assertEqual((state["goal_id"], state["seat"], state["work_operation_id"]),
                         (self.goal_id, SEAT, self.work_op))
        for field in ("native_host_connected", "woke_workstation", "new_task_created",
                      "goal_operation_settled", "external_api_called", "replay_authorized"):
            self.assertIs(state[field], False)
        return state

    def check_single_worker(self, revision, plan_operation, expected_value):
        original = self.external("status", grant=self.grant)
        self.assertEqual(original["operation"]["status"], "STARTED")
        self.assertNotEqual(plan_operation, self.work_op)
        with ThreadPoolExecutor(max_workers=3) as pool:
            attempts = [pool.submit(self.run_worker, plan_operation, expected=None) for _ in range(3)]
            replies = [attempt.result() for attempt in attempts]
        self.assertEqual(sorted(r["status"] for r in replies),
                         ["completed", "denied_or_unconfirmed", "denied_or_unconfirmed"])
        done = next(r for r in replies if r["status"] == "completed")
        self.assertTrue(done["executed_by_original_worker"])
        self.assertEqual([row["value"] for row in done["result"]], [expected_value])
        self.assertEqual(done["operation_id"], plan_operation)
        observed = self.state(revision, phase="completed", claims=3)
        self.assertEqual(observed["operation_id"], plan_operation)
        self.assertLessEqual(observed["started_at_ms"], observed["terminal_at_ms"])
        self.assertEqual(self.goal_receipts()[1:],
                         [(n, "PROGRESS", digest) for n, digest in enumerate(observed["receipt_sha256"], 2)])
        self.assertEqual(len(set(observed["receipt_sha256"])), 3)
        unchanged = self.goal_receipts()
        self.run_worker(plan_operation, expected=4)
        self.assertEqual(self.goal_receipts(), unchanged)
        after = self.external("status", grant=self.grant)
        self.assertEqual((after["goal_id"], after["goal_status"], after["operation"]["operation_id"],
                          after["operation"]["round"], after["operation"]["status"]),
                         (self.goal_id, "ACTIVE", self.work_op, 1, "STARTED"))


class LocalPortAcceptance(RetainedRoomFixture):
    def test_real_original_worker_once_after_current_revision(self):
        old = self.draft()
        a = old["revision_sha256"]
        self.state(a, phase="awaiting_visible_card")
        early = self.choice("fixture-old-card", a)
        self.plan("approve", packet=early, host=True, expected=4)
        self.plan("register", packet=self.shown("fixture-old-card", old), host=True)
        revised = self.plan("revise", "--expect", a, packet=self.recipe([21, -5, -4, 8]), host=True)
        b = revised["revision_sha256"]
        self.assertNotEqual(a, b)
        self.assertIn("21, -5, -4, 8", revised["question"])
        self.plan("register", packet=self.shown("fixture-current-card", revised), host=True)
        before = self.goal_receipts()
        valid = self.choice("fixture-current-card", b)
        for name, denied in {
            "old revision": self.choice("fixture-current-card", a),
            "old card": self.choice("fixture-old-card", b),
            "wrong owner": self.choice("fixture-current-card", b, owner="fixture-other-user"),
            "wrong room": self.choice("fixture-current-card", b, room="fixture-other-room"),
            "wrong channel": self.choice("fixture-current-card", b, channel="slack"),
            "not current": self.choice("fixture-current-card", b, current=False),
            "generic assent": self.choice("fixture-current-card", b, text="继续"),
        }.items():
            with self.subTest(name=name):
                self.plan("approve", packet=denied, host=True, expected=4)
        self.plan("approve", packet=valid, expected=4)  # The same JSON is not itself a trusted caller.
        waiting = self.state(b, phase="awaiting_owner_choice")
        self.assertNotIn("operation_id", waiting)
        self.assertEqual(self.goal_receipts(), before)
        approved = self.plan("approve", packet=valid, host=True)
        self.assertEqual(approved, self.plan("approve", packet=valid, host=True))
        self.assertEqual(self.state(b, phase="approved_waiting_original_worker"), approved)
        self.assertEqual(self.goal_receipts(), before)
        plan_operation = approved["operation_id"]
        self.run_worker(self.work_op, expected=4)
        self.check_single_worker(b, plan_operation, 20)

    def test_withdrawal_before_or_after_approval_prevents_first_claim(self):
        before = self.goal_receipts()
        for approved in (False, True):
            with self.subTest(approved=approved):
                self.plan_state = self.root / ("plan-after" if approved else "plan-before")
                preview = self.draft()
                revision, card = preview["revision_sha256"], "fixture-withdrawal-card"
                self.plan("register", packet=self.shown(card, preview), host=True)
                yes = self.choice(card, revision)
                self.plan("withdraw", packet=self.choice(card, revision, owner="fixture-other-user",
                                                       decline=True, reply="fixture-no"), host=True, expected=4)
                if approved:
                    result = self.plan("approve", packet=yes, host=True)
                    op = result["operation_id"]
                    self.state(revision, phase="approved_waiting_original_worker")
                else:
                    op = self.work_op
                    self.state(revision, phase="awaiting_owner_choice")
                self.plan("withdraw", packet=self.choice(card, revision, decline=True, reply="fixture-no"), host=True)
                self.state(revision, phase="withdrawn")
                self.plan("approve", packet=yes, host=True, expected=4)
                self.run_worker(op, expected=4)
                self.assertEqual(self.goal_receipts(), before)


class ThinRelayAcceptance(RetainedRoomFixture):
    def relay(self, revision, action, packet=None, *, host=True, expected=0):
        out = self.run_cli("ieh-plan-room-relay", "--plan-state", self.plan_state, "--expect", revision,
                           action, packet=packet, host=host and action != "status", expected=expected)
        self.assertEqual(out["schema"], "ieh.plan-room-relay/v1")
        for field in ("native_host_connected", "message_sent", "message_read_by_relay",
                      "worker_started_by_relay", "new_task_created"):
            self.assertIs(out[field], False)
        return out

    @staticmethod
    def private_room():
        return {"channel": "chatgpt", "room_id": ROOM, "owner_id": OWNER, "direct_owner_room": True}

    def prepare(self, preview):
        revision = preview["revision_sha256"]
        prepared = self.relay(revision, "prepare", self.private_room())
        self.assertEqual(prepared["phase"], "prepared_not_displayed")
        self.assertEqual(prepared["question_args"], {
            "destination": {"room_id": ROOM}, "question": preview["question"], "options": [IMPLEMENT, DECLINE],
        })
        return prepared

    def relay_offer(self, card, preview, prepared):
        return {"presentation_sha256": prepared["presentation_sha256"],
                "submitted_question": prepared["question_args"], "receipt": self.shown(card, preview)["receipt"]}

    def relay_choice(self, revision, card, reply, *, decline=False):
        delivery = {"delivery_channel": "chatgpt", "room_id": ROOM, "message_id": reply}
        found = self.relay(revision, "lookup-decision", delivery)
        self.assertEqual(found["phase"], "exact_current_message_verification_needed")
        self.assertEqual(found["read_args"], {"room_id": ROOM, "message_id": reply, "before": 0, "after": 0})
        packet = self.choice(card, revision, decline=decline, reply=reply)["verified_reply"]
        return {"delivery": delivery, "lookup_sha256": found["lookup_sha256"], "current_and_unwithdrawn": not decline,
                "observed": {"before": [], "after": [], "partial": False,
                             "message": {"channel": "chatgpt", "room_id": ROOM, "message_id": reply,
                                         "reply_to_message_id": card, "author_id": OWNER,
                                         "created_at": datetime.now(timezone.utc).isoformat(), "text": packet["text"],
                                         "selection": packet["selection"], "unchanged_and_visible": True}}}

    def test_relay_rejects_stale_or_unverified_decisions_then_witnesses_one_real_worker(self):
        old = self.draft()
        a = old["revision_sha256"]
        self.relay(a, "prepare", {**self.private_room(), "direct_owner_room": False}, expected=4)
        self.assertEqual(self.relay(a, "status")["phase"], "not_prepared")
        first = self.prepare(old)
        self.relay(a, "prepare", self.private_room(), expected=4)  # No automatic resend.
        self.relay(a, "register", self.relay_offer("fixture-card-a", old, first))
        stale = self.relay_choice(a, "fixture-card-a", "fixture-reply-a")

        new = self.plan("revise", "--expect", a, packet=self.recipe([21, -5, -4, 8]), host=True)
        b = new["revision_sha256"]
        self.assertNotEqual(a, b)
        ready = self.prepare(new)
        self.relay(a, "status", expected=4)
        self.relay(b, "register", self.relay_offer("fixture-card-a", new, ready), expected=4)
        self.assertEqual(self.relay(b, "status")["phase"], "prepared_not_displayed")
        offer = self.relay_offer("fixture-card-b", new, ready)
        wrong = deepcopy(offer)
        wrong["submitted_question"]["question"] += " <not the shown plan>"
        self.relay(b, "register", wrong, expected=4)
        self.relay(b, "lookup-decision", stale["delivery"], expected=4)
        displayed = self.relay(b, "register", offer)
        self.assertEqual(displayed["phase"], "displayed_waiting_owner")
        self.assertTrue(displayed["display_observed"])
        self.assertFalse(displayed["approval_recorded"])
        self.relay(a, "receive", stale, expected=4)
        self.relay(b, "receive", stale, expected=4)
        valid = self.relay_choice(b, "fixture-card-b", "fixture-reply-b")

        for key, value in {
            "author_id": "fixture-other-owner",
            "room_id": "fixture-other-room",
            "channel": "slack",
            "message_id": "fixture-other-reply",
            "reply_to_message_id": "fixture-card-a",
            "unchanged_and_visible": False,
            "created_at": "2000-01-01T00:00:00Z",
        }.items():
            with self.subTest(wrong=key):
                wrong = deepcopy(valid)
                wrong["observed"]["message"][key] = value
                self.relay(b, "receive", wrong, expected=4)
        not_exact = deepcopy(valid)
        not_exact["observed"]["partial"] = True
        self.relay(b, "receive", not_exact, expected=4)
        no_withdrawal_check = {**valid, "current_and_unwithdrawn": False}
        self.relay(b, "receive", no_withdrawal_check, expected=4)
        self.relay(b, "receive", valid, host=False, expected=4)
        self.assertEqual(self.relay(b, "status"), displayed)
        before = self.goal_receipts()
        self.assertEqual(len(before), 1)

        with ThreadPoolExecutor(max_workers=3) as pool:
            approvals = [pool.submit(self.relay, b, "receive", valid) for _ in range(3)]
            accepted, *repeats = [approval.result() for approval in approvals]
        self.assertTrue(all(duplicate == accepted for duplicate in repeats))
        self.assertEqual(accepted["phase"], "approved_waiting_original_worker")
        self.assertTrue(accepted["approval_recorded"])
        self.assertFalse(accepted["claim_observed"] or accepted["start_observed"] or accepted["terminal_observed"])
        self.assertEqual(self.goal_receipts(), before)
        other_grant, other_ticket, other_op = self.assign(3)
        self.external("claim", grant=other_grant)
        self.external("started", "--operation", other_op, grant=other_grant)
        self.run_worker(accepted["operation_id"], other_grant, other_ticket, expected=4)
        self.assertEqual(self.relay(b, "status"), accepted)
        self.assertEqual(self.goal_receipts(), before)
        self.check_single_worker(b, accepted["operation_id"], 20)
        done = self.relay(b, "status")
        self.assertEqual((done["phase"], done["operation_id"], done["receipt_count"]),
                         ("completed", accepted["operation_id"], 3))
        self.assertTrue(all(done[k] for k in ("claim_observed", "start_observed", "terminal_observed")))

    def test_legacy_ack_alone_is_not_the_relays_verified_display(self):
        preview = self.draft()
        rev, card = preview["revision_sha256"], "fixture-interrupted-registration"
        ready = self.prepare(preview)
        offer = self.relay_offer(card, preview, ready)
        self.plan("register", packet={"receipt": offer["receipt"],
                                     "sent_question": {k: preview[k] for k in ("question", "options")}}, host=True)
        pending = self.relay(rev, "status")
        self.assertEqual(pending["phase"], "display_not_verified_by_this_relay")
        self.assertFalse(pending["display_observed"] or pending["approval_recorded"] or pending["start_observed"])
        delivery = {"delivery_channel": "chatgpt", "room_id": ROOM, "message_id": "fixture-interrupted-reply"}
        self.relay(rev, "lookup-decision", delivery, expected=4)
        confirmed = self.relay(rev, "register", offer)
        self.assertEqual(confirmed["phase"], "displayed_waiting_owner")
        self.assertTrue(confirmed["display_observed"])
        self.assertEqual(self.relay(rev, "register", offer), confirmed)
        self.assertEqual([(n, kind) for n, kind, _ in self.goal_receipts()], [(1, "STARTED")])

    def test_chatgpt_readback_requires_canonical_card_and_explicit_current_owner_facts(self):
        # Connector-shaped fixture only: no call to ChatGPT or real message read.
        preview = self.draft([7, 3])
        rev, card, reply = preview["revision_sha256"], "fixture-card-raw", "fixture-read-exact-reply"
        ready = self.prepare(preview)
        offer = self.relay_offer(card, preview, ready)
        self.relay(rev, "register", offer)
        delivery = {"delivery_channel": "chatgpt", "room_id": ROOM, "message_id": reply}
        result = self.relay(rev, "lookup-decision", delivery)
        self.assertEqual(result["read_args"], {"room_id": ROOM, "message_id": reply, "before": 0, "after": 0})
        canonical_parent = "chatgpt:fixture:parent-reference"
        packet = {"delivery": delivery, "lookup_sha256": result["lookup_sha256"],
                  "read_result": {"room_id": ROOM, "before": [], "after": [], "partial": False,
                                  "message": {"channel": "chatgpt", "author": "user", "author_id": OWNER,
                                              "message_id": reply, "reply_to_id": canonical_parent, "deleted_at": None,
                                              "sent_at": datetime.now(timezone.utc).isoformat(), "content": IMPLEMENT}},
                  "verified_context": {"unchanged_and_visible": True, "current_and_unwithdrawn": True}}
        self.assertNotEqual(card, canonical_parent)
        self.relay(rev, "receive-chatgpt", packet, expected=4)  # Correct-looking reply does not attest its parent.
        wrong_offer = {**offer, "verified_card_context": {"accepted_card_message_id": "fixture-previous-card",
                                                         "canonical_reply_reference": canonical_parent}}
        self.relay(rev, "register", wrong_offer, expected=4)
        seal = {**offer, "verified_card_context": {"accepted_card_message_id": card,
                                                   "canonical_reply_reference": canonical_parent}}
        self.relay(rev, "register", seal)
        packet["lookup_sha256"] = self.relay(rev, "lookup-decision", delivery)["lookup_sha256"]
        before = self.goal_receipts()
        for section, field, replacement in (
            (("read_result", "message"), "reply_to_id", card),
            (("read_result", "message"), "author", "aeon"),
            (("read_result", "message"), "author_id", "fixture-other-owner"),
            (("read_result", "message"), "deleted_at", "2030-01-01T00:00:00Z"),
            (("read_result", "message"), "content", "继续"),
            (("read_result",), "room_id", "fixture-other-room"),
            (("verified_context",), "unchanged_and_visible", False),
            (("verified_context",), "current_and_unwithdrawn", False),
        ):
            with self.subTest(field=field):
                invalid = deepcopy(packet)
                dest = invalid
                for field_path in section:
                    dest = dest[field_path]
                dest[field] = replacement
                self.relay(rev, "receive-chatgpt", invalid, expected=4)
        self.relay(rev, "receive-chatgpt", packet, host=False, expected=4)
        waiting = self.relay(rev, "status")
        self.assertEqual(waiting["phase"], "displayed_waiting_owner")
        self.assertFalse(waiting["approval_recorded"])
        self.assertEqual(self.goal_receipts(), before)
        approved = self.relay(rev, "receive-chatgpt", packet)
        self.assertEqual(approved["phase"], "approved_waiting_original_worker")
        self.assertEqual(self.goal_receipts(), before)
        self.check_single_worker(rev, approved["operation_id"], 10)
        self.assertEqual(self.relay(rev, "status")["phase"], "completed")

    def test_relay_same_card_decline_fences_approved_but_unclaimed_plan(self):
        preview = self.draft()
        rev, card = preview["revision_sha256"], "fixture-card-for-decline"
        ready = self.prepare(preview)
        self.relay(rev, "register", self.relay_offer(card, preview, ready))
        yes = self.relay_choice(rev, card, "fixture-explicit-yes")
        no = self.relay_choice(rev, card, "fixture-explicit-no", decline=True)
        prepared = self.relay(rev, "receive", yes)
        self.assertEqual(prepared["phase"], "approved_waiting_original_worker")
        wrong = deepcopy(no)
        wrong["observed"]["message"]["author_id"] = "fixture-unrelated-user"
        self.relay(rev, "receive", wrong, expected=4)
        self.assertEqual(self.relay(rev, "status"), prepared)

        stopped = self.relay(rev, "receive", no)
        self.assertEqual(stopped["phase"], "withdrawn")
        self.assertFalse(stopped["claim_observed"] or stopped["start_observed"] or stopped["terminal_observed"])
        self.assertEqual(self.relay(rev, "status"), stopped)
        self.relay(rev, "receive", yes, expected=4)
        self.run_worker(prepared["operation_id"], expected=4)
        self.assertEqual([(n, kind) for n, kind, _ in self.goal_receipts()], [(1, "STARTED")])


if __name__ == "__main__":
    unittest.main(verbosity=2)
