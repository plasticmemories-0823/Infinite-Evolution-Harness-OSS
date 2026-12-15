"""Offline handoffs over real external ledgers. No native session or host claims."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "server"), str(Path(__file__).resolve().parent)]
import ieh_connected_goal as work
import ieh_restart_transfer as relay
import test_ieh_connected_goal as fixture
from ieh_support import IEHError, canonical, sha

team = fixture.team


def scope(name):
    parent = "root/" + name
    return dict(connection_id=sha(name.encode()), workspace_sha256=sha(("workspace:" + name).encode()),
                parent=parent, roster=[parent + "/seat" + str(n) for n in range(1, 6)])


class Transfer(unittest.TestCase):
    def setUp(self):
        w = self.w = fixture.Work()
        w.setUp()
        self.addCleanup(w.doCleanups)
        self.h, self.t = w.h, w.t
        self.other = scope("replacement")
        self.answer = team.private_file(self.h.base / "response.json", json.dumps(
            {"reply": "Offline result", "artifacts": {"note.txt": "pass"}}))

    def ledger(self):
        # Short path for fault injections only. Both teams in the integration
        # test below use the public onboarding and Goal entry points instead.
        w = self.w
        first = scope("seat6")
        first.update(connection_id=w.scope, workspace_sha256=work.load(self.h.ws / "connect.json")["workspace_sha256"])
        work.folder(self.t.parent, create=True)
        intent = work.route(self.t.parent, first, w.gid, sha(canonical(w.policy)))
        st, closed = work.setup(self.t, intent, w.goal.read_bytes(), w.policy, True)
        for row in st["workers"]:
            work.grant(self.t, first, row, st, closed)
        work.pin(self.t / "ready.json", canonical(dict(intent_sha256=sha(canonical(intent)),
                                                       project_id=st["project_id"])), True)
        return relay.snapshot(self.t)

    def cmd(self, seat, *args, using=None, ok=True):
        suffix = ("." + using["connection_id"]) if using else ""
        who = (["--token-file", self.t / "workers" / str(seat) / ("grant" + suffix)] if seat else
               ["--parent-key-file", self.t / "parent" / ("key" + suffix)])
        opts = dict(self.h.args, env=dict(self.h.env, HOME=str(self.t / "home")))
        r = subprocess.run([fixture.EXT, "--state", self.t / "state", *who, *map(str, args)], timeout=30, **opts)
        self.assertFalse(r.stderr)
        self.assertGreaterEqual(r.returncode, 0)
        d = team.one_object(r.stdout)
        self.assertEqual(r.returncode == 0, ok, d.get("reason"))
        return d

    def finish(self, n, op, using=None, answer=None):
        self.assertEqual(self.cmd(n, "claim", "--expect-operation", op, using=using)["status"], "claimed")
        self.assertEqual(self.cmd(n, "claim", "--expect-operation", op, using=using)["status"], "already_attempted")
        self.assertEqual(self.cmd(n, "started", "--operation", op, using=using)["status"], "started")
        return self.cmd(n, "submit", "--operation", op, "--result", answer or self.answer, using=using)

    def switch(self, snap, new=None):
        return relay.transfer(self.t, snap["scope"], new or self.other, snap)

    def no_switch(self, snap, new=None):
        tree = team.fingerprint(self.t)
        with self.assertRaises(IEHError):
            self.switch(snap, new)
        self.assertEqual(team.fingerprint(self.t), tree)

    def test_cli_mixed_resume_accept_and_open_again(self):
        w, h = self.w, self.h
        w.onboard()
        first = w.begin()
        self.assertTrue(first["dot_policy"]["watch"]["enabled_by_default"])
        ids = [r["operation_id"] for r in first["workers"]]
        self.assertEqual(self.finish(1, ids[0])["verdict"], "MET")
        result = ("result", "--operation", ids[0], "--round", 1, "--artifacts")
        prior = self.cmd(1, *result)
        new, other = self.other, w.prefix / "replacement"
        cid = h.prepare(at=other)["connection_id"]
        args = ["--agent", new["parent"]]
        for n, a in enumerate(new["roster"], 1):
            args += ["--worker", f"{n}={a}"]
        h.cli("parent", *args, at=other)
        for n, a in enumerate(new["roster"], 1):
            h.join(n, parent=new["parent"], agent=a, at=other)
        self.assertEqual(h.cli("verify", at=other)["status"], "external_verified")

        def reopen(goal, *, ok=True):
            with (other/"probe/owner/key").open("rb") as cap:
                return h.call(fixture.OPEN, "open", "--workspace", other, "--agent", new["parent"],
                              "--connection-id", cid, "--goal-file", goal, "--rules", w.rules,
                              "--connector-parent-key-fd", str(cap.fileno()), fds=(cap.fileno(),), ok=ok)

        nxt = team.private_file(h.base / "next.txt", "Check a different fixture.\n")
        reopen(w.goal, ok=False)
        tree = team.fingerprint(self.t)
        original = relay.snapshot(self.t)
        self.assertEqual(tree, team.fingerprint(self.t))
        self.assertEqual(original["preserve_seats"], [1])
        self.assertEqual(original["resume_seats"], [2, 3, 4, 5])
        with work.locked(h.ws, "open", None) as (a, _), work.locked(other, "open", None) as (b, _):
            left = work.verified_team(SimpleNamespace(agent=team.PARENT, connection_id=w.scope), h.ws, a)
            right = work.verified_team(SimpleNamespace(agent=new["parent"], connection_id=cid), other, b)
            after = relay.transfer(self.t, left, right, original)
        self.assertEqual(after["scope"], right)
        self.assertEqual(after["disposition"], "transferred")
        self.assertFalse(after["redispatch_authorized"])
        self.assertFalse(after["automatic_dispatch"])
        for k in ("goal_id", "project_id", "goal_epoch", "rules_sha256", "resume_seats", "preserve_seats"):
            self.assertEqual(after[k], original[k])
        self.assertEqual([s["operation_id"] for s in after["workers"]], ids)
        self.assertEqual([s["binding_id"] for s in after["workers"]], [s["binding_id"] for s in original["workers"]])
        self.assertNotIn("worker_grant", json.dumps(after))
        self.assertNotIn("Review the two sample notes", json.dumps(after))
        self.assertEqual(self.cmd(1, *result, using=right), prior)
        for n in range(6):
            self.cmd(n, "status", ok=False)
        self.cmd(0, "pause", ok=False)
        self.cmd(2, "claim", "--expect-operation", ids[1], ok=False)
        self.cmd(1, *result, ok=False)
        w.begin(ok=False)
        reopened = reopen(w.goal)
        self.assertEqual(reopened["status"], "goal_reconciled")
        self.assertEqual(reopened["dot_policy"], first["dot_policy"])
        self.assertEqual([r["operation_id"] for r in reopened["workers"]], ids)
        self.assertEqual(reopened["workers"][0]["reconciliation"], "verified_met")
        self.assertEqual(self.cmd(1, "claim", using=right)["status"], "no_new_operation")
        reopen(nxt, ok=False)
        for n in range(2, 6):
            self.assertEqual(self.finish(n, ids[n - 1], using=right)["verdict"], "MET")
        tree = team.fingerprint(self.t)
        retry = self.switch(original, right)
        self.assertEqual(retry["disposition"], "existing")
        self.assertEqual(retry["resume_seats"], [])
        self.assertEqual(team.fingerprint(self.t), tree)
        audit = self.cmd(0, "reconcile", "--goal-id", w.gid, "--project-id", first["project_id"],
                         "--expected-epoch", 1, using=right)
        self.assertEqual(audit["reconciliation_sha256"], retry["reconciliation_sha256"])
        self.assertTrue(audit["parent_acceptance_ready"])
        accepted = self.cmd(0, "accept", "--seat", 4, "--operation", ids[3],
                            "--reconciliation-sha256", audit["reconciliation_sha256"], using=right)
        self.assertEqual(accepted["status"], "goal_accepted")
        end = relay.snapshot(self.t)
        self.assertTrue(end["closed_verified"])
        self.assertFalse(end["transferable"])
        self.assertEqual(end["goal_epoch"], 2)
        self.assertEqual(end["preserve_seats"], list(range(1, 6)))
        self.no_switch(end, scope("again"))
        self.assertEqual(reopen(nxt)["status"], "goal_registered")

    def test_pause_cancel_and_pending_are_never_resumed(self):
        start = self.ledger()
        n = 3
        op = start["workers"][n - 1]["operation_id"]
        self.cmd(n, "claim", "--expect-operation", op)
        self.no_switch(start)
        attempted = relay.snapshot(self.t)
        self.assertEqual(attempted["workers"][n - 1]["state"], "reconcile_only")
        self.assertEqual(attempted["resume_seats"], [])
        self.assertEqual(attempted["blocked_seats"], [n])
        self.no_switch(attempted)
        self.cmd(n, "started", "--operation", op)
        live = relay.snapshot(self.t)
        self.assertEqual(live["workers"][n - 1]["status"], "STARTED")
        self.no_switch(live)
        self.cmd(0, "pause")
        paused = relay.snapshot(self.t)
        self.assertEqual(paused["goal_status"], "PAUSED")
        self.no_switch(paused)
        self.cmd(0, "cancel")
        cancelled = relay.snapshot(self.t)
        self.assertEqual(cancelled["goal_status"], "CANCELLED")
        self.assertFalse(cancelled["closed_verified"])
        self.assertIn(n, cancelled["pending_seats"])
        self.no_switch(cancelled)

    def test_successors_keep_their_operations_and_independent_work(self):
        first = self.ledger()
        row = first["workers"][1]
        one = row["operation_id"]
        self.finish(2, one)
        original = self.cmd(2, "result", "--operation", one, "--round", 1, "--artifacts")
        policy = dict(self.w.policy, checks=[dict(self.w.policy["checks"][0], value="second")])
        body = {"schema": "ieh.parent6-successor-work/v1", "work_id": "follow-up",
                "text": "Verify one additional calculation.", "acceptance": policy}
        job = team.private_file(self.h.base / "job.json", json.dumps(body))
        offer = self.cmd(0, "offer-successor", "--goal-id", first["goal_id"], "--project-id", first["project_id"],
                         "--seat", 2, "--binding", row["binding_id"], "--expected-epoch", 1, "--after", one,
                         "--verdict-evidence-sha256", original["verdict_evidence_sha256"],
                         "--work", job, "--work-sha256", sha(job.read_bytes()))
        self.no_switch(first)
        current = relay.snapshot(self.t)
        self.assertEqual(current["workers"][1]["work"], offer["work"])
        self.assertEqual(current["workers"][1]["round"], 2)
        self.assertTrue(current["transferable"])
        after = self.switch(current)
        self.assertEqual(after["workers"][1]["operation_id"], offer["operation"]["operation_id"])
        self.assertEqual(self.cmd(2, "result", "--operation", one, "--round", 1,
                                  "--artifacts", using=self.other), original)
        self.cmd(2, "claim", "--expect-operation", one, using=self.other, ok=False)
        self.assertEqual(relay.snapshot(self.t)["checkpoint_sha256"], after["checkpoint_sha256"])
        response = team.private_file(self.h.base / "second.json", json.dumps(
            {"reply": "Later result", "artifacts": {"note.txt": "second"}}))
        self.assertEqual(self.finish(2, after["workers"][1]["operation_id"], using=self.other,
                                     answer=response)["verdict"], "MET")
        met = relay.snapshot(self.t)
        self.assertEqual(met["preserve_seats"], [2])
        new = self.switch(met, scope("third"))
        self.assertEqual(new["preserve_seats"], [2])
        self.assertEqual(new["workers"][1]["work"], offer["work"])

    def test_owner_files_preserved_and_retired_bearers_not_recycled(self):
        first = self.ledger()
        extra = team.private_file(self.t / "workers/3/answer.json", '{"my":"notes"}')
        untouched = team.fingerprint(self.t)
        with self.assertRaises(IEHError) as error:
            relay.snapshot(self.t)
        self.assertEqual(error.exception.code, "restart_transfer_worker_inventory")
        self.no_switch(first)
        self.assertEqual(team.fingerprint(self.t), untouched)
        extra.rename(self.h.base / "notes.json")
        after = self.switch(first)
        path = self.t / "workers/3" / ("grant." + self.other["connection_id"])
        ticket = Path(str(path) + ".claim")
        with relay.ext._ticket_lock(ticket), self.assertRaises(IEHError):
            self.switch(after, scope("third"))
        self.assertEqual(relay.snapshot(self.t)["generation"], 1)
        db = sqlite3.connect(self.t / "state" / relay.ext.DB)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT count(*) FROM ieh_restart_retired").fetchone()[0], 6)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "worker_grant_previously_used"):
            db.execute("""INSERT INTO ieh_external_grants SELECT goal_id,seat,generation+1,
                       worker_id,binding_id,(SELECT token_hash FROM ieh_restart_retired LIMIT 1),
                       continuation_rule_sha256,'REVOKED',issued_at_ms,issued_at_ms
                       FROM ieh_external_grants WHERE seat=3""")
        db.rollback()
        with db:
            db.execute("UPDATE requests SET request_hash=? WHERE operation_id=?",
                       ("0" * 64, after["workers"][0]["operation_id"]))
        self.no_switch(after, scope("third"))
        with self.assertRaises(IEHError):
            relay.snapshot(self.t)

    def test_clean_cancellation_can_be_archived(self):
        first = self.ledger()
        self.finish(4, first["workers"][3]["operation_id"])
        self.cmd(0, "cancel")
        end = relay.snapshot(self.t)
        self.assertTrue(end["closed_verified"])
        self.assertEqual(end["pending_seats"], [])
        self.no_switch(end)

    def test_all_met_preserved_including_reconciliation(self):
        first = self.ledger()
        for row in first["workers"]:
            self.finish(row["seat"], row["operation_id"])
        complete = relay.snapshot(self.t)
        self.assertTrue(complete["reconciliation_sha256"])
        staged = self.switch(complete)
        self.assertEqual(staged["resume_seats"], [])
        self.assertEqual(staged["reconciliation_sha256"], complete["reconciliation_sha256"])
        self.assertTrue(staged["transferable"])
        self.assertFalse(staged["closed_verified"])
        path = next((self.t / "state" / relay.ext.SPOOL).rglob("*.json"))
        path.write_bytes(b"{}")
        damaged = relay.snapshot(self.t)
        self.assertFalse(damaged["transferable"])
        self.assertFalse(damaged["closed_verified"])
        self.assertIsNone(damaged["reconciliation_sha256"])
        self.no_switch(damaged, scope("next"))

    def test_recover_partial_stage_and_rollback_concurrent_retry(self):
        first = self.ledger()
        pin = relay.work.pin

        def interrupted(path, raw, allow_new):
            pin(path, raw, allow_new)
            if path.parent.name == "3":
                raise OSError("deliberate interruption")

        with patch.object(relay.work, "pin", interrupted), self.assertRaises(IEHError) as error:
            self.switch(first)
        self.assertNotIn("deliberate", str(error.exception))
        self.assertEqual(relay.snapshot(self.t), first)
        self.cmd(0, "status")
        self.cmd(0, "status", using=self.other, ok=False)
        self.cmd(3, "status", using=self.other, ok=False)
        commit = relay._commit

        def rolled_back(*args):
            commit(*args)
            raise OSError("simulated lost acknowledgement")

        with patch.object(relay, "_commit", rolled_back), self.assertRaises(IEHError):
            self.switch(first)
        self.assertEqual(relay.snapshot(self.t), first)
        with ThreadPoolExecutor(max_workers=2) as pool:
            done = [p.result(timeout=20) for p in [pool.submit(self.switch, first) for _ in range(2)]]
        self.assertEqual(sorted(x["disposition"] for x in done), ["existing", "transferred"])
        after = relay.snapshot(self.t)
        self.assertEqual(after["generation"], 1)
        self.no_switch(after, first["scope"])
        self.no_switch(after, dict(first["scope"], parent=self.other["parent"], roster=self.other["roster"]))
        final = self.switch(after, scope("third"))
        self.assertEqual(final["generation"], 2)
        self.no_switch(first)
        self.no_switch(relay.snapshot(self.t), first["scope"])
        self.cmd(2, "status", using=self.other, ok=False)
        self.cmd(2, "status", using=scope("third"))
        self.assertEqual(team.fingerprint(self.t)["state/" + relay.ext.DB][0] & 0o777, 0o600)

    def test_reject_mismatches_and_prepared_without_claim(self):
        first = self.ledger()
        self.no_switch(dict(first, resume_seats=[1]))
        self.no_switch(dict(first, goal_epoch=True))
        self.no_switch(first, dict(self.other, roster=self.other["roster"][1:] * 2))
        self.no_switch(first, dict(self.other, roster=first["scope"]["roster"]))
        self.no_switch(first, dict(self.other, workspace_sha256=first["scope"]["workspace_sha256"]))
        p = self.t / "workers/2/grant"
        token = work.load(p)
        path = Path(str(p) + ".claim")
        with relay.ext._ticket_lock(path), self.assertRaises(IEHError):
            self.switch(first)
        self.assertEqual(relay.snapshot(self.t), first)
        ticket = dict(schema=relay.ext.TICKET, scope=relay.ext.scope(token),
                      operation_id=first["workers"][1]["operation_id"], round=1, goal_epoch=1,
                      request_id="pending", claim_ticket="a" * 64, phase="prepared")
        team.private_file(path, json.dumps(ticket))
        blocked = relay.snapshot(self.t)
        self.assertEqual(blocked["blocked_seats"], [2])
        self.no_switch(blocked)
        self.no_switch(first)
        path.unlink()
        p.chmod(0o644)
        with self.assertRaises(IEHError):
            relay.snapshot(self.t)
        p.chmod(0o600)
        duplicate = self.t / "duplicate"
        duplicate.hardlink_to(p)
        with self.assertRaises(IEHError):
            relay.snapshot(self.t)
        duplicate.unlink()
        pin = self.t / "parent/key"
        alternate = self.t / "parent/fixture"
        pin.rename(alternate)
        pin.symlink_to(alternate)
        with self.assertRaises(IEHError):
            relay.snapshot(self.t)
        pin.unlink()
        alternate.rename(pin)
        self.assertEqual(relay.snapshot(self.t), first)
        rules = self.t / "parent/rules.json"
        rules.write_bytes(rules.read_bytes() + b"\n")
        self.no_switch(first)


if __name__ == "__main__":
    unittest.main()
