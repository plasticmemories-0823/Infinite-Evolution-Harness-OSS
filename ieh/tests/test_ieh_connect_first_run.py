"""Public first-run contract, not a native host simulator or live-host certification.

The only inputs are a temporary private HOME, public launchers and anonymous
operator-reported identities. The positive probes run real local commands and
must leave independent, joined acceptance evidence. No production state, host
credentials, model or network access. Run with python3 -I -B on Linux.
"""
from __future__ import annotations

import concurrent.futures
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import threading
import unittest


PACKAGE = Path(__file__).resolve().parents[1]
ENTRY = PACKAGE / "bin" / "ieh-connect"
PARENT = "root/seat6"
IDS = {n: f"{PARENT}/seat{n}" for n in range(1, 6)}
SHA256 = r"^[0-9a-f]{64}$"


def sha(b):
    return hashlib.sha256(b).hexdigest()


def fingerprint(directory):
    """Read-only evidence of rewrites as well as changes to payloads."""
    out = {}
    if directory.exists():
        for path in (directory, *directory.rglob("*")):
            s = path.lstat()
            checksum = sha(path.read_bytes()) if stat.S_ISREG(s.st_mode) else None
            out[str(path.relative_to(directory))] = (
                s.st_mode, s.st_dev, s.st_ino, s.st_ctime_ns, checksum,
            )
    return out


def private_file(path, content):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(content.encode())
    return path


def one_object(data):
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("duplicate output member")
        return dict(pairs)

    doc = json.loads(data, object_pairs_hook=unique)
    if type(doc) is not dict:
        raise ValueError("CLI must return one JSON object")
    return doc


