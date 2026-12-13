"""A genuine late claim/start/terminal across the receipt TTL, in a fresh local Goal."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_ieh_parent6_continuity_watch as watcher
import test_ieh_parent6_continuity as fixtures


class ObserveUnsettledAfterTtl(unittest.TestCase):
    def setUp(self):
        self.fx = f = watcher.ForegroundContinuity()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.f = f.f

    def wait_until(self, observed):
        expires = observed + fixtures.EVIDENCE_TTL_MS + 120
        deadline = time.monotonic() + fixtures.EVIDENCE_TTL_MS/1000 + 4
        while time.time_ns()//1_000_000 < expires:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.06)

    def test_claim_past_ttl_late_actual_start_and_final_stale_started_are_observed(self):
        f, fx = self.f, self.fx
        r1 = f.bind(1)
        # This timestamp is sampled after the real local claim commits, so
        # crossing its TTL necessarily crosses the older dispatch stamp.
        f.claim(1, r1)
        claimed = time.time_ns()//1_000_000
        plan = f.plan("late-start-proof.json", (1, [fixtures.item("late-review",
                          "Read the separate synthetic late-settling material", "review")]))
        watch, log = fx.spawn(plan, "stale-claim")
        fx.state_event(watch, log, 1, "awaiting_reconciliation", 1)
        frozen = f.ledger()
        lines_before = fx.rows(log)
        self.wait_until(claimed)
        self.assertIsNone(watch.poll(), fx.rows(log))
        self.assertEqual(fx.rows(log), lines_before)
        self.assertEqual(f.ledger(), frozen)
        self.assertEqual(f.status(plan)["working_seats"], 0)

        f.start(1, r1)
        fx.state_event(watch, log, 1, "working", 1)
        f.settle(1, r1)  # existing worker, not the watcher, sends this result
        admitted = fx.state_event(watch, log, 1, "queued", 2)
        self.assertEqual(len(admitted["offers"]), 1)
        queued = fixtures.lane(admitted, 1)
        self.assertFalse(queued["active_work_confirmed"])
        r2 = queued["operation_id"]
        f.claim(1, r2)
        f.start(1, r2)
        fx.state_event(watch, log, 1, "working", 2)
        snapshot = f.ledger()
        past = fx.state_event(watch, log, 1, "stale_receipt", 2, timeout=20)
        self.assertFalse(fixtures.lane(past, 1)["active_work_confirmed"])
        self.assertEqual(past["offers"], [])
        self.assertIsNone(watch.poll())
        time.sleep(.5)
        self.assertIsNone(watch.poll(), fx.rows(log))
        self.assertEqual(snapshot, f.ledger())

        f.settle(1, r2, "review")
        self.assertEqual(watch.wait(8), 0, fx.rows(log))
        overall = fx.rows(log)
        self.assertEqual([x["operation_id"] for row in overall if row.get("observation")
                          for x in row["observation"]["offers"]], [r2])
        self.assertEqual(overall[-1]["reason"], "no_unblocked_approved_work")
        self.assertEqual(f.status(plan)["goal_phase"], "ACTIVE")

    def test_exact_claim_revocation_is_not_infinite_observation(self):
        f, fx = self.f, self.fx
        op = f.bind(1)
        f.claim(1, op)
        plan = f.plan("revoke-case.json",
                      (1, [{"condition":"waiting_approval","work":None}]))
        watch, log = fx.spawn(plan, "revoke")
        fx.state_event(watch, log, 1, "awaiting_reconciliation", 1)
        self.assertEqual(f.owner("revoke", "--seat", 1)["status"], "worker_revoked")
        self.assertEqual(watch.wait(7), 0, fx.rows(log))
        self.assertEqual(fx.rows(log)[-1]["reason"], "no_unblocked_approved_work")
        self.assertFalse(any(row.get("observation", {}).get("offers") for row in fx.rows(log)))
        outcome = f.status(plan)
        self.assertEqual(outcome["working_seats"], 0)
        self.assertEqual(fixtures.lane(outcome,1)["operation_id"], op)


if __name__ == "__main__":
    side = os.environ.get("IEH_QA_OUTER_NETNS")
    if side is not None:
        assert os.readlink("/proc/self/ns/net") != side
        assert {r.split(":")[0].strip()
                for r in Path("/proc/self/net/dev").read_text().splitlines()[2:]} <= {"lo"}
    unittest.main()

