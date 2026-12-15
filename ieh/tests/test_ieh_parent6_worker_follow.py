"""Foreground 6→1–5 integration on synthetic local Goals, with no host or network."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_ieh_parent6_continuity as fixture
import test_ieh_parent6_continuity_watch as watcher
import ieh_parent6_continuity as core
import ieh_parent6_continuity_watch as watch
from ieh_parent6_successor import work_identity
from ieh_parent6_worker_handoff import ExistingWorker


RESIDENT = r"""
import json, os, sys, subprocess
from pathlib import Path
pkg, state, grant, after, seat, *approved = sys.argv[1:]
sys.path.insert(0, str(Path(pkg) / 'server'))
from ieh_parent6_worker_handoff import ExistingWorker
def cli(*args, result=None):
    p = subprocess.run([str(Path(pkg) / 'bin/ieh-parent6-external'), '--state', state, '--token-file', grant, *args],
                       text=True, input=json.dumps(result) if result else None, capture_output=True, timeout=12, check=True)
    return json.loads(p.stdout)
def submit(op, subject):
    return cli('submit', '--operation', op, '--result', '-',
               result={'reply':'synthetic arithmetic', 'artifacts':{'verification.json':json.dumps({'subject':subject})}})
worker = ExistingWorker(state=state, token_file=grant)
assert cli('claim','--expect-operation',after)['status']=='claimed'
assert cli('started','--operation',after)['status']=='started'
assert submit(after, 'initial')['verdict']=='MET'
events = []
def handle(inv):
    ref = inv.reference
    assert ref['seat']==int(seat)
    start = inv.started()
    assert start['start_observed']
    value = sum((int(seat), 10 if ref['work_id'].endswith('first') else 20))
    settled = submit(ref['operation_id'], value)
    events.append([os.getpid(), ref['round'], ref['operation_id'], ref['work_sha256'], settled['verdict']])
print(json.dumps({'waiting':os.getpid()}), flush=True)
report = worker.follow(handle, after_operation=after, after_round=1, expected_epoch=1,
                       approved_sha256=approved, poll_seconds=.1, timeout_seconds=20)
