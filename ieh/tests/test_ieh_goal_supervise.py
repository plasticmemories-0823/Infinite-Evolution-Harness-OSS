"""Run the shipped foreground watch against real, new anonymous local state.

Only explicitly test-owned children are terminated. The bounded waits here
are assertion deadlines, not production runtime or total retry limits.
"""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_ieh_goal_recover as recovery


GUARD = "ieh.goal-recover/v1"
TRAINING_EVENT = "ieh.training-auto-event/v1"


class ForegroundWatchTest(unittest.TestCase):
    def setUp(self):
        # A fixture instance, not a TestCase subclass: this suite does not
        # double count or re-run the preceding one-shot recovery suite.
        self.fixture = f = recovery.ColdRecoveryEntry()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.watch_count = 0

    def guard_argv(self, **overrides):
        f = self.fixture
        facts = dict(expected_goal_epoch=1, expected_training_epoch=1,
                     training_version=recovery.VERSION)
        facts.update(overrides)
        cmd = f.recover_command("supervise", **facts)
        return [*cmd, "--poll-seconds", "0.1"]

    def spawn(self, argv):
        f = self.fixture
        self.watch_count += 1
        log = f.root / ("watch-%d.jsonl" % self.watch_count)
        with log.open("wb") as sink:
            p = subprocess.Popen(argv, cwd=f.home, env=f.env, stdout=sink, stderr=sink,
                                 start_new_session=True)

        def close_our_group():
            if p.poll() is not None:
                return
            p.terminate()
            try:
                p.wait(8)
            except subprocess.TimeoutExpired:
                if p.poll() is None and os.getpgid(p.pid) == p.pid == os.getsid(p.pid):
                    os.killpg(p.pid, signal.SIGKILL)
                p.wait(5)
        self.addCleanup(close_our_group)
        return p, log

    @staticmethod
    def rows(log):
        return [json.loads(line) for line in log.read_bytes().splitlines(keepends=True)
                if line.endswith(b"\n") and line.strip()]

    def rows_matching(self, log, *, schema=GUARD, key="status", value=None):
        return [x for x in self.rows(log) if x.get("schema") == schema and x.get(key) == value]

    def await_row(self, p, log, *, schema=GUARD, key="status", value, count=1):
        deadline = time.monotonic() + 14
        while time.monotonic() < deadline:
            found = self.rows_matching(log, schema=schema, key=key, value=value)
            if len(found) >= count:
                return found[count - 1]
            if p.poll() is not None:
                self.fail(("watch exited before required evidence", value, p.returncode, self.rows(log)))
            time.sleep(.04)
        self.fail(("missing expected evidence", value, count, self.rows(log)))

    def quiet(self, seconds=.45):
        # Wider than four fixture polling ticks; comparison is of later
        # events/lock state, not a numerical benchmark.
        time.sleep(seconds)

    def await_connection(self, p, log, *, count=1):
        f = self.fixture
        self.await_row(p, log, schema=TRAINING_EVENT, key="event", value="runner_connected", count=count)
        self.await_row(p, log, schema=TRAINING_EVENT, key="event", value="waiting_no_new_source", count=count)
        frame = f.train("status", "--scope-id", f.scope)
        self.assertTrue(frame["runner_lock_held"])
        self.assertFalse(frame["active_work_confirmed"])
        self.assertEqual(frame["phase"], "waiting_no_new_source")
        self.assertIsNone(p.poll())
        return frame

    def checkpoint(self):
        f = self.fixture
        return recovery.readonly_fingerprint(
            f.goal, f.home, f.training / "ieh-training-auto.sqlite3",
            f.training / "advisory" / "ieh-training-auto-advisory.sqlite", f.training / "mode",
        )

    def assert_guard_exit(self, p, log, *, code, reason=None):
        self.assertEqual(p.wait(14), code, self.rows(log))
        terminal = self.rows_matching(log, value="stopped")
        self.assertTrue(terminal, self.rows(log))
        self.assertEqual(self.rows(log)[-1], terminal[-1])
        if reason is not None:
            self.assertEqual(terminal[-1].get("reason"), reason)
        return terminal[-1]

    def assert_no_new_evidence(self, log, baseline, *, original_advice):
        f = self.fixture
        self.assertFalse(self.rows_matching(log, schema=TRAINING_EVENT, key="event", value="checkpoint_verified"))
        new = f.independent_advice()
        self.assertEqual(new["active_count"], 3)
        self.assertEqual(new["active"], original_advice["active"])
        self.assertEqual(new["last_receipt_sha256"], original_advice["last_receipt_sha256"])
        f.assert_checkpoint(baseline, f.train("status"))

    def kill_owned_runner_from_event(self, guardian, launched):
        pid = launched.get("runner_pid")
        self.assertIs(type(pid), int)
        self.assertGreater(pid, 1)
        self.assertNotEqual(pid, guardian.pid)
        self.assertIsNone(guardian.poll())
        # Both identities are seeded by our Popen(start_new_session=True).
        # Verify kernel membership before signalling so a log PID alone can
        # never attribute another process to the anonymous test.
        self.assertEqual((os.getpgid(pid), os.getsid(pid)), (guardian.pid, guardian.pid))
        if hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal"):
            fd = os.pidfd_open(pid)
            try:
                self.assertEqual((os.getpgid(pid), os.getsid(pid)), (guardian.pid, guardian.pid))
                signal.pidfd_send_signal(fd, signal.SIGKILL)
            finally:
                os.close(fd)
        else:
            os.kill(pid, signal.SIGKILL)

    def test_watch_existing_then_recover_two_real_process_losses_without_replay(self):
        f = self.fixture
        token, op = f.unobserved_operation()
        original, original_log, baseline = f.start_trainer()
        self.assertEqual(sum(e.get("event") == "checkpoint_verified" for e in f.events(original_log)), 3)
        advice = f.independent_advice()
        frozen = self.checkpoint()

        guard, log = self.spawn(self.guard_argv())
        self.await_row(guard, log, value="waiting_existing_runner")
        self.quiet()
        self.assertIsNone(original.poll())
        self.assertFalse(self.rows_matching(log, value="runner_launched"))
        self.assertEqual(len(self.rows_matching(log, value="waiting_existing_runner")), 1)
        self.assertEqual(frozen, self.checkpoint())

        original.kill()
        self.assertEqual(original.wait(5), -signal.SIGKILL)
        self.await_connection(guard, log)
        owned = self.await_row(guard, log, value="runner_launched")
        self.assertFalse(owned["runner_started"])
        self.assertFalse(owned["goal_worker_dispatch"])
        self.assertFalse(owned["automatic_host_wake"])
        self.assertNotEqual(owned["runner_pid"], original.pid)
        self.assertEqual(f.train("run", "--scope-id", f.scope, expected=4)["reason"],
                         "automatic_runner_already_connected")
        self.assert_no_new_evidence(log, baseline, original_advice=advice)
        self.assertEqual(frozen, self.checkpoint())
        unknown = f.worker(token, "status")["operation"]
        self.assertEqual(unknown["operation_id"], op)
        self.assertTrue(unknown["needs_reconciliation"])

        self.kill_owned_runner_from_event(guard, owned)
        dead = self.await_row(guard, log, value="runner_exited")
        self.assertEqual(dead.get("returncode"), -signal.SIGKILL)
        retry = self.await_row(guard, log, value="retry_scheduled")
        self.assertTrue(0 < retry.get("retry_in_seconds", 0) <= 60)
        self.await_connection(guard, log, count=2)
        again = self.rows_matching(log, value="runner_launched")
        self.assertEqual(len(again), 2)
        self.assertNotEqual(again[1]["runner_pid"], owned["runner_pid"])
        self.assert_no_new_evidence(log, baseline, original_advice=advice)
        self.assertEqual(frozen, self.checkpoint())

        guard.terminate()
        self.assert_guard_exit(guard, log, code=0, reason="signal_sigterm")
        self.quiet()
        status = f.train("status")
        self.assertTrue(status["enabled"])
        self.assertFalse(status["runner_lock_held"])
        self.assertEqual(len(self.rows_matching(log, value="runner_launched")), 2)
        self.assert_no_new_evidence(log, baseline, original_advice=advice)
        self.assertEqual(frozen, self.checkpoint())

    def test_explicit_training_stop_disarms_watch_permanently_for_epoch(self):
        f = self.fixture
        original, _, baseline = f.start_trainer()
        original.kill()
        original.wait(5)
        guard, log = self.spawn(self.guard_argv())
        self.await_connection(guard, log)
        stopped = f.train("stop")
        self.assertEqual(stopped["epoch"], baseline["epoch"] + 1)
        self.assertFalse(stopped["enabled"])
        self.assert_guard_exit(guard, log, code=0)
        self.assertEqual(len(self.rows_matching(log, value="runner_launched")), 1)
        frozen = self.checkpoint()
        blocked = f.one(self.guard_argv(), expected=4)
        self.assertEqual(blocked.get("status"), "denied")
        self.assertFalse(f.train("status")["runner_lock_held"])
        self.assertEqual(frozen, self.checkpoint())

    def test_goal_pause_changes_epoch_and_does_not_signal_existing_runner(self):
        f = self.fixture
        original, _, baseline = f.start_trainer()
        advice = f.independent_advice()
        guard, log = self.spawn(self.guard_argv())
        self.await_row(guard, log, value="waiting_existing_runner")
        self.assertEqual(f.owner("pause")["goal_status"], "PAUSED")
        self.assert_guard_exit(guard, log, code=0)
        self.assertFalse(self.rows_matching(log, value="runner_launched"))
        self.assertIsNone(original.poll(), "watch must not signal a process it didn't launch")
        self.assert_no_new_evidence(log, baseline, original_advice=advice)
        original.kill()
        original.wait(5)
        self.assertEqual(f.owner("resume")["goal_status"], "ACTIVE")
        blocked = f.one(self.guard_argv(), expected=4)
        self.assertEqual(blocked.get("reason"), "goal_epoch_mismatch")
        self.assertFalse(f.train("status")["runner_lock_held"])

    def test_goal_cancel_does_not_relaunch_owned_runner(self):
        f = self.fixture
        original, _, baseline = f.start_trainer()
        advice = f.independent_advice()
        original.kill()
        original.wait(5)
        watch, log = self.spawn(self.guard_argv())
        self.await_connection(watch, log)
        self.assertEqual(f.owner("cancel")["goal_status"], "CANCELLED")
        self.assert_guard_exit(watch, log, code=0)
        self.assertEqual(len(self.rows_matching(log, value="runner_launched")), 1)
        self.assertFalse(f.train("status")["runner_lock_held"])
        self.assert_no_new_evidence(log, baseline, original_advice=advice)

    def test_underlying_training_revocation_stops_owned_then_refuses_reentry(self):
        f = self.fixture
        original, _, baseline = f.start_trainer()
        original.kill()
        original.wait(5)
        guard, log = self.spawn(self.guard_argv())
        self.await_connection(guard, log)
        revoked = f.call("ieh-training-mode", "--state", f.training / "mode", "disable")
        self.assertFalse(revoked["enabled"])
        self.assert_guard_exit(guard, log, code=0)
        self.assertEqual(len(self.rows_matching(log, value="runner_launched")), 1)
        denied = f.one(self.guard_argv(), expected=4)
        self.assertEqual(denied.get("reason"), "isolated_training_mode_off")
        after = f.train("status")
        self.assertFalse(after["runner_lock_held"])
        f.assert_checkpoint(baseline, after)

    def test_sigterm_watch_without_child_leaves_existing_lock_owner_untouched(self):
        f = self.fixture
        existing, _, baseline = f.start_trainer()
        advice = f.independent_advice()
        before = self.checkpoint()
        guard, log = self.spawn(self.guard_argv())
        self.await_row(guard, log, value="waiting_existing_runner")
        guard.terminate()
        self.assert_guard_exit(guard, log, code=0, reason="signal_sigterm")
        self.assertFalse(self.rows_matching(log, value="runner_launched"))
        self.assertIsNone(existing.poll())
        self.assertTrue(f.train("status")["runner_lock_held"])
        self.assert_no_new_evidence(log, baseline, original_advice=advice)
        self.assertEqual(before, self.checkpoint())

    def test_both_byte_identical_control_db_replacements_fail_closed(self):
        f = self.fixture
        original, _, baseline = f.start_trainer()
        # Pause the *anonymous fixture* without dropping its lock, so this
        # test isolates the guard's identity check rather than the runner's
        # response to an intervening rename.
        original.send_signal(signal.SIGSTOP)
        try:
            for i, database in enumerate((f.goal / "ieh-parent6-external.sqlite3",
                                           f.training / "ieh-training-auto.sqlite3")):
                with self.subTest(database=database.name):
                    guard, log = self.spawn(self.guard_argv())
                    self.await_row(guard, log, value="waiting_existing_runner")
                    old = database.stat()
                    original_bytes = database.read_bytes()
                    alias = f.root / ("anonymous-copy-%d.sqlite" % i)
                    with os.fdopen(os.open(alias, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as stream:
                        stream.write(original_bytes)
                        stream.flush()
                        os.fsync(stream.fileno())
                    os.replace(alias, database)
                    new = database.stat()
                    self.assertNotEqual((new.st_dev, new.st_ino), (old.st_dev, old.st_ino))
                    self.assertEqual(database.read_bytes(), original_bytes)
                    self.assert_guard_exit(guard, log, code=4, reason="supervisor_control_ledger_replaced")
                    self.assertFalse(self.rows_matching(log, value="runner_launched"))
                    self.assertIsNone(original.poll())
                    self.assertTrue(f.train("status")["runner_lock_held"])
        finally:
            if original.poll() is None:
                original.send_signal(signal.SIGCONT)
        f.assert_checkpoint(baseline, f.train("status"))

    def test_missing_guard_fields_and_scope_not_previously_attached_fail_closed(self):
        f = self.fixture
        before = recovery.readonly_fingerprint(f.goal, f.training, f.home)
        no_expected_epoch = f.one(self.guard_argv(expected_training_epoch=None), expected=4)
        self.assertEqual(no_expected_epoch.get("status"), "denied")
        complete_but_fresh = f.one(self.guard_argv(), expected=4)
        self.assertEqual(complete_but_fresh.get("reason"), "isolated_advisory_reconciliation_required")
        self.assertFalse(f.train("status")["runner_lock_held"])
        self.assertEqual(before, recovery.readonly_fingerprint(f.goal, f.training, f.home))


if __name__ == "__main__":
    previous = os.environ.get("IEH_QA_OUTER_NETNS")
    if previous:
        assert os.readlink("/proc/self/ns/net") != previous
        assert {line.split(":")[0].strip()
                for line in Path("/proc/self/net/dev").read_text().splitlines()[2:]} <= {"lo"}
    unittest.main()

