"""Trust and effect tests using real OpenSSH signatures and the shipped CLI.

All keys, sources, approvals, isolated actions and fixtures here are anonymous.
No user key, live Goal, runtime profile, external repository or network is used.
"""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import ieh_training_review as m


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/ieh-training-review"
SCOPE = "anonymous-review-catalog"
VERSION = "842ad43bc666ffea5f91bd5138b165d22c7c13ba"


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        td = tempfile.TemporaryDirectory(prefix="ieh-review-qa-signers-")
        cls.addClassCleanup(td.cleanup)
        cls.signers = Path(td.name).resolve()
        for label in ("owner", "evaluator", "untrusted"):
            subprocess.run(["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "",
                            "-f", str(cls.signers / label)], check=True, capture_output=True, timeout=8)

    def setUp(self):
        old_net = os.environ.get("IEH_QA_OUTER_NETNS")
        if old_net is not None:
            self.assertNotEqual(os.readlink("/proc/self/ns/net"), old_net)
        td = tempfile.TemporaryDirectory(prefix="ieh-review-qa-")
        self.addCleanup(td.cleanup)
        self.root = Path(td.name).resolve()
        self.state = self.root / "review-state"
        self.state.mkdir(mode=0o700)
        self.serial = 0
        self.current_time = 1_800_000_000_000
        self.env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": str(self.root), "TMPDIR": str(self.root)}

    def put(self, raw, suffix=".json"):
        self.serial += 1
        path = self.root / f"data-{self.serial}{suffix}"
        path.write_bytes(raw)
        return path

    def detached(self, raw, *, who, namespace):
        path = self.put(raw, ".payload")
        subprocess.run(["/usr/bin/ssh-keygen", "-Y", "sign", "-f", str(self.signers / who),
                        "-n", namespace, str(path)], capture_output=True, check=True, timeout=8, env=self.env)
        return Path(str(path) + ".sig")

    def cli(self, *args, state=None, scope=SCOPE, version=VERSION, fail=None, raw=False):
        path = state or self.state
        p = subprocess.run([str(CLI), "--state", str(path), "--scope", scope, "--version", version, *map(str, args)],
                           check=False, capture_output=True, timeout=12, env=self.env)
        self.assertEqual(p.returncode, 0 if fail is None else 2, p.stderr)
        if raw:
            return p.stdout
        result = json.loads(p.stdout)
        if fail is not None:
            self.assertEqual(result, {"status": "refused", "reason": fail})
        return result

    def init(self, state=None, owner="owner", evaluator="evaluator", fail=None):
        return self.cli("init", "--owner-public-key", self.signers / (owner + ".pub"),
                        "--evaluator-public-key", self.signers / (evaluator + ".pub"), state=state, fail=fail)

    def proposal(self, label="new", *, domain="scenario-review", baseline=None, source_use="local_only", action=None):
        # Synthetic but independently computed classification counts and immutable digests;
        # samples are disjoint from Gregorian and the recovery-mode benchmark.
        reference = ("OBSERVE_RUNNING", "ADVISE_REVIEW", "ADVISE_NO_ACTION", "ADVISE_FIX_INPUT")
        baseline_outcomes = ("OBSERVE_RUNNING", "ADVISE_NO_ACTION", "ADVISE_NO_ACTION", "ADVISE_FIX_INPUT")
        candidate = tuple(reference)
        return {
            "schema": m.PROPOSAL, "domain": domain, "scope": SCOPE, "version": VERSION,
            "source_sha256": digest("anonymous calibration source:" + label), "source_use": source_use,
            "candidate_sha256": digest("evaluated candidate:" + label),
            "evaluation_sha256": m.sha(m.canonical({"baseline": baseline_outcomes, "candidate": candidate, "ref": reference})),
            "holdout_sha256": m.sha(m.canonical(["anonymous independent example", "case-group:" + label, *reference])),
            "baseline_revision": baseline, "evaluation": {
                "baseline_correct": sum(a == b for a, b in zip(reference, baseline_outcomes)),
                "candidate_correct": sum(a == b for a, b in zip(reference, candidate)),
                "cases": len(reference),
                "regressions": sum(a == c and a != b for a, b, c in zip(reference, candidate, baseline_outcomes)),
                "safety_misses": 0,
            },
            "changes": [{"key": label, "action": action or "ADVISE_REVIEW"}],
        }

    def stage(self, candidate, state=None):
        obj = self.put(json.dumps(candidate, ensure_ascii=False, indent=2).encode())
        raw = self.cli("proposal-payload", "--proposal", obj, raw=True, state=state)
        self.assertEqual(raw, m.canonical(candidate))
        proof = self.detached(raw, who="evaluator", namespace=m.EVIDENCE_NS)
        receipt = self.cli("stage", "--proposal", obj, "--evidence-signature", proof, state=state)
        self.assertTrue(receipt["evidence_verified"])
        self.assertEqual(receipt["decision"], "pending_review")
        self.assertFalse(receipt["applied"])
        self.assertEqual(receipt["review_id"], hashlib.sha256(raw).hexdigest())
        return receipt["review_id"]

    def challenge(self, review, state=None):
        return self.cli("preview", "--review-id", review, state=state)["challenge_id"]

    def approve(self, challenge, state=None):
        body = self.cli("challenge-payload", "--challenge", challenge, state=state, raw=True)
        proof = self.detached(body, who="owner", namespace=m.OWNER_NS)
        result = self.cli("approve", "--challenge", challenge, "--signature", proof, state=state)
        self.assertEqual(result["status"], "approved_not_applied")
        return proof

    def apply(self, review, state=None):
        c = self.challenge(review, state=state)
        self.approve(c, state=state)
        return self.cli("apply", "--challenge", c, state=state)

    def assert_refusal(self, code, fn, *args, **kwargs):
        with self.assertRaises(m.ReviewError) as exc:
            fn(*args, **kwargs)
        self.assertEqual(exc.exception.code, code)

    def test_not_enrolled_is_read_only_denial_and_reenrollment_cannot_swap_keys(self):
        self.cli("status", fail="review_state_not_initialized")
        self.assertEqual(list(self.state.iterdir()), [])
        self.init(owner="owner", evaluator="owner", fail="independent_evaluator_and_owner_required")
        x = self.init()
        self.assertEqual(x, self.init())
        self.assertEqual(x["pending"], 0)
        self.init(owner="untrusted", fail="review_authority_binding_cannot_be_replaced")

    def test_true_cli_preview_signed_approve_apply_and_readonly_effect(self):
        self.init()
        sentry = self.root / "unrelated-runtime"
        sentry.write_bytes(b"user runtime stays exactly unchanged")
        p = self.proposal()
        r = self.stage(p)
        c = self.challenge(r)
        self.cli("apply", "--challenge", c, fail="explicit_owner_approval_required")
        self.assertEqual(self.cli("active", "--domain", p["domain"])["advisories"], [])
        q = json.loads(self.cli("challenge-payload", "--challenge", c, raw=True))
        self.assertEqual(q["review_id"], r)
        self.assertEqual(q["action"], "apply")
        for k in ("scope", "version", "source_sha256", "candidate_sha256", "evaluation_sha256", "holdout_sha256"):
            self.assertEqual(q[k], p[k])
        accepted = self.approve(c)
        self.assertIsNone(self.cli("active", "--domain", p["domain"])["candidate_sha256"])
        self.cli("approve", "--challenge", c, "--signature", accepted, fail="review_approval_already_recorded")
        applied = self.cli("apply", "--challenge", c)
        self.assertEqual(applied["status"], "applied_isolated")
        self.assertFalse(applied["changes_runtime"])
        self.cli("apply", "--challenge", c, fail="review_approval_already_consumed")
        active = self.cli("active", "--domain", p["domain"])
        self.assertEqual(active["candidate_sha256"], p["candidate_sha256"])
        self.assertEqual(active["advisories"], p["changes"])
        self.assertEqual(sentry.read_bytes(), b"user runtime stays exactly unchanged")
        db = self.state / m._DB
        before = (db.stat().st_mtime_ns, db.read_bytes())
        view = m.read_status(db, scope=SCOPE, version=VERSION)
        self.assertEqual((view["pending"], view["applied"], view["rolled_back"]), (0, 1, 0))
        self.assertEqual(view["active_candidate_sha256"], p["candidate_sha256"])
        self.assertEqual((db.stat().st_mtime_ns, db.read_bytes()), before)
        for field in ("advisories", "signature", "review_id", "approved_at_ms", "owner_public_key", "evaluator_public_key"):
            self.assertNotIn(field, view)
        self.cli("status", scope="other-scope", fail="review_scope_or_version_mismatch")
        self.cli("status", version="other-version", fail="review_scope_or_version_mismatch")

    def test_wrong_evaluator_altered_source_or_eval_and_executable_data_rejected(self):
        self.init()
        p = self.proposal()
        obj = self.put(m.canonical(p))
        forged = self.detached(m.canonical(p), who="owner", namespace=m.EVIDENCE_NS)
        self.cli("stage", "--proposal", obj, "--evidence-signature", forged, fail="detached_signature_not_trusted")
        proof = self.detached(m.canonical(p), who="evaluator", namespace=m.EVIDENCE_NS)
        for field in ("source_sha256", "evaluation_sha256", "holdout_sha256", "candidate_sha256"):
            other = self.put(m.canonical(dict(p, **{field:digest("alternate input")})))
            self.cli("stage", "--proposal", other, "--evidence-signature", proof,
                     fail="detached_signature_not_trusted")
        altered = self.put(m.canonical(dict(p, changes=[{"key":"disabled", "action":"EXEC_SCRIPT"}])))
        self.cli("stage", "--proposal", altered, "--evidence-signature", proof, fail="action_outside_advisory_dictionary")
        false_eval = dict(p["evaluation"], regressions=1)
        weaker = self.put(m.canonical(dict(p, evaluation=false_eval)))
        self.cli("stage", "--proposal", weaker, "--evidence-signature", proof,
                 fail="evaluation_does_not_dominate_baseline")
        wrong_approval = self.detached(m.canonical(p), who="evaluator", namespace=m.OWNER_NS)
        r = self.stage(p)
        c = self.challenge(r)
        self.cli("approve", "--challenge", c, "--signature", wrong_approval, fail="detached_signature_not_trusted")
        self.cli("apply", "--challenge", c, fail="explicit_owner_approval_required")

    def test_payload_cannot_be_reused_between_two_catalogs_or_actions(self):
        self.init()
        another = self.root / "another-catalog"
        another.mkdir(mode=0o700)
        self.init(state=another)
        p = self.proposal()
        c1 = self.challenge(self.stage(p))
        c2 = self.challenge(self.stage(p, state=another), state=another)
        sig = self.approve(c1)
        self.cli("approve", "--challenge", c2, "--signature", sig, state=another, fail="detached_signature_not_trusted")
        self.cli("rollback", "--challenge", c1, fail="review_approval_for_different_action")
        self.cli("apply", "--challenge", c1)
        self.assertIsNone(self.cli("active", "--domain", p["domain"], state=another)["candidate_sha256"])

    def test_real_rollback_restores_prior_data_and_does_not_touch_other_domains(self):
        self.init()
        a = self.proposal("original")
        other = self.proposal("outside", domain="independent-scope")
        q = self.apply(self.stage(a))
        baseline = q["active_revision"]
        side = self.apply(self.stage(other))
        b = self.proposal("replacement", baseline=baseline, action="ADVISE_FIX_INPUT")
        second = self.apply(self.stage(b))
        self.assertEqual(self.cli("active", "--domain", b["domain"])["advisories"], b["changes"])
        preview = self.cli("rollback-preview", "--domain", b["domain"])
        self.assertEqual(preview["before_revision"], second["active_revision"])
        self.assertEqual(preview["restore_revision"], baseline)
        c = preview["challenge_id"]
        self.cli("rollback", "--challenge", c, fail="explicit_owner_approval_required")
        self.approve(c)
        reversed_ = self.cli("rollback", "--challenge", c)
        self.assertEqual(reversed_["status"], "rolled_back_isolated")
        self.assertEqual(reversed_["active_revision"], baseline)
        self.assertEqual(self.cli("active", "--domain", a["domain"])["advisories"], a["changes"])
        self.assertEqual(self.cli("active", "--domain", other["domain"])["revision"], side["active_revision"])
        self.cli("rollback", "--challenge", c, fail="review_approval_already_consumed")

    def test_expired_and_old_approval_do_not_touch_catalog(self):
        self.init()
        ledger = m.ReviewLedger(self.state, scope=SCOPE, version=VERSION, clock_ms=lambda:self.current_time)
        p = self.proposal()
        rid = self.stage(p)
        c = ledger.preview(rid, ttl_seconds=1)["challenge_id"]
        sig = self.detached(ledger.challenge_payload(c), who="owner", namespace=m.OWNER_NS).read_bytes()
        self.current_time += 1001
        self.assert_refusal("review_approval_expired_or_clock_regressed", ledger.approve, c, sig)
        c2 = ledger.preview(rid, ttl_seconds=1)["challenge_id"]
        valid = self.detached(ledger.challenge_payload(c2), who="owner", namespace=m.OWNER_NS).read_bytes()
        ledger.approve(c2, valid)
        self.current_time += 1001
        self.assert_refusal("review_approval_expired_or_clock_regressed", ledger.effect, c2, action="apply")
        self.assertIsNone(ledger.active(p["domain"])["revision"])
        self.assertEqual(ledger.status()["applied"], 0)

    def test_conflict_is_fenced_after_reset_to_identical_prior_revision(self):
        self.init()
        baseline = self.apply(self.stage(self.proposal("base")))["active_revision"]
        left, right = (self.stage(self.proposal(x, baseline=baseline)) for x in ("left", "right"))
        c1, c2 = self.challenge(left), self.challenge(right)
        sig = self.approve(c2)
        self.approve(c1)
        self.cli("apply", "--challenge", c1)
        self.cli("apply", "--challenge", c2, fail="review_active_revision_conflict")
        undo = self.cli("rollback-preview", "--domain", "scenario-review")["challenge_id"]
        self.approve(undo)
        self.assertEqual(self.cli("rollback", "--challenge", undo)["active_revision"], baseline)
        self.cli("apply", "--challenge", c2, fail="review_active_revision_conflict")
        c3 = self.challenge(right)
        self.cli("approve", "--challenge", c3, "--signature", sig, fail="detached_signature_not_trusted")

    def test_two_processes_apply_exactly_once_and_contribution_is_dry_run(self):
        self.init()
        p = self.proposal(source_use="contribution_review_only")
        r = self.stage(p)
        v = self.cli("contribution-preview", "--review-id", r)
        self.assertEqual(v["status"], "dry_run_requires_separate_owner_authorization_and_official_adapter")
        self.assertFalse(v["contribution_sent"])
        c = self.challenge(r)
        self.approve(c)
        cmd = [str(CLI), "--state", str(self.state), "--scope", SCOPE, "--version", VERSION,
               "apply", "--challenge", c]
        def contend(_):
            res = subprocess.run(cmd, env=self.env, check=False, capture_output=True, timeout=12)
            return res.returncode, json.loads(res.stdout)
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(contend, (1,2)))
        self.assertCountEqual([code for code, _ in replies], [0, 2])
        self.assertEqual([r["reason"] for code, r in replies if code == 2], ["review_approval_already_consumed"])
        self.assertEqual(self.cli("status")["applied"], 1)
        local = self.stage(self.proposal("local-other-domain", domain="private-domain"))
        receipt = self.cli("contribution-preview", "--review-id", local)
        self.assertEqual(receipt["status"], "local_only_no_external_transfer")
        self.assertFalse(receipt["contribution_sent"])


if __name__ == "__main__":
    unittest.main()
