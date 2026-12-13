"""Real external successor hooks in an isolated original worker; no native account."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import select
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_ieh_plan_work as fixture


RESIDENT = r'''
import json, os, subprocess, sys
from pathlib import Path
pkg,volume,grant,initial=map(str,sys.argv[1:])
sys.path.insert(0,str(Path(pkg)/"server"))
from ieh_parent6_worker_handoff import ExistingWorker
p=ExistingWorker(state=Path(volume), token_file=Path(grant))
owner_pid=os.getpid()
def cli(*args, packet=None):
    run=subprocess.run([str(Path(pkg)/"bin/ieh-parent6-external"),"--state",volume,"--token-file",grant,*args],
        input=None if packet is None else json.dumps(packet),capture_output=True,text=True,timeout=5,check=True)
    return json.loads(run.stdout)
assert json.loads(sys.stdin.readline())=={"next":"predecessor"}
a=cli("claim","--expect-operation",initial)
assert a["status"]=="claimed" and a["request"]["operation_id"]==initial
b=cli("started","--operation",initial)
assert b["status"]=="started" and b["operation"]["started_source"]=="external_pull"
c=cli("submit","--operation",initial,"--result","-",packet={"reply":"first local worker contract",
      "artifacts":{"proof.md":"verified ok"}})
print(json.dumps({"pid":owner_pid,"event":"predecessor_settled","result":c}),flush=True)
ref=json.loads(sys.stdin.readline())
def same_handler(inv):
    assert inv.reference==ref and inv.request["work"]["work_id"]==ref["work_id"]
    started=inv.started()
    print(json.dumps({"pid":owner_pid,"event":"handler_started","report":started}),flush=True)
    assert json.loads(sys.stdin.readline())=={"next":"finish"}
    artifact={"summary.md":"value="+str(sum((17,6)))}
    assert inv.checkpoint("sum-evidence",artifact)["progress_observed"]
    result=cli("submit","--operation",ref["operation_id"],"--result","-",packet={"reply":"same resident handler",
       "artifacts":artifact})
    assert result["verdict"]=="MET"
final=p.run_exact(ref,same_handler)
print(json.dumps({"pid":owner_pid,"event":"finished","report":final}),flush=True)
'''


class WorkerHandoffIntegration(unittest.TestCase):
    def setUp(self):
        self.base = fixture.ExternalPlanWorkTest()
        self.addCleanup(self.base.doCleanups)
        self.base.setUp()
        sys.path.insert(0, str(fixture.PACKAGE / "server"))
        self.addCleanup(sys.path.remove, str(fixture.PACKAGE / "server"))
        env = patch.dict(os.environ, {"HOME": str(self.base.home)})
        env.start()
        self.addCleanup(env.stop)
        import ieh_parent6_worker_handoff as handoff
        self.module = handoff
        self.worker = handoff.ExistingWorker(state=self.base.goal_dir, token_file=self.base.grant)
        self.legacy_operation = self.base.op
        self.current_goal = self.base.goal
        self.parent = self.base.goal_proc("status")

    def submit(self, op, body):
        return self.base.cmd("ieh-parent6-external", "--state", self.base.goal_dir,
                             "--token-file", self.base.grant, "submit", "--operation", op,
                             "--result", "-", packet=body)

    def successor(self):
        original = self.submit(self.legacy_operation, {"reply": "首项完成",
                         "artifacts": {"proof.md": "verified ok"}})
        self.assertEqual(original["verdict"], "MET")
        self.assertIsNone(original["next_operation"])  # Finishing is not perpetual fake work.
        return self._approve_successor(original, self.legacy_operation, 4, self.worker)

    def _approve_successor(self, original, predecessor, seat, worker):
        work = {"schema": "ieh.parent6-successor-work/v1", "work_id": "verified-sum-23",
                "text": "匿名核对 17+6，生成校验摘要。",
                "acceptance": {"schema": "ieh.parent6-external-rules/v1", "artifacts": ["summary.md"],
                               "checks": [{"id":"sum-evidence", "artifact":"summary.md",
                                           "kind":"text-contains", "value":"value=23"}]}}
        source = self.base.private(self.base.creds/"next-work.json", json.dumps(work, ensure_ascii=False))
        owner = self.base.goal_proc("offer-successor", "--goal-id", self.current_goal,
                   "--project-id", self.parent["project_id"], "--seat", seat, "--binding", f"anonymous-lane{seat}",
                   "--expected-epoch", 1, "--after", predecessor,
                   "--verdict-evidence-sha256", original["verdict_evidence_sha256"], "--work", source,
                   "--work-sha256", hashlib.sha256(source.read_bytes()).hexdigest())
        next_op = owner["operation"]["operation_id"]
        self.assertNotEqual(next_op, predecessor)
        discovered = worker.status()
        self.assertEqual(discovered["phase"], "ready_for_exact_pull")
        self.assertFalse(discovered["active_work_confirmed"])
        ref = discovered["work"]
        self.assertEqual((ref["work_id"], ref["operation_id"], ref["round"]), (work["work_id"], next_op, 2))
        return ref, work

    def cli(self, ref=None):
        command = self.base.cmd
        args = () if ref is None else ("--expect-operation", ref["operation_id"], "--expect-work-id", ref["work_id"])
        return command("ieh-parent6-worker-handoff", "--state", self.base.goal_dir,
                       "--token-file", self.base.grant, "status", *args)

    def test_real_same_worker_claim_handler_and_started_for_distinct_successor(self):
        ref, work = self.successor()
        self.assertEqual(self.cli(ref)["phase"], "ready_for_exact_pull")
        effects = []
        called = []
        supervisor = os.getpid()

        def already_running_worker_handler(invocation):
            called.append(invocation)
            self.assertEqual(invocation.reference, ref)
            self.assertEqual(invocation.request["work"]["text"], work["text"])
            self.assertEqual(invocation.request["rules"], work["acceptance"])
            self.assertEqual(os.getpid(), supervisor)
            status_before = self.cli(ref)
            self.assertEqual(status_before["phase"], "reconcile_only")  # True claim but not entered yet.
            self.assertFalse(status_before["active_work_confirmed"] or status_before["start_observed"])
            with self.assertRaises(self.module.IEHError):
                invocation.checkpoint("sum-evidence", {"summary.md": "value=23"})
            started = invocation.started()
            self.assertEqual(started["phase"], "start_observed")
            self.assertTrue(started["active_work_confirmed"])
            self.assertEqual(started["work"], ref)
            self.assertTrue(started["started_evidence_sha256"])
            with patch.object(self.module.external, "now_ms", return_value=self.module.external.now_ms() + 16_000):
                self.assertFalse(self.worker.status(expected=ref)["active_work_confirmed"])
            with self.assertRaises(self.module.IEHError):
                invocation.checkpoint("sum-evidence", {"summary.md": "value=22"})
            with ThreadPoolExecutor(max_workers=1) as foreign:
                with self.assertRaises(self.module.IEHError):
                    foreign.submit(invocation.checkpoint,"sum-evidence", {"summary.md":"value=23"}).result()
            artifacts = {"summary.md": "value=" + str(sum([17, 6]))}
            actual = invocation.checkpoint("sum-evidence", artifacts)
            self.assertEqual([actual["work_id"], actual["operation_id"]], [ref["work_id"],ref["operation_id"]])
            self.assertTrue(self.worker.status(expected=ref)["active_work_confirmed"])
            with self.assertRaises(self.module.IEHError):
                invocation.checkpoint("sum-evidence", artifacts)
            effects.append({"reply": "原工位已计算", "artifacts": artifacts})
            with self.assertRaises(self.module.IEHError):
                invocation.started()

        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(self.worker.run_exact, ref, already_running_worker_handler)
            b = pool.submit(self.worker.run_exact, ref, already_running_worker_handler)
            observations = [a.result(), b.result()]
        self.assertEqual(sum(v["handler_invoked_now"] for v in observations), 1)
        self.assertEqual(len(effects), 1)
        with self.assertRaises(self.module.IEHError):
            called[0].checkpoint("sum-evidence", {"summary.md": "value=23"})
        repeat = self.worker.run_exact(ref, already_running_worker_handler)
        self.assertTrue(repeat["start_observed"])
        self.assertFalse(repeat["handler_invoked_now"] or repeat["remote_send"] or repeat["native_host_connected"])
        status = self.base.goal_proc("status", grant=self.base.grant)["operation"]
        self.assertEqual((status["operation_id"], status["started_source"], status["status"], status["last_kind"]),
                         (ref["operation_id"], "external_pull", "STARTED", "PROGRESS"))
        held = self.base.file_state(self.base.db, self.base.ticket)
        self.assertEqual(self.cli(ref)["phase"], "start_observed")
        self.assertEqual(held, self.base.file_state(self.base.db, self.base.ticket))
        with patch.object(self.module.external, "now_ms", return_value=self.module.external.now_ms() + 30_000):
            stale = self.worker.status(expected=ref)
            self.assertEqual(stale["phase"], "reconcile_only")
            self.assertTrue(stale["start_observed"])
            self.assertFalse(stale["active_work_confirmed"])
        final = self.submit(ref["operation_id"], effects[0])
        self.assertEqual(final["verdict"], "MET")
        done = self.cli(ref)
        self.assertEqual(done["phase"], "terminal_observed")
        self.assertFalse(done["active_work_confirmed"])

    def test_one_resident_process_owns_both_work_items_without_host_waking(self):
        grant, _, first_op = self.base.assign(3)  # Fresh Anonymous third seat, not the user's seat.
        original = self.module.ExistingWorker(state=self.base.goal_dir, token_file=grant)
        with subprocess.Popen([sys.executable, "-I", "-B", "-c", RESIDENT, str(fixture.PACKAGE),
                               str(self.base.goal_dir), str(grant), first_op], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=self.base.env) as child:
            def send(obj):
                child.stdin.write(json.dumps(obj) + "\n")
                child.stdin.flush()
            def receive():
                ready, _, _ = select.select([child.stdout], [], [], 8)
                self.assertTrue(ready, "resident worker had no exact receipt")
                line = child.stdout.readline()
                self.assertTrue(line, "resident worker exited before the exact receipt")
                return json.loads(line)
            try:
                send({"next":"predecessor"})
                first = receive()
                self.assertEqual((first["pid"], first["event"]), (child.pid, "predecessor_settled"))
                self.assertEqual(first["result"]["verdict"], "MET")
                ref, _ = self._approve_successor(first["result"], first_op, 3, original)
                send(ref)
                active = receive()
                self.assertEqual((active["pid"], active["event"]), (child.pid, "handler_started"))
                self.assertEqual(active["report"]["work"], ref)
                self.assertTrue(active["report"]["start_observed"] and original.status(expected=ref)["active_work_confirmed"])
                self.assertIsNone(child.poll())
                send({"next":"finish"})
                end = receive()
                self.assertEqual((end["pid"], end["event"]), (child.pid, "finished"))
                self.assertEqual(end["report"]["phase"], "terminal_observed")
                self.assertEqual(child.wait(timeout=3),0)
            finally:
                if child.poll() is None:
                    child.kill()

    def test_no_handler_or_wrong_work_scope_never_claims_a_new_offer(self):
        ref, _ = self.successor()
        held = self.base.file_state(self.base.db, self.base.ticket)
        self.assertEqual(self.worker.run_exact(ref, None)["phase"], "existing_handler_unavailable")
        for wrong in ({"operation_id": self.legacy_operation}, {"round": 1}, {"work_id": "old-work"},
                      {"binding_sha256": "0"*64}, {"goal_epoch": 2}, {"work_sha256": "f"*64}):
            with self.subTest(wrong=wrong):
                changed = {**ref, **wrong}
                denied = self.worker.run_exact(changed, lambda _: self.fail("must not invoke handler"))
                self.assertEqual(denied["phase"], "reference_changed")
        self.assertEqual(held, self.base.file_state(self.base.db, self.base.ticket))
        self.assertEqual(self.cli(ref)["phase"], "ready_for_exact_pull")

    def test_acceptance_without_handler_start_remains_reconciliation_and_no_replay(self):
        ref, _ = self.successor()
        entered = []

        def lost(invocation):
            entered.append(invocation.reference["work_id"])
            raise TimeoutError("pretend transport vanished without a worker start")

        attempt = self.worker.run_exact(ref, lost)
        self.assertEqual(attempt["phase"], "reconcile_only")
        self.assertTrue(attempt["handler_invoked_now"])
        self.assertFalse(attempt["start_observed"])
        self.assertEqual(self.worker.run_exact(ref, lost)["phase"], "reconcile_only")
        self.assertEqual(entered, [ref["work_id"]])
        p = self.base.goal_proc("status", grant=self.base.grant)["operation"]
        self.assertEqual((p["dispatch_state"], p["status"]), ("ATTEMPTED", "AUTHORIZED"))

    def test_reservation_with_no_claim_ack_is_not_ready_even_if_sql_is_unclaimed(self):
        ref, _ = self.successor()
        from ieh_parent6_successor import Parent6SuccessorState
        with patch.object(Parent6SuccessorState, "claim", side_effect=OSError):
            result = self.worker.run_exact(ref, lambda _: self.fail("claim not admitted"))
        self.assertEqual(result["phase"], "reconcile_only")
        self.assertFalse(result["handler_invoked_now"])
        self.assertEqual(self.cli(ref)["phase"], "reconcile_only")
        op = self.base.goal_proc("status", grant=self.base.grant)["operation"]
        self.assertEqual((op["dispatch_state"], op["status"]), ("UNCLAIMED", "AUTHORIZED"))
        self.assertEqual(self.worker.run_exact(ref, lambda _: self.fail("pending acknowledgement"))["phase"],
                         "reconcile_only")

    def test_third_party_start_is_not_this_handler_evidence_and_legacy_has_no_new_work(self):
        unavailable = self.worker.status()
        self.assertEqual(unavailable["phase"], "verified_work_binding_unavailable")
        self.assertFalse(unavailable["start_observed"])
        ref, _ = self.successor()
        self.base.goal_proc("claim", "--expect-operation", ref["operation_id"], grant=self.base.grant)
        self.base.goal_proc("started", "--operation", ref["operation_id"], grant=self.base.grant)
        actual = self.cli(ref)
        self.assertEqual(actual["phase"], "reconcile_only")
        self.assertFalse(actual["start_observed"])
        self.assertEqual(self.worker.run_exact(ref, lambda _: self.fail("already claimed"))["phase"], "reconcile_only")


if __name__ == "__main__":
    unittest.main(verbosity=2)
