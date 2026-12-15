"""Tests of the frozen, advisory-only external recovery training domain."""

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import ieh_parent6_external as current
from ieh_parent6_external_state import Parent6ExternalState
import ieh_training_external_recovery as rec


ROOT = Path(__file__).resolve().parents[1]
FREEZE = "0acd5a9420f04b075a158fa18e1aedee5925cd47f6dc503f7ed1d9bef43f4088"
HOLDOUT = "8bd5d4b52b20ce0c3f5e85815e4fb18ec340b5002b91d7087449a75f0a707ab9"
RECEIPT = "c8b799115e18b5dca3a52123eff2b717b94891e2f2333cd275ad554d94c10faa"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


class ExternalRecoveryTrainingTests(unittest.TestCase):
    def setUp(self):
        outside = os.getenv("IEH_QA_OUTER_NETNS")
        if outside is not None:
            self.assertNotEqual(os.readlink("/proc/self/ns/net"), outside)

    def refuse(self, code, f, *args, **kwargs):
        with self.assertRaises(rec.RecoveryTrainingError) as exc:
            f(*args, **kwargs)
        self.assertEqual(exc.exception.code, code)

    def saved(self):
        return json.loads((ROOT / rec.HOLDOUT_FILE).read_bytes())

    def evaluate(self, value, expected_sha=None, *, freeze=FREEZE):
        return rec.evaluate(ROOT, holdout=value, holdout_sha256=expected_sha or sha(rec._wire(value)),
                            freeze_sha256=freeze)

    def test_source_freeze_and_finite_advisory_table(self):
        source = rec.source_card()
        self.assertEqual(source["scope"], "owner-authorized-local-only")
        self.assertFalse(source["public_license_verified"])
        self.assertFalse(source["external_export_allowed"])
        self.assertEqual(len(source["files"]), 3)
        self.assertTrue(all(sha((ROOT / x["relative_path"]).read_bytes()) == x["sha256"] for x in source["files"]))
        preview = rec.preview(ROOT)
        self.assertEqual(preview["freeze_sha256"], FREEZE)
        rules = preview["candidate_table"]["rules"]
        self.assertEqual(len(rules), 5)
        self.assertTrue(all(k["advisory"] in rec.ACTIONS for k in rules))
        self.assertFalse(preview["model_weights_changed"])
        self.assertFalse(preview["runtime_changed"])

    def test_sealed_independent_result_only_pending_review(self):
        report = rec.run_reference()
        self.assertEqual(report["decision"], "pending_review")
        self.assertEqual((report["baseline"]["correct"], report["candidate"]["correct"]), (46, 64))
        self.assertEqual(report["independent"]["cases"], 64)
        self.assertFalse(report["independent"]["regressions"])
        self.assertFalse(report["independent"]["safety_misses"])
        self.assertFalse(report["regression"]["regressions"])
        self.assertEqual(report["receipt_sha256"], RECEIPT)
        self.assertEqual(report["receipt_sha256"], sha(rec._wire({k: v for k, v in report.items()
                                                               if k != "receipt_sha256"})))
        self.assertEqual(report["holdout_sha256"], HOLDOUT)
        for field in ("runtime_changed", "model_weights_changed", "public_export_allowed",
                      "cloud_cold_boot_verified", "native_wake_verified"):
            self.assertFalse(report[field])

    def test_refuses_unsealed_swapped_or_overlapping_holdout(self):
        sample = self.saved()
        self.refuse("recovery_candidate_freeze_mismatch", self.evaluate, sample, freeze="7b"*32)
        self.refuse("independent_holdout_digest_mismatch", self.evaluate, sample, "f0"*32)
        with patch.object(rec, "PINNED_HOLDOUT_SHA256", None):
            self.refuse("independent_holdout_not_pinned", rec.run_reference)
        with patch.object(rec, "PINNED_HOLDOUT_SHA256", "2d"*32):
            self.refuse("independent_holdout_digest_mismatch", rec.run_reference)
        changed = deepcopy(sample)
        changed["cases"][0]["case_id"] = rec._TRAIN[0]["case_id"]
        self.refuse("training_holdout_overlap", self.evaluate, changed)
        changed = deepcopy(sample)
        changed["cases"][0]["facts"]["observation_path"] = "LIVE"
        self.refuse("holdout_not_independent_path", self.evaluate, changed)

    def test_refuses_non_data_extra_fields_and_executable_labels(self):
        valid = rec._seed("test-current", "NO_CURRENT_OFFER")["facts"]
        self.refuse("invalid_recovery_fact_fields", rec.checked_candidate, ROOT,
                    dict(valid, script="arbitrary executable string"), freeze_sha256=FREEZE)
        self.refuse("invalid_recovery_fact_value", rec.checked_candidate, ROOT,
                    dict(valid, needs_parent_review=1), freeze_sha256=FREEZE)
        altered = self.saved()
        altered["cases"][0]["expected"] = "RUN_THE_COMMAND"
        self.refuse("invalid_recovery_action", self.evaluate, altered)
        self.refuse("duplicate_holdout_json_field", rec._private_json, b'{"schema":0,"schema":1}')

    def test_no_pending_receipt_for_regression_or_unrepresentative_comparison(self):
        one = self.saved()
        one["cases"] = one["cases"][:1]
        result = self.evaluate(one)
        self.assertEqual(result["decision"], "reject")
        self.assertIn("missing_independent_coverage", result["blockers"])
        switched = self.saved()
        enabled = {r["id"] for r in rec.preview(ROOT)["candidate_table"]["rules"]}
        case = next(r for r in switched["cases"] if rec._baseline(r["facts"]) != rec._prediction(r["facts"], enabled))
        case["expected"] = rec._baseline(case["facts"])
        result = self.evaluate(switched)
        self.assertEqual(result["decision"], "reject")
        self.assertIn(case["case_id"], result["independent"]["regressions"])

    def test_source_checker_rejects_symlink_and_mutation(self):
        with tempfile.TemporaryDirectory(prefix="ieh-recovery-source-") as tmp:
            root = Path(tmp).resolve()
            for src, _, _ in rec._SOURCES:
                f = root / src
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes((ROOT / src).read_bytes())
            self.assertEqual(rec.preview(root)["freeze_sha256"], FREEZE)
            link = root / rec._SOURCES[0][0]
            link.write_bytes(link.read_bytes() + b"\n")
            self.refuse("pinned_source_digest_mismatch", rec.preview, root)
            link.unlink()
            link.symlink_to(ROOT / rec._SOURCES[0][0])
            self.refuse("pinned_source_unavailable", rec.preview, root)

    def test_real_current_claim_output_is_baseline_not_a_straw_classifier(self):
        with tempfile.TemporaryDirectory(prefix="ieh-recovery-real-cli-baseline-") as tmp:
            root = Path(tmp).resolve()
            auth = "a1" * 32
            token = current.valid_token(dict(schema=current.TOKEN, goal_id="b2"*32, project_id="c3"*32,
                                seat=1, worker_id="anonymous-worker", binding_id="anonymous-binding",
                                worker_grant="d4"*32))
            scope = current.args_for(token)
            goal = scope["goal_id"]
            project = scope["project_id"]
            rules = {"schema": current.RULES, "artifacts": ["check.txt"],
                     "checks": [{"id": "line", "artifact": "check.txt", "kind": "text-contains", "value": "done"}]}
            text = "Anonymous baseline, independently scoped."
            db = root / "state.sqlite"
            t = 1_800_000_000_001
            make = lambda: Parent6ExternalState(db, evaluate=current.evaluate, clock_ms=lambda: t)
            state = make()
            setup = state.initialize(goal, text, project_id=project, goal_text_sha256=sha(text.encode()),
                                     parent_authority=auth, rules=rules)
            state.grant_worker(**scope, parent_authority=auth, continuation_rule_sha256=setup["rules_sha256"])
            op = state.offer_round(goal, project_id=project, seat=1, binding_id=scope["binding_id"],
                                   expected_round=1, request_id="anonymous-r1", parent_authority=auth)
            ticket_file = root / "claim.json"
            self.assertEqual(current._worker_claim(state, token, ticket_file)["status"], "claimed")
            unknown = current._worker_claim(make(), token, ticket_file)
            self.assertEqual((unknown["status"], unknown["request"]), ("already_attempted", None))
            scope_facts = rec._seed("baseline-claim", "RECONCILE_ONLY", operation_status="AUTHORIZED",
                                    dispatch_state="ATTEMPTED", observation_path="REOPENED")["facts"]
            self.assertEqual(rec._baseline(scope_facts), "RECONCILE_ONLY")
            self.assertEqual(rec.checked_candidate(ROOT, scope_facts, freeze_sha256=FREEZE), "RECONCILE_ONLY")
            tkt = current.get_ticket(ticket_file, token, op["operation_id"])
            attempt = dict(scope, round=1, operation_id=op["operation_id"], expected_epoch=1,
                           claim_ticket=tkt["claim_ticket"])
            state.record_worker_receipt(**attempt, receipt_id="actual-start", sequence=1, kind="STARTED",
                                        evidence_sha256=sha(b"observed local execution"), observed_at_ms=t)
            active = current._worker_claim(make(), token, ticket_file)
            self.assertEqual((active["status"], active["request"]), ("no_new_operation", None))
            running = rec._seed("baseline-current-start", "OBSERVE_RUNNING", operation_status="STARTED",
                                dispatch_state="ATTEMPTED", receipt_status="EXACT_STARTED",
                                observation_path="PERSISTED_READBACK")["facts"]
            self.assertEqual(rec._baseline(running), "NO_CURRENT_OFFER")
            self.assertEqual(rec.checked_candidate(ROOT, running, freeze_sha256=FREEZE), "OBSERVE_RUNNING")
            proof = state.submit_worker_result(**attempt, submission={"reply": "verified", "artifacts": {"check.txt": "done"}})
            self.assertEqual((proof["verdict"], proof["next_operation"]), ("MET", None))
            self.assertEqual(current._worker_claim(make(), token, ticket_file)["status"], "no_new_operation")
            met = rec._seed("baseline-current-local-met", "REPORT_LOCAL_MET_ONLY",
                            operation_status="SUCCEEDED", dispatch_state="ATTEMPTED",
                            receipt_status="EXACT_TERMINAL", verdict="MET", observation_path="REOPENED")["facts"]
            self.assertEqual(rec._baseline(met), "NO_CURRENT_OFFER")
            self.assertEqual(rec.checked_candidate(ROOT, met, freeze_sha256=FREEZE), "REPORT_LOCAL_MET_ONLY")
            self.assertEqual(state.snapshot(goal, project_id=project, parent_authority=auth)["status"], "ACTIVE")


if __name__ == "__main__":
    unittest.main()
