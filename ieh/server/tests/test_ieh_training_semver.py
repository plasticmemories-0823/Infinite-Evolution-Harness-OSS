"""Release-candidate training, no users or installations touched."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

IEH = Path(__file__).resolve().parents[2]
CMD = IEH/"bin/ieh-training-mode"
sys.path.insert(0, str(IEH/"server"))
from ieh_support import canonical, sha
from ieh_training_mode import TrainingError, verify_review_candidate
from ieh_training_semver import HOLDOUT_SHA256, _call, _learn, run_reference, source_card, compare_advisory
from ieh_training_semver_oracle import holdout

VERSION = "842ad43bc666ffea5f91bd5138b165d22c7c13ba"


class SourceAndHandoff(unittest.TestCase):
    def setUp(self):
        w = tempfile.TemporaryDirectory(prefix="ieh-release-training-")
        self.addCleanup(w.cleanup)
        self.private = Path(w.name)
        self.state = self.private/"mode"
        self.state.mkdir(mode=0o700)

    def cli(self, *args, rc=0):
        p = subprocess.run([str(CMD),"--state",str(self.state),*map(str,args)],
                           cwd=self.private, env={"HOME":str(self.private),"PATH":"/usr/bin:/bin","LANG":"C.UTF-8"},
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE,timeout=16)
        self.assertEqual(p.returncode, rc, (args,p.stdout,p.stderr))
        self.assertEqual(p.stderr, b"")
        return p.stdout, json.loads(p.stdout)

    def prepared(self):
        self.cli("enable")
        self.cli("select","semver")
        _, result = self.cli("run")
        self.assertEqual(result["phase"], "pending_review")
        return result

    def test_allowed_source_and_genuine_independent_result(self):
        before = list(self.state.iterdir())
        _, p = self.cli("preview","semver")
        src = p["sources"][0]
        card = source_card()
        self.assertEqual(src["license"], "CC-BY-3.0")
        self.assertEqual(src["source_sha256"], sha(canonical(card)))
        self.assertEqual(src["upstream_sha256"],
                         "d2b702f9e767ef75a4e0665675903a454000884b6d2171f97c1c380fef5e708a")
        self.assertEqual(before,list(self.state.iterdir()))
        _, blocked = self.cli("run",rc=4)
        self.assertEqual(blocked["reason"],"training_mode_off")
        r = self.prepared()
        _, review = self.cli("review","semver")
        ev = review["record"]["details"]["evaluation"]
        i = ev["independent"]
        self.assertEqual((i["baseline_correct"],i["candidate_correct"],i["cases"]), (260,372,372))
        self.assertEqual((i["regressions"],i["safety_misses"]), (0,0))
        self.assertEqual(sha(canonical(holdout())),HOLDOUT_SHA256)
        self.assertEqual(r["independent_evidence_sha256"],sha(canonical(ev)))
        self.assertFalse(r["runtime_changed"])
        self.assertFalse(r["network_used"])
        self.assertFalse(r["applied"])
        data = (self.state/"ieh-training-mode.json").read_bytes()
        self.assertTrue(self.cli("run")[1]["current_pinned_inputs_revalidated"])
        self.assertEqual(data,(self.state/"ieh-training-mode.json").read_bytes())

    def test_canonical_read_only_distinct_review_payload_and_forgery_rejected(self):
        r = self.prepared()
        args = ("review-package","semver","--scope-id",r["scope_id"],"--version",VERSION)
        before = (self.state/"ieh-training-mode.json").read_bytes()
        raw, payload = self.cli(*args)
        self.assertEqual(raw, canonical(payload))
        self.assertEqual(payload["scope"],r["scope_id"])
        self.assertEqual(payload["version"],VERSION)
        self.assertEqual(payload["source_use"],"local_only")
        self.assertEqual(payload["changes"], [{"key":"semver-precedence-advisory","action":"ADVISE_REVIEW"}])
        self.assertEqual(payload["evaluation_sha256"],r["independent_evidence_sha256"])
        self.assertEqual(payload["holdout_sha256"],HOLDOUT_SHA256)
        self.assertTrue(verify_review_candidate(self.state,payload,
                         expected_scope_id=r["scope_id"],expected_version=VERSION))
        self.assertEqual(before,(self.state/"ieh-training-mode.json").read_bytes())
        for key,value in (("scope","f"*64),("holdout_sha256","c"*64),
                          ("evaluation_sha256","a"*64),("source_use","contribution_review_only"),
                          ("evaluation",{**payload["evaluation"],"cases":373})):
            fake = deepcopy(payload)
            fake[key] = value
            with self.assertRaisesRegex(TrainingError,"does_not_match_independent_evidence"):
                verify_review_candidate(self.state,fake,expected_scope_id=r["scope_id"],expected_version=VERSION)
        self.cli("review-package","semver","--scope-id","f"*64,"--version",VERSION,rc=4)
        self.cli("disable")
        self.assertEqual(self.cli(*args,rc=4)[1]["reason"],"training_review_requires_exact_current_verified_candidate")
        self.assertTrue(self.cli("review","semver")[1]["historical_saved_review"])

    def test_invalid_versions_untrusted_data_and_unregistered_caller_sources(self):
        for v in ("v1.2.3","1.02.3","1.2.3-alpha.03","1.2.3+","1.2.3;anything","1.2.3\n","\u6d4b\u8bd5"):
            self.assertEqual(compare_advisory(v,"1.2.3"),"REJECT")
        self.assertEqual(compare_advisory("1.2.3+001","1.2.3+new"),"EQ")
        self.assertEqual(compare_advisory("1.2.3-beta.11","1.2.3"),"LT")
        self.cli("enable")
        self.cli("select","unregistered",rc=4)
        _, out = self.cli("select","semver","--holdout",self.private/"not-allowed.json",
                          "--holdout-sha256","0"*64,rc=4)
        self.assertEqual(out["reason"],"semver_accepts_only_packaged_fixed_source_and_holdout")

    def test_modified_local_license_pin_refuses_even_before_training(self):
        clone=self.private/"clone"
        for name in ("server","config","bin"):
            (clone/name).mkdir(parents=True,exist_ok=True)
        for name in ("ieh_training_semver.py","ieh_training_semver_oracle.py","ieh_support.py"):
            shutil.copyfile(IEH/"server"/name,clone/"server"/name)
        card={**source_card(),"license":"UNKNOWN"}
        (clone/"config/ieh-training-source-semver.json").write_bytes(canonical(card))
        c="import sys;sys.path.insert(0,sys.argv[1]);from ieh_training_semver import source_card;source_card()"
        q=subprocess.run([sys.executable,"-I","-B","-c",c,str(clone/"server")],
                         cwd=self.private,env={"HOME":str(self.private)},capture_output=True,timeout=12)
        self.assertNotEqual(q.returncode,0)
        self.assertIn(b"semver_source_or_license_pin_mismatch",q.stderr)


@unittest.skipUnless(os.getenv("IEH_VERIFY_NPM_ORACLE")=="1",
                     "explicit opt-in to an already-installed local npm semver cross-check")
class NpmIndependentCrossCheck(unittest.TestCase):
    def test_all_valid_witness_pairs_match_trusted_installed_oracle(self):
        node=shutil.which("node")
        self.assertIsNotNone(node)
        js=r"""const fs=require('node:fs'), semver=require('semver'), m=require('semver/package.json');
        const rows=JSON.parse(fs.readFileSync(0,'utf8'));
        const predictions=rows.map(([l,r])=>['LT','EQ','GT'][semver.compare(l,r)+1]);
        process.stdout.write(JSON.stringify({version:m.version, license:m.license, predictions}));"""
        pure=run_reference()
        self.assertEqual(pure["decision"],"pending_review")
        rows=[(l,r,target) for _,l,r,target in holdout() if target!="REJECT"]
        probe=subprocess.run([node,"-e",js],input=canonical([[l,r] for l,r,_ in rows]),
                             capture_output=True,timeout=10,check=True)
        verified=json.loads(probe.stdout)
        self.assertEqual(verified["license"],"ISC")
        self.assertEqual(verified["predictions"],[t for _,_,t in rows])
        self.assertEqual([_call(l,r,_learn(source_card())) for l,r,_ in rows],verified["predictions"])
        print("Independent preinstalled npm semver",verified["version"],"matches",len(rows),"valid ordered pairs")


if __name__ == "__main__":
    unittest.main()
