"""Offline qualification, using only new private fixtures and the shipped CLIs.

Every identity in this file is a synthetic *test* label. No host, user Goal,
installed team or model credential is needed or proved by these checks.
"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE / "server"))
import ieh_connect_probe as probe
from ieh_support import IEHError


def snapshot(folder):
    result = {}
    for p in sorted(folder.rglob("*")):
        s = p.lstat()
        data = hashlib.sha256(p.read_bytes()).hexdigest() if stat.S_ISREG(s.st_mode) else None
        result[str(p.relative_to(folder))] = (s.st_ino, s.st_mode, s.st_mtime_ns, s.st_ctime_ns, data)
    return result


class Probe(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory(prefix="ieh-connect-probe-test-")
        self.addCleanup(area.cleanup)
        self.home = Path(area.name).resolve()
        self.work = self.home / "private fixture"
        self.work.mkdir(mode=0o700)
        self.root = self.work / "probe"
        self.cid = secrets.token_hex(32)
        self.parent = "root/anonymous_parent"
        self.scope = (self.work, self.cid, self.parent)
        self.roster = {n: self.parent + "/local_test_" + str(n) for n in range(1, 6)}
        self.goal = self.home / ".ieh-goal" / "goal.txt"
        self.goal.parent.mkdir(mode=0o700)
        self.goal.write_text("Prior test Goal: do not touch.\n")
        self.goal.chmod(0o600)
        self.old = snapshot(self.goal.parent)
        env = patch.dict(os.environ, {"HOME": str(self.home), "IEH_OFFLINE": "1",
                                     "OPENAI_API_KEY": "fixture-marker-never-sent"})
        env.start()
        self.addCleanup(env.stop)

    def tearDown(self):
        self.assertEqual(self.old, snapshot(self.goal.parent))

    def parent_setup(self, *numbers):
        return probe.setup(*self.scope, bindings={n: self.roster[n] for n in numbers})

    def join(self, n):
        return probe.join(*self.scope, n, self.roster[n])

    @contextmanager
    def lose_reply(self, action, *, resume=False):
        """Drop one real success ACK after the external protocol committed."""
        called = Counter()
        original = probe._run

        def intercept(home, tool, *args, **kw):
            command = args[6] if "--token-file" in args else args[4] if tool != "ieh-goal" else "goal"
            returned = original(home, tool, *args, **kw)
            called[command] += 1
            if command == action:
                if resume:
                    self.fail("Repeated an already committed " + command)
                raise IEHError("connect_probe_reconcile_required")
            return returned

        with patch.object(probe, "_run", side_effect=intercept):
            if resume:
                yield called
            else:
                with self.assertRaisesRegex(IEHError, "^connect_probe_reconcile_required$"):
                    yield called
                self.assertEqual(called[action], 1)

    def test_full_round_trip_exact_evidence_all_five_and_accept_ack_loss(self):
        report = self.parent_setup()
        self.assertEqual(report["workers"], [])
        self.assertEqual((report["goal_status"], report["goal_epoch"]), ("ACTIVE", 1))
        self.assertFalse(report["accepted_evidence_verified"])
        report = self.parent_setup(4, 2, 5, 1, 3)
        self.assertEqual([r["state"] for r in report["workers"]], ["unclaimed"] * 5)
        expected = {r["seat"]: r["operation_id"] for r in report["workers"]}
        self.assertEqual(len(set(expected.values())), 5)
        results = []
        for n in (3, 1, 4, 2, 5):
            row = self.join(n)
            self.assertEqual(len(row["workers"]), 1)
            worker = row["workers"][0]
            self.assertEqual((worker["seat"], worker["agent"], worker["operation_id"],
                              worker["round"], worker["state"]),
                             (n, self.roster[n], expected[n], 1, "verified_met"))
            self.assertIsNone(row["reconciliation_sha256"])
            for key in ("binding_id", "submission_sha256", "verdict_evidence_sha256"):
                self.assertRegex(worker[key], "^[0-9a-f]{64}$")
            results.append(worker)
        review = probe.observe(*self.scope)
        self.assertEqual(review["workers"], sorted(results, key=lambda r: r["seat"]))
        self.assertRegex(review["reconciliation_sha256"], "^[0-9a-f]{64}$")
        proof = review["reconciliation_sha256"]
        before = snapshot(self.work)
        with self.assertRaisesRegex(IEHError, "scope_mismatch"):
            probe.verify(*self.scope, expected_proof="0" * 64)
        self.assertEqual(snapshot(self.work), before)
        with self.lose_reply("accept"):
            probe.verify(*self.scope, expected_proof=proof)
        before = snapshot(self.work)
        with self.lose_reply("accept", resume=True):
            final = probe.verify(*self.scope, expected_proof=proof)
        self.assertEqual((final["goal_status"], final["goal_epoch"]), ("ACCEPTED", 2))
        self.assertTrue(final["accepted_evidence_verified"])
        self.assertEqual(final, probe.observe(*self.scope))
        self.assertEqual(self.parent_setup(1, 2, 3, 4, 5), final)
        replay = self.join(1)
        self.assertEqual(replay["workers"], final["workers"][:1])
        self.assertFalse(replay["accepted_evidence_verified"])  # Child cannot attest the parent.
        self.assertEqual(replay["goal_status"], "ACCEPTED")
        self.assertEqual(snapshot(self.work), before)
        public = json.dumps([final, review, replay, results])
        for forbidden in ("worker_grant", "claim_ticket", "parent_authority", "fixture-marker-never-sent",
                          str(self.home), (self.root / "owner/key").read_text()):
            self.assertTrue(forbidden not in public)
        for p in self.root.rglob("*"):
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o700 if p.is_dir() else 0o600)

    def test_single_worker_is_never_global_acceptance_or_parent_access(self):
        self.parent_setup(1)
        key = self.root / "owner/key"
        # Remove parent access in this fixture.  A join must still work using
        # only its pre-bound grant, ticket, and readback under the worker role.
        away = key.with_name("quarantined")
        key.rename(away)
        with patch.object(probe._Probe, "_parent", side_effect=AssertionError("parent call from join")):
            receipt = self.join(1)
            self.assertEqual(self.join(1), receipt)
            with self.assertRaises(IEHError):
                self.join(2)
        away.rename(key)
        before = snapshot(self.work)
        partial = probe.verify(*self.scope)
        self.assertEqual(partial["goal_status"], "ACTIVE")
        self.assertIsNone(partial["reconciliation_sha256"])
        self.assertEqual(partial["workers"], receipt["workers"])
        self.assertEqual(snapshot(self.work), before)
        expanded = self.parent_setup(1, 3)
        self.assertEqual(expanded["workers"][:1], receipt["workers"])
        self.assertEqual(expanded["workers"][1]["state"], "unclaimed")

    def test_lost_external_acknowledgements_resume_same_operation(self):
        with self.lose_reply("setup"):
            self.parent_setup(1)
        with self.lose_reply("setup", resume=True):
            with self.lose_reply("assign"):
                self.parent_setup(1)
        observed = probe.observe(*self.scope)
        op = observed["workers"][0]["operation_id"]
        with self.lose_reply("assign", resume=True):
            self.assertEqual(self.parent_setup(1), observed)
        for stage, phase in (("claim", "claimed"), ("started", "started"), ("submit", "verified_met")):
            with self.lose_reply(stage) as calls:
                self.join(1)
            for prior in ("claim", "started", "submit"):
                if stage == prior:
                    break
                self.assertEqual(calls[prior], 0)
            now = probe.observe(*self.scope)["workers"][0]
            self.assertEqual((now["operation_id"], now["state"], now["round"]), (op, phase, 1))
        with self.lose_reply("submit", resume=True) as replay:
            self.assertEqual(self.join(1)["workers"], [now])
        self.assertEqual(replay, {"status": 1, "result": 1})

    def test_wrong_identity_or_binding_and_new_authorization_never_mixed(self):
        with self.assertRaises(IEHError):
            probe.observe(*self.scope)
        self.assertFalse(self.root.exists())
        for bad in ({True: self.roster[1]}, {6: self.roster[2]}, {1: self.parent}, {1: "root/other/id"},
                    {1: self.parent + "/nested/child"}, {1: self.roster[1], 2: self.roster[1]}):
            with self.assertRaises(IEHError):
                probe.setup(*self.scope, bindings=bad)
        self.assertFalse(self.root.exists())
        self.parent_setup(2)
        before = snapshot(self.work)
        for fn in (lambda: self.parent_setup(1),
                   lambda: probe.setup(*self.scope, bindings={1: self.roster[1], 2: self.roster[5]}),
                   lambda: probe.join(*self.scope, 2, self.roster[3]),
                   lambda: probe.join(*self.scope, 2, self.roster[2], expected_operation="0" * 32),
                   lambda: probe.observe(self.work, "a" * 64, self.parent),
                   lambda: probe.setup(self.work, self.cid, "root/wrong_parent", bindings={})):
            with self.assertRaises(IEHError):
                fn()
        self.assertEqual(snapshot(self.work), before)

    def test_prepared_ticket_does_not_authorize_a_new_claim(self):
        source = self.parent_setup(1)
        op = source["workers"][0]["operation_id"]
        claim = self.root / "1/claim.json"
        grant = json.loads((self.root / "1/grant.json").read_bytes())
        ticket = dict(schema=probe.ext.TICKET, scope=probe.ext.scope(grant), operation_id=op,
                      round=1, goal_epoch=1, request_id="interrupted", claim_ticket=secrets.token_hex(32),
                      phase="prepared")
        claim.write_text(json.dumps(ticket))
        claim.chmod(0o600)
        before = snapshot(self.work)
        with self.assertRaisesRegex(IEHError, "reconcile_required"):
            self.join(1)
        self.assertEqual(snapshot(self.work), before)

    def test_damaged_artifact_is_not_a_verified_worker_or_recreated(self):
        self.parent_setup(5)
        row = self.join(5)["workers"][0]
        path = self.root / "state" / probe.ext.SPOOL / (
            row["operation_id"] + "." + row["submission_sha256"] + ".json")
        path.write_bytes(b"{}")
        before = snapshot(self.work)
        for fn in (lambda: self.join(5), lambda: probe.observe(*self.scope),
                   lambda: probe.verify(*self.scope), lambda: self.parent_setup(1, 5)):
            with self.assertRaises(IEHError):
                fn()
            self.assertEqual(snapshot(self.work), before)

    def test_next_volume_links_permissions_and_database_rollback_rejected(self):
        self.parent_setup(2)
        folder = self.root / "2"
        grant = folder / "grant.json"
        grant.chmod(0o644)
        with self.assertRaises(IEHError):
            self.join(2)
        grant.chmod(0o600)
        other = self.home / "other"
        os.link(grant, other)
        with self.assertRaises(IEHError):
            self.join(2)
        other.unlink()
        real_home = self.root / "home"
        saved = self.root / "original_home"
        real_home.rename(saved)
        real_home.symlink_to(self.home)
        with self.assertRaises(IEHError):
            self.join(2)
        real_home.unlink()
        saved.rename(real_home)
        db = self.root / "state" / probe.ext.DB
        copy = self.home / "same-content"
        shutil.copy2(db, copy)
        copy.replace(db)
        before = snapshot(self.work)
        for fn in (lambda: self.join(2), lambda: probe.observe(*self.scope),
                   lambda: self.parent_setup(2), lambda: probe.verify(*self.scope)):
            with self.assertRaises(IEHError):
                fn()
            self.assertEqual(snapshot(self.work), before)


if __name__ == "__main__":
    unittest.main()