print(json.dumps({'report':report,'events':events}),flush=True)
"""


class FollowIntegration(unittest.TestCase):
    def setUp(self):
        self.fx = fx = watcher.ForegroundContinuity()
        self.addCleanup(fx.doCleanups)
        fx.setUp()
        self.f = fx.f
        home = patch.dict(os.environ, {"HOME": str(self.f.home)})
        home.start()
        self.addCleanup(home.stop)

    def digest(self, task):
        return work_identity(task["work"], goal_id=self.f.goal, project_id=self.f.project)["work_sha256"]

    def setup_lane(self, *, enqueue=True):
        f = self.f
        op = f.complete_initial(1)
        task = fixture.item("check-first", "Check the anonymous distinct arithmetic exercise", 11)
        plan = f.plan("next.json", (1, [task]))
        digest = self.digest(task)
        worker = ExistingWorker(state=f.state, token_file=f.grants[1])
        if enqueue:
            self.assertEqual(len(f.tick(plan)["offers"]), 1)
        return worker, plan, dict(after_operation=op, after_round=1, expected_epoch=1,
                                  approved_sha256=[digest], timeout_seconds=1, poll_seconds=.1)

    def test_five_existing_processes_take_ten_distinct_parent_approved_items(self):
        f, fx = self.f, self.fx
        residents, lanes = {}, []
        for n in range(1, 6):
            op = f.bind(n)
            tasks = [fixture.item(f"sum-{n}-{name}", f"Add {n} and {term}", n + term)
                     for name, term in (("first", 10), ("second", 20))]
            lanes.append((n, tasks))
            digests = list(map(self.digest, tasks))
            proc = subprocess.Popen([sys.executable, "-I", "-B", "-c", RESIDENT, str(fixture.IEH), str(f.state),
                                     str(f.grants[n]), op, str(n), *digests], cwd=f.home, env=f.env, text=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.addCleanup(self.cleanup_resident, proc)
            residents[n] = proc, digests
        for proc, _ in residents.values():
            self.assertTrue(select.select([proc.stdout], [], [], 15)[0])
            self.assertEqual(json.loads(proc.stdout.readline()), {"waiting": proc.pid})
        plan = f.plan("five.json", *lanes)
        self.assertEqual(f.status(plan)["working_seats"], 0)
        supervisor, log = fx.spawn(plan, "parent-six")
        operations = set()
        for n, (proc, digests) in residents.items():
            raw, err = proc.communicate(timeout=25)
            self.assertEqual(proc.returncode, 0, err)
            o = json.loads(raw)
            self.assertEqual(o["report"]["phase"], "approved_work_exhausted", o)
            self.assertEqual(o["report"]["completed_items"], 2)
            self.assertEqual(o["report"]["handler_calls"], 2)
            self.assertFalse(o["report"]["native_host_connected"] or o["report"]["active_work_confirmed"])
            self.assertEqual([v[0] for v in o["events"]], [proc.pid] * len(o["events"]))
            self.assertEqual([v[1] for v in o["events"]], [2, 3])
            self.assertEqual([v[3] for v in o["events"]], digests)
            self.assertEqual([v[4] for v in o["events"]], ["MET", "MET"])
            operations.update(v[2] for v in o["events"])
        self.assertEqual(len(operations), 10)
        self.assertEqual(supervisor.wait(7), 0, fx.rows(log))
        reports = fx.rows(log)
        self.assertEqual(sum(len(r.get("observation", {}).get("offers", [])) for r in reports), 10)
        self.assertEqual(reports[-1]["reason"], "no_unblocked_approved_work")
        self.assertEqual(f.status(plan)["goal_phase"], "ACTIVE")  # Never auto-accept globally.
        self.assertEqual(f.tick(plan)["offers"], [])

    @staticmethod
    def cleanup_resident(proc):
        if proc.poll() is None:
            proc.terminate()
        proc.communicate(timeout=5)

    def test_wait_next_cli_pins_round_operation_epoch_and_work_and_never_claims(self):
        worker, plan, kw = self.setup_lane(enqueue=False)
        f = self.f
        op = kw["after_operation"]
        digest = kw["approved_sha256"][0]

        def wait(after=op, epoch=1, number=1, key=digest):
            r = f.call("ieh-parent6-worker-handoff", "--state", f.state, "--token-file", f.grants[1],
                       "wait-next", "--after", after, "--round", number, "--expected-epoch", epoch,
                       "--work-sha256", key, "--timeout-seconds", 0)
            self.assertFalse(r["active_work_confirmed"] or r["handler_invoked_now"] or r["start_observed"])
            return r["phase"]

        before = f.ledger()
        self.assertEqual(wait(), "waiting_for_successor")
        self.assertEqual(f.ledger(), before)
        f.tick(plan)
        queued = f.ledger()
        self.assertEqual(wait(), "ready_for_exact_pull")
        self.assertEqual(wait(after="a"*32), "reconcile_only")
        self.assertEqual(wait(number=7), "reconcile_only")
        self.assertEqual(wait(key="f"*64), "reference_changed")
        self.assertEqual(wait(epoch=2), "current_goal_epoch_changed")
        self.assertEqual(f.ledger(), queued)
        self.assertEqual(worker.follow(None, **kw)["phase"], "existing_handler_unavailable")

    def test_restart_after_verified_unmet_pulls_only_the_new_linked_retry(self):
        worker, _, kw = self.setup_lane()
        f = self.f
        ref = worker.status()["work"]
        f.claim(1, ref["operation_id"])
        f.start(1, ref["operation_id"])
        bad = f.actor(1, "submit", "--operation", ref["operation_id"], "--result", "-",
                      input=json.dumps({"reply":"wrong first answer", "artifacts":{"verification.json":"{}"}}))
        self.assertEqual(bad["verdict"], "UNMET")
        self.assertIsNone(bad["next_operation"])
        self.assertTrue(bad["needs_parent_review"])
        retry = f.owner("offer", "--seat", 1, "--after", ref["operation_id"],
                        "--review-verdict-sha256", bad["verdict_evidence_sha256"])["operation"]["operation_id"]
        self.assertNotEqual(retry, ref["operation_id"])
        fresh = ExistingWorker(state=f.state, token_file=f.grants[1])
        called = []
        def action(inv):
            called.append(inv.reference["operation_id"])
            inv.started()
            f.settle(1, called[-1], 11)
        self.assertEqual(fresh.follow(action, **kw)["phase"], "reference_changed")  # stale cursor
        self.assertEqual(called, [])
        kw.update(after_operation=ref["operation_id"], after_round=ref["round"])
        out = fresh.follow(action, **kw)
        self.assertEqual((out["phase"], called), ("approved_work_exhausted", [retry]))
        self.assertEqual(out["last_settled_work"]["round"], 3)

    def test_missing_ack_or_prior_reservation_never_replaced_even_after_reopening(self):
        worker, plan, kw = self.setup_lane()
        captured = []
        with patch("ieh_parent6_successor.Parent6SuccessorState.claim", side_effect=OSError):
            self.assertEqual(worker.follow(captured.append, **kw)["phase"], "reconcile_only")
        frozen = self.f.ledger()
        ticket = worker.claim_file.read_bytes()
        self.assertEqual(fixture.lane(self.f.status(plan), 1)["state"], "queued")
        fresh = ExistingWorker(state=self.f.state, token_file=self.f.grants[1])
        self.assertEqual(fresh.follow(captured.append, **kw)["phase"], "reconcile_only")
        self.assertEqual(captured, [])
        self.assertEqual(frozen, self.f.ledger())
        self.assertEqual(fresh.claim_file.read_bytes(), ticket)

    def test_grant_replacement_during_wait_stops_instead_of_using_cached_authority(self):
        worker, _, kw = self.setup_lane()
        self.f.grants[1].write_bytes(b"{}")
        before = self.f.ledger()
        out = worker.follow(self.fail, **kw)
        self.assertIsNone(out["last_settled_work"])
        self.assertEqual((out["phase"], out["handler_calls"]), ("reconcile_only", 0))
        self.assertEqual(before, self.f.ledger())

    def test_claim_lost_before_start_never_calls_handler_twice(self):
        worker, _, kw = self.setup_lane()
        entered = []

        def lost(inv):
            entered.append(inv.reference["operation_id"])
            raise TimeoutError("unknown result")

        first = worker.follow(lost, **kw)
        self.assertEqual((first["phase"], first["completed_items"]), ("reconcile_only", 0))
        before = self.f.ledger()
        second = worker.follow(lost, **kw)
        self.assertEqual((second["phase"], second["handler_calls"]), ("reconcile_only", 0))
        self.assertEqual(self.f.ledger(), before)
        self.assertEqual(len(entered), 1)

    def test_racing_followers_one_invocation_even_when_parent_moves_before_readback(self):
        worker, plan, kw = self.setup_lane()
        f = self.f
        calls = []

        def action(inv):
            calls.append(inv.reference["operation_id"])
            inv.started()
            f.settle(1, calls[0], 11)
            p = f.plan("fast-parent.json", (1, [fixture.item("later", "Distinct task after handler", 88)]))
            self.assertEqual(len(f.tick(p)["offers"]), 1)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(worker.follow, action, **kw) for _ in range(2)]
            reports = [future.result(timeout=10) for future in futures]
        self.assertEqual(len(calls), 1)
        self.assertEqual(sum(r["handler_calls"] for r in reports), 1)
        self.assertEqual(sum(r["completed_items"] for r in reports), 1)
        self.assertEqual(fixture.lane(f.status(plan), 1)["round"], 3)
        self.assertEqual(fixture.lane(f.status(plan), 1)["state"], "queued")

    def test_first_unmet_waits_for_parent_no_automatic_retry(self):
        worker, plan, kw = self.setup_lane()
        f = self.f
        def bad(inv):
            inv.started()
            f.actor(1, "submit", "--operation", inv.reference["operation_id"], "--result", "-",
                    input=json.dumps({"reply":"anonymous incorrect check",
                                      "artifacts":{"verification.json":json.dumps({"subject": "incorrect"})}}))
        out = worker.follow(bad, **kw)
        self.assertEqual((out["phase"], out["handler_calls"], out["completed_items"]),
                         ("needs_parent_review", 1, 0))
        self.assertEqual(f.tick(plan)["offers"], [])

    def test_stopped_paused_and_revoked_workers_never_claim(self):
        worker, plan, kw = self.setup_lane()
        f = self.f
        calls = []
        stop = threading.Event()
        stop.set()
        before = f.ledger()
        self.assertEqual(worker.follow(calls.append, stop=stop, **kw)["phase"], "wait_stopped")
        self.assertEqual(f.ledger(), before)
        f.owner("pause")
        self.assertEqual(worker.follow(calls.append, **kw)["phase"], "goal_not_active")
        f.owner("resume")
        self.assertEqual(worker.follow(calls.append, **kw)["phase"], "current_goal_epoch_changed")
        f.owner("revoke", "--seat", 1)
        self.assertEqual(worker.follow(calls.append, **kw)["phase"], "reconcile_only")
        self.assertEqual(calls, [])

    def test_parent_waits_for_exact_missing_artifact_then_continues(self):
        _, plan, kw = self.setup_lane(enqueue=False)
        f, fx = self.f, self.fx
        published = next((f.state / "ieh-parent6-external-artifacts").glob(kw["after_operation"] + ".*"))
        saved = f.controls / "original"
        published.replace(saved)
        proc, log = fx.spawn(plan, "missing")
        stale = fx.state_event(proc, log, 1, "waiting_material", 1)
        self.assertEqual(fixture.lane(stale, 1)["reason"], "committed_artifacts_not_published")
        self.assertEqual(stale["offers"], [])
        self.assertFalse(stale["working_seats"])
        f.actor(1, "result", "--operation", kw["after_operation"], "--round", 1, "--restore-from", saved)
        queued = fx.state_event(proc, log, 1, "queued", 2)
        self.assertEqual(len(queued["offers"]), 1)
        proc.terminate()
        proc.wait(6)

    def test_mismatched_artifacts_and_stale_binding_or_ledger_identity_block_offers(self):
        worker, plan, kw = self.setup_lane(enqueue=False)
        f = self.f
        args = dict(project_id=f.project, plan=plan, plan_sha256=fixture.sha(plan.read_bytes()), parent_key=f.secret)
        identity = core._database_identity(f.state, f.goal, f.project)
        blocked = core.tick(f.state, f.goal, **args, expected_bindings={1:("wrong", 2)})
        self.assertEqual(blocked["offers"], [])
        self.assertEqual(fixture.lane(blocked, 1)["reason"], "continuity_worker_binding_changed")
        saved = f.controls / "ledger-before-replacement"
        f.db.replace(saved)
        shutil.copy2(saved, f.db)
        with self.assertRaisesRegex(core.SchedulerError, "continuity_ledger_replaced"):
            core.tick(f.state, f.goal, **args, expected_identity=identity)
        self.assertEqual(worker.follow(self.fail, **kw)["phase"], "reconcile_only")
        published = next((f.state / "ieh-parent6-external-artifacts").glob(kw["after_operation"] + ".*"))
        published.write_bytes(b"{}")
        before = f.ledger()
        denied = f.tick(plan)
        self.assertEqual(denied["offers"], [])
        self.assertEqual(fixture.lane(denied, 1)["reason"], "external_committed_artifacts_unverified")
        self.assertEqual(before, f.ledger())

    def test_settlement_between_tick_and_watch_decision_cannot_strand_approved_work(self):
        f = self.f
        op = f.bind(1)
        f.claim(1, op)
        plan = f.plan("interleaving.json", (1, [fixture.item("check-late", "Check the late result", 44)]))
        args = SimpleNamespace(state=f.state, goal_id=f.goal, project_id=f.project, plan=plan,
                               plan_sha256=fixture.sha(plan.read_bytes()), poll_seconds=.1)
        interrupted, observed, real_tick = [False], [], core.tick
        def raced(*argv, **kw):
            report = real_tick(*argv, **kw)
            observed.append(report)
            if len(observed) == 1:
                f.start(1, op)
                f.settle(1, op)
            else:
                interrupted[0] = True
            return report
        identity = core._database_identity(f.state, f.goal, f.project)
        with patch.object(core, "tick", side_effect=raced), patch.object(watch, "_emit"):
            watch._watch(args, f.secret, identity, interrupted, [None])
        self.assertEqual(len(observed), 2)
        self.assertTrue(fixture.lane(observed[0], 1)["observe_until_settled"])
        self.assertEqual(len(observed[1]["offers"]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
