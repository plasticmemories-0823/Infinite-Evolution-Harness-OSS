"""Real foreground renewal with independently started anonymous workstations."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_ieh_parent6_continuity as fixtures

SCHEMA = "ieh.parent6-continuity-watch/v1"


class ForegroundContinuity(unittest.TestCase):
    def setUp(self):
        self.f = f = fixtures.RealContinuity()
        self.addCleanup(f.doCleanups)
        f.setUp()

    def spawn(self, plan, label):
        f = self.f
        command = f.argv("ieh-parent6-continuity-watch", "--state", f.state, "--goal-id", f.goal,
                         "--project-id", f.project, "--plan", plan, "--plan-sha256", fixtures.sha(plan.read_bytes()),
                         "--parent-key-file", f.key, "--poll-seconds", "0.15")
        log = f.tmp / (label + ".jsonl")
        with log.open("wb") as stdout:
            proc = subprocess.Popen(command, cwd=f.home, env=f.env, stdout=stdout, stderr=stdout)

        def cleanup():
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(5)
        self.addCleanup(cleanup)
        return proc, log

    def rows(self, log):
        lines = [json.loads(row) for row in log.read_bytes().splitlines(keepends=True) if row.endswith(b"\n")]
        for row in lines:
            self.assertEqual(row["schema"], SCHEMA)
            self.assertFalse(row["host_wake"])
            self.assertFalse(row["dispatch_performed"])
            self.assertEqual(row["messages_sent"], 0)
            self.assertNotIn(self.f.secret, json.dumps(row))
        return lines

    def take(self, proc, log, predicate, *, timeout=10):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            for row in self.rows(log):
                if predicate(row):
                    return row
            if proc.poll() is not None:
                self.fail(("watch process unexpectedly stopped", proc.returncode, self.rows(log)))
            time.sleep(.04)
        self.fail(("no watch event for exact assertion", self.rows(log)))

    def state_event(self, proc, log, seat, state, round_number, *, timeout=10):
        return self.take(proc, log,
                         lambda r: r["event"] == "continuity_changed" and
                         (fixtures.lane(r["observation"], seat)["state"],
                          fixtures.lane(r["observation"], seat)["round"]) == (state, round_number),
                         timeout=timeout)["observation"]

    def test_real_watch_alone_advances_met_to_two_distinct_work_items_and_then_exits(self):
        f = self.f
        seat = 3
        initial = f.bind(seat)
        f.claim(seat, initial)
        f.start(seat, initial)
        plan = f.plan("exact-signed-off.json", (seat, [
            fixtures.item("first-verified", "Review the new anonymous test notes", "first"),
            fixtures.item("second-verified", "Check a distinct record in the anonymous status report", "second")]))
        proc, log = self.spawn(plan, "continuity")
        first = self.state_event(proc, log, seat, "working", 1)
        self.assertTrue(fixtures.lane(first, seat)["active_work_confirmed"])
        before = f.ledger()
        count = len(self.rows(log))
        time.sleep(.65)  # multiple actual polls, identical work state
        self.assertEqual(len(self.rows(log)), count)
        self.assertEqual(f.ledger(), before)

        # Read the actual scope until its real STARTED ages out. The existing
        # loop remains alive to observe an eligible future result; it does
        # not replay that old STARTED or mislabel the process as running.
        stale = self.state_event(proc, log, seat, "stale_receipt", 1, timeout=20)
        self.assertFalse(fixtures.lane(stale, seat)["active_work_confirmed"])
        self.assertEqual(stale["offers"], [])
        self.assertIsNone(proc.poll())
        self.assertEqual(f.ledger(), before)

        for number, label in ((2, "first"), (3, "second")):
            f.settle(seat, initial, label="initial" if number == 2 else "first")
            event = self.state_event(proc, log, seat, "queued", number)
            queued = fixtures.lane(event, seat)
            self.assertFalse(queued["active_work_confirmed"])
            self.assertEqual(event["working_seats"], 0)
            self.assertTrue(event["active_goal_without_confirmed_work"])
            self.assertEqual(len(event["offers"]), 1)
            self.assertFalse(event["offers"][0]["worker_started"])
            next_op = queued["operation_id"]
            work = f.claim(seat, next_op)
            self.assertEqual(work["work"]["work_id"], label + "-verified")
            pre = self.state_event(proc, log, seat, "awaiting_reconciliation", number)
            self.assertEqual(pre["working_seats"], 0)
            f.start(seat, next_op)
            active = self.state_event(proc, log, seat, "working", number)
            self.assertEqual(fixtures.lane(active, seat)["operation_id"], next_op)
            self.assertTrue(fixtures.lane(active, seat)["active_work_confirmed"])
            initial = next_op
        f.settle(seat, initial, label="second")
        self.assertEqual(proc.wait(timeout=8), 0, self.rows(log))
        self.assertEqual(self.rows(log)[-1]["reason"], "no_unblocked_approved_work")
        self.assertEqual(f.status(plan)["goal_phase"], "ACTIVE")
        self.assertEqual(fixtures.lane(f.status(plan), seat)["round"], 3)

    def test_sigterm_stops_watch_but_does_not_claim_or_replay_queued_work(self):
        f = self.f
        f.complete_initial(1)
        plan = f.plan("later.json", (1, [fixtures.item("later-only", "Review the anonymous later material", "later")]))
        proc, log = self.spawn(plan, "watch-signal")
        queued = self.state_event(proc, log, 1, "queued", 2)
        op = fixtures.lane(queued, 1)["operation_id"]
        frozen = f.ledger()
        proc.terminate()
        self.assertEqual(proc.wait(6), 0)
        self.assertEqual(self.rows(log)[-1]["reason"], "signal_sigterm")
        self.assertEqual(f.ledger(), frozen)
        self.assertEqual(fixtures.lane(f.status(plan), 1)["operation_id"], op)

    def test_obvious_only_waits_exit_without_offers_and_pause_disarms_a_running_watch(self):
        f = self.f
        f.complete_initial(1)
        paused_plan = f.plan("approval-still-needed.json",
                             (1, [{"condition": "waiting_approval", "work": None}]))
        before = f.ledger()
        proc, log = self.spawn(paused_plan, "blocked")
        self.assertEqual(proc.wait(6), 0)
        self.assertEqual(self.rows(log)[-1]["reason"], "no_unblocked_approved_work")
        self.assertEqual(f.ledger(), before)
        ready = f.plan("can-queue.json", (1, [fixtures.item("pause-ready", "Review the scoped anonymous artifact", "pause")]))
        poll, trace = self.spawn(ready, "watch-pause")
        self.state_event(poll, trace, 1, "queued", 2)
        self.assertEqual(f.owner("pause")["goal_status"], "PAUSED")
        self.assertEqual(poll.wait(6), 0, self.rows(trace))
        self.assertEqual(self.rows(trace)[-1]["reason"], "goal_epoch_or_phase_changed")
        self.assertEqual(f.owner("resume")["goal_status"], "ACTIVE")
        self.assertEqual(fixtures.lane(f.status(), 1)["state"], "unknown")


if __name__ == "__main__":
    outer = os.environ.get("IEH_QA_OUTER_NETNS")
    if outer is not None:
        assert os.readlink("/proc/self/ns/net") != outer
        assert {r.split(":")[0].strip()
                for r in Path("/proc/self/net/dev").read_text().splitlines()[2:]} <= {"lo"}
    unittest.main()

