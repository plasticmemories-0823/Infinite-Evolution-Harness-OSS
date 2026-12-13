"""Independent subprocess acceptance of local recovery, not a host reboot test.

All capabilities, work, Goal, and trainer state are new anonymous fixtures.
Only PIDs created here are signalled. No app, backend, or model is contacted.
"""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import stat
import subprocess
import tempfile
import time
import unittest


IEH = Path(__file__).resolve().parents[1]
VERSION = "9eaf2897bd527b1663e920534c69274f31ed83e6"
SCHEMA = "ieh.goal-recover/v1"
OTHER = "ab" * 32


def private_file(path, obj):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(obj if isinstance(obj, str) else json.dumps(obj))
    return path


def readonly_fingerprint(*roots):
    """Ignore atime (a lawful read can update it), include names, bytes and mtime."""
    out = {}
    for root in roots:
        for path in (root, *sorted(root.rglob("*"))):
            s = path.lstat()
            relative = (str(root), str(path.relative_to(root)))
            payload = None
            if stat.S_ISREG(s.st_mode):
                payload = hashlib.sha256(path.read_bytes()).hexdigest()
            elif stat.S_ISLNK(s.st_mode):
                payload = os.readlink(path)
            out[relative] = (s.st_dev, s.st_ino, s.st_mode, s.st_mtime_ns, payload)
    return out


