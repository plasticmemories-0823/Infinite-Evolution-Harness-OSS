"""Post-install operator handoff. Fresh anonymous local fixtures; no real task or host."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_ieh_connect_first_run as team

OPEN = team.PACKAGE / "bin/ieh-connected-goal"
EXT = team.PACKAGE / "bin/ieh-parent6-external"


class Work(unittest.TestCase):
    def setUp(self):
        h = self.h = team.FirstRun()
        h.setUp()
        self.addCleanup(h.doCleanups)
        self.prefix = h.base / "授权环境"
        self.prefix.mkdir(mode=0o700)
        h.ws = self.prefix / "connection"
        self.scope = h.prepare()["connection_id"]
        self.goal = team.private_file(h.base / "goal.txt", "Review the two sample notes.\n")
        self.gid = hashlib.sha256(self.goal.read_bytes()).hexdigest()
        self.policy = {"schema": "ieh.parent6-external-rules/v1", "artifacts": ["note.txt"],
                       "checks": [{"id": "ok", "artifact": "note.txt", "kind": "text-equals", "value": "pass"}]}
        self.rules = team.private_file(h.base / "rules.json", json.dumps(self.policy))
        self.t = self.prefix / "work" / self.gid
        self.key = self.h.ws / "probe/owner/key"
        self.other_key = team.private_file(h.base / "other-connection-capability", secrets.token_hex(32))

    def begin(self, *, ok=True, agent=team.PARENT, cid=None, text=None, rules=None, cap=True):
        args = (OPEN, "open", "--workspace", self.h.ws, "--agent", agent, "--connection-id",
                cid or self.scope, "--goal-file", text or self.goal, "--rules", rules or self.rules)
        if cap is None:
            d = self.h.call(*args, ok=ok)
        else:
            key = self.key if cap is True and self.key.exists() else self.other_key
            with key.open("rb") as f:
                fd = f.fileno()
                d = self.h.call(*args, "--connector-parent-key-fd", str(fd), fds=(fd,), ok=ok)
        for k in ("native_host_connected", "automatic_dispatch", "redispatch_authorized",
                  "work_started_by_command", "host_identity_verified"):
            self.assertIs(d[k], False)
        self.assertNotIn("worker_grant", json.dumps(d))
        self.assertNotIn("Review the two sample notes", json.dumps(d))
        if ok:
            self.assertIs(d["connection_parent_capability_verified"], True)
            self.assertEqual(d["connection_id"], self.scope)
            self.assertEqual(d["goal_id"], self.gid)
            self.assertEqual([r["agent"] for r in d["workers"]], list(team.IDS.values()))
            self.assertEqual(len({r["operation_id"] for r in d["workers"]}), 5)
        else:
            self.assertEqual(d["status"], "blocked")
            self.assertIs(d["connection_parent_capability_verified"], False)
        return d

    def onboard(self):
        self.h.parent(team.IDS)
        for n in team.IDS:
            self.h.join(n)
        self.assertEqual(self.h.cli("verify")["status"], "external_verified")

    def external(self, seat, *args):
        who = (["--token-file", self.t / "workers" / str(seat) / "grant"] if seat
               else ["--parent-key-file", self.t / "parent/key"])
        r = subprocess.run([EXT, "--state", self.t / "state", *who, *args],
                           env=dict(self.h.env, HOME=str(self.t / "home")), capture_output=True, timeout=25)
        self.assertFalse(r.stderr)
        d = json.loads(r.stdout)
        self.assertEqual(r.returncode, 0, d.get("reason"))
        return d

    def test_no_goal_before_verification_or_with_untrusted_inputs(self):
        self.begin(ok=False)
        self.h.parent(team.IDS)
        for n in team.IDS:
            self.h.join(n)
        self.assertEqual(self.h.status(6)["status"], "ready_to_verify")
        self.begin(ok=False)
        self.h.cli("verify")
        before = team.fingerprint(self.prefix)
        self.begin(agent="root/not-the-parent", ok=False)
        self.begin(cid="0" * 64, ok=False)
        echo = dict(self.policy, artifacts=["connection.json"],
                    checks=[dict(self.policy["checks"][0], artifact="connection.json")])
        self.begin(rules=team.private_file(self.h.base / "probe.json", json.dumps(echo)), ok=False)
        os.chmod(self.rules, 0o644)
        self.begin(ok=False)
        os.chmod(self.rules, 0o600)
        src = self.h.base / "different"
        src.symlink_to(self.goal)
        self.begin(text=src, ok=False)
        self.assertEqual(team.fingerprint(self.prefix), before)
        self.assertFalse(self.t.parent.exists())

    def test_accepted_roster_and_exact_agent_label_are_not_the_parent6_capability(self):
        self.onboard()
        before = team.fingerprint(self.prefix)
        self.assertEqual(self.begin(ok=False, cap=None)["reason"], "invalid_arguments")
        self.assertEqual(self.begin(ok=False, cap=False)["reason"], "connection_parent_capability_denied")
        self.assertEqual(team.fingerprint(self.prefix), before)
        opened = self.begin()
        self.assertEqual(opened["status"], "goal_registered")
        self.assertTrue(all(x["dispatch_state"] == "UNCLAIMED" for x in opened["workers"]))
        self.assertNotEqual(self.key.read_bytes(), (self.t / "parent/key").read_bytes())

    def test_real_ledger_one_active_task_until_verified_acceptance(self):
        self.onboard()
        probe = team.fingerprint(self.h.ws)
        oldhome = team.fingerprint(self.h.home)
        registrations = self.h.race(self.begin)
        self.assertEqual({r["status"] for r in registrations}, {"goal_registered", "goal_reconciled"})
        ref = registrations[0]
        self.assertEqual(ref["workers"], registrations[1]["workers"])
        ids = [r["operation_id"] for r in ref["workers"]]
        self.assertTrue(all(r["status"] == "AUTHORIZED" and r["dispatch_state"] == "UNCLAIMED"
                            and r["round"] == 1 for r in ref["workers"]))
        other = team.private_file(self.h.base / "next.txt", "A separate task.\n")
        changed = dict(self.policy, checks=[dict(self.policy["checks"][0], value="changed")])
        self.begin(rules=team.private_file(self.h.base / "other.json", json.dumps(changed)), ok=False)
        response = team.private_file(self.h.base / "answer.json", json.dumps(
            {"reply": "Local test result", "artifacts": {"note.txt": "pass"}}))
        for n, op in enumerate(ids, 1):
            self.assertEqual(self.external(n, "claim", "--expect-operation", op)["status"], "claimed")
            self.assertEqual(self.external(n, "started", "--operation", op)["status"], "started")
            if n == 1:
                self.begin(text=other, ok=False)
                before = team.fingerprint(self.t)
                again = self.begin()
                self.assertEqual(again["workers"][0]["status"], "STARTED")
                self.assertEqual([w["operation_id"] for w in again["workers"]], ids)
                self.assertEqual(team.fingerprint(self.t), before)
            self.assertEqual(self.external(n, "submit", "--operation", op, "--result", response)["verdict"], "MET")
        self.begin(text=other, ok=False)
        audit = self.external(0, "reconcile", "--goal-id", ref["goal_id"], "--project-id", ref["project_id"],
                              "--expected-epoch", "1")
        self.assertTrue(audit["parent_acceptance_ready"])
        accepted = self.external(0, "accept", "--seat", "4", "--operation", ids[3],
                                 "--reconciliation-sha256", audit["reconciliation_sha256"])
        self.assertEqual(accepted["status"], "goal_accepted")
        self.gid = hashlib.sha256(other.read_bytes()).hexdigest()
        follow = self.begin(text=other)
        self.assertTrue(set(ids).isdisjoint({w["operation_id"] for w in follow["workers"]}))
        self.assertEqual(team.fingerprint(self.h.home), oldhome)
        self.assertEqual(team.fingerprint(self.h.ws), probe)


if __name__ == "__main__":
    unittest.main()
