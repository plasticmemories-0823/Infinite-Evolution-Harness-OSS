"""Temporary repository only. Anonymous readback fields are not owner evidence."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_ieh_plan_repository as repository
import test_ieh_plan_work as fixture


class OwnerReceiptTest(unittest.TestCase):
    def setUp(self):
        c = self.case = repository.RepositoryPlanTest()
        c.setUp()
        self.addCleanup(c.doCleanups)
        show = c.draft()
        self.assertIn("10 分钟内点选", show["question"])
        self.assertIn("5 分钟内核实", show["question"])
        self.assertIn("5 分钟执行", show["question"])
        display = c.accepted_display(c.prepare())
        display["verified_card_context"] = {"accepted_card_message_id": "anon-card",
                                            "canonical_reply_reference": "trusted:anon-card"}
        c.relay("register", display)
        self.delivery = c.current_delivery()
        self.lookup = c.relay("lookup-decision", self.delivery)
        self.packet = c.current_reply(self.lookup, self.delivery)
        self.raw = {"delivery": self.delivery, "lookup_sha256": self.lookup["lookup_sha256"],
                    "verified_context": {"unchanged_and_visible": True, "current_and_unwithdrawn": True},
                    "read_result": {"room_id": fixture.ROOM, "before": [], "after": [], "partial": False,
                                    "message": {"channel": "chatgpt", "author": "user", "author_id": fixture.OWNER,
                                                "message_id": self.delivery["message_id"],
                                                "reply_to_id": "trusted:anon-card", "sent_at": c.stamp(),
                                                "content": fixture.LABEL, "selection": 0, "deleted_at": None}}}

    def assert_no_run(self, operation):
        c = self.case
        self.assertEqual(c.relay("status")["phase"], "withdrawn")
        c.base.worker(operation, rc=4)
        c.relay("receive", self.packet, rc=4)
        self.assertEqual(c.relay("status")["receipt_count"], 0)
        self.assertEqual(len(c.base.goal_rows()), 1)
        self.assertEqual(list(c.output.iterdir()), [])
        self.assertEqual(c.git("status", "--porcelain"), b"")

    def test_exact_chatgpt_message_needs_real_integer_picker(self):
        c = self.case
        for bad in (None, 0.0, False, "0", 1, -1, 2, {"index": 0, "label": fixture.LABEL}):
            with self.subTest(selection=bad):
                f = deepcopy(self.raw)
                f["read_result"]["message"]["selection"] = bad
                c.relay("receive-chatgpt", f, rc=4)
                self.assertFalse(c.relay("status")["approval_recorded"])
        self.assertTrue(c.relay("receive-chatgpt", self.raw)["approval_recorded"])

    def test_deletion_after_approval_fences_unclaimed_operation(self):
        c = self.case
        op = c.relay("receive-chatgpt", self.raw)["operation_id"]
        tombstone = deepcopy(self.raw)
        tombstone["read_result"]["message"].update(deleted_at=c.stamp(), content=None, selection=None)
        refused = c.relay("receive-chatgpt", tombstone, rc=4)
        self.assertEqual(refused["reason"], "plan_relay_prior_approval_invalidated")
        self.assert_no_run(op)

    def test_deleted_before_approval_cannot_be_used(self):
        c = self.case
        packet = deepcopy(self.raw)
        packet["read_result"]["message"]["deleted_at"] = c.stamp()
        c.relay("receive-chatgpt", packet, rc=4)
        self.assertEqual(c.relay("status")["phase"], "displayed_waiting_owner")
        self.assertEqual(list(c.output.iterdir()), [])

    def test_edited_after_approval_fences_unclaimed_operation(self):
        c = self.case
        op = c.relay("receive", self.packet)["operation_id"]
        f = deepcopy(self.packet)
        f["observed"]["message"].update(text="changed", unchanged_and_visible=False)
        c.relay("receive", f, rc=4)
        self.assert_no_run(op)

    def test_owner_withdrew_after_approval_no_restart(self):
        c = self.case
        op = c.relay("receive", self.packet)["operation_id"]
        c.relay("receive", {**self.packet, "current_and_unwithdrawn": False}, rc=4)
        self.assert_no_run(op)

    def test_stop_only_exact_prior_message_and_receipt(self):
        c = self.case
        request = {"delivery": self.delivery, "lookup_sha256": self.lookup["lookup_sha256"], "reason": "deleted"}
        c.relay("invalidate", request, rc=4)
        op = c.relay("receive", self.packet)["operation_id"]
        other = c.current_delivery("other")
        other_lookup = c.relay("lookup-decision", other)
        for bad in ({"reason": "approve"}, {"lookup_sha256": "0" * 64},
                    {"delivery": other, "lookup_sha256": other_lookup["lookup_sha256"]}):
            c.relay("invalidate", {**request, **bad}, rc=4)
            self.assertEqual(c.relay("status")["phase"], "approved_waiting_original_worker")
        c.relay("invalidate", request)
        self.assert_no_run(op)

    def test_changed_handoff_timeout_rejected_before_claim(self):
        c = self.case
        op = c.relay("receive", self.packet)["operation_id"]
        loc = c.base.plan / "ieh-plan-work-handoff.json"
        original = loc.read_bytes()
        for field in ("owner_clicked_at_ms", "expires_ms", "approved_at_ms"):
            with self.subTest(tampered=field):
                h = json.loads(original)
                h[field] += 1
                loc.write_text(json.dumps(h))
                c.base.worker(op, rc=4)
                self.assertEqual(len(c.base.goal_rows()), 1)
                self.assertEqual(list(c.output.iterdir()), [])
        loc.write_bytes(original)
        self.assertEqual(c.relay("status")["phase"], "approved_waiting_original_worker")


if __name__ == "__main__":
    unittest.main(verbosity=2)
