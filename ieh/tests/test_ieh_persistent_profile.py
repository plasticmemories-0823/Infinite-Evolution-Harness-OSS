"""Explicit six-seat persistent requests, not native host availability."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'server'))
from ieh_parent6_topology import HostObservation, SeatObservation, reconcile_host
from ieh_seat_feed import SeatFeed, FeedError
from ieh_task_registry import load
from ieh_turn_view import _public_params

MODEL, EFFORT = "gpt-6.3-astra", "persistent"


class ExplicitProfiles(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.state = self.tmp / "init"
        self.config = self.tmp / "settings.json"
        self.config.touch(mode=0o600)
        self.config.write_text(json.dumps({"requested_model": MODEL, "requested_effort": EFFORT, "seats": 6}))

    def call(self, name, *args, rc=0):
        p = subprocess.run([ROOT / 'bin' / name, *args], capture_output=True, cwd=self.tmp,
                           env={"HOME": str(self.tmp), "PATH": os.defpath, "LANG": "C.UTF-8"}, timeout=20)
        self.assertEqual((p.returncode, p.stderr), (rc, b''), p.stdout)
        return json.loads(p.stdout)

    def test_new_profile_keeps_same_reserved_topology_and_does_not_start(self):
        setup = self.call("ieh", "--state",self.state, "init", "--model", MODEL, "--effort", EFFORT, rc=4)
        self.assertEqual(setup["reason"], "host_unavailable")
        self.assertTrue(setup["local_initialized"])
        self.assertFalse(setup["host_started"] or setup["handoff_permitted"])
        self.assertEqual(setup["root_handoff_preview"]["spawn_args"],
                         dict(model=MODEL, reasoning_effort=EFFORT, task_name="seat6", fork_turns="none"))
        self.assertEqual(self.call("ieh", "--state", self.state, "init", rc=4), setup)
        self.assertEqual(self.call("ieh", "--state", self.state, "--config", self.config, "init", rc=4), setup)
        conflict = self.call("ieh", "--state", self.state, "init","--model", MODEL, "--effort", "max",rc=4)
        self.assertEqual(conflict["reason"], "init_selection_conflict")
        self.assertEqual(conflict["selection"], setup["selection"])
        self.assertEqual(conflict["init_id"], setup["init_id"])

    def test_explicit_effort_overrides_config_not_existing_state(self):
        for configured, selected in ((EFFORT, "ultra"), ("ultra", EFFORT)):
            with self.subTest(configured=configured, selected=selected):
                self.config.write_text(json.dumps({"requested_model": MODEL, "requested_effort": configured}))
                state = self.tmp / selected
                args = ("ieh", "--state", state, "--config", self.config, "init")
                first = self.call(*args, "--effort", selected, rc=4)
                self.assertEqual(first["reason"], "host_unavailable")
                self.assertEqual(first["selection"], {"model": MODEL, "effort": selected})
                self.assertEqual(first["root_handoff_preview"]["spawn_args"]["reasoning_effort"], selected)
                self.assertEqual(self.call(*args, rc=4), {**first, "reason": "init_selection_conflict"})
                self.assertEqual(self.call("ieh", "--state", state, "init", rc=4), first)

    def test_legacy_model_only_preview_does_not_inherit_incompatible_effort(self):
        self.config.write_text(json.dumps({"requested_model": "gpt-6.2-astra"}))
        preview = self.call("ieh", "--config", self.config, "plan", "math")
        rows = preview["requested_seats"]
        self.assertEqual([(r["model_requested"], r["effort_requested"]) for r in rows],
                         [("gpt-6.2-astra", "max")] * 6)
        self.assertFalse(preview["model_effective_verified"] or preview["work_or_codex_tasks_started"])

    def test_synthetic_host_sees_exact_choice_for_each_child_and_never_reserves_twice(self):
        self.call("ieh", "--state", self.state,"--config", self.config, "init",rc=4)
        seats = [SeatObservation(6,"parent","root",MODEL,EFFORT,"established",fork_turns="none")]
        def observe():
            return reconcile_host(self.state, lambda init: HostObservation(
                init, "demo", "root", "parent", tuple(seats)),reserve=True)
        for seat in range(1,6):
            h = observe()["handoff"]
            self.assertEqual((h["parent"], h["seat"]),(6,seat))
            self.assertEqual(h["spawn_args"],dict(model=MODEL,reasoning_effort=EFFORT,
                                                 task_name=f"seat{seat}",fork_turns="none"))
            seats.append(SeatObservation(seat,f"id-{seat}","parent",MODEL,EFFORT,"established",
                                        operation_id=h["operation_id"],fork_turns="none"))
        self.assertEqual(observe()["status"],"topology_verified")
        self.assertIsNone(observe()["handoff"])

    def test_preview_and_help_distinguish_configuration_from_execution(self):
        h = self.call("ieh-help","--config",self.config,"--json","help")
        self.assertEqual(h["requested"],dict(seats=6,model=MODEL,effort=EFFORT,
                                             effective_verified=False,source="configured_request"))
        self.assertFalse(h["model_called"] or h["work_started"])
        x = self.call("ieh","--config",self.config,"plan","math")
        self.assertFalse(x["model_effective_verified"] or x["work_or_codex_tasks_started"])
        self.assertEqual(len(x["requested_seats"]),6)
        for i,row in enumerate(x["requested_seats"],1):
            self.assertEqual((row["seat"],row["parent"],row["model_requested"],row["effort_requested"]),
                             (i,"root" if i==6 else 6,MODEL,EFFORT))
            self.assertEqual(row["role"] == "commander", i == 6)
        self.assertFalse(self.state.exists())

    def test_smaller_previews_do_not_invent_parent_six_or_reassign_roles(self):
        old_roles = ["coordinator", "production", "reference", "verification", "integration"]
        for size in range(1, 6):
            self.config.write_text(json.dumps({"requested_model": MODEL, "requested_effort": EFFORT,
                                               "seats": size}))
            plan = self.call("ieh", "--config", self.config, "plan", "math")
            self.assertEqual([r["role"] for r in plan["requested_seats"]], old_roles[:size])
            for row in plan["requested_seats"]:
                self.assertNotIn("parent", row)
                self.assertNotIn("duty", row)
                self.assertEqual((row["model_requested"], row["effort_requested"]), (MODEL, EFFORT))

    def test_reject_unknown_profiles_and_preserve_legacy(self):
        for model, effort in (("gpt-6.2-astra", EFFORT), ("demo", "ultra"), (MODEL, "forever")):
            got=self.call("ieh","--state",self.state,"init","--model",model,"--effort",effort,rc=4)
            self.assertEqual(got["reason"],"init_model_and_effort_required")
            self.assertFalse(self.state.exists())
        for model, effort in ((MODEL, "ultra"), ("gpt-6.2-sol", "xhigh")):
            got=self.call("ieh","--state",self.tmp / effort,"init","--model",model,"--effort",effort,rc=4)
            self.assertEqual(got["selection"], {"model":model,"effort":effort})
        for task in ("math","format","ieh-edge-seat3-help","ieh-edge-seat5-data"):
            self.assertEqual(load(task)[0].slug,task)

    def test_settings_only_cannot_promote_launch_or_current_turn(self):
        f = SeatFeed(self.tmp / 'view',create=True)
        grant = f.register(6,model_source='settings')
        known = dict(kind="model_params",seq=1,model=MODEL,effort=EFFORT,
                     basis="configured", evidence="explicit-run-configuration")
        f.emit(6,grant,known)
        with self.assertRaises(FeedError):
            f.emit(6,grant,{**known,"seq":2,"basis":"launch","evidence":"direct-host-launch-ack"})
        params = f.snapshot(f.viewer())["seats"][5]["model_params"]
        self.assertEqual(params,dict(configured={"model":MODEL,"effort":EFFORT},launch=None,observed=None))
        self.assertEqual(_public_params(MODEL, EFFORT),(MODEL,EFFORT))
        self.assertEqual(_public_params("private-custom", "custom-effort"), (None,None))


if __name__ == '__main__':
    unittest.main()
