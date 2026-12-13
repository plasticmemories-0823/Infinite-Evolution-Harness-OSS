"""Regression through bin/ieh and an anonymous, non-native host fixture."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
from ieh_parent6_topology import HostObservation, SeatObservation, reconcile_host


DEFAULT_MODEL = "gpt-6.3-astra"
DEFAULT_EFFORT = "persistent"
DEFAULT_ROLES = {
    6: ("commander", "总指挥：拆解目标、派工并最终验收"),
    1: ("architecture", "架构"),
    2: ("backend-data", "后端与数据"),
    3: ("frontend-interaction", "前端与交互"),
    4: ("independent-test", "测试与独立验证"),
    5: ("integration-delivery", "集成与交付"),
}


class InitTests(unittest.TestCase):
    model = "gpt-6.2-sol"
    effort = "xhigh"
    selection = {"model": model, "effort": effort}

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="ieh-parent6-test-", dir=os.getenv("IEH_TEST_TMP"))
        self.addCleanup(temp.cleanup)
        self.scratch = Path(temp.name)
        self.state = self.scratch / "state"
        self.home = self.scratch / "home"
        self.home.mkdir(mode=0o700)
        self.env = {"HOME": str(self.home), "PATH": os.defpath, "LANG": "C.UTF-8"}

    def cli(self, *args, state=None, config=None):
        command = [str(ROOT / "bin/ieh"), "--state", str(self.state if state is None else state)]
        if config is not None:
            command.extend(("--config", str(config)))
        return subprocess.run(
            command + ["init", *args], cwd=self.scratch, env=self.env,
            text=True, capture_output=True, check=False, timeout=12,
        )

    def response(self, *args, **kw):
        result = self.cli(*args, **kw)
        self.assertEqual(result.returncode, 4, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def prep(self):
        return self.response("--model", self.model, "--effort", self.effort)

    def observe(self, *seats, actor="root-A", scope="scope-A", root="root-A", reserve=True, **kw):
        return reconcile_host(self.state, lambda init: HostObservation(init, scope, root, actor, seats, **kw),
                              reserve=reserve)

    def seat(self, n, *, instance=None, parent=None, phase="established", **kw):
        fields = {"model": self.model, "effort": self.effort, "fork_turns": "none", **kw}
        return SeatObservation(n, instance or f"agent-{n}", parent or ("root-A" if n == 6 else "agent-6"),
                               phase=phase, **fields)

    @staticmethod
    def phase(result, seat):
        return {row["seat"]: row["status"] for row in result["observed_seats"]}[seat]

    def test_fresh_default_for_absent_and_empty_private_state(self):
        for name in ("absent", "empty"):
            with self.subTest(name=name):
                root = self.scratch / name
                if name == "empty":
                    root.mkdir(mode=0o700)
                got = self.response(state=root)
                self.assertEqual((got["status"], got["reason"]), ("blocked", "host_unavailable"))
                self.assertIs(got["local_initialized"], True)
                self.assertIs(got["host_started"], False)
                self.assertIs(got["handoff_permitted"], False)
                self.assertEqual(got["selection"], {"model": DEFAULT_MODEL, "effort": DEFAULT_EFFORT})
                self.assertEqual(got["role_basis"], "preset_only")
                self.assertEqual(got["topology"], [
                    {"seat": n, "parent": "root" if n == 6 else 6, "role": role, "duty": duty}
                    for n, (role, duty) in DEFAULT_ROLES.items()])
                self.assertEqual(self.response(state=root), got)
                self.assertEqual(sorted(p.name for p in root.iterdir()),
                                 ["ieh-parent6-init.json", "ieh-parent6-init.lock"])
        self.assertEqual(list(self.home.iterdir()), [])

    def test_reconciliation_alone_cannot_initialize(self):
        # Only an explicit init may apply the fresh default.
        def unexpected(_):
            self.fail("no observation before initialization")
        for exists in (False, True):
            if exists:
                self.state.mkdir(mode=0o700)
            got = reconcile_host(self.state, unexpected, reserve=True)
            self.assertFalse(got["local_initialized"])
            self.assertFalse(got["handoff_permitted"])
            self.assertIsNone(got["root_handoff_preview"])
            self.assertEqual(self.state.exists(), exists)
            if exists:
                self.assertEqual(list(self.state.iterdir()), [])

    def test_live_cli_preview_never_starts_and_defaults_to_no_private_relay(self):
        got = self.prep()
        self.assertEqual(got["reason"], "host_unavailable")
        self.assertTrue(got["local_initialized"])
        self.assertFalse(got["host_started"])
        self.assertFalse(got["handoff_permitted"])
        self.assertEqual(got["selection"], self.selection)
        self.assertEqual(got["root_handoff_preview"]["seat"], 6)
        self.assertEqual(got["root_handoff_preview"]["spawn_args"], {
            "task_name":"seat6","model":self.model,"reasoning_effort":self.effort,"fork_turns":"none",
        })
        self.assertEqual(got["root_seat6_communication"], {
            "policy":"explicit_user_visible_relay_only",
            "requires_explicit_user_request":True,
            "requires_verified_user_conversation":True,
            "background_message_allowed":False,
            "status_receipt_is_user_message":False,
            "platform_enforced":False,
        })
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertEqual(sorted(p.name for p in self.state.iterdir()),
                         ["ieh-parent6-init.json", "ieh-parent6-init.lock"])

    def test_chat0_is_read_only_alias_not_a_workstation_or_host_authority(self):
        before = self.response(state=self.scratch / "default")
        preview = self.prep()
        for response in (before, preview):
            self.assertEqual(response["chat0"], {
                "code": 0,
                "actor": "dot_chat",
                "policy": "read_only_progress",
                "is_workstation": False,
                "spawn": False,
                "receipt_source": "authorized_structured_receipts",
                "may_contact_workstations": False,
                "may_wake_workstations": False,
                "may_cancel_workstations": False,
                "may_dispatch_workstations": False,
                "unconfirmed_status": "无法确认",
                "native_routing_connected_by_init": False,
            })
            self.assertNotIn(0, {row["seat"] for row in response["topology"]})
            self.assertNotIn(0, {row["parent"] for row in response["topology"]})
        self.assertEqual(self.observe(self.seat(0))["reason"], "host_observation_unverified")
        got = self.observe(self.seat(6), actor="chat0")
        self.assertEqual(got["reason"], "init_parent_authority_unverified")
        self.assertFalse(got["handoff_permitted"])

    def test_partial_config_and_standalone_model_fail_before_state_creation(self):
        self.assertEqual(self.response("--model", self.model)["reason"], "init_model_and_effort_required")
        config = self.scratch / "user-config.json"
        config.touch(mode=0o600)
        for partial in ({"requested_model": self.model}, {"requested_effort": "persistent"}):
            config.write_text(json.dumps(partial))
            self.assertEqual(self.response(config=config)["reason"], "init_model_and_effort_required")
            self.assertEqual(self.response("--effort", "high", config=config)["reason"],
                             "init_model_and_effort_required")
            self.assertFalse(self.state.exists())
        config.write_text(json.dumps({"requested_model": self.model, "requested_effort":self.effort}))
        self.assertEqual(self.response(config=config)["selection"], self.selection)

    def test_explicit_effort_selects_default_model_unless_configured(self):
        for effort in ("persistent", "ultra", "max", "xhigh", "high", "medium", "low"):
            with self.subTest(effort=effort):
                root = self.scratch / effort
                init = self.response("--effort", effort, state=root)
                self.assertEqual(init["reason"], "host_unavailable")
                self.assertEqual(init["selection"], {"model": DEFAULT_MODEL, "effort": effort})
                self.assertEqual(self.response(state=root), init)
        config = self.scratch / "legacy.json"
        config.touch(mode=0o600)
        config.write_text(json.dumps({"requested_model": self.model, "requested_effort": self.effort}))
        self.env["IEH_CONFIG"] = str(config)
        # An incompatible effort must not silently switch an explicitly configured model.
        self.assertEqual(self.response("--effort", "persistent")["reason"], "init_model_and_effort_required")
        self.assertFalse(self.state.exists())
        configured = self.response("--effort", "low", state=self.scratch / "configured")
        self.assertEqual(configured["reason"], "host_unavailable")
        self.assertEqual(configured["selection"], {"model": self.model, "effort": "low"})
        override = self.response("--model", DEFAULT_MODEL, "--effort", "persistent")
        self.assertEqual(override["selection"], {"model": DEFAULT_MODEL, "effort": "persistent"})
        self.assertEqual(self.response()["reason"], "init_selection_conflict")
        del self.env["IEH_CONFIG"]
        self.assertEqual(self.response(), override)

    def test_rerun_and_switch_never_replace_selection_or_operation(self):
        first = self.prep()
        record = self.state / "ieh-parent6-init.json"
        inode = record.stat().st_ino
        self.assertEqual(self.prep(), first)
        self.assertEqual(self.response(), first)
        different = self.response("--model", "test-other-model", "--effort", "low")
        self.assertEqual(different["reason"], "init_selection_conflict")
        self.assertEqual(different["init_id"], first["init_id"])
        self.assertEqual(different["selection"], first["selection"])
        self.assertEqual(different["root_handoff_preview"], first["root_handoff_preview"])
        self.assertEqual(record.stat().st_ino, inode)

    def test_concurrent_cold_cli_has_one_stable_manifest(self):
        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(lambda _ : self.prep(), range(10)))
        self.assertTrue(all(result == results[0] for result in results))

    def test_concurrent_default_and_ultra_never_overwrite_the_winner(self):
        requests = [(), ("--effort", "ultra")] * 5
        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(lambda options: self.response(*options), requests))
        saved = self.response()
        self.assertEqual(saved["reason"], "host_unavailable")
        self.assertIn(saved["selection"]["effort"], ("ultra", "persistent"))
        for options, result in zip(requests, results):
            # No explicit request means reuse the winner, not a conflicting default.
            conflict = bool(options) and saved["selection"]["effort"] != options[-1]
            self.assertEqual(result, {**saved, "reason": "init_selection_conflict"} if conflict else saved)

    def test_v1_reserved_manifest_keeps_original_bytes_and_operation(self):
        # Construct a historical file independently of the implementation's current writer.
        def digest(parts):
            return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode("ascii")).hexdigest()

        def fingerprint(name):
            return hashlib.sha256(b"ieh/parent6/host-instance/v1\x00" + name).hexdigest()

        for model, effort in (("gpt-6.2-astra", "max"), (DEFAULT_MODEL, "max"),
                              (DEFAULT_MODEL, "ultra"), (DEFAULT_MODEL, "persistent")):
            with self.subTest(model=model, effort=effort):
                self.state = self.scratch / f"{model}-{effort}"
                self.state.mkdir(mode=0o700)
                st = self.state.stat()
                old = {
                    "schema": "ieh.parent6-init/v1", "init_id": "f" * 64,
                    "volume": digest([st.st_dev, st.st_ino]),
                    "selection": {"model": model, "effort": effort},
                    "host_scope": fingerprint(b"scope-A"), "host_root": fingerprint(b"root-A"),
                    "seats": {str(n): {"reserved": n == 6, "instance": None} for n in range(1, 7)},
                }
                manifest = self.state / "ieh-parent6-init.json"
                manifest.touch(mode=0o600)
                raw = json.dumps(old, indent=2).encode("ascii")
                manifest.write_bytes(raw)
                ino = manifest.stat().st_ino
                original_op = digest([old["schema"], old["init_id"], 6, model, effort])
                reuse = self.response()
                self.assertEqual(reuse["selection"], old["selection"])
                self.assertEqual(reuse["init_id"], old["init_id"])
                self.assertEqual(reuse["root_handoff_preview"]["operation_id"], original_op)
                self.assertEqual(self.response("--model", model, "--effort", effort), reuse)
                other = "ultra" if effort == DEFAULT_EFFORT else DEFAULT_EFFORT
                self.assertEqual(self.response("--model", DEFAULT_MODEL, "--effort", other),
                                 {**reuse, "reason": "init_selection_conflict"})
                uncertain = self.observe()
                self.assertEqual(self.phase(uncertain, 6), "launch_unconfirmed")
                self.assertIsNone(uncertain["handoff"])
                self.assertEqual((manifest.stat().st_ino, manifest.read_bytes()), (ino, raw))

    def test_synthetic_default_handoffs_and_untrusted_receipts_are_not_work_start(self):
        start = self.response()
        self.assertTrue(start["local_initialized"])
        inventory = []
        operations = set()
        for n, (role, duty) in DEFAULT_ROLES.items():
            actor = "root-A" if n == 6 else "agent-6"
            result = self.observe(*inventory, actor=actor)
            self.assertIs(result["host_started"], False)
            handoff = result["handoff"]
            self.assertEqual((handoff["seat"], handoff["parent"]), (n, "root" if n == 6 else 6))
            self.assertEqual((handoff["role"], handoff["duty"], handoff["role_basis"]),
                             (role, duty, "preset_only"))
            self.assertEqual(handoff["spawn_args"], {
                "task_name": f"seat{n}", "model": DEFAULT_MODEL,
                "reasoning_effort": DEFAULT_EFFORT, "fork_turns": "none",
            })
            op = handoff["operation_id"]
            self.assertNotIn(op, operations)
            operations.add(op)
            fields = dict(model=DEFAULT_MODEL, effort=DEFAULT_EFFORT, operation_id=op)
            if n == 6:
                self.assertEqual(op, start["root_handoff_preview"]["operation_id"])
                self.assertIsNone(self.observe()["handoff"])
                for diff in ({"effort": None}, {"effort": "ultra"}, {"operation_id": None},
                             {"fork_turns": "all"}, {"phase": "pending_init"}):
                    fake = self.seat(6, **{**fields, **diff})
                    denied = self.observe(fake, actor="agent-6")
                    self.assertEqual(denied["reason"], "init_parent_authority_unverified")
                    self.assertFalse(denied["handoff_permitted"])
            else:
                # Even the right operation with the old default cannot confirm a child.
                stale = self.seat(n, **{**fields, "effort": "ultra"})
                refused = self.observe(*inventory, stale)
                self.assertEqual(self.phase(refused, n), "configuration_conflict")
                self.assertIsNone(refused["handoff"])
                # An out-of-order receipt from another seat cannot satisfy this reservation.
                wrong = self.seat(n, **{**fields, "operation_id": start["root_handoff_preview"]["operation_id"]})
                refused = self.observe(*inventory, wrong)
                self.assertEqual(self.phase(refused, n), "launch_unconfirmed")
                self.assertIsNone(refused["handoff"])
            inventory.append(self.seat(n, **fields))
        verified = self.observe(*reversed(inventory), actor="agent-6")
        self.assertEqual(verified["status"], "topology_verified")
        self.assertFalse(verified["host_started"])
        self.assertIsNone(verified["handoff"])
        self.assertEqual(self.response(), start, "fixture observations are not native CLI evidence")

    def test_untrusted_cli_observation_and_actor_flags_not_supported(self):
        got = self.cli("--receipt", "fake-authority", "--actor", "seat6")
        self.assertEqual(got.returncode, 2)
        self.assertNotIn("fake-authority", got.stderr)
        self.assertFalse(self.state.exists())

    def test_symlinks_and_other_volume_fail_closed(self):
        self.prep()
        clone = self.scratch / "clone"
        shutil.copytree(self.state, clone)
        self.assertEqual(self.response(state=clone)["reason"], "init_state_invalid_or_volume_changed")
        link = self.scratch / "directory-symlink"
        link.symlink_to(self.state, target_is_directory=True)
        self.assertEqual(self.response(state=link)["reason"], "init_private_state_unavailable")

    def test_record_symlink_and_hard_link_never_followed(self):
        self.state.mkdir(mode=0o700)
        payload = self.scratch / "target"
        payload.touch(mode=0o600)
        payload.write_text("untouched")
        pointer = self.state / "ieh-parent6-init.json"
        pointer.symlink_to(payload)
        self.assertEqual(self.prep()["reason"], "init_private_state_unavailable")
        pointer.unlink()
        pointer.hardlink_to(payload)
        self.assertEqual(self.prep()["reason"], "init_private_state_unavailable")
        self.assertEqual(payload.read_text(), "untouched")

    def test_manifest_inode_is_never_opened_outside_the_rotation_lock(self):
        import ieh_parent6_topology as topology
        held = False
        original_lock, original_load = topology._lock, topology._load

        @contextmanager
        def track_lock(fd):
            nonlocal held
            with original_lock(fd):
                held = True
                try:
                    yield
                finally:
                    held = False

        def require_lock(fd):
            self.assertTrue(held, "an atomic replace can unlink an unlocked open inode")
            return original_load(fd)

        self.prep()
        with patch.object(topology, "_lock", track_lock), patch.object(topology, "_load", require_lock):
            self.assertTrue(topology.initialize(self.state)["local_initialized"])
            self.assertEqual(self.observe()["handoff"]["seat"], 6)
            self.assertFalse(self.observe()["handoff_permitted"])

    def test_root_can_reserve_only_six_concurrently(self):
        preview = self.prep()["root_handoff_preview"]
        with ThreadPoolExecutor(max_workers=4) as pool:
            seen = list(pool.map(lambda _: self.observe(), range(8)))
        permitted = [item for item in seen if item["handoff_permitted"]]
        self.assertEqual(len(permitted), 1)
        handoff = permitted[0]["handoff"]
        for field in preview:
            self.assertEqual(handoff[field], preview[field])
        self.assertTrue(all(not item["host_started"] for item in seen))
        self.assertTrue(all(self.phase(item,1) == "parent_not_verified" for item in seen))
        self.assertEqual(self.phase(self.observe(), 6), "launch_unconfirmed")

    def test_new_six_needs_same_operation_and_empty_fork(self):
        self.prep()
        op = self.observe()["handoff"]["operation_id"]
        for unconfirmed in (
            self.seat(6),
            self.seat(6, operation_id=op, fork_turns="all"),
            self.seat(6, operation_id="1"*64, fork_turns="none"),
            self.seat(6, operation_id=op, fork_turns="none", phase="pending_init"),
        ):
            self.assertEqual(self.observe(unconfirmed, actor="agent-6")["reason"],
                             "init_parent_authority_unverified")
            self.assertFalse(self.observe(unconfirmed)["handoff_permitted"])
        correct = self.seat(6, operation_id=op, fork_turns="none")
        root = self.observe(correct)
        self.assertEqual(root["observed_actor"], "root")
        self.assertFalse(root["handoff_permitted"])
        self.assertEqual(self.phase(root,6), "verified")
        child = self.observe(correct, actor="agent-6")
        self.assertEqual(child["handoff"]["parent"], 6)
        self.assertEqual(child["handoff"]["seat"], 1)
        self.assertEqual(child["handoff"]["spawn_args"]["fork_turns"], "none")

    def test_existing_partial_hierarchy_reuses_then_reserves_only_missing(self):
        self.prep()
        six, one, four = (self.seat(k) for k in (6,1,4))
        raw = self.observe(six, one, four)
        self.assertFalse(raw["handoff_permitted"])
        self.assertEqual(self.phase(raw,6), "verified")
        first = self.observe(six, one, four, actor="agent-6")
        second = self.observe(six, one, four, actor="agent-6")
        third = self.observe(six, one, four, actor="agent-6")
        no_more = self.observe(six, one, four, actor="agent-6")
        self.assertEqual([item["handoff"]["seat"] for item in (first,second,third)], [2,3,5])
        self.assertIsNone(no_more["handoff"])
        self.assertEqual(self.phase(no_more,1), "verified")
        self.assertEqual(self.phase(no_more,4), "verified")
        self.assertEqual(self.phase(no_more,2), "launch_unconfirmed")
        self.assertFalse(self.response()["handoff_permitted"])

    def test_confirm_new_children_and_then_require_same_instance_when_seen(self):
        self.prep()
        existing = tuple(self.seat(k) for k in (6,1,2,3,5))
        handoff = self.observe(*existing, actor="agent-6")["handoff"]
        self.assertEqual(handoff["seat"],4)
        correct = self.seat(4, operation_id=handoff["operation_id"],fork_turns="none")
        got = self.observe(*existing, correct, actor="agent-6")
        self.assertEqual(got["status"], "topology_verified")
        self.assertFalse(got["host_started"])
        self.assertFalse(got["handoff_permitted"])
        # Previous positive receipt can be reconciled by the same live instance
        # without including the historical dispatch metadata on every read.
        self.assertEqual(self.observe(*existing, self.seat(4), actor="agent-6")["status"], "topology_verified")
        self.assertEqual(self.phase(self.observe(*existing, actor="agent-6"),4), "previous_instance_unconfirmed")
        changed = self.observe(*existing, self.seat(4,instance="different-4"), actor="agent-6")
        self.assertEqual(self.phase(changed,4), "instance_conflict")
        self.assertFalse(changed["handoff_permitted"])

    def test_wrong_parent_and_mismatched_or_unknown_model_do_not_spawn_replacement(self):
        self.prep()
        six = self.seat(6)
        false_one = self.seat(1, parent="root-A")
        false_two = self.seat(2, model="another-model")
        false_three = self.seat(3, effort=None)
        false_four = self.seat(4, effort="max")
        got = self.observe(six,false_one,false_two,false_three,false_four,actor="agent-6")
        self.assertEqual(self.phase(got,1), "parent_conflict")
        self.assertEqual(self.phase(got,2), "configuration_conflict")
        self.assertEqual(self.phase(got,3), "configuration_unconfirmed")
        self.assertEqual(self.phase(got,4), "configuration_conflict")
        self.assertEqual(got["handoff"]["seat"],5)

    def test_existing_context_must_be_proven_empty_without_replacing_it(self):
        self.prep()
        for fork, expected in ((None, "fork_context_unconfirmed"), ("all", "fork_context_conflict")):
            six = self.seat(6, fork_turns=fork)
            root = self.observe(six)
            self.assertEqual(self.phase(root, 6), expected)
            self.assertFalse(root["handoff_permitted"])
            self.assertEqual(self.observe(six, actor="agent-6")["reason"], "init_parent_authority_unverified")
        six = self.seat(6)
        got = self.observe(six, self.seat(1, fork_turns=None), self.seat(2, fork_turns="all"), actor="agent-6")
        self.assertEqual(self.phase(got, 1), "fork_context_unconfirmed")
        self.assertEqual(self.phase(got, 2), "fork_context_conflict")
        self.assertEqual(got["handoff"]["seat"], 3)

    def test_unverified_absence_stale_scope_wrong_actor_or_malformed_reject(self):
        self.prep()
        for obs in (
            lambda init: {"init_id":init,"actor":"root-A"},
            lambda init: HostObservation("0"*64,"scope-A","root-A","root-A",()),
            lambda init: HostObservation(init,"scope-A","root-A","root-A",(),complete=False),
            lambda init: HostObservation(init,"scope-A","root-A","root-A",(self.seat(6),self.seat(6))),
            lambda init: HostObservation(init,"scope-A","root-A","root-A",(self.seat(6,phase=[]),)),
        ):
            got = reconcile_host(self.state,obs,reserve=True)
            self.assertEqual(got["reason"], "host_observation_unverified")
            self.assertFalse(got["handoff_permitted"])
        self.assertEqual(self.observe(self.seat(6), actor="named-seat6")["reason"],
                         "init_parent_authority_unverified")
        self.assertEqual(self.observe()["handoff"]["seat"],6)
        self.assertEqual(self.observe(scope="other")["reason"], "host_scope_conflict")
        self.assertEqual(self.observe(actor="root-B", root="root-B")["reason"], "host_scope_conflict")


if __name__ == "__main__":
    unittest.main(verbosity=2)
