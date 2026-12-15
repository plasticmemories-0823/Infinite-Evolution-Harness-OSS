"""Black-box local Parent 6 restart. All PIDs, grants, artifacts and Goals are fixture-only."""
from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import secrets
import signal
import sqlite3
import subprocess
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_ieh_parent6_continuity as fixture
import ieh_parent6_local_recovery as rec


class LocalRecovery(unittest.TestCase):
    def setUp(self):
        self.f = f = fixture.RealContinuity()
        self.addCleanup(f.doCleanups)
        f.setUp()
        outer = os.environ.get("IEH_QA_OUTER_NETNS")
        if outer:
            self.assertNotEqual(os.readlink("/proc/self/ns/net"), outer)
        self.directory, self.grant = f.tmp/"supervisor", f.controls/"dot0-recovery-grant"
        self.directory.mkdir(mode=0o700)
        self.seat = 3

    def command(self, plan, fd, seconds=120):
        f = self.f
        return f.argv("ieh-parent6-local-recovery", "serve", "--state", f.state, "--goal-id", f.goal,
                      "--project-id", f.project, "--plan", plan, "--plan-sha256", fixture.sha(plan.read_bytes()),
                      "--parent-key-fd", fd, "--control-directory", self.directory, "--recovery-grant-out", self.grant,
                      "--recovery-seconds", seconds, "--poll-seconds", .2)

    def find(self, predicate, *, timeout=10):
        end = time.monotonic()+timeout
        while time.monotonic() < end:
            found = predicate()
            if found:
                return found
            time.sleep(.04)
        self.fail("expected exact process/ledger transition was not observed")

    def spawn(self, plan, *, seconds=120):
        f = self.f
        log = f.tmp/"supervisor.log"
        with f.key.open("rb") as key, log.open("wb") as out:
            fd = key.fileno()
            p = subprocess.Popen(self.command(plan,fd,seconds), env=f.env, cwd=f.home,
                                 pass_fds=(fd,), stdout=out, stderr=subprocess.STDOUT)
        def stop():
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(timeout=5)
        self.addCleanup(stop)
        def ready():
            payload = log.read_bytes()
            self.assertNotIn(f.secret.encode(), payload)
            rows = payload.splitlines() if payload.endswith(b"\n") else []
            if rows:
                body = json.loads(rows[0])
                self.assertEqual(body["status"], "supervisor_ready", rows)
                self.assertEqual(body["broker_pid"], p.pid)
                return body["old_pid"]
            self.assertIsNone(p.poll(), payload)
        self.broker, self.old, self.plan = p, self.find(ready), plan
        return self.old

    def prepare_started(self):
        f = self.f
        self.op = f.bind(self.seat)
        f.claim(self.seat, self.op)
        f.start(self.seat, self.op)
        plan = f.plan("approved.json",
                      (self.seat,[fixture.item("fixed-review", "Review the new anonymous handoff note", "next")]))
        self.spawn(plan)

    def produce(self, verb="restart-local", *, grant=None, expected=0):
        doc = self.f.call("ieh-dot0", verb, "--recovery-grant", grant or self.grant, expected=expected)
        self.assertFalse(doc.get("native_session_restart") or doc.get("worker_dispatch") or doc.get("host_restart"))
        return doc

    def exited(self):
        try:
            return (Path("/proc") / str(self.old) / "stat").read_text().split(") ",1)[1][0] == "Z"
        except FileNotFoundError:
            return True

    def die(self):
        raw = (Path("/proc") / str(self.old) / "stat").read_text()
        # Only signal the ready PID of our own anonymous process supervisor.
        self.assertEqual(int(raw[raw.rindex(")")+2:].split()[1]), self.broker.pid)
        os.kill(self.old, signal.SIGKILL)
        self.find(self.exited)

    def current(self):
        return self.f.actor(self.seat, "status")["operation"]

    def original_bindings(self):
        with closing(sqlite3.connect(self.f.db.as_uri()+"?mode=ro",uri=True)) as db:
            return db.execute("SELECT seat,binding_id FROM workers WHERE goal_id=? ORDER BY seat",
                              (self.f.goal,)).fetchall()

    def test_live_old_refused_then_real_wait_lease_and_one_distinct_pid(self):
        self.prepare_started()
        f = self.f
        before = f.ledger()
        original = self.current()
        bindings = self.original_bindings()
        self.assertEqual(self.produce(expected=4)["reason"], "original_watcher_exit_not_confirmed")
        with (self.directory / rec.LEASE).open("rb+") as lock:
            with self.assertRaises(BlockingIOError):
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.assertEqual(self.produce("restart-local-status")["status"], "no_recorded_attempt")
        self.assertEqual(before, f.ledger())
        self.die()
        # Separate OFD held by the test, after the real Old PID exited.
        with (self.directory / rec.LEASE).open("rb+") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            self.assertEqual(self.produce(expected=4)["reason"], "original_watcher_lease_held")
            self.assertFalse((self.directory/"consumed.json").exists())
        result = self.produce()
        self.assertEqual((result["status"],result["old_pid"],result["old_wait_returncode"]),
                         ("restarted",self.old,-signal.SIGKILL))
        self.assertTrue(result["old_wait_confirmed"] and result["lease_verified"] and result["replacement_ready_receipt"])
        self.assertNotEqual(result["new_pid"],self.old)
        raw = (Path("/proc")/str(result["new_pid"])/"stat").read_text()
        self.assertEqual(int(raw[raw.rindex(")")+2:].split()[1]), self.broker.pid)
        self.assertEqual((self.current()["operation_id"], self.current()["goal_epoch"]),
                         (self.op, original["goal_epoch"]))
        self.assertEqual(self.original_bindings(),bindings)
        self.assertEqual(before, f.ledger())
        spent = (self.directory/"consumed.json").read_bytes()
        self.assertEqual(self.produce(expected=4)["status"], "reconcile_only")
        self.assertEqual(self.produce("restart-local-status"),result)
        f.settle(self.seat,self.op)
        successor = self.find(lambda: (x := self.current())["round"] == 2 and x)
        self.assertEqual((successor["status"],successor["dispatch_state"]),("AUTHORIZED","UNCLAIMED"))
        with closing(sqlite3.connect(f.db.as_uri()+"?mode=ro",uri=True)) as db:
            rows = db.execute("SELECT operation_id,after_operation_id FROM operations "
                              "WHERE goal_id=? AND seat=? ORDER BY round",(f.goal,self.seat)).fetchall()
        self.assertEqual(rows,[(self.op,None),(successor["operation_id"],self.op)])
        time.sleep(.35)
        self.assertEqual(self.current()["operation_id"],successor["operation_id"])
        self.assertEqual((self.directory/"consumed.json").read_bytes(),spent)
        print("REAL_LOCAL_WATCHER",json.dumps({"old_pid": self.old,"new_pid":result["new_pid"],
              "supervisor_pid": self.broker.pid,"old_wait":result["old_wait_returncode"],
              "same_goal":True,"same_bindings":True,"before_completion_unchanged":True,
              "successor_round":2,"worker_claimed_by_recovery":False}))

    def test_wrong_capability_and_changed_binding_refused_without_consumption(self):
        self.prepare_started()
        original = json.loads(self.grant.read_bytes())
        wrong = fixture.file(self.f.controls/"other-capability", dict(original,token=secrets.token_hex(32)))
        self.assertEqual(self.produce(grant=wrong,expected=4)["reason"], "exact_recovery_capability_required")
        self.die()
        self.f.bind(2)  # Distinct current roster; same Goal and same plan bytes.
        before = self.f.ledger()
        self.assertEqual(self.produce(expected=4)["status"], "denied")
        self.assertEqual(self.produce("restart-local-status")["status"], "no_recorded_attempt")
        self.assertEqual(before, self.f.ledger())

    def test_dropped_real_client_reply_reconciles_and_cannot_retry(self):
        self.prepare_started()
        self.die()
        grant = json.loads(self.grant.read_bytes())
        before = self.f.ledger()
        # A real authenticated submission; requester leaves without reading its receipt.
        rec.submit_request(self.directory,grant)
        self.find(lambda: (self.directory/"result.json").is_file())
        status = self.produce("restart-local-status")
        self.assertEqual(status["status"],"restarted")
        self.assertNotEqual(status["old_pid"], status["new_pid"])
        self.assertEqual(self.produce(expected=4)["reason"],"single_recovery_already_consumed")
        self.assertEqual(before,self.f.ledger())

    def test_expired_and_paused_guards_never_launch_or_consume(self):
        f = self.f
        op = f.bind(self.seat)
        plan = f.plan("waiting.json",(self.seat,[{"condition":"waiting_approval","work":None}]))
        self.spawn(plan,seconds=3)
        self.assertEqual(self.current()["operation_id"],op)
        self.die()
        f.owner("pause")
        before = f.ledger()
        self.assertEqual(self.produce(expected=4)["status"], "denied")
        deadline = json.loads(self.grant.read_bytes())["expires_at_ms"]
        self.find(lambda: rec.now_ms() >= deadline)
        self.assertEqual(self.produce(expected=4)["reason"],"recovery_authority_expired_or_stopping")
        self.assertEqual(self.produce("restart-local-status")["status"], "no_recorded_attempt")
        self.assertEqual(before,f.ledger())

    def test_attempted_without_start_remains_lookup_only_after_real_restart(self):
        f = self.f
        op = f.bind(self.seat)
        f.claim(self.seat,op)
        plan = f.plan("no-replay.json",(self.seat,[fixture.item("later-only","Check another anonymous note","later")]))
        self.spawn(plan)
        before = f.ledger()
        self.die()
        result = self.produce()
        self.assertEqual(result["status"],"restarted")
        self.assertNotEqual(result["old_pid"],result["new_pid"])
        time.sleep(.45)
        row = self.current()
        self.assertEqual((row["operation_id"],row["round"],row["status"],row["dispatch_state"]),
                         (op,1,"AUTHORIZED","ATTEMPTED"))
        self.assertIsNone(row["started_at_ms"])
        self.assertEqual(f.ledger(),before)

    def test_drifted_plan_refused_without_consumption_or_ledger_write(self):
        self.prepare_started()
        self.die()
        self.plan.write_bytes(self.plan.read_bytes()+b"\\n")
        before = self.f.ledger()
        denied = self.produce(expected=4)
        self.assertEqual(denied["reason"],"continuity_plan_sha256_mismatch")
        self.assertEqual(self.produce("restart-local-status")["status"],"no_recorded_attempt")
        self.assertEqual(self.f.ledger(),before)

    def test_routine_stop_is_not_a_fault_and_no_cold_rearm(self):
        f = self.f
        old_op = f.complete_initial(self.seat)
        before = f.ledger()
        plan = f.plan("not-approved.json",(self.seat,[{"condition":"waiting_approval","work":None}]))
        self.spawn(plan)
        # A normal no-work return (0): never restart it as a fault.
        self.find(self.exited)
        self.assertEqual(self.produce(expected=4)["reason"],"original_watcher_stopped_normally")
        self.broker.terminate()
        self.assertEqual(self.broker.wait(timeout=6),0)
        self.assertEqual(self.produce(expected=4)["status"],"reconcile_only")
        self.assertEqual(self.produce("restart-local-status")["status"],"no_recorded_attempt")
        with f.key.open("rb") as key:
            argv = self.command(plan,key.fileno())
            argv[argv.index("--recovery-grant-out")+1] = str(f.controls/"second-issuer")
            p = subprocess.run(argv,env=f.env,cwd=f.home,pass_fds=(key.fileno(),),capture_output=True,timeout=8)
        self.assertEqual((p.returncode,json.loads(p.stdout)["reason"]),
                         (4,"new_supervisor_directory_required_no_cold_rearm"))
        self.assertEqual(self.current()["operation_id"],old_op)
        self.assertEqual(before,f.ledger())


if __name__ == "__main__":
    unittest.main()
