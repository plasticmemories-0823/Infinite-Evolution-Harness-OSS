"""Independent data-gate tests; hosted verification uses only anonymous data."""
from contextlib import closing
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

BASE = Path(__file__).resolve().parents[1]
BIN = BASE / "bin"
sys.path.insert(0, str(BASE / "server"))
import ieh_workflow_review as gate


def wire(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("ascii")


def sha(value):
    return hashlib.sha256(value).hexdigest()


class WorkflowReview(unittest.TestCase):
    def setUp(self):
        outer = os.environ.get("IEH_QA_OUTER_NETNS")
        if outer is not None:
            self.assertNotEqual(outer, os.readlink("/proc/self/ns/net"))
            routes = Path("/proc/self/net/dev").read_text().splitlines()[2:]
            self.assertLessEqual({line.split(":")[0].strip() for line in routes}, {"lo"})
        self.source = b"anonymous independent candidate bytes"
        self.checks = [
            {"check_id": "delivery", "criterion_sha256": sha(b"anonymous output spec"), "units": ["export"]},
            {"check_id": "action", "criterion_sha256": sha(b"anonymous independent temporal test"),
             "units": ["shot-a", "shot-b"]},
        ]
        self.scope = {"goal_id": sha(b"anonymous goal"), "project_id": sha(b"anonymous project"),
                      "goal_epoch": 3, "seat": 1, "operation_id": "b"*32, "round": 4,
                      "candidate_sha256": sha(self.source), "review_spec_sha256": gate.review_spec_sha256(self.checks)}
        self.known = {}
        self.calls = []

    def request(self, evidence=(), *, prior=(), submission="recorded", parent=None):
        return {"schema": "ieh.workflow-review-request/v1", "scope": deepcopy(self.scope),
                "required_checks": deepcopy(self.checks), "evidence": list(evidence),
                "prior_failures": list(prior), "submission_state": submission, "parent_acceptance": parent}

    def finding(self, check, *, failure=None, units=(), other=None, proof=b"frame sequence",
                purpose="current", enroll=True):
        # Trusted fixture observes independent bytes. The requested finding is a
        # projection, not its own authority; no bool in the request signs it.
        scope = deepcopy(self.scope if other is None else other)
        rule = next(c["criterion_sha256"] for c in self.checks if c["check_id"] == check)
        verdict = "pass" if failure is None else "defect"
        raw_observation = wire({"source": "anonymous-offline-independent-collector", "Scope": scope,
                                "criterion": rule, "check": check, "observed_sha256": sha(proof),
                                "outcome": verdict, "units": sorted(units), "failure": failure})
        result = {"scope": scope, "check_id": check, "outcome": verdict, "evidence_sha256": sha(raw_observation),
                  "failure_code": failure, "affected_units": list(units)}
        if enroll:
            self.known[(purpose, result["evidence_sha256"])] = (raw_observation, deepcopy(result))
        return result

    def verify(self, finding, *, purpose):
        self.calls.append((purpose, finding["check_id"]))
        item = self.known.get((purpose, finding["evidence_sha256"]))
        return (item is not None and sha(item[0]) == finding["evidence_sha256"]
                and finding == item[1] and finding["scope"]["candidate_sha256"] == sha(self.source))

    def verdict(self, request, decision, *, independent=None, parent=None):
        result = gate.classify(request, verify_independent=self.verify if independent is None else independent,
                               verify_parent=parent)
        self.assertEqual(result["decision"], decision)
        self.assertEqual(result["schema"], "ieh.workflow-review-decision/v1")
        self.assertTrue(result["preserve_existing"])
        self.assertFalse(any(result[k] for k in ("writes_performed", "dispatch_performed", "replay_authorized",
                                                 "native_host_connected")))
        self.assertEqual(result["complete"], decision == "complete")
        if decision != "complete":
            self.assertIsNone(result["parent_receipt_sha256"])
        if decision != "rework_affected":
            self.assertEqual(result["rework_units"], [])
        if decision != "unverified":
            self.assertEqual(result["scope"], self.scope)
        return result

    def alleged_parent(self, review, *, receipt=None):
        return {"scope": deepcopy(self.scope), "kind": "ACCEPTED", "parent_seat": 6,
                "receipt_sha256": sha(b"hypothetical parent receipt") if receipt is None else receipt,
                "review_set_sha256": review}

    def test_missing_or_untrusted_evidence_preserves_all_and_requires_sampling(self):
        technical = self.finding("delivery")
        missing = self.verdict(self.request([technical]), "sample_more")
        self.assertEqual(missing["missing_checks"], ["action"])
        forged = self.finding("action", failure="phase", units=["shot-b"], enroll=False)
        missing = self.verdict(self.request([technical, forged]), "sample_more")
        self.assertEqual(missing["missing_checks"], ["action"])
        confirmed = self.finding("action", failure="phase", units=["shot-b"])
        missing = self.verdict(self.request([confirmed]), "sample_more")
        self.assertEqual(missing["missing_checks"], ["delivery"])

    def test_independently_confirmed_defect_limits_rework_to_explicit_units(self):
        inputs = [self.finding("delivery"), self.finding("action", failure="timing", units=["shot-b"])]
        result = self.verdict(self.request(inputs), "rework_affected")
        self.assertEqual(result["rework_units"], ["shot-b"])
        unrelated = self.finding("action", failure="timing", units=["export"])
        self.verdict(self.request([inputs[0], unrelated]), "unverified")
        missing_scope = self.finding("action", failure="timing")
        blocked = self.verdict(self.request([inputs[0], missing_scope]), "parent_reconcile")
        self.assertEqual(blocked["reason"], "confirmed_defect_needs_bounded_impact")
        # Same scope and known report digest are not enough after range mutation.
        edited = {**inputs[1], "affected_units": ["shot-a"]}
        self.verdict(self.request([inputs[0], edited]), "sample_more")

    def test_impact_reference_preserves_segment_ids_and_is_not_a_defect(self):
        # Same output shape as the impact preview. Potential locations are not findings.
        reference = {"candidate_sha256": sha(self.source), "criterion_sha256": sha(b"fixture impact digest"),
                     "potential_units": ["B", "E"], "is_defect_evidence": False,
                     "requires_independent_review": True}
        self.assertEqual(reference["candidate_sha256"], self.scope["candidate_sha256"])
        self.checks = [{"check_id": "impact-resample", "criterion_sha256": reference["criterion_sha256"],
                        "units": reference["potential_units"]}]
        self.scope["review_spec_sha256"] = gate.review_spec_sha256(self.checks)
        self.verdict(self.request(), "sample_more")
        confirmed = self.finding("impact-resample", failure="timing", units=["E"])
        result = self.verdict(self.request([confirmed]), "rework_affected")
        self.assertEqual(result["rework_units"], ["E"])
        self.verdict(self.request([{**confirmed, "affected_units": ["e"]}]), "unverified")

    def test_same_failure_after_new_observation_requires_parent_and_not_rework(self):
        previous = {**self.scope, "operation_id": "a"*32, "round": 3}
        prior = self.finding("action", failure="timing", units=["shot-b"], other=previous, purpose="prior")
        current = self.finding("action", failure="timing", units=["shot-b"], proof=b"second independent capture")
        self.assertNotEqual(prior["evidence_sha256"], current["evidence_sha256"])
        out = self.verdict(self.request([self.finding("delivery"), current], prior=[prior]), "parent_reconcile")
        self.assertEqual(out["reconcile"], {"operation_id": self.scope["operation_id"], "round": self.scope["round"]})
        untrusted_prior = {**prior, "evidence_sha256": sha(b"undocumented older result")}
        self.verdict(self.request([self.finding("delivery"), current], prior=[untrusted_prior]), "rework_affected")
        cross_version = {**prior, "scope": {**previous, "candidate_sha256": sha(b"previous candidate")}}
        self.verdict(self.request([current], prior=[cross_version]), "unverified")
        future = {**prior, "scope": {**previous, "round": 5}}
        self.verdict(self.request([current], prior=[future]), "unverified")

    def test_unknown_submission_exact_reconciliation_short_circuits_even_apparent_acceptance(self):
        evidence = [self.finding("delivery"), self.finding("action")]
        alleged = self.alleged_parent(sha(b"cannot trust pending"))
        def should_not_be_called(*args, **kwargs):
            self.fail("pending submission must not re-verify or activate anything")
        value = self.verdict(self.request(evidence, submission="unknown", parent=alleged),
                             "reconcile_submission", independent=should_not_be_called, parent=should_not_be_called)
        self.assertEqual(value["reconcile"], {"operation_id": self.scope["operation_id"], "round": self.scope["round"]})
        self.assertEqual(self.calls, [])

    def test_complete_needs_the_exact_independent_set_and_verified_parent(self):
        inputs = [self.finding("delivery"), self.finding("action")]
        before = self.verdict(self.request(inputs), "await_parent_acceptance")
        review = before["review_set_sha256"]
        alleged = self.alleged_parent(review)
        self.verdict(self.request(inputs, parent=alleged), "await_parent_acceptance")
        self.verdict(self.request(inputs, parent=alleged), "await_parent_acceptance", parent=lambda _: 1)
        self.verdict(self.request(inputs, parent=alleged, submission="unsubmitted"), "unverified",
                     parent=lambda _: self.fail("must not use parent authority for unsubmitted state"))
        self.verdict(self.request(inputs, parent={**alleged, "parent_seat": 1}), "unverified")
        self.verdict(self.request(inputs, parent={**alleged, "kind": "QUEUED"}), "unverified")
        changed_report = self.finding("action", proof=b"different actual review sample")
        self.verdict(self.request([inputs[0], changed_report], parent=alleged), "unverified")
        self.verdict(self.request(inputs, parent=alleged), "unverified",
                     parent=lambda _: (_ for _ in ()).throw(RuntimeError("fixture should not be leaked")))
        self.verdict(self.request(inputs[:1], parent=alleged), "sample_more",
                     parent=lambda _: self.fail("a genuine parent is not a substitute for independent evidence"))

        reordered = self.request(reversed(inputs))
        reordered["required_checks"].reverse()
        reordered["required_checks"][0]["units"].reverse()
        self.assertEqual(self.verdict(reordered, "await_parent_acceptance")["review_set_sha256"], review)

    def test_wrong_goal_operation_epoch_criterion_or_scope_and_duplicate_conflict_fail_closed(self):
        evidence = [self.finding("delivery"), self.finding("action")]
        values = {"goal_id": sha(b"wrong"), "project_id": sha(b"wrong"), "goal_epoch": 2, "seat": 2,
                  "operation_id": "c"*32, "round": 3, "candidate_sha256": sha(b"other cut"),
                  "review_spec_sha256": sha(b"another scope spec")}
        for key, value in values.items():
            with self.subTest(field=key):
                wrong = {**evidence[1], "scope": {**self.scope, key: value}}
                rejected = self.verdict(self.request([evidence[0], wrong]), "unverified")
                self.assertIsNone(rejected["scope"])
        altered = self.request(evidence)
        altered["required_checks"][0]["criterion_sha256"] = sha(b"silently edited criterion")
        self.verdict(altered, "unverified")
        self.verdict(self.request([*evidence, evidence[0]]), "unverified")

    def test_shipped_cli_cannot_trust_submission_own_parent_flags_and_never_writes(self):
        a, b = self.finding("delivery"), self.finding("action")
        review = self.verdict(self.request([a,b]), "await_parent_acceptance")["review_set_sha256"]
        real_shape = self.request([a,b], parent=self.alleged_parent(review))
        with TemporaryDirectory(prefix="ieh-workflow-cli-") as d:
            root = Path(d)
            env = {"HOME": d, "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
            def invoke(payload, code):
                proc = subprocess.run([BIN/"ieh-workflow-review"], input=payload, env=env, cwd=d,
                                      check=False, capture_output=True, timeout=8)
                self.assertEqual(proc.returncode, code, (proc.stdout, proc.stderr))
                self.assertEqual(proc.stderr, b"")
                return json.loads(proc.stdout)
            advisory = invoke(wire(real_shape), 0)
            self.assertEqual(advisory["decision"], "sample_more")
            self.assertEqual(advisory["missing_checks"], ["action", "delivery"])
            self.assertFalse(advisory["complete"])
            outstanding = invoke(wire({**real_shape, "submission_state": "unknown"}), 0)
            self.assertEqual(outstanding["decision"], "reconcile_submission")
            self.assertEqual(outstanding["reconcile"], {"operation_id": self.scope["operation_id"],
                                                         "round": self.scope["round"]})
            wrong = invoke(wire({**real_shape, "verified": True}), 4)
            duplicate_key = invoke(b'{"scope":{},"scope":{}}', 4)
            over_limit = invoke(b" "*(gate.MAX_INPUT+1), 4)
            self.assertEqual(wrong, duplicate_key)
            self.assertEqual(wrong, over_limit)
            self.assertEqual(list(root.iterdir()), [])

    def test_completion_from_actual_anonymous_parent_acceptance_and_durable_exact_scope(self):
        with TemporaryDirectory(prefix="ieh-workflow-parent-") as tmp:
            root=Path(tmp).resolve()
            home,state,keys=(root/name for name in ("home","state","keys"))
            for p in (home,state,keys):
                p.mkdir(mode=0o700)
            parent,grant,rules=keys/"parent",keys/"seat1",keys/"rules"
            secret=secrets.token_hex(32)
            env={"HOME": str(home), "PATH":"/usr/bin:/bin", "LANG":"C.UTF-8"}
            def write(path, value):
                fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
                with os.fdopen(fd,"wb") as out:
                    out.write(value)
            def run(cmd,*args,body=None):
                proc=subprocess.run([BIN/cmd,*map(str,args)],env=env,cwd=root,
                                    input=b"" if body is None else wire(body),capture_output=True,timeout=8)
                self.assertEqual(proc.returncode,0,(proc.stdout,proc.stderr))
                self.assertNotIn(secret.encode(),proc.stdout+proc.stderr)
                return json.loads(proc.stdout)
            def owner(*args):
                return run("ieh-parent6-external","--state",state,"--parent-key-file",parent,*args)
            def worker(*args,body=None):
                return run("ieh-parent6-external","--state",state,"--token-file",grant,*args,body=body)

            goal=run("ieh-goal","匿名审片：仅验证固定资料。")["goal_text_sha256"]
            write(parent,secret.encode())
            rule={"schema":"ieh.parent6-external-rules/v1","artifacts":["proof.json"],
                  "checks":[{"id":"candidate","artifact":"proof.json","kind":"json-equals",
                             "pointer":"/candidate_sha256","value":sha(self.source)},
                            {"id":"review-spec","artifact":"proof.json","kind":"json-equals",
                             "pointer":"/review_spec_sha256","value":gate.review_spec_sha256(self.checks)}]}
            write(rules,wire(rule))
            staged=owner("setup","--rules",rules)
            self.assertEqual(staged["goal_id"],goal)
            enrolled=owner("assign","--seat",1,"--worker","fixture-seat1","--binding","fixture-seat1-binding",
                           "--token-out",grant)
            operation=enrolled["operation"]["operation_id"]
            self.scope={**self.scope,"goal_id":goal,"project_id":staged["project_id"],
                        "goal_epoch":1,"round":1,"operation_id":operation}
            claim=worker("claim")
            self.assertEqual(claim["request"]["operation_id"],operation)
            self.assertEqual(worker("started","--operation",operation)["status"],"started")
            observed=[self.finding("delivery",proof=b"independent media container"),self.finding("action")]
            waiting=self.verdict(self.request(observed), "await_parent_acceptance")
            review=waiting["review_set_sha256"]
            body={"reply":"anonymous independently observed result","artifacts":{
                "proof.json":wire({"candidate_sha256":self.scope["candidate_sha256"],
                                   "review_set_sha256":review,"review_spec_sha256":self.scope["review_spec_sha256"]}).decode()}}
            submitted=worker("submit","--operation",operation,"--result","-",body=body)
            self.assertEqual((submitted["verdict"],submitted["submission_sha256"]),("MET",sha(wire(body))))
            db=state/"ieh-parent6-external.sqlite3"

            def accepted_digest():
                # Test-local adapter with a pinned anonymous DB path and
                # externally committed approved submission. No packet paths.
                with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as connection:
                    row=connection.execute("""SELECT g.status,g.goal_epoch,g.acceptance_seat,g.acceptance_operation_id,
                              g.acceptance_receipt_id,x.project_id,r.submission_sha256,r.verdict,e.kind,e.evidence_sha256
                              FROM goals g JOIN ieh_external_goals x USING(goal_id)
                              JOIN ieh_external_results r ON g.goal_id=r.goal_id AND r.operation_id=?
                              LEFT JOIN receipts e ON g.goal_id=e.goal_id AND g.acceptance_receipt_id=e.receipt_id
                                  AND g.acceptance_operation_id=e.operation_id
                              WHERE g.goal_id=?""",(operation,goal)).fetchone()
                if (row is None or row[:4]!=("ACCEPTED",2,1,operation) or type(row[4]) is not str
                        or row[5:]!=(self.scope["project_id"],sha(wire(body)),"MET","SUCCEEDED",sha(wire(body)))):
                    return None
                return sha(wire({"durable_authorized_parent_control":row,
                                 "goal_id":goal,"review_set_sha256":review}))

            def authenticate_parent(receipt):
                digest=accepted_digest()
                return digest is not None and receipt==self.alleged_parent(review,receipt=digest)

            before=self.request(observed,parent=self.alleged_parent(review))
            self.assertIsNone(accepted_digest())
            self.verdict(before,"await_parent_acceptance",parent=authenticate_parent)
            accepted=owner("accept","--seat",1,"--operation",operation)
            self.assertEqual((accepted["status"],accepted["goal_status"]),("goal_accepted","ACCEPTED"))
            unchanged=(db.read_bytes(),db.stat().st_mtime_ns)
            digest=accepted_digest()
            self.assertRegex(digest,r"^[0-9a-f]{64}$")
            repaired=self.request(observed,parent=self.alleged_parent(review,receipt=digest))
            done=self.verdict(repaired,"complete",parent=authenticate_parent)
            self.assertEqual((done["review_set_sha256"],done["parent_receipt_sha256"]),(review,digest))
            self.verdict(before,"await_parent_acceptance",parent=authenticate_parent)
            self.assertEqual((db.read_bytes(),db.stat().st_mtime_ns),unchanged)


if __name__ == "__main__":
    unittest.main(verbosity=2)
