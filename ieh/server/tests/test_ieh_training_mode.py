"""Real unified shell and signed/rescoping tests, using only anonymous locals."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

IEH = Path(__file__).resolve().parents[2]
CLI = IEH / "bin/ieh-training-mode"
LEGACY = IEH / "bin/ieh-training"
PACKAGED_HOLDOUT = IEH / "config/ieh-training-external-recovery-holdout.json"
PACKAGED_HOLDOUT_SHA = "8bd5d4b52b20ce0c3f5e85815e4fb18ec340b5002b91d7087449a75f0a707ab9"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TrainingMode(unittest.TestCase):
    def setUp(self):
        w = tempfile.TemporaryDirectory(prefix="ieh-mode-anonymous-")
        self.addCleanup(w.cleanup)
        self.w = Path(w.name)
        self.mode = self.w / "mode"
        self.mode.mkdir(mode=0o700)
        self.home = self.w / "home"
        self.home.mkdir(mode=0o700)
        self.env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
        self.record = self.mode / "ieh-training-mode.json"

    def cli_text(self, tool, *args, rc=0):
        proc = subprocess.run([str(tool), *map(str, args)], cwd=self.home, env=self.env,
                              capture_output=True, timeout=12)
        self.assertEqual(proc.returncode, rc, (args, proc.stdout, proc.stderr))
        self.assertEqual(proc.stderr, b"")
        return proc.stdout

    def run_mode(self, *args, rc=0):
        result = json.loads(self.cli_text(CLI, "--state", self.mode, *args, rc=rc))
        self.assertFalse(result["runtime_changed"])
        self.assertFalse(result["model_weights_changed"])
        self.assertFalse(result["published"])
        self.assertFalse(result["network_used"])
        return result

    def prepare_legacy(self):
        signer = self.w/"authority"
        receiver = self.w/"receiver"
        self.cli_text(LEGACY, "authority-init", signer)
        self.cli_text(LEGACY, "trust-local", "--state", receiver, "--public-record",
                      signer/"ieh-training-authority.json")
        return signer, receiver

    def test_initial_status_preview_and_manual_do_not_create_state_or_start_training(self):
        self.assertEqual(self.run_mode("status")["phase"], "off")
        result = self.run_mode("preview", "gregorian")
        self.assertEqual(result["sources"][0]["license"], "PSF-2.0")
        self.assertEqual(self.cli_text(CLI, "manual"), (IEH/"docs/ieh-training-mode.zh-CN.md").read_bytes())
        self.assertEqual(list(self.mode.iterdir()), [])
        self.assertEqual(self.run_mode("run", rc=4)["reason"], "training_mode_off")
        self.assertEqual(self.run_mode("enable")["phase"], "enabled")
        self.assertEqual(self.run_mode("run", rc=4)["reason"], "explicit_training_enable_and_selection_required")

    def test_new_explicit_calendar_real_signed_legacy_work_then_keep_historical_provenance(self):
        signer, receiver = self.prepare_legacy()
        self.run_mode("enable")
        self.run_mode("select", "gregorian", "--receiver", receiver)
        need = self.run_mode("run", rc=4)
        self.assertEqual(need["reason"], "calendar_run_requires_explicit_local_signer_or_existing_receipt")
        result = self.run_mode("run", "--authority", signer)
        self.assertEqual(result["phase"], "pending_review")
        self.assertTrue(result["independently_verified"])
        self.assertTrue(result["review_required"])
        exact = self.run_mode("review", "gregorian")
        details = exact["record"]["details"]
        self.assertEqual(details["license"], "PSF-2.0")
        self.assertEqual((details["date_domain"]["prior_correct"], details["date_domain"]["candidate_correct"],
                          details["date_domain"]["cases"]), (9924, 9999, 9999))
        self.assertEqual(details["independent_holdout"]["cases"], 2800)
        self.assertGreater(details["signed_expires"], details["signed_issued"])
        old = sha(receiver/"ieh-modes.json")
        new = sha(self.record)
        self.assertTrue(self.run_mode("run")["current_pinned_inputs_revalidated"])
        self.assertEqual((sha(receiver/"ieh-modes.json"), sha(self.record)), (old, new))
        self.run_mode("disable")
        self.assertEqual(self.run_mode("status")["phase"], "off")
        self.assertTrue(self.run_mode("review")["historical_saved_review"])
        self.run_mode("enable")
        self.assertEqual(self.run_mode("run")["phase"], "pending_review")

    def test_gregorian_wrong_public_signer_is_refused_before_opening_training(self):
        signer, receiver = self.prepare_legacy()
        wrong = self.w/"wrong-second-authority"
        self.cli_text(LEGACY, "authority-init", wrong)
        self.run_mode("enable")
        self.run_mode("select", "gregorian", "--receiver", receiver)
        state_before = {p.name: sha(p) for p in receiver.iterdir() if p.is_file()}
        self.assertEqual(self.run_mode("run", "--authority", wrong, rc=4)["reason"],
                         "calendar_signer_not_registered_to_selected_receiver")
        self.assertEqual({p.name: sha(p) for p in receiver.iterdir() if p.is_file()}, state_before)
        self.assertEqual(self.run_mode("status")["phase"], "selected")
        self.assertEqual(self.run_mode("run", "--authority", signer)["phase"], "pending_review")

    def test_packaged_external_recovery_actual_independent_holdout_and_status_readback(self):
        self.run_mode("enable")
        self.run_mode("select", "external-recovery")
        result = self.run_mode("run")
        self.assertEqual(result["phase"], "pending_review")
        r = self.run_mode("review")["record"]["details"]
        self.assertEqual((r["recovery_gate"]["baseline"]["correct"], r["recovery_gate"]["candidate"]["correct"]),
                         (46, 64))
        self.assertEqual(r["recovery_gate"]["independent"]["regressions"], [])
        self.assertEqual(r["recovery_gate"]["independent"]["safety_misses"], [])
        self.assertTrue(r["advisory_candidate"]["advisory_only"])
        before = sha(self.record)
        status = self.run_mode("status", "--scope-id", result["scope_id"])
        self.assertEqual(status["candidate_sha256"], result["candidate_sha256"])
        self.assertEqual(self.run_mode("status", "--scope-id", "0"*64, rc=4)["reason"], "training_scope_mismatch")
        self.assertTrue(self.run_mode("run")["current_pinned_inputs_revalidated"])
        self.assertEqual(before, sha(self.record))

    def test_repeated_run_does_not_endorse_swapped_holdout_historical_review_retained(self):
        hold = self.w/"sealed-allowlisted-cases.json"
        hold.write_bytes(PACKAGED_HOLDOUT.read_bytes())
        hold.chmod(0o600)
        self.run_mode("enable")
        self.run_mode("select", "external-recovery", "--holdout", hold,
                      "--holdout-sha256", PACKAGED_HOLDOUT_SHA)
        approved = self.run_mode("run")
        hold.write_text('{"schema":"ieh.training.external-recovery-holdout/v1","cases":[]}', encoding="utf-8")
        changed = self.run_mode("run", rc=4)
        self.assertEqual(changed["reason"], "independent_holdout_hash_or_schema_mismatch")
        status = self.run_mode("status")
        self.assertFalse(status["independently_verified"])
        self.assertEqual(status["phase"], "rejected")
        hist = self.run_mode("review")
        self.assertTrue(hist["historical_saved_review"])
        self.assertFalse(hist["current_inputs_revalidated_here"])
        self.assertEqual(hist["record"]["candidate_sha256"], approved["candidate_sha256"])

    def test_same_unified_scope_reopens_two_domains_no_release_promotion(self):
        signer, receiver = self.prepare_legacy()
        first = self.run_mode("enable")
        self.run_mode("select", "gregorian", "--receiver", receiver)
        cal = self.run_mode("run", "--authority", signer)
        before = sha(receiver/"ieh-modes.json")
        self.run_mode("select", "external-recovery")
        rec = self.run_mode("run")
        self.assertEqual((first["scope_id"], cal["scope_id"]), (rec["scope_id"], rec["scope_id"]))
        self.assertEqual([x["source"] for x in rec["retained"]], ["gregorian", "external-recovery"])
        self.assertEqual(self.run_mode("review", "gregorian")["record"]["candidate_sha256"],cal["candidate_sha256"])
        self.assertEqual(before, sha(receiver/"ieh-modes.json"))
        self.assertFalse(rec["applied"])
        self.assertEqual(self.run_mode("promote", rc=4)["reason"], "invalid_training_mode_arguments")


if __name__ == "__main__":
    unittest.main()
