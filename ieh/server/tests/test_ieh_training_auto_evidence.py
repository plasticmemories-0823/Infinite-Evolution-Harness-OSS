"""Exercise receipt reconciliation and equivalent material through the shipped CLI.

Only synthetic, disposable local training scopes are used. Damage is introduced
after the fixture runner exits, never in an installed advisory catalog.
"""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_ieh_training_local_intake as fixture


class TrainingEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.f = fixture.LocalIntakeTest()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.catalog = self.f.path / "advisory/ieh-training-auto-advisory.sqlite"
        self.control = self.f.path / "ieh-training-auto.sqlite3"

    def proof(self, source="semver", *, scope=None, version=fixture.VERSION, code=0):
        return self.f.call("evidence", "--source", source, "--scope-id", scope or self.f.scope,
                           "--version", version, code=code)

    def admit(self, name, cases, **args):
        return self.f.call(*self.f.admit_args(*self.f.material(name, cases)), **args)

    def baseline(self):
        events = self.f.run_to_idle("baseline")
        receipts = {v["source"]: v["receipt_sha256"] for v in events if v["event"] == "checkpoint_verified"}
        self.assertEqual(set(receipts), {"semver", "external-recovery", "gregorian"})
        return receipts

    def frozen(self):
        return [fixture.digest(p.read_bytes()) for p in (self.control, self.catalog)]

    def advisory_cli(self, action, *args):
        proc = subprocess.run([sys.executable, "-I", "-B", str(fixture.ROOT / "server/ieh_training_auto_promote.py"),
                               "--state", self.catalog.parent, "--scope", self.f.scope, "--version", fixture.VERSION,
                               action, "--source", "semver", *args], env=self.f.env,
                              capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, 0, (proc.stdout, proc.stderr))
        return json.loads(proc.stdout)

    def test_actual_rollback_never_lends_a_withdrawn_receipt_to_a_new_witness(self):
        saved = self.baseline()["semver"]
        prior = self.admit("before.json", [fixture.row(332)])
        self.f.run_to_idle("before-withdrawal")
        existing = self.f.data(prior["pin_sha256"])
        self.assertEqual(existing["isolated_advisory_receipt_sha256"], saved)
        with closing(sqlite3.connect(self.catalog)) as db:
            active = json.loads(db.execute("SELECT effective_json FROM heads WHERE source='semver'").fetchone()[0])
            active["features"].remove("ignore_build")
            db.execute("UPDATE heads SET effective_json=? WHERE source='semver'", (fixture.canonical(active).decode(),))
            db.commit()
        withdrawal = self.advisory_cli("audit", "--training-state", self.f.path / "mode")
        self.assertEqual(withdrawal["status"], "rolled_back")
        self.assertGreater(withdrawal["exact_case_regressions"], 0)
        frozen = fixture.digest(self.catalog.read_bytes())
        new = self.admit("after.json", [fixture.row(333)])
        events = self.f.run_to_idle("after-withdrawal")
        settled = self.f.data(new["pin_sha256"])
        self.assertEqual(settled["status"], "verified_reference_only")
        self.assertIsNone(settled["isolated_advisory_receipt_sha256"])
        self.assertTrue(settled["evaluation"]["passed"])
        self.assertFalse(any(e.get("receipt_sha256") == saved for e in events))
        self.assertEqual(self.proof()["status"], "no_active")
        self.assertEqual(existing["receipt_state"], "active")
        history = self.f.data(prior["pin_sha256"])
        self.assertEqual(history["receipt_state"], "historical")
        self.assertEqual(history["isolated_advisory_receipt_sha256"], saved)
        self.assertEqual(self.f.call("status")["isolated_active_count"], 2)
        self.assertEqual(fixture.digest(self.catalog.read_bytes()), frozen)

    def test_missing_committed_body_does_not_show_healthy_or_allow_new_effect(self):
        saved = self.baseline()["semver"]
        new = self.admit("pending.json", [fixture.row(334)])
        with closing(sqlite3.connect(self.catalog)) as db:
            db.execute("DELETE FROM effects WHERE receipt_sha256=?", (saved,))
            db.commit()
        frozen = self.frozen()
        status = self.f.call("status")
        self.assertFalse(status["isolated_catalog_confirmed"])
        self.assertEqual(status["next_step"]["action"], "resolve_blocker")
        self.assertEqual(self.advisory_cli("active")["status"], "reconcile_required")
        self.assertEqual(self.proof(code=4)["reason"], "auto_advisory_checkpoint_receipt_missing")
        self.assertEqual(self.frozen(), frozen)
        result = self.f.call("run", "--scope-id", self.f.scope, code=4)
        self.assertEqual(result["reason"], "auto_advisory_checkpoint_receipt_missing")
        self.assertEqual(self.f.data(new["pin_sha256"])["status"], "queued")
        self.assertEqual(self.frozen()[1], frozen[1])

    def test_readonly_proof_binds_scores_licenses_and_receipts_without_reopening_sources(self):
        receipts = self.baseline()
        self.f.call("stop")
        frozen = self.frozen()
        for source, expected in {"semver": ("CC-BY-3.0", 260, 372),
                                 "gregorian": ("PSF-2.0", 9924, 9999),
                                 "external-recovery": ("first-party-owner-local-only", 46, 64)}.items():
            result = self.proof(source)
            self.assertEqual(result["status"], "verified_active")
            self.assertEqual((result["source"], result["scope_id"], result["version"]),
                             (source, self.f.scope, fixture.VERSION))
            self.assertEqual(result["receipt_sha256"], receipts[source])
            self.assertEqual(result["license"], expected[0])
            self.assertEqual(result["source_use"], "local_only")
            self.assertEqual(result["evaluation"], {"baseline_correct":expected[1], "candidate_correct":expected[2],
                                                    "cases":expected[2], "regressions":0, "safety_misses":0})
            for key in ("source_sha256", "candidate_sha256", "holdout_sha256", "evaluation_sha256",
                        "operation_id", "pin_sha256", "active_revision", "behavior_sha256", "proposal_sha256"):
                self.assertRegex(result[key], "^[0-9a-f]{64}$")
            self.assertFalse(result["network_used"] or result["runtime_changed"] or result["published"])
            self.assertFalse(result["recomputed"])
            self.assertNotIn(str(self.f.root), json.dumps(result))
        self.assertEqual(self.proof(scope="00"*32, code=4)["status"], "denied")
        self.assertEqual(self.proof(version="wrong-version", code=4)["status"], "denied")
        self.assertEqual(self.frozen(), frozen)

    def test_mirrored_full_batch_reuses_first_admission_even_across_restart_and_revocation(self):
        rows = [fixture.row(1111),
                {"kind":"numeric_prerelease", "base":[1234,1,2], "left":1, "right":12, "expected":"LT"},
                {"kind":"build_equivalence", "base":[1234,2,3], "left":9, "right":111, "expected":"EQ"},
                {"kind":"release_boundary", "base":[1234,3,4], "prerelease":2, "release_side":"right", "expected":"LT"},
                {"kind":"invalid_leading_zero", "base":[1234,5,6], "side":"left", "expected":"REJECT"}]
        first = self.admit("source.json", rows)
        self.f.call("stop")
        self.f.call("enable", "--version", fixture.VERSION)
        mirrored = [dict(x, left=x["right"], right=x["left"], expected="GT" if x["expected"] == "LT" else "EQ")
                    for x in rows[:3]] + [dict(rows[3], release_side="left", expected="GT"), dict(rows[4], side="right")]
        before = fixture.digest(self.control.read_bytes())
        same = self.admit("mirrored.json", mirrored[::-1])
        self.assertFalse(same["new_pin"])
        self.assertEqual(same["pin_sha256"], first["pin_sha256"])
        self.assertEqual(same["admission_sha256"], first["admission_sha256"])
        self.assertEqual(same["raw_material_sha256"], first["raw_material_sha256"])
        self.assertNotEqual(same["submitted_raw_material_sha256"], first["raw_material_sha256"])
        self.assertFalse(same["authorization_current"])
        self.assertEqual(fixture.digest(self.control.read_bytes()), before)
        # A different label is not a duplicate of a true assertion: it must be refuted, not passed.
        mirrored[0]["expected"] = "LT"
        different = self.admit("wrong.json", mirrored)
        self.assertTrue(different["new_pin"])
        self.f.run_to_idle("restored")
        self.assertEqual(self.f.data(first["pin_sha256"])["reason"], "local_witness_authorization_epoch_expired")
        self.assertEqual(self.f.data(different["pin_sha256"])["reason"], "local_witness_independent_evaluation_rejected")

    def test_pre_index_v1_scope_backfills_without_replacing_any_prior_admission(self):
        original = self.admit("v1.json", [fixture.row(876)])
        # Strip only the new, derived index from this private fixture. All v1
        # pins and their original authorization epochs remain intact.
        with closing(sqlite3.connect(self.control)) as db:
            db.execute("DROP TABLE local_semver_batches")
            db.commit()
        old_pin = original["pin_sha256"]
        old = self.f.data(old_pin)
        self.assertEqual(self.f.call("status")["pending_pins"], 4)
        mirrored = dict(fixture.row(876), left=[876,10,0], right=[876,9,0], expected="GT")
        again = self.admit("v1-mirror.json", [mirrored])
        self.assertEqual((again["new_pin"], again["pin_sha256"]), (False, old_pin))
        self.assertEqual(old, self.f.data(old_pin))
        self.assertEqual(again["batch_identity_sha256"], original["batch_identity_sha256"])
        self.assertTrue(self.admit("new.json", [fixture.row(877)])["new_pin"])
        self.assertEqual(self.f.call("status")["pending_pins"], 5)

    def test_disabled_underlying_mode_refuses_both_intake_routes_before_reading_input(self):
        result = subprocess.run([fixture.ROOT / "bin/ieh-training-mode", "--state", self.f.path / "mode", "disable"],
                                capture_output=True, timeout=10, env=self.f.env)
        self.assertEqual(result.returncode, 0)
        frozen = fixture.digest(self.control.read_bytes())
        denied = self.f.call(*self.f.admit_args(self.f.root / "never-opened", "0" * 64), code=4)
        self.assertEqual(denied["reason"], "automatic_training_mode_disabled")
        pin = self.f.call("pin", "external-recovery", "--holdout", self.f.root / "never-opened",
                          "--holdout-sha256", "0" * 64, code=4)
        self.assertEqual(pin["reason"], "automatic_training_mode_disabled")
        self.assertEqual(fixture.digest(self.control.read_bytes()), frozen)

    def test_matching_catalog_without_the_original_control_receipt_is_not_evidence(self):
        receipts = self.baseline()
        with closing(sqlite3.connect(self.control)) as db:
            db.execute("UPDATE behaviors SET receipt_sha256=? WHERE source='semver'", (receipts["gregorian"],))
            db.commit()
        frozen = self.frozen()
        self.assertEqual(self.proof(code=4)["reason"], "automatic_advisory_control_receipt_unverified")
        self.assertEqual(self.proof("external-recovery")["receipt_sha256"], receipts["external-recovery"])
        self.assertEqual(self.frozen(), frozen)

    def test_lost_head_is_not_proof_of_a_rollback(self):
        self.baseline()
        with closing(sqlite3.connect(self.catalog)) as db:
            db.execute("DELETE FROM heads WHERE source='semver'")
            db.commit()
        frozen = self.frozen()
        self.assertEqual(self.proof(code=4)["reason"], "auto_advisory_checkpoint_head_unverified")
        self.assertFalse(self.f.call("status")["isolated_catalog_confirmed"])
        self.assertEqual(self.frozen(), frozen)


if __name__ == "__main__":
    unittest.main()