class ColdRecoveryEntry(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(prefix="ieh-anonymous-recovery-")
        self.addCleanup(d.cleanup)
        self.root = Path(d.name).resolve()
        self.home = self.root / "home"
        self.goal = self.root / "external-goal"
        self.training = self.root / "training"
        self.credentials = self.root / "capability-files"
        for path in (self.home, self.goal, self.training, self.credentials):
            path.mkdir(mode=0o700)
        self.env = {"PATH": "/usr/bin:/bin", "HOME": str(self.home), "LANG": "C.UTF-8"}
        self.parent = secrets.token_hex(32)
        self.parent_file = private_file(self.credentials / "anonymous-parent.key", self.parent + "\n")
        self.rules = private_file(self.root / "anonymous-rules.json", {
            "schema": "ieh.parent6-external-rules/v1",
            "artifacts": ["proof.md"],
            "checks": [{"id": "qa", "artifact": "proof.md", "kind": "text-contains", "value": "checked"}],
        })
        self.goal_digest = self.call("ieh-goal", "anonymous cold-recovery QA with checked proof")["goal_text_sha256"]
        setup = self.owner("setup", "--rules", self.rules)
        self.assertEqual(setup["status"], "setup_ready")
        self.project = setup["project_id"]
        enabled = self.train("enable", "--version", VERSION)
        self.assertTrue(enabled["enabled"])
        self.scope = enabled["scope_id"]
        self.known_processes = 0

    def command(self, name, *args):
        return [str(IEH / "bin" / name), *map(str, args)]

    def one(self, command, *, expected=0):
        p = subprocess.run(command, cwd=self.home, env=self.env, capture_output=True,
                           text=True, timeout=10)
        self.assertEqual(p.returncode, expected, (Path(command[0]).name, p.stdout, p.stderr))
        self.assertNotIn(self.parent, p.stdout + p.stderr)
        return json.loads(p.stdout)

    def call(self, name, *args, expected=0):
        return self.one(self.command(name, *args), expected=expected)

    def owner(self, *args, expected=0):
        return self.call("ieh-parent6-external", "--state", self.goal, "--parent-key-file",
                         self.parent_file, *args, expected=expected)

    def worker(self, token, *args, expected=0):
        return self.call("ieh-parent6-external", "--state", self.goal, "--token-file", token,
                         *args, expected=expected)

    def unobserved_operation(self, *, seat=3):
        token = self.credentials / ("anonymous-worker-%d.grant" % seat)
        self.owner("assign", "--seat", seat, "--worker", "anonymous-seat-%d" % seat,
                   "--binding", "anonymous-binding-%d" % seat, "--token-out", token)
        claim = self.worker(token, "claim")
        self.assertEqual(claim["status"], "claimed")
        op = claim["request"]["operation_id"]
        status = self.worker(token, "status")["operation"]
        self.assertEqual((status["operation_id"], status["status"], status["dispatch_state"]),
                         (op, "AUTHORIZED", "ATTEMPTED"))
        self.assertTrue(status["needs_reconciliation"])
        return token, op

    def train(self, *args, expected=0):
        return self.call("ieh-training-auto", "--state", self.training, *args, expected=expected)

    def recover_command(self, action, *, goal=None, project=None, goal_path=None,
                        training_path=None, scope=None, previous_boot=None, expected_goal_epoch=None,
                        expected_training_epoch=None, training_version=None):
        cmd = self.command("ieh-goal-recover", "--goal-state", goal_path or self.goal, "--goal-id",
                           goal or self.goal_digest, "--project-id", project or self.project,
                           "--training-state", training_path or self.training, "--training-scope-id",
                           scope or self.scope)
        for flag, value in (("--previous-boot-sha256", previous_boot),
                            ("--expected-goal-epoch", expected_goal_epoch),
                            ("--expected-training-epoch", expected_training_epoch),
                            ("--training-version", training_version)):
            if value is not None:
                cmd.extend((flag, str(value)))
        return [*cmd, action]

    def recover(self, action, *, expected=0, **selection):
        out = self.one(self.recover_command(action, **selection), expected=expected)
        self.assertEqual(out["schema"], SCHEMA)
        return out

    def process(self, argv):
        self.known_processes += 1
        log = self.root / ("subprocess-%d.jsonl" % self.known_processes)
        with log.open("wb") as sink:
            p = subprocess.Popen(argv, cwd=self.home, env=self.env, stdout=sink, stderr=sink)

        def cleanup():
            if p.poll() is None:
                # This test never discovers or kills another process.
                p.kill()
                p.wait(5)
        self.addCleanup(cleanup)
        return p, log

    @staticmethod
    def events(log):
        return [json.loads(line) for line in log.read_text().splitlines() if line.strip()]

    def wait_idle(self, p, log):
        deadline = time.monotonic() + 10
        frame = None
        while time.monotonic() < deadline:
            if p.poll() is not None:
                self.fail(("anonymous trainer exited before idle", p.returncode, log.read_text()))
            frame = self.train("status", "--scope-id", self.scope)
            if (frame["phase"] == "waiting_no_new_source" and frame["runner_lock_held"]
                    and frame["completed_pins"] == 3):
                # Persisted 'waiting' can predate this process. Require the
                # newly held lock AND this process's new runner event.
                lines = log.read_bytes()
                ready = b'"event":"runner_connected"' in lines and b'"event":"waiting_no_new_source"' in lines
                if ready:
                    self.assertTrue(frame["isolated_catalog_confirmed"])
                    self.assertEqual((frame["distinct_behaviors"], frame["isolated_active_count"]), (3, 3))
                    self.assertFalse(frame["active_work_confirmed"])
                    return frame
            time.sleep(.05)
        self.fail(("no actual trainer idle evidence", frame, log.read_text()))

    def start_trainer(self):
        p, log = self.process(self.command("ieh-training-auto", "--state", self.training, "run",
                                           "--scope-id", self.scope, "--idle-seconds", "1"))
        return p, log, self.wait_idle(p, log)

    def independent_advice(self):
        code = (
            "from pathlib import Path\nimport json,sys\nsys.path.insert(0,sys.argv[1])\n"
            "from ieh_training_auto_promote import read_status\n"
            "print(json.dumps(read_status(Path(sys.argv[2]),scope=sys.argv[3],version=sys.argv[4])))\n"
        )
        return self.one(["/usr/bin/python3", "-I", "-B", "-c", code, str(IEH / "server"),
                         str(self.training / "advisory"), self.scope, VERSION])

    def assert_checkpoint(self, baseline, new):
        keys = ("scope_id", "version", "epoch", "revision", "updated_at_ms", "completed_pins",
                "distinct_behaviors", "isolated_active_count", "last_receipt_sha256",
                "isolated_last_receipt_sha256")
        self.assertEqual({k: baseline[k] for k in keys}, {k: new[k] for k in keys})

    def test_real_process_death_resume_keeps_receipts_and_no_second_runner(self):
        token, op = self.unobserved_operation()
        first, log, baseline = self.start_trainer()
        self.assertEqual(sum(e.get("event") == "checkpoint_verified" for e in self.events(log)), 3)
        advisory = self.independent_advice()
        before = readonly_fingerprint(self.goal, self.training, self.home)
        self.assertEqual(advisory["active_count"], 3)

        attached = self.recover("status")
        self.assertEqual((attached["goal"]["phase"], attached["goal"]["epoch"]), ("ACTIVE", 1))
        self.assertEqual(attached["training"]["phase"], "running")
        self.assertEqual(attached["training"]["runner_phase"], "waiting_no_new_source")
        self.assertFalse(attached["training"]["active_work_confirmed"])
        self.assertEqual(self.recover("resume")["status"], "already_running")
        self.assertIsNone(first.poll())
        self.assertEqual(before, readonly_fingerprint(self.goal, self.training, self.home))

        # Real process failure; synthetic boot hint does NOT reboot the kernel.
        first.kill()
        first.wait(5)
        self.assertNotEqual(first.returncode, 0)
        lost = self.recover("status", previous_boot=OTHER)
        self.assertEqual(lost["training"]["phase"], "enabled_disconnected")
        self.assertEqual(lost["reconciliation_required_count"], 1)
        self.assert_checkpoint(baseline, self.train("status", "--scope-id", self.scope))
        self.assertEqual(before, readonly_fingerprint(self.goal, self.training, self.home))

        second, out = self.process(self.recover_command("resume", previous_boot=OTHER))
        current = self.wait_idle(second, out)
        self.assert_checkpoint(baseline, current)
        self.assertEqual(advisory["active"], self.independent_advice()["active"])
        self.assertEqual(advisory["last_receipt_sha256"], self.independent_advice()["last_receipt_sha256"])
        recovered_events = self.events(out)
        self.assertEqual(recovered_events[0]["status"], "handoff")
        self.assertFalse(recovered_events[0]["runner_started"])
        self.assertEqual(recovered_events[1]["event"], "runner_connected")
        self.assertFalse(any(e.get("event") == "checkpoint_verified" for e in recovered_events))
        self.assertEqual(self.recover("resume")["status"], "already_running")
        self.assertIsNone(second.poll())
        self.assertEqual(before, readonly_fingerprint(self.goal, self.training, self.home))

        again = self.worker(token, "claim")
        self.assertEqual((again["status"], again["request"], again["operation"]["operation_id"]),
                         ("already_attempted", None, op))
        stopped = self.train("stop")
        self.assertEqual(stopped["epoch"], baseline["epoch"] + 1)
        self.assertFalse(stopped["enabled"])
        self.assertEqual(second.wait(timeout=6), 0)
        snapshot = readonly_fingerprint(self.goal, self.training)
        self.assertEqual(self.recover("status")["training"]["phase"], "disabled")
        blocked = self.recover("resume", expected=4)
        self.assertEqual(blocked["reason"], "automatic_training_off")
        self.assertEqual(snapshot, readonly_fingerprint(self.goal, self.training))

    def test_exact_scope_mismatches_and_no_copied_volume_write(self):
        p, _, _ = self.start_trainer()
        p.kill()
        p.wait(5)
        copied = self.root / "copied-goal"
        shutil.copytree(self.goal, copied)
        copied_training = self.root / "copied-training"
        shutil.copytree(self.training, copied_training)
        symlink = self.root / "training-link"
        symlink.symlink_to(self.training, target_is_directory=True)
        absent = self.root / "no-training-state"
        untouched = readonly_fingerprint(self.goal, self.training, copied, copied_training, self.home)
        for bad, code in (
            ({"goal": OTHER}, "current_saved_goal_mismatch"),
            ({"project": OTHER}, "goal_project_identity_mismatch"),
            ({"scope": OTHER}, "original_training_scope_unverified"),
            ({"goal_path": copied}, "goal_project_identity_mismatch"),
            ({"training_path": copied_training}, "original_training_scope_unverified"),
            ({"training_path": symlink}, "original_training_scope_unverified"),
            ({"training_path": absent}, "original_training_scope_unverified"),
            ({"expected_goal_epoch": 2}, "goal_epoch_mismatch"),
            ({"expected_training_epoch": 2}, "training_epoch_mismatch"),
            ({"training_version": "unrelated-local-release"}, "training_version_mismatch"),
        ):
            with self.subTest(selection=bad):
                status = self.recover("status", expected=4, **bad)
                self.assertEqual((status["status"], status["reason"]), ("unconfirmed", code))
                denied = self.recover("resume", expected=4, **bad)
                self.assertEqual((denied["status"], denied["reason"]), ("denied", code))
                self.assertFalse(self.train("status")["runner_lock_held"])
                self.assertEqual(untouched,
                                 readonly_fingerprint(self.goal, self.training, copied, copied_training, self.home))
                self.assertFalse(absent.exists())

        other_home = self.root / "another-anonymous-home"
        other_home.mkdir(mode=0o700)
        original_home = self.env["HOME"]
        try:
            self.env["HOME"] = str(other_home)
            newest = self.call("ieh-goal", "another explicit anonymous saved Goal")
            self.assertNotEqual(newest["goal_text_sha256"], self.goal_digest)
            frozen = readonly_fingerprint(self.goal, self.training, self.home, other_home)
            self.assertEqual(self.recover("resume", expected=4)["reason"], "current_saved_goal_mismatch")
            self.assertEqual(frozen, readonly_fingerprint(self.goal, self.training, self.home, other_home))
        finally:
            self.env["HOME"] = original_home

    def test_goal_pause_blocks_recovery_and_old_attempt_not_reoffered(self):
        token, op = self.unobserved_operation()
        p, _, _ = self.start_trainer()
        p.kill()
        p.wait(5)
        self.assertEqual(self.owner("pause")["goal_status"], "PAUSED")
        before = readonly_fingerprint(self.goal, self.training)
        self.assertEqual(self.recover("status")["goal"]["phase"], "PAUSED")
        self.assertEqual(self.recover("resume", expected=4)["reason"], "goal_not_active")
        self.assertEqual(before, readonly_fingerprint(self.goal, self.training))

        self.assertEqual(self.owner("resume")["goal_status"], "ACTIVE")
        back = self.recover("status")
        self.assertEqual(back["goal"]["epoch"], 3)
        self.assertEqual(back["reconciliation_required_count"], 1)
        no_retry = self.worker(token, "claim")
        self.assertIsNone(no_retry["request"])
        self.assertEqual(no_retry["operation"]["operation_id"], op)
        self.assertTrue(no_retry["operation"]["needs_reconciliation"])
        self.owner("offer", "--seat", 3, "--after", op, expected=4)
        self.assertEqual(self.owner("cancel")["goal_status"], "CANCELLED")
        frozen = readonly_fingerprint(self.goal, self.training)
        self.assertEqual(self.recover("status")["goal"]["phase"], "CANCELLED")
        self.assertEqual(self.recover("resume", expected=4)["reason"], "goal_not_active")
        self.assertEqual(frozen, readonly_fingerprint(self.goal, self.training))

    def test_missing_previously_committed_catalog_is_not_recreated(self):
        p, _, prior = self.start_trainer()
        p.kill()
        p.wait(5)
        catalog = self.training / "advisory"
        moved = self.training / "withheld-advisory"
        catalog.rename(moved)
        before = readonly_fingerprint(self.goal, self.training)
        self.assertEqual(self.recover("resume", expected=4)["reason"], "isolated_advisory_reconciliation_required")
        self.assertFalse(catalog.exists())
        self.assertEqual(before, readonly_fingerprint(self.goal, self.training))
        state = self.train("status")
        self.assertFalse(state["runner_lock_held"])
        self.assertFalse(state["isolated_catalog_confirmed"])
        self.assertEqual(state["last_receipt_sha256"], prior["last_receipt_sha256"])

    def test_existing_start_is_not_liveness_and_terminal_receipt_excluded(self):
        _, one = self.unobserved_operation(seat=1)
        started, two = self.unobserved_operation(seat=2)
        settled, three = self.unobserved_operation(seat=3)
        self.assertEqual(self.worker(started, "started", "--operation", two)["status"], "started")
        self.assertEqual(self.worker(settled, "started", "--operation", three)["status"], "started")
        artifact = private_file(self.root / "verified-fixture.json",
                                {"reply": "anonymous",
                                 "artifacts": {"proof.md": "checked"}})
        submitted = self.worker(settled, "submit", "--operation", three, "--result", artifact)
        self.assertEqual(submitted["verdict"], "MET")
        frozen = readonly_fingerprint(self.goal, self.training, self.home)
        out = self.recover("status", expected=4)  # Goal confirmed; trainer has never attached
        self.assertEqual((out["goal"]["phase"], out["reconciliation_required_count"],
                          out["reconciliation_required_seats"]), ("ACTIVE", 2, [1, 2]))
        self.assertFalse(out["goal_worker_dispatch"])
        self.assertFalse(out["native_host_connected"])
        self.assertFalse(out["native_goal_training_binding"])
        self.assertTrue(out["operator_supplied_pair"])
        for raw in (one, two, three):
            self.assertNotIn(raw, json.dumps(out))
        self.assertEqual(frozen, readonly_fingerprint(self.goal, self.training, self.home))

    def test_boot_comparison_never_authorizes_unattached_training(self):
        frozen = readonly_fingerprint(self.goal, self.training, self.home)
        first = self.recover("status", expected=4)
        self.assertEqual(first["boot"]["comparison"], "unknown")
        boot_bytes = Path("/proc/sys/kernel/random/boot_id").read_bytes()
        self.assertTrue(boot_bytes.endswith(b"\n"))
        own_boot = hashlib.sha256(boot_bytes).hexdigest()
        self.assertEqual(first["boot"]["current_sha256"], own_boot)
        alternate = ("1" if own_boot[0] != "1" else "0") + own_boot[1:]
        self.assertFalse(first["automatic_host_wake"])
        self.assertEqual(self.recover("status", expected=4, previous_boot=own_boot)["boot"]["comparison"], "same")
        denied = self.recover("resume", expected=4, previous_boot=alternate)
        self.assertEqual(denied["boot"]["comparison"], "changed")
        # An invented older boot hash tests comparison, not reboot or causality.
        self.assertEqual(denied["reason"], "isolated_advisory_reconciliation_required")
        self.assertFalse(denied["resume_eligible"])
        self.assertEqual(frozen, readonly_fingerprint(self.goal, self.training, self.home))

    def test_real_status_reads_only_private_projection_and_no_capability_file(self):
        token, _ = self.unobserved_operation()
        p, _, _ = self.start_trainer()
        p.kill()
        p.wait(5)
        issuer = self.training / "calendar-signer"
        canary = private_file(self.home / "unrequested-credential-canary", secrets.token_hex(32))
        paths = sorted(self.credentials.iterdir()) + sorted(p for p in issuer.rglob("*") if p.is_file()) + [canary]
        libc = ctypes.CDLL(None, use_errno=True)
        if hasattr(libc, "inotify_init1"):
            fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
            self.assertGreaterEqual(fd, 0, ctypes.get_errno())
            try:
                for path in paths:
                    self.assertGreaterEqual(libc.inotify_add_watch(fd, os.fsencode(path), 0x20),
                                            0, ctypes.get_errno())  # IN_OPEN
                # Verify notifications work here before drawing a negative
                # conclusion for the real CLI child process.
                canary.read_bytes()
                self.assertTrue(os.read(fd, 8192))
                watched = self.recover("status")
                self.assertEqual(watched["status"], "observed")
                with self.assertRaises(BlockingIOError):
                    os.read(fd, 8192)
            finally:
                os.close(fd)

        # Also run with the fixture's credential names physically unavailable;
        # absence must not force the user to re-authenticate or do a fallback.
        moved = self.root / "withheld-capabilities"
        self.credentials.rename(moved)
        if issuer.exists():
            issuer.rename(self.root / "withheld-local-issuer")
        before = readonly_fingerprint(self.goal, self.training, self.home, moved)
        frame = self.recover("status")
        self.assertEqual(frame["reconciliation_required_count"], 1)
        self.assertEqual(frame["training"]["phase"], "enabled_disconnected")
        serialized = json.dumps(frame)
        for forbidden in (self.parent, self.parent_file.name, token.name, "anonymous-binding",
                          str(self.root), "worker_grant", "claim_ticket"):
            self.assertNotIn(forbidden, serialized)
        self.assertEqual(before, readonly_fingerprint(self.goal, self.training, self.home, moved))
        resumed, trace = self.process(self.recover_command("resume"))
        self.wait_idle(resumed, trace)
        self.assertEqual(before, readonly_fingerprint(self.goal, self.training, self.home, moved))

    def test_racing_resume_keeps_exactly_one_actual_lock_holder(self):
        original, _, baseline = self.start_trainer()
        original.kill()
        original.wait(5)
        frozen = readonly_fingerprint(self.goal, self.training)
        contestants = [self.process(self.recover_command("resume")) for _ in range(2)]
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if sum(p.poll() is None for p, _ in contestants) < 2:
                break
            time.sleep(.05)
        live = [(p, log) for p, log in contestants if p.poll() is None]
        lost = [(p, log) for p, log in contestants if p.poll() is not None]
        self.assertEqual((len(live), len(lost)), (1, 1))
        self.assert_checkpoint(baseline, self.wait_idle(*live[0]))
        loser, logfile = lost[0]
        lines = self.events(logfile)
        self.assertFalse(any(e.get("event") == "runner_connected" for e in lines))
        self.assertTrue((loser.returncode == 0 and lines[-1].get("status") == "already_running")
                        or (loser.returncode == 4 and
                            lines[-1].get("reason") == "automatic_runner_already_connected"),
                        lines)
        self.assertEqual(frozen, readonly_fingerprint(self.goal, self.training))


if __name__ == "__main__":
    outside = os.environ.get("IEH_QA_OUTER_NETNS")
    if outside:
        # A changed namespace without a usable external interface is the
        # requested offline qualification. Ordinary invocations remain usable.
        assert os.readlink("/proc/self/ns/net") != outside
        assert {row.split(":")[0].strip()
                for row in Path("/proc/self/net/dev").read_text().splitlines()[2:]} <= {"lo"}
    unittest.main()