class FirstRun(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(
            prefix="ieh-first-run-新机器 ", dir=os.getenv("IEH_TEST_TMP")
        )
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name).resolve()
        self.home = self.base / "blank home"
        self.cwd = self.base / "not-the-checkout"
        self.ws = self.base / "独立 接入区"
        self.home.mkdir(mode=0o700)
        self.cwd.mkdir(mode=0o700)
        self.canary = "private-marker-" + secrets.token_hex(20)
        self.env = {
            "HOME": str(self.home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8",
            "TMPDIR": str(self.base), "IEH_OFFLINE": "1",
            "XDG_DATA_HOME": str(self.home / "data"),
            "XDG_CONFIG_HOME": str(self.home / "config"),
            "CODEX_HOME": str(self.home / "no-codex"),
            "IEH_TEST_PRIVATE_MARKER": self.canary,
        }
        self.args = dict(env=self.env, cwd=self.cwd, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)

    def call(self, *args, ok=True, fds=()):
        p = subprocess.run(args, timeout=35, pass_fds=fds, **self.args)
        self.assertNotIn(self.canary.encode(), p.stdout + p.stderr, "private input leaked")
        self.assertNotIn(b"Traceback (", p.stdout + p.stderr)
        self.assertLess(len(p.stdout), 256 * 1024)
        self.assertGreaterEqual(p.returncode, 0)
        self.assertFalse(p.stderr, "unexpected stderr")
        doc = one_object(p.stdout)
        reason = doc.get("reason", doc.get("status"))
        if not isinstance(reason, str) or not re.fullmatch("[a-z_]{1,80}", reason):
            reason = "not_reported"
        self.assertEqual(p.returncode == 0, ok, f"{Path(args[0]).name}: rc={p.returncode}, {reason}")
        return doc

    def cli(self, action, *rest, at=None, ok=True):
        doc = self.call(ENTRY, action, "--workspace", self.ws if at is None else at,
                        *map(str, rest), ok=ok)
        # Never convert cached state, native readiness, or access to a tool
        # into permission to dispatch actual work.
        if ok:
            self.assertIs(doc["native_host_connected"], False)
            self.assertIs(doc["automatic_dispatch"], False)
            self.assertRegex(doc["connection_id"], SHA256)
            self.assertIs(type(doc["external_verified_count"]), int)
            self.assertIn(doc["external_verified_count"], range(7))
        else:
            self.assertNotEqual(doc.get("status"), "external_verified")
            self.assertNotEqual(doc.get("external_verified_count"), 6)
        def redacted(obj):
            if type(obj) is dict:
                for k, v in obj.items():
                    self.assertNotIn(k, ("worker_grant", "parent_authority", "parent_key",
                                         "claim_ticket", "raw_token", "private_key"))
                    redacted(v)
            elif type(obj) is list:
                for v in obj:
                    redacted(v)
        redacted(doc)
        return doc

    def prepare(self, *args, **opts):
        return self.cli("prepare", *args, **opts)

    def parent(self, seats=(), agent=PARENT, **opts):
        args = ["--agent", agent]
        for n in seats:
            args += ["--worker", f"{n}=/{IDS[n]}"]
        return self.cli("parent", *args, **opts)

    def join(self, n, *, parent=PARENT, agent=None, **opts):
        return self.cli("join", "--seat", n, "--agent", agent or IDS[n],
                        "--parent", parent, **opts)

    def status(self, count):
        before = fingerprint(self.ws)
        d = self.cli("status")
        self.assertEqual(fingerprint(self.ws), before, "status must be observational")
        self.assertEqual(d["external_verified_count"], count)
        return d

    def test_first_run_default_and_preserved_effort(self):
        self.cli("status", ok=False)
        self.assertFalse(self.ws.exists())
        self.assertFalse(tuple(self.home.iterdir()))
        first = self.prepare()
        self.assertEqual(first["external_verified_count"], 0)
        self.assertEqual(first["model"], "gpt-6.3-astra")
        self.assertEqual(first["effort"], "persistent")
        record = self.ws / "connect.json"
        cfg = one_object(record.read_bytes())
        self.assertEqual(cfg["schema"], "ieh.connect/v1")
        self.assertEqual(cfg["connection_id"], first["connection_id"])
        self.assertEqual(stat.S_IMODE(self.ws.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(record.stat().st_mode), 0o600)
        before = record.read_bytes()
        self.status(0)
        self.assertEqual(self.prepare()["connection_id"], first["connection_id"])
        self.prepare("--effort", "ultra", ok=False)
        self.assertEqual(record.read_bytes(), before)
        other = self.base / "separate"
        saved = self.prepare("--model", "gpt-6.3-astra", "--effort", "ultra", at=other)
        self.assertNotEqual(saved["connection_id"], first["connection_id"])
        resumed = self.prepare(at=other)
        self.assertEqual((resumed["connection_id"], resumed["effort"]),
                         (saved["connection_id"], "ultra"))

    def test_binding_is_incremental_and_must_be_authorized(self):
        self.prepare()
        self.join(2, ok=False)
        self.status(0)
        self.parent(agent="/" + PARENT)
        self.status(1)
        self.join(2, ok=False)
        self.parent((2,))
        self.join(2, parent="root/different", ok=False)
        self.join(2, agent=IDS[4], ok=False)
        self.join(2, agent=IDS[2] + "/other", ok=False)
        self.parent(agent="root/different", ok=False)
        self.status(1)
        self.join(2, parent="/" + PARENT, agent="/" + IDS[2])
        self.cli("parent", "--agent", PARENT, "--worker", "2=" + IDS[3], ok=False)
        self.cli("parent", "--agent", PARENT, "--worker", "4=" + IDS[2], ok=False)
        self.parent((5,))
        self.assertEqual(self.status(2)["parent"], PARENT)
        self.join(5)
        self.status(3)

    def test_no_ambient_workspace_claim_or_unsafe_permissions(self):
        elsewhere = self.base / "existing files"
        elsewhere.mkdir(mode=0o700)
        private_file(elsewhere / "notes.txt", self.canary)
        unsafe = self.base / "shared"
        unsafe.mkdir(mode=0o700)
        unsafe.chmod(0o755)
        linked = self.base / "alias"
        linked.symlink_to(elsewhere, target_is_directory=True)
        for folder in (elsewhere, unsafe, linked):
            with self.subTest(workspace=folder.name):
                before = fingerprint(elsewhere)
                self.prepare(at=folder, ok=False)
                self.assertEqual(before, fingerprint(elsewhere))
        self.assertFalse(list(unsafe.iterdir()))
        self.prepare(at="relative", ok=False)
        self.assertFalse((self.cwd / "relative").exists())
        self.prepare()
        cfg = self.ws / "connect.json"
        marker = cfg.read_bytes()
        cfg.chmod(0o644)
        self.parent(ok=False)
        cfg.chmod(0o600)
        self.assertEqual(marker, cfg.read_bytes())
        self.status(0)

    def test_workspace_binding_not_a_transferable_badge(self):
        ident = self.prepare()["connection_id"]
        self.parent((1,))
        self.join(1)
        self.status(2)
        # Test relocation under an independent empty HOME. This does not
        # constitute real-device identification on a shared filesystem.
        clone = self.base / "copy"
        shutil.copytree(self.ws, clone)
        prior_home = self.env["HOME"]
        new_home = self.base / "other-machine-fixture"
        new_home.mkdir(mode=0o700)
        self.env["HOME"] = str(new_home)
        try:
            self.prepare(at=clone, ok=False)
            self.cli("status", at=clone, ok=False)
            other = self.prepare(at=new_home / "new connection")
            self.assertNotEqual(other["connection_id"], ident)
            self.assertEqual(other["external_verified_count"], 0)
        finally:
            self.env["HOME"] = prior_home
        # Same absolute path, different filesystem identity.
        held = self.base / "moved"
        self.ws.rename(held)
        shutil.copytree(held, self.ws)
        self.prepare(ok=False)
        self.join(1, ok=False)
        self.ws.rename(self.base / "replica")
        held.rename(self.ws)
        self.assertEqual(self.status(2)["connection_id"], ident)

    def test_controller_interrupted_then_resumed_without_relaunch(self):
        original = self.prepare()["connection_id"]
        self.parent((1, 4))
        self.join(1)
        self.status(2)
        # Interrupt exactly our own local test subprocess waiting for the
        # controller lock. There is no live worker and no production data.
        with (self.ws / ".connect.lock").open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            cmd = [ENTRY, "join", "--workspace", self.ws, "--seat", "4",
                   "--agent", IDS[4], "--parent", PARENT]
            with subprocess.Popen(cmd, **self.args) as child:
                try:
                    child.communicate(timeout=.24)
                except subprocess.TimeoutExpired:
                    child.terminate()
                    child.communicate(timeout=8)
                self.assertNotEqual(child.returncode, 0)
        self.assertEqual(self.status(2)["connection_id"], original)
        self.assertEqual(self.prepare()["connection_id"], original)
        self.join(4)
        self.status(3)

    def race(self, op):
        gate = threading.Barrier(2)
        def both():
            gate.wait(timeout=8)
            return op()
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            pair = [pool.submit(both) for _ in range(2)]
            return [r.result(timeout=70) for r in pair]

    def test_two_starters_one_handshake(self):
        ids = {d["connection_id"] for d in self.race(self.prepare)}
        self.assertEqual(len(ids), 1)
        self.race(lambda: self.parent((3,)))
        self.status(1)
        self.race(lambda: self.join(3))
        self.status(2)
        self.assertEqual(self.proofs()[1].keys(), {3})

    def proofs(self):
        """Recompute from this case's external ledger, not the summary count."""
        area = self.ws / "probe"
        self.assertTrue((area / "ready.json").is_file(), "missing local parent receipt")
        state = area / "state"
        filename = state / "ieh-parent6-external.sqlite3"
        self.assertTrue(filename.is_file() and filename.resolve() == filename)
        with contextlib.closing(sqlite3.connect(filename.as_uri() + "?mode=ro&immutable=1",
                                               uri=True)) as db:
            self.assertEqual(db.execute("PRAGMA quick_check").fetchall(), [("ok",)])
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            head, = db.execute("SELECT goal_id, status, goal_epoch FROM goals")
            goals = db.execute("SELECT goal_id, project_id, rules_sha256 FROM ieh_external_goals")
            (goal, project, rules), = goals
            self.assertEqual(head[0], goal)
            self.assertRegex(project, SHA256)
            self.assertRegex(rules, SHA256)
            self.assertEqual(db.execute("SELECT count(*) FROM operations WHERE round != 1").fetchone(), (0,))
            rows = db.execute("""
                SELECT r.seat, r.operation_id, r.submission_sha256, r.verdict_evidence_sha256,
                       r.verdict, o.status, r.rule_sha256, r.terminal_receipt_id
                  FROM ieh_external_results r
                  JOIN operations o USING (goal_id, operation_id, seat)
                  JOIN ieh_external_offers a USING (goal_id, operation_id, seat)
                 WHERE r.goal_id=? AND a.claim_ticket_hash IS NOT NULL
                 ORDER BY r.seat""", (goal,)).fetchall()
            self.assertEqual(db.execute("SELECT count(*) FROM ieh_external_results").fetchone(),
                             (len(rows),))
            result = {}
            for n, op, body, evidence, verdict, operation, rule, terminal in rows:
                self.assertIn(n, IDS)
                self.assertNotIn(n, result)
                self.assertEqual((verdict, operation, rule), ("MET", "SUCCEEDED", rules))
                self.assertRegex(body, SHA256)
                self.assertRegex(evidence, SHA256)
                trace = db.execute("""
                    SELECT r.kind, r.receipt_id, r.evidence_sha256 FROM receipts r
                      JOIN ieh_external_receipts x USING (goal_id, operation_id, receipt_id)
                     WHERE r.goal_id=? AND r.operation_id=? ORDER BY r.sequence""",
                                   (goal, op)).fetchall()
                self.assertEqual([s[0] for s in trace], ["STARTED", "SUCCEEDED"])
                self.assertEqual(trace[-1][1:], (terminal, body))
                artifact = state / "ieh-parent6-external-artifacts" / f"{op}.{body}.json"
                self.assertEqual(sha(artifact.read_bytes()), body)
                self.assertEqual(stat.S_IMODE(artifact.stat().st_mode), 0o600)
                result[n] = (op, terminal, body, evidence)
            self.assertEqual(len({x[0] for x in result.values()}), len(result))
            return head, result

    def test_six_bound_receipts_then_exact_reentry(self):
        ident = self.prepare()["connection_id"]
        self.parent(IDS)
        self.status(1)
        self.assertEqual(self.proofs()[1], {})
        signed = {}
        # The last invitation is deliberately *not* the last seat number.
        for n in (4, 2, 5, 1, 3):
            if n == 3:
                self.assertNotEqual(self.cli("verify")["status"], "external_verified")
                self.status(5)
            self.join(n)
            head, actual = self.proofs()
            self.assertEqual(head[1:], ("ACTIVE", 1))
            self.assertEqual(set(actual), set(signed) | {n})
            for prior, identity in signed.items():
                self.assertEqual(identity, actual[prior])
            signed = actual
            self.status(1 + len(signed))
        accepted = self.cli("verify")
        self.assertEqual(accepted["status"], "external_verified")
        head, after = self.proofs()
        self.assertEqual(head[1:], ("ACCEPTED", 2))
        self.assertEqual(signed, after)
        # New process per request, including after final acceptance.
        self.assertEqual(self.prepare()["connection_id"], ident)
        self.parent(IDS)
        self.join(4)
        self.assertEqual(self.cli("verify")["connection_id"], ident)
        done = self.status(6)
        self.assertEqual(done["status"], "external_verified")
        self.assertEqual(self.proofs(), (head, signed))
        self.assertEqual({w["seat"]: w["agent"] for w in done["workers"]}, IDS)
        self.assertFalse(done["pending_seats"])
        self.assertTrue(all(w["status"] == "verified_met" for w in done["workers"]))
        self.assertIs(done["accepted_evidence_verified"], True)

    def test_local_success_hidden_by_caller_exit_is_recovered(self):
        # Lose the stdout of an otherwise completed child call. Start a new
        # process with exactly the original arguments, not a second grant.
        mark = self.prepare()["connection_id"]
        self.parent((5,))
        cmd = [ENTRY, "join", "--workspace", self.ws, "--seat", "5",
               "--agent", IDS[5], "--parent", PARENT]
        opts = dict(self.args, stdout=subprocess.DEVNULL)
        p = subprocess.run(cmd, timeout=30, **opts)
        self.assertEqual((p.returncode, p.stderr), (0, b""))
        checkpoint = self.proofs()
        self.assertEqual(set(checkpoint[1]), {5})
        self.assertEqual(self.status(2)["connection_id"], mark)
        self.join(5)
        self.assertEqual(self.proofs(), checkpoint)

    def test_misbound_worker_batch_not_equivalent_to_authorization(self):
        self.prepare()
        self.parent()
        for invalid in (PARENT, "root/other/seat2", PARENT + "/a/more", PARENT + "/",
                        PARENT + "//seat2", PARENT + "/..", PARENT + "/bad\nname"):
            with self.subTest(identity=repr(invalid)):
                self.cli("parent", "--agent", PARENT, "--worker", "2=" + invalid, ok=False)
        self.cli("parent", "--agent", PARENT, "--worker", "2=" + IDS[2],
                 "--worker", "3=" + IDS[2], ok=False)
        self.join(2, ok=False)
        self.status(1)
        self.assertEqual(self.proofs()[1], {})

    def install_old_goal(self):
        # A separate real local Goal with one in-progress synthetic operation.
        old = self.home / "older goal"
        old.mkdir(mode=0o700)
        state = old / "state"
        state.mkdir(mode=0o700)
        owner = private_file(old / "owner", secrets.token_hex(32))
        token = old / "worker"
        rules = private_file(old / "policy", json.dumps({
            "schema": "ieh.parent6-external-rules/v1", "artifacts": ["note.txt"],
            "checks": [{"id": "copy", "artifact": "note.txt", "kind": "text-contains",
                        "value": "local"}],
        }))
        goal = "保留这张测试便条。 " + secrets.token_hex(12)
        saved = self.call(PACKAGE / "bin/ieh-goal", goal)
        self.assertEqual(saved["goal_text_sha256"], sha(goal.encode()))
        ctl = (PACKAGE / "bin/ieh-parent6-external", "--state", state)
        root = (*ctl, "--parent-key-file", owner)
        self.call(*root, "setup", "--rules", rules)
        self.call(*root, "assign", "--seat", "1", "--worker", "old-test-1",
                  "--binding", "prior-test-instance", "--token-out", token)
        member = (*ctl, "--token-file", token)
        op = self.call(*member, "claim")["request"]["operation_id"]
        self.call(*member, "started", "--operation", op)
        self.assertEqual(self.call(*member, "status")["operation"]["status"], "STARTED")
        return state

    def test_old_goal_init_and_inflight_operation_untouched(self):
        old_state = self.install_old_goal()
        old_init = self.home / "existing-init"
        old_init.mkdir(mode=0o700)
        prior = self.call(PACKAGE / "bin/ieh", "--state", old_init,
                          "init", "--effort", "ultra", ok=False)
        self.assertEqual(prior["selection"]["effort"], "ultra")
        self.assertFalse(prior["host_started"])
        self.env.update(IEH_STATE=str(old_init), IEH_CHAT0_EXTERNAL_STATE=str(old_state))
        old = fingerprint(self.home)
        self.prepare(at=old_state, ok=False)
        self.prepare(at=old_init, ok=False)
        self.prepare()
        self.parent((1,))
        self.join(1)
        self.parent(agent="root/other", ok=False)
        self.prepare()
        self.status(2)
        self.assertEqual(fingerprint(self.home), old)
        self.parent((2, 3, 4, 5))
        for n in (5, 4, 3, 2):
            self.join(n)
        self.cli("verify")
        self.status(6)
        self.assertEqual(fingerprint(self.home), old)

    def test_missing_evidence_not_satisfied_by_cached_badge(self):
        self.prepare()
        self.parent((2,))
        self.join(2)
        self.status(2)
        _, rows = self.proofs()
        op, _, body, _ = rows[2]
        output = self.ws / "probe/state/ieh-parent6-external-artifacts" / f"{op}.{body}.json"
        elsewhere = self.base / "interrupted-publication"
        output.rename(elsewhere)
        try:
            # Lack of an independent publication must not produce an all-good
            # result merely because the connector remembers an earlier join.
            p = subprocess.run([ENTRY, "status", "--workspace", self.ws],
                               timeout=30, **self.args)
            state = one_object(p.stdout)
            self.assertFalse(p.stderr)
            self.assertNotEqual(state.get("status"), "external_verified")
            if p.returncode == 0:
                self.assertLess(state["external_verified_count"], 2)
            self.assertFalse(output.exists(), "a status check must not repair evidence")
        finally:
            elsewhere.rename(output)
        self.status(2)
        self.assertEqual(self.proofs()[1], rows)


if __name__ == "__main__":
    unittest.main()
