"""Anonymous real repository/Goal integration. No production decision or messages."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import secrets
import sys
import threading
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "server")]
import test_ieh_plan_repository as fixture
import ieh_plan_worker_wait as standby


class OriginalWorkerStandby(unittest.TestCase):
    def setUp(self):
        self.fx = fx = fixture.RepositoryPlanTest()
        self.addCleanup(fx.doCleanups)
        fx.setUp()
        self.b = fx.base
        home = patch.dict(os.environ, {"HOME": str(self.b.home)})
        home.start()
        self.addCleanup(home.stop)
        fx.draft()

    def wait(self, seconds=5, *, revision=None, grant=None, ticket=None, ready=None):
        return standby.wait(self.b.plan, revision or self.fx.rev, grant or self.b.grant,
                            ticket or self.b.ticket, seconds, ready=ready)

    def frozen(self):
        files = sorted((self.b.db, self.b.grant, self.b.ticket, *self.b.plan.iterdir()))
        return (files, self.b.file_state(*files), list(self.fx.output.iterdir()), self.b.goal_rows())

    def assert_redacted(self, obj):
        encoded = json.dumps(obj)
        for private in (str(self.b.root), self.b.cap, self.fx.host["owner_id"], self.fx.host["room_id"],
                        json.loads(self.b.grant.read_text())["worker_grant"],
                        json.loads(self.b.ticket.read_text())["claim_ticket"]):
            self.assertNotIn(private, encoded)

    def test_idle_timeout_no_new_files_no_child_no_pseudo_progress(self):
        before = self.frozen()
        events = []
        with patch.object(standby.work.subprocess, "Popen") as child:
            result = self.wait(.65, ready=events.append)
            child.assert_not_called()
        self.assertEqual(result["status"], "wait_timeout")
        self.assertFalse(result["run_invoked"])
        self.assertEqual(len(events), 1)
        ready = events[0]
        self.assertEqual((ready["status"], ready["phase"], ready["seat"]), ("worker_ready", "not_prepared", 4))
        self.assertEqual(ready["work_operation_id"], self.b.op)
        self.assertFalse(ready["start_observed"] or ready["run_invoked"])
        self.assert_redacted([result, ready])
        self.assertEqual(self.frozen(), before)
        self.assertEqual(self.wait(0)["status"], "wait_timeout")
        for value in (-1, 1501, float("nan"), float("inf"), True):
            self.assertEqual(self.wait(value)["status"], "denied_or_unconfirmed")
        self.assertEqual(self.frozen(), before)

    def test_competing_waits_real_original_worker_and_once_only_after_approval(self):
        fx, b = self.fx, self.b
        arrived = threading.Event()
        reports = []
        def inform(view):
            reports.append(view)
            arrived.set()
        with patch.object(standby.work, "work", wraps=standby.work.work) as execute, ThreadPoolExecutor(2) as pool:
            future = pool.submit(self.wait, 10, ready=inform)
            self.assertTrue(arrived.wait(3))
            duplicate = self.wait(.5, ready=reports.append)
            self.assertEqual(duplicate["reason"], "plan_wait_already_listening")
            self.assertFalse(duplicate["run_invoked"])
            packet = fx.allow()
            self.assertEqual(fx.relay("status")["phase"], "displayed_waiting_owner")
            self.assertEqual(len(b.goal_rows()), 1)
            self.assertEqual(list(fx.output.iterdir()), [])
            execute.assert_not_called()
            approval = fx.relay("receive", packet)
            result = future.result(timeout=15)
            self.assertEqual(result["status"], "completed", result)
            execute.assert_called_once_with(b.plan, approval["operation_id"], b.grant, b.ticket)
            duplicate = self.wait(.5, ready=reports.append)
            self.assertEqual(duplicate["status"], "wait_stopped")
            self.assertEqual(execute.call_count, 1)
        self.assertEqual(len(reports), 1)
        self.assertTrue(result["executed_by_original_worker"] and result["start_observed"])
        self.assertEqual(result["receipt_count"], 3)
        self.assertEqual(result["revision_sha256"], fx.rev)
        self.assertEqual(result["work_operation_id"], b.op)
        self.assertEqual(b.goal_rows()[1:], [(b.op, i, "PROGRESS", evidence)
                                             for i, evidence in enumerate(result["receipt_sha256"], 2)])
        self.assertTrue(fx.verify(approval["operation_id"])["worktree_verified_now"])
        self.assertEqual(len(list(fx.output.iterdir())), 1)
        self.assertEqual(fx.original, b.file_state(fx.readme, fx.py))
        self.assert_redacted(reports)

    def test_wrong_worker_revision_request_or_ticket_never_ready(self):
        b = self.b
        wrong_grant, wrong_ticket, wrong_op = b.assign(3)
        b.goal_proc("claim", grant=wrong_grant)
        b.goal_proc("started", "--operation", wrong_op, grant=wrong_grant)
        tests = [{"revision": "0"*64}, {"grant": wrong_grant, "ticket": wrong_ticket}]
        for field, value in (("request_id", "another-request"), ("claim_ticket", secrets.token_hex(32)),
                             ("phase", "prepared"), ("round", 22)):
            data = json.loads(b.ticket.read_text())
            data[field] = value
            tests.append({"ticket": b.private(b.creds / (field+".claim"), json.dumps(data))})
        before, reports = self.frozen(), []
        with patch.object(standby.work, "work") as execute:
            for kwargs in tests:
                out = self.wait(.5, ready=reports.append, **kwargs)
                self.assertEqual(out["status"], "denied_or_unconfirmed", out)
                self.assert_redacted(out)
            execute.assert_not_called()
        self.assertEqual(reports, [])
        self.assertEqual(self.frozen(), before)

    def test_owner_event_verification_is_read_only_never_approval(self):
        # The future-window status can legitimately follow display. Its
        # presence is not a substitute for a verified owner decision.
        self.fx.allow()
        shown = self.fx.relay("status")
        self.assertTrue(shown["display_observed"])
        self.assertFalse(shown["approval_recorded"])
        reports = []
        before = self.frozen()
        verifying = {**shown, "phase":"verifying_owner_event"}
        with patch.object(standby.relay, "status", return_value=verifying), patch.object(standby.work, "work") as execute:
            outcome = self.wait(.65, ready=reports.append)
            execute.assert_not_called()
        self.assertEqual(outcome["status"], "wait_timeout")
        self.assertEqual([e["phase"] for e in reports], ["verifying_owner_event"])
        self.assertEqual(self.frozen(), before)

    def test_non_repository_recipe_never_enrolls_the_worker(self):
        b = self.b
        b.plan = b.root / "not-a-repository"
        other = b.draft()
        events = []
        before = self.frozen()
        with patch.object(standby.work, "work") as execute:
            out = self.wait(.5, revision=other["revision_sha256"], ready=events.append)
            execute.assert_not_called()
        self.assertEqual(out["reason"], "plan_wait_repository_required")
        self.assertEqual(events, [])
        self.assertEqual(self.frozen(), before)

    def test_failed_ready_delivery_never_starts_or_exposes_exception_data(self):
        self.fx.relay("receive", self.fx.allow())
        frozen = self.frozen()
        def lost(_):
            raise BrokenPipeError(str(self.b.root))
        with patch.object(standby.work, "work") as execute:
            report = self.wait(ready=lost)
            execute.assert_not_called()
        self.assertFalse(report["run_invoked"])
        self.assert_redacted(report)
        self.assertEqual(self.frozen(), frozen)

    def test_decline_while_listening_stops_before_run(self):
        fx = self.fx
        packet = fx.allow()
        reply = fx.current_delivery("declined")
        decision = fx.current_reply(fx.relay("lookup-decision", reply), reply, agree=False)
        self.assertNotEqual(packet["delivery"], reply)
        def decline(report):
            self.assertEqual(report["phase"], "displayed_waiting_owner")
            fx.relay("receive", decision)
        with patch.object(standby.work, "work") as execute:
            result = self.wait(ready=decline)
            execute.assert_not_called()
        self.assertEqual((result["status"], result["reason"]), ("wait_stopped", "withdrawn"))
        self.assertEqual(len(self.b.goal_rows()), 1)

    def test_approval_withdrawn_in_ready_callback_is_rechecked(self):
        fx = self.fx
        fx.relay("receive", fx.allow())
        reply = fx.current_delivery("withdrawn")
        decision = fx.current_reply(fx.relay("lookup-decision", reply), reply, agree=False)
        with patch.object(standby.work, "work") as execute:
            result = self.wait(ready=lambda _: fx.relay("receive", decision))
            execute.assert_not_called()
        self.assertEqual(result["reason"], "withdrawn")
        self.assertEqual(len(self.b.goal_rows()), 1)
        self.assertEqual(list(fx.output.iterdir()), [])

    def test_revision_changed_mid_wait_never_switches_to_the_new_card(self):
        fx = self.fx
        fx.prepare()
        def revise(report):
            self.assertEqual(report["phase"], "prepared_not_displayed")
            self.b.plan_proc("revise", "--expect", fx.rev, packet=fx.body, root=True)
        with patch.object(standby.work, "work") as execute:
            out = self.wait(ready=revise)
            execute.assert_not_called()
        self.assertEqual(out["reason"], "plan_wait_revision_changed")
        self.assertEqual(len(self.b.goal_rows()), 1)

    def test_original_goal_pause_stops_wait_without_relay_action(self):
        b = self.b
        def pause(_):
            b.goal_proc("pause")
        with patch.object(standby.work, "work") as execute:
            out = self.wait(ready=pause)
            execute.assert_not_called()
        self.assertEqual(out["status"], "denied_or_unconfirmed")
        self.assertFalse(out["run_invoked"])
        self.assertEqual(len(b.goal_rows()), 1)

    def test_lost_sidecar_existing_goal_claim_blocks_replay(self):
        fx = self.fx
        approval = fx.relay("receive", fx.allow())
        self.assertEqual(self.b.worker(approval["operation_id"])["status"], "completed")
        (self.b.plan / standby.work.FRAMES).rename(self.b.root / "missing-frames")
        before = self.frozen()
        with patch.object(standby.work, "work") as execute:
            out = self.wait(.5)
            execute.assert_not_called()
        self.assertFalse(out["run_invoked"])
        self.assertEqual(self.frozen(), before)

    def test_unconfirmed_worker_call_is_never_retried_or_reported_as_no_effect(self):
        self.fx.relay("receive", self.fx.allow())
        with patch.object(standby.work, "work", side_effect=TimeoutError(str(self.b.root))) as execute:
            out = self.wait()
            self.assertEqual(execute.call_count, 1)
        self.assertEqual(out["status"], "reconcile_only")
        self.assertTrue(out["run_invoked"] and out["requires_reconciliation"])
        self.assertFalse(out["replay_authorized"])
        self.assertNotIn("project_files_changed", out)
        self.assert_redacted(out)

    def test_relay_must_confirm_display_and_approval_without_any_claim(self):
        fx = self.fx
        original = fx.relay("receive", fx.allow())
        before = self.frozen()
        with patch.object(standby.work, "work") as execute:
            for change in ({"display_observed": False}, {"approval_recorded": False}, {"receipt_count": 1},
                           {"claim_observed": True}, {"terminal_observed": True}, {"start_observed": True},
                           {"work_operation_id": "f"*32}, {"phase": "unknown"}, {"repository_plan": False},
                           {"operation_id": "0"*64}, {"requires_reconciliation": True}):
                with self.subTest(change=change), patch.object(standby.relay, "status", return_value={**original, **change}):
                    self.assertFalse(self.wait(.5)["run_invoked"])
            execute.assert_not_called()
        self.assertEqual(before, self.frozen())


if __name__ == "__main__":
    unittest.main(verbosity=2)
