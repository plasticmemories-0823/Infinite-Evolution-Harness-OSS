"""Combine the real media and impact entry points over one anonymous candidate."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

IEH = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(IEH / "tests"), str(IEH / "server")]
import ieh_workflow_review as gate
import test_ieh_media_witness as media_fixture
import test_ieh_plan_impact as impact_fixture


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("ascii")


def sha(data):
    return hashlib.sha256(data).hexdigest()


class ReviewToolIntegration(unittest.TestCase):
    def test_real_decode_and_impact_do_not_supply_missing_visual_evidence(self):
        outer = os.environ.get("IEH_QA_OUTER_NETNS")
        if outer is not None:
            self.assertNotEqual(os.readlink("/proc/self/ns/net"), outer)
            devices = Path("/proc/self/net/dev").read_text().splitlines()[2:]
            self.assertLessEqual({line.split(":")[0].strip() for line in devices}, {"lo"})

        self.addCleanup(media_fixture.MediaWitnessTests.doClassCleanups)
        media_fixture.MediaWitnessTests.setUpClass()
        media = media_fixture.MediaWitnessTests()
        self.addCleanup(media.doCleanups)
        media.setUp()
        project = impact_fixture.PlanImpactTest()
        self.addCleanup(project.doCleanups)
        project.setUp()

        before = project.base.file_state(media.media, media.report)
        technical = media.call(*media.args())  # packaged media CLI, real local decode
        self.assertEqual(project.base.file_state(media.media, media.report), before)
        self.assertIs(technical["technical_verified"], True)
        self.assertIs(technical["visual_review_performed"], False)
        self.assertIs(technical["visual_review_passed"], False)
        self.assertEqual(technical["frames_decoded"], 48)
        actual_candidate = sha(media.media.read_bytes())
        self.assertEqual(actual_candidate, technical["artifact_sha256"])

        baseline = {**project.manifest, "duration_ms": technical["video_ms"],
                    "segments": [impact_fixture.span("B", 0, 1001), impact_fixture.span("E", 1001, 2002)],
                    "windows": [impact_fixture.span("cue", 0, 500)], "dependencies": [], "callsites": []}
        candidate = {**baseline, "candidate_sha256": actual_candidate, "windows": [impact_fixture.span("cue", 1300, 1700)]}
        project.old = project.write("integrated-base.json", baseline)
        item = project.write("integrated-candidate.json", candidate)
        protected = (project.old[0], item[0], project.base.db, *project.base.plan.iterdir())
        plan_before = project.base.file_state(*protected)
        preview = project.preview(item, accepted=False)  # packaged impact CLI, current Plan
        ref = preview["review_reference"]
        self.assertEqual(ref["candidate_sha256"], actual_candidate)
        self.assertEqual(ref["potential_units"], ["B", "E"])
        self.assertIs(ref["is_defect_evidence"], False)
        self.assertIs(ref["requires_independent_review"], True)

        observed_goal = project.base.goal_proc("status", grant=project.base.grant)
        work, location = observed_goal["operation"], preview["plan"]
        self.assertEqual((observed_goal["goal_id"], work["operation_id"]),
                         (location["goal_id"], location["work_operation_id"]))
        criteria = [
            {"check_id": "technical-container", "criterion_sha256": technical["report_sha256"], "units": ["export"]},
            {"check_id": "independent-visual-review", "criterion_sha256": ref["criterion_sha256"],
             "units": ref["potential_units"]},
        ]
        scope = {"goal_id": location["goal_id"], "project_id": location["project_id"], "seat": location["seat"],
                 "goal_epoch": work["goal_epoch"], "round": work["round"], "operation_id": work["operation_id"],
                 "candidate_sha256": actual_candidate, "review_spec_sha256": gate.review_spec_sha256(criteria)}
        exact_witness = {"scope": scope, "check_id": "technical-container", "outcome": "pass", "failure_code": None,
                         "affected_units": [], "evidence_sha256": sha(canonical(technical))}
        fake_defect = {"scope": scope, "check_id": "independent-visual-review", "outcome": "defect",
                       "failure_code": "unchecked", "affected_units": ["E"], "evidence_sha256": sha(canonical(ref))}
        envelope = {"schema": "ieh.workflow-review-request/v1", "scope": scope, "required_checks": criteria,
                    "evidence": [exact_witness, fake_defect], "prior_failures": [],
                    "submission_state": "unsubmitted", "parent_acceptance": None}
        pinned = deepcopy(exact_witness)
        # Test-only verified port: accepts exactly the real decoder output chosen
        # above, not the origin or truth of any supplied visual-finding JSON.
        def independent(finding, *, purpose):
            return purpose == "current" and finding == pinned

        observed = gate.classify(envelope, verify_independent=independent)
        self.assertEqual(observed["decision"], "sample_more")
        self.assertEqual(observed["missing_checks"], ["independent-visual-review"])
        self.assertTrue(observed["preserve_existing"])
        self.assertFalse(observed["complete"])
        self.assertEqual(observed["rework_units"], [])
        wrong = {**envelope, "evidence": [exact_witness, {**fake_defect, "affected_units": ["e"]}]}
        self.assertEqual(gate.classify(wrong, verify_independent=independent)["decision"], "unverified")

        proc = subprocess.run([IEH / "bin" / "ieh-workflow-review"], input=canonical(envelope), capture_output=True,
                              env=project.base.env, cwd=project.base.root, timeout=10, check=True)
        standalone = json.loads(proc.stdout)
        self.assertEqual(standalone["decision"], "sample_more")
        self.assertEqual(standalone["missing_checks"], ["independent-visual-review", "technical-container"])
        self.assertIsNone(standalone["reconcile"])
        self.assertEqual(project.base.file_state(*protected), plan_before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
