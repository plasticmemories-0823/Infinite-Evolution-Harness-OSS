"""Repository-card deadlines, using anonymous time vectors, not real room events.

Only fixture subprocesses get a mock clock. For positive cases the Goal,
review, and choice are set in the recent past so that the unmodified
worker-run launcher and isolated worker use actual time and actual Git.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_ieh_plan_repository as repository
import test_ieh_plan_work as fixture


# Same Python entry points as bin/*; the synthetic clock dies with this child.
# The fixture controls stdin and passes its own private, anonymous capability FD.
ENTRY = {
    "ieh-parent6-external": "ieh_parent6_external_entry.py",
    "ieh-plan-work": "ieh_plan_work.py",
    "ieh-plan-room-relay": "ieh_plan_room_relay.py",
}
CLOCKED = """
import runpy, sys, time
from unittest.mock import patch
now = int(sys.argv.pop(1))
path = sys.argv.pop(1)
with patch.object(time, 'time_ns', return_value=now * 1_000_000):
    runpy.run_path(path, run_name='__main__')
"""


@contextmanager
def fixture_time(ms):
    real_run = subprocess.run

    def run(argv, *args, **kwargs):
        exe = Path(argv[0])
        if exe.parent == fixture.PACKAGE / "bin" and exe.name in ENTRY:
            target = fixture.PACKAGE / "server" / ENTRY[exe.name]
            argv = [sys.executable, "-I", "-B", "-c", CLOCKED, str(ms), str(target), *argv[1:]]
        return real_run(argv, *args, **kwargs)

    with patch.object(subprocess, "run", new=run):
        yield


class VerifiedTimingTest(unittest.TestCase):
    """Delegate fixture setup, not test inheritance or a second approval adapter."""

    def setUp(self):
        self.case = repository.RepositoryPlanTest()
        self.addCleanup(self.case.doCleanups)
        self.now = time.time_ns() // 1_000_000_000 * 1000
        # The anonymous Goal operation precedes every card in this suite.
        with patch.dict(os.environ, {"PATH": os.defpath, "LANG": "C.UTF-8"}, clear=True), \
                fixture_time(self.now - 1_000_000):
            self.case.setUp()
        self.base = self.case.base
        self.original_rows = self.base.goal_rows()
        self.assertEqual(len(self.original_rows), 1)
        self.assertEqual(self.original_rows[0][2], "STARTED")  # Goal, NOT Plan.

    def iso(self, offset):
        start = datetime.fromtimestamp(self.shown // 1000, tz=timezone.utc)
        return (start + timedelta(milliseconds=offset)).isoformat(timespec="milliseconds")

    def display(self, age=350_000):
        self.shown = self.now - age
        with fixture_time(self.shown - 5_000):
            self.case.draft()
            offer = self.case.prepare()
        card = self.case.accepted_display(offer)
        card["receipt"]["created_at"] = self.iso(0)
        # Neither preparing the question nor delayed registration starts
        # the click window: only the accepted card's own timestamp does.
        with fixture_time(self.shown + 2_000):
            registered = self.case.relay("register", card)
        self.assertEqual(registered["phase"], "displayed_waiting_owner")
        self.assertFalse(registered["approval_recorded"])
        self.untouched()

    def packet(self, click, *, agree=True, reply="anon-choice"):
        delivery = self.case.current_delivery(reply)
        lookup = self.case.relay("lookup-decision", delivery)
        self.assertEqual(lookup["read_args"], {"room_id": fixture.ROOM, "message_id": reply,
                                               "before": 0, "after": 0})
        packet = self.case.current_reply(lookup, delivery, agree=agree)
        packet["observed"]["message"]["created_at"] = self.iso(click)
        return packet

    def status(self):
        return self.base.plan_proc("status", "--expect", self.case.rev)

    def untouched(self):
        self.assertEqual(self.base.goal_rows(), self.original_rows)
        self.assertEqual(self.case.original, self.base.file_state(self.case.readme, self.case.py))
        self.assertEqual(list(self.case.output.iterdir()), [])

    def timing(self, state):
        return tuple(state[k] for k in ("owner_clicked_at_ms", "verified_at_ms", "handoff_expires_ms"))

    def approve_and_execute(self, click, verified, worker_age):
        self.display(worker_age)
        with fixture_time(self.shown + verified):
            packet = self.packet(click)
            approved = self.case.relay("receive", packet)
            self.assertEqual(approved["phase"], "approved_waiting_original_worker")
            self.assertFalse(approved["claim_observed"] or approved["start_observed"])
            self.assertEqual(approved["work_operation_id"], self.base.op)
            op = approved["operation_id"]
            self.assertNotEqual(op, self.base.op)
            waiting = self.status()
            self.untouched()

        # No clock patch here. The worker must really claim, start and
        # complete once after the previous five-minute card cutoff.
        self.assertGreater(time.time_ns() // 1_000_000, self.shown + 300_000)
        result = self.base.worker(op)
        self.assertEqual(result["status"], "completed")
        self.assertTrue(result["executed_by_original_worker"] and result["start_observed"]
                        and result["terminal_observed"] and result["isolated_worktree_edited"])
        self.assertFalse(result["native_host_connected"] or result["source_checkout_modified"])
        self.assertGreater(result["started_at_ms"], self.shown + 300_000)
        expected = (self.shown + click, self.shown + verified, self.shown + verified + 300_000)
        self.assertEqual(self.timing(waiting), expected)
        self.assertEqual(self.timing(self.status()), expected)
        self.assertLess(result["terminal_at_ms"], expected[2])
        self.assertEqual(self.base.goal_rows()[1:],
                         [(self.base.op, i, "PROGRESS", h) for i, h in enumerate(result["receipt_sha256"], 2)])
        self.assertTrue(self.case.verify(op)["worktree_verified_now"])
        self.assertEqual(self.case.original, self.base.file_state(self.case.readme, self.case.py))
        self.assertEqual(len(list(self.case.output.iterdir())), 1)
        self.base.worker(op, rc=4)
        self.assertEqual(len(self.base.goal_rows()), 4)

    def test_click_240102_handoff_272332_real_worker_after_original_card_cutoff(self):
        self.approve_and_execute(240_102, 272_332, 350_000)

    def test_click_285682_readback_310000_real_worker(self):
        self.approve_and_execute(285_682, 310_000, 370_000)

    def test_click_599800_readback_650000_real_worker(self):
        self.approve_and_execute(599_800, 650_000, 700_000)

    def test_verified_handoff_can_outlive_both_click_and_readback_windows(self):
        # A verified handoff has its own execution budget, even after the
        # last conceivable click's readback deadline (card + 900 seconds).
        self.approve_and_execute(599_800, 880_000, 960_000)

    def test_unanswered_card_enters_verification_then_expires_without_work(self):
        self.display()
        for elapsed, phase in ((599_999, "displayed_waiting_owner"), (600_000, "verifying_owner_event"),
                               (899_999, "verifying_owner_event"), (900_000, "expired")):
            with self.subTest(elapsed=elapsed), fixture_time(self.shown + elapsed):
                status = self.case.relay("status")
                self.assertEqual(status["phase"], phase)
                self.assertFalse(status["approval_recorded"] or status["claim_observed"] or status["start_observed"])
                self.assertNotIn("operation_id", status)
                self.untouched()
        with fixture_time(self.shown + 900_000):
            self.case.relay("lookup-decision", self.case.current_delivery("too-late"), rc=4)
            self.untouched()

    def test_click_at_ten_minutes_is_denied_even_during_readback_grace(self):
        self.display()
        with fixture_time(self.shown + 600_000):
            packet = self.packet(600_000)
            self.case.relay("receive", packet, rc=4)
            status = self.case.relay("status")
            self.assertEqual(status["phase"], "verifying_owner_event")
            self.assertFalse(status["approval_recorded"])
            self.untouched()

    def test_readback_deadline_uses_the_click_not_the_lookup_or_card(self):
        self.display()
        with fixture_time(self.shown + 500_000):
            self.case.relay("receive", self.packet(200_000), rc=4)
            self.assertFalse(self.case.relay("status")["approval_recorded"])
            self.untouched()
            # Independent owner event only one millisecond newer, just in time.
            packet = self.packet(200_001, reply="anon-recent")
            accepted = self.case.relay("receive", packet)
            self.assertEqual(accepted["phase"], "approved_waiting_original_worker")
            self.assertEqual(self.timing(self.status()),
                             (self.shown + 200_001, self.shown + 500_000, self.shown + 800_000))
            self.untouched()

    def test_early_lookup_cannot_hold_open_a_late_receive(self):
        self.display()
        with fixture_time(self.shown + 599_900):
            packet = self.packet(599_800)
        with fixture_time(self.shown + 899_800):
            self.case.relay("receive", packet, rc=4)
            status = self.case.relay("status")
            self.assertEqual(status["phase"], "verifying_owner_event")
            self.assertFalse(status["approval_recorded"])
            self.untouched()
        with fixture_time(self.shown + 900_000):
            self.case.relay("receive", packet, rc=4)
            self.assertEqual(self.case.relay("status")["phase"], "expired")
            self.untouched()

    def test_exact_label_without_button_is_not_approval(self):
        self.display()
        with fixture_time(self.shown + 60_000):
            packet = self.packet(59_000)
            packet["observed"]["message"]["selection"] = None
            self.case.relay("receive", packet, rc=4)
            self.assertFalse(self.case.relay("status")["approval_recorded"])
            self.untouched()

    def test_wrong_facts_are_not_approval(self):
        self.display()
        with fixture_time(self.shown + 60_000):
            source = self.packet(59_000)
            for name, change in (
                ("prior", {"created_at": self.iso(-1)}),
                ("future", {"created_at": self.iso(60_001)}),
                ("author", {"author_id": "another-owner"}),
                ("room", {"room_id": "another-room"}),
                ("event", {"message_id": "another-message"}),
                ("parent", {"reply_to_message_id": "another-card"}),
                ("index", {"selection": {"index": 1, "label": fixture.LABEL}}),
                ("boolean", {"selection": {"index": False, "label": fixture.LABEL}}),
                ("label", {"selection": {"index": 0, "label": fixture.DECLINE}}),
                ("text", {"text": fixture.DECLINE}),
                ("no-longer-visible", {"unchanged_and_visible": False}),
                ("missing-parent", {}),
                ("withdrawn", {}),
            ):
                with self.subTest(name=name):
                    packet = deepcopy(source)
                    message = packet["observed"]["message"]
                    message.update(change)
                    if name == "missing-parent":
                        del message["reply_to_message_id"]
                    if name == "withdrawn":
                        packet["current_and_unwithdrawn"] = False
                    self.case.relay("receive", packet, rc=4)
                    self.assertFalse(self.case.relay("status")["approval_recorded"])
                    self.untouched()

    def test_duplicate_receive_is_denied_and_cannot_refresh_the_handoff(self):
        self.display()
        with fixture_time(self.shown + 100_000):
            packet = self.packet(90_000)
            op = self.case.relay("receive", packet)["operation_id"]
            before = self.status()
        with fixture_time(self.shown + 110_000):
            self.case.relay("receive", packet, rc=4)
            after = self.status()
            self.assertEqual(after["operation_id"], op)
            self.assertEqual(self.timing(after), self.timing(before))
            self.assertEqual(self.timing(after),
                             (self.shown + 90_000, self.shown + 100_000, self.shown + 400_000))
            self.untouched()
        with fixture_time(self.shown + 399_999):
            self.assertEqual(self.status()["status"], "approved_waiting_original_worker")
        with fixture_time(self.shown + 400_000):
            self.assertEqual(self.status()["status"], "expired")
            self.base.worker(op, rc=4)
            self.untouched()

    def test_concurrent_receives_only_one_authorizes(self):
        self.display()
        with fixture_time(self.shown + 100_000):
            packet = self.packet(90_000)
            with ThreadPoolExecutor(max_workers=2) as pool:
                jobs = [pool.submit(self.case.relay, "receive", packet, rc=None) for _ in range(2)]
                results = [job.result() for job in jobs]
            self.assertEqual(sorted(row["phase"] for row in results),
                             ["approved_waiting_original_worker", "denied_or_unconfirmed"])
            owner = next(row for row in results if row["phase"] == "approved_waiting_original_worker")
            self.assertEqual(self.status()["operation_id"], owner["operation_id"])
            self.untouched()

    def test_withdrawal_fences_worker_and_prevents_replay(self):
        self.display()
        with fixture_time(self.shown + 60_000):
            packet = self.packet(59_000)
            op = self.case.relay("receive", packet)["operation_id"]
        with fixture_time(self.shown + 65_000):
            decline = self.packet(64_000, agree=False, reply="anon-withdraw")
            self.assertEqual(self.case.relay("receive", decline)["phase"], "withdrawn")
            self.case.relay("receive", packet, rc=4)
            self.base.worker(op, rc=4)
            self.assertEqual(self.status()["status"], "withdrawn")
            self.untouched()


if __name__ == "__main__":
    unittest.main(verbosity=2)
