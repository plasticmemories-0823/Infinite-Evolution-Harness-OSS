"""Two-generation restart and installer interop; no real agents or host calls."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_ieh_dot_continuity_acceptance as fixtures

SRC = HERE.parent
INSTALL = SRC.parent / "install-ieh.py"


@unittest.skipUnless(INSTALL.is_file(), "installer requires the source checkout")
class RestartInstall(unittest.TestCase):
    def setUp(self):
        c = self.c = fixtures.Restart()
        c.setUp()
        self.addCleanup(c.doCleanups)
        f = patch.multiple(fixtures, EFFORT="ultra", BIN=c.prefix / "current/ieh/bin")
        f.start()
        self.addCleanup(f.stop)
        self.pin = fixtures.digest((SRC / "EXTERNAL-BUNDLE-MANIFEST.json").read_bytes())

    def install(self, ok=True):
        c = self.c
        proc = subprocess.run(["/usr/bin/python3", "-I", "-S", "-B", INSTALL, "--prefix", c.prefix,
                               "--manifest-sha256", self.pin, "--effort", "ultra"],
                              cwd=c.home, capture_output=True, env=c.env, timeout=90)
        self.assertFalse(proc.stderr)
        doc = json.loads(proc.stdout, object_pairs_hook=fixtures.unique)
        self.assertEqual(proc.returncode == 0, ok, doc.get("reason"))
        self.assertFalse(doc["automatic_dispatch"])
        self.assertFalse(doc["native_host_connected"])
        if ok:
            self.assertEqual(doc["effort"], "ultra")
            self.assertEqual(doc["installation"], "current_verified")
            self.assertFalse(doc["onboarding"]["granted"])
        return doc

    def test_two_generations_and_reinstall_do_not_revive_first_team(self):
        c = self.c
        initial = self.install()
        self.assertEqual(initial["external_verified_count"], 0)
        self.assertTrue(initial["dot_policy"]["watch"]["enabled_by_default"])
        c.connect()
        self.assertEqual(initial["connection_id"], c.cid)
        agents = {fixtures.PARENT, *fixtures.TEAM.values()}
        first = c.ws
        for number in (1, 2):
            c.rid = fixtures.digest("local event " + str(number))
            plan = c.prepare()
            c.verify_sessions(plan)
            self.assertIsNone(plan["goal"])
            self.assertTrue(agents.isdisjoint(c.new_agents.values()))
            agents.update(c.new_agents.values())
            # No side route via connect before a single-use launch grant.
            c.call("ieh-connect", "parent", "--workspace", c.next_ws, "--agent", c.new_agents[6],
                   ok=False, private_ok=True)
            self.assertFalse(self.install(ok=False)["next_actions"])
            self.assertEqual(c.restart("status")["launched_or_unresolved"], [])
            c.link_replacements()
            proof = fixtures.private(c.files / f"host-{number}.json", c.witness(plan))
            result = c.commit(proof)
            self.assertEqual(result["status"], "committed")
            self.assertFalse(result["resume_after_host_reconciliation"])
            self.assertFalse(c.launch(6, "root")["granted"])
            old = c.call("ieh-connect", "status", "--workspace", c.ws, private_ok=True)
            self.assertEqual(old["restart_state"], "retired")
            self.assertEqual(old["next_actions"], [])
            self.assertFalse(old["new_task_allowed"])
            located = c.restart("locate", workspace=first)
            self.assertEqual(located["workspace_suffix"], c.next_ws.name)
            again = self.install()
            self.assertTrue(again["reused_release"])
            self.assertEqual(again["workspace_suffix"], c.next_ws.name)
            self.assertEqual(again["onboarding"]["installation_id"],
                             initial["onboarding"]["installation_id"])
            self.assertEqual(again["external_verified_count"], 6)
            self.assertEqual(again["connection_id"], c.next_id)
            c.ws, c.cid = c.next_ws, c.next_id
        c.rid = fixtures.digest("local event 1")
        c.prepare(ok=False)
        self.assertEqual(self.install()["connection_id"], c.cid)

    def test_late_claim_prevents_any_new_grant(self):
        c = self.c
        self.install()
        c.connect()
        c.register()
        c.rid = fixtures.digest("explicit local restart")
        plan = c.prepare()
        c.verify_sessions(plan)
        c.claim_one(1)
        c.launch(6, "root", ok=False)
        self.assertFalse(c.restart("status")["launched_or_unresolved"])
        c.start_one(1)
        c.finish_one(1)
        c.launch(6, "root", ok=False)
        current = c.restart("refresh", "--request-id", c.rid, "--owner-confirmed")
        self.assertEqual(current["goal"]["preserve_seats"], [1])
        self.assertTrue(c.launch(6, "root")["granted"])
        self.assertFalse(c.launch(6, "root")["granted"])
        for agent in (fixtures.PARENT, "root/other"):
            c.call("ieh-connect", "parent", "--workspace", c.next_ws, "--agent", agent,
                   ok=False, private_ok=True)
        c.call("ieh-connect", "parent", "--workspace", c.next_ws, "--agent", c.new_agents[6],
               "--worker", "1=" + c.new_agents[1], ok=False, private_ok=True)
        self.assertEqual(c.restart("status")["launched_or_unresolved"], [6])


if __name__ == "__main__":
    unittest.main()
