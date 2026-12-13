"""Offline tests with real Training CLI evidence and isolated advisory effects."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import ieh_training_auto_promote as m
import ieh_training_semver as semver


ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "server/ieh_training_auto_promote.py"
VERSION = "97b6c609078e803964f4d230207c8cdf3725992c"


class AutoAdvisoryTests(unittest.TestCase):
    def setUp(self):
        declared = os.environ.get("IEH_QA_OUTER_NETNS")
        if declared is not None:
            self.assertNotEqual(os.readlink("/proc/self/ns/net"), declared)
        d = tempfile.TemporaryDirectory(prefix="ieh-auto-independent-qa-")
        self.addCleanup(d.cleanup)
        self.root = Path(d.name).resolve()
        self.mode = self.root / "mode"
        self.advisory = self.root / "advisory"
        for p in (self.mode, self.advisory):
            p.mkdir(mode=0o700)
        self.train = [str(ROOT / "bin/ieh-training-mode"), "--state", str(self.mode)]
        self.env = {"HOME": str(self.root), "LANG": "C.UTF-8", "PATH": "/usr/bin:/bin",
                    "TMPDIR": str(self.root), "IEH_OFFLINE": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        self.call(self.train, "enable")
        self.scope = self.call(self.train, "status")["scope_id"]
        self.cli = [sys.executable, "-I", "-B", str(CORE), "--state", str(self.advisory),
                    "--scope", self.scope, "--version", VERSION]

    def call(self, prefix, *args, fail=None):
        r = subprocess.run(prefix+list(map(str,args)), env=self.env, check=False, capture_output=True, timeout=35)
        self.assertEqual(r.returncode, 0 if fail is None else 2, r.stderr)
        out = json.loads(r.stdout)
        if fail is not None:
            self.assertEqual(out["status"], "refused")
            self.assertEqual(out["reason"], fail)
        return out

    def setup(self, *sources):
        return self.call(self.cli, "init", *(tok for source in sources for tok in ("--source", source)))

    def train_source(self, source, *select_args):
        self.call(self.train, "select", source, *select_args)
        return self.call(self.train, "run")

    def promote(self, source, fail=None):
        return self.call(self.cli, "promote", "--source", source, "--training-state", str(self.mode), fail=fail)

    def audit(self, source):
        return self.call(self.cli, "audit", "--source", source, "--training-state", str(self.mode))

    def active(self, source):
        return self.call(self.cli, "active", "--source", source)

    def snap(self):
        return m.read_status(self.advisory, scope=self.scope, version=VERSION)

    def tamper_effective_in_fixture(self, source, data):
        # Only in a disposable anonymous catalog: simulate an older/faulty
        # consumer applying a valid but deficient effective rule set.
        with closing(sqlite3.connect(self.advisory / m.DB_NAME)) as db, db:
            count = db.execute("UPDATE heads SET effective_json=? WHERE source=?",
                               (m.canonical(data).decode("ascii"), source)).rowcount
            self.assertEqual(count, 1)

    def test_requires_explicit_registered_sources_and_separate_scope(self):
        self.call(self.cli,"status",fail="auto_advisory_state_not_initialized")
        self.assertEqual(list(self.advisory.iterdir()), [])
        self.call(self.cli, "init", "--source", "arbitrary-remote-command",
                  fail="explicit_fixed_auto_training_sources_required")
        self.setup("semver")
        self.call(self.cli, "init", "--source", "semver", "--source", "gregorian",
                  fail="auto_training_authorized_sources_immutable")
        self.promote("gregorian", fail="auto_training_source_not_enabled")
        self.call(self.cli,"promote","--source","semver","--training-state",str(self.advisory),
                  fail="training_and_advisory_directories_must_be_separate")
        v=list(self.cli)
        v[v.index("--scope")+1]="ab"*32
        self.call(v,"status",fail="auto_advisory_scope_or_version_mismatch")
        v=list(self.cli)
        v[v.index("--version")+1]="release-other-version"
        self.call(v,"status",fail="auto_advisory_scope_or_version_mismatch")

    def test_real_semver_auto_promote_readback_and_exact_reopen(self):
        self.setup("semver")
        self.train_source("semver")
        sentry=self.root/"unchanged-existing-runtime"
        sentry.write_bytes(b"untouched")
        a=self.promote("semver")
        self.assertEqual((a["status"],a["performed_effect"]),("promoted",True))
        self.assertEqual(a["evaluation"], {"baseline_correct":260,"candidate_correct":372,"cases":372,
                                             "regressions":0,"safety_misses":0})
        self.assertEqual(a["candidate_sha256"],"ff279733ad6fb9767b2019ef1b7908d461d26b5c1f62782e519d1848674084e1")
        self.assertTrue(a["isolated_advisory_only"])
        for k in ("owner_signature_used","runtime_changed","model_weights_changed","network_used","official_contribution_sent"):
            self.assertFalse(a[k])
        active=self.active("semver")
        self.assertEqual(active["advisory"]["features"],sorted(semver.FEATURES))
        b=self.promote("semver")
        self.assertEqual((b["status"],b["performed_effect"]),("already_active",False))
        self.assertEqual(b["receipt_sha256"],a["receipt_sha256"])
        self.assertEqual(self.audit("semver")["status"],"healthy")
        self.assertEqual(sentry.read_bytes(),b"untouched")
        db=self.advisory/m.DB_NAME
        before=(db.stat().st_mtime_ns,db.read_bytes())
        v=self.snap()
        self.assertEqual((v["active_count"],v["active"]["semver"]["receipt_sha256"]),(1,a["receipt_sha256"]))
        self.assertEqual((db.stat().st_mtime_ns,db.read_bytes()),before)
        with closing(sqlite3.connect(db)) as tx:
            self.assertEqual(tx.execute("SELECT COUNT(*) FROM effects").fetchone()[0],1)

    def test_unverified_or_different_training_state_never_writes_advisory_effect(self):
        self.setup("semver","external-recovery")
        self.assertEqual(self.promote("semver")["status"],"rejected")
        self.train_source("semver")
        self.assertEqual(self.promote("external-recovery")["status"],"rejected")
        another=self.root/"wrong-mode"
        another.mkdir(mode=0o700)
        self.call([self.train[0],"--state",str(another)],"enable")
        self.call(self.cli,"promote","--source","semver","--training-state",str(another),
                  fail="auto_training_scope_mismatch")
        self.call(self.train,"disable")
        self.promote("semver",fail="explicit_auto_training_enable_required")
        self.assertEqual(self.snap()["active_count"],0)

    def test_custom_holdout_even_if_same_digest_is_not_read_by_auto(self):
        from ieh_training_external_recovery import HOLDOUT_FILE,PINNED_HOLDOUT_SHA256
        self.setup("external-recovery")
        alternate=self.root/"explicit-custom-holdout"
        fd=os.open(alternate,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
        with os.fdopen(fd,"wb") as out:
            out.write((ROOT/HOLDOUT_FILE).read_bytes())
        self.train_source("external-recovery","--holdout",alternate,"--holdout-sha256",PINNED_HOLDOUT_SHA256)
        alternate.unlink()
        v=self.promote("external-recovery")
        self.assertEqual((v["status"],v["reason"]),("rejected","automatic_training_allows_packaged_holdout_only"))
        self.assertEqual(self.snap()["active_count"],0)

    def test_real_oracle_regression_withdraws_exact_scope_and_preserves_other_source(self):
        self.setup("semver","external-recovery")
        self.train_source("external-recovery")
        other=self.promote("external-recovery")
        self.assertEqual(other["status"],"promoted")
        self.assertEqual((other["evaluation"]["baseline_correct"],other["evaluation"]["candidate_correct"]),(46,64))
        self.train_source("semver")
        promoted=self.promote("semver")
        self.assertEqual(promoted["status"],"promoted")
        data=self.active("semver")["advisory"]
        data["features"].remove("ignore_build")
        self.tamper_effective_in_fixture("semver",data)
        self.assertEqual(self.active("semver")["status"],"reconcile_required")
        self.assertEqual(self.promote("semver")["status"],"reconcile_required")
        rb=self.audit("semver")
        self.assertEqual(rb["status"],"rolled_back")
        self.assertEqual(rb["previous_revision"],promoted["active_revision"])
        self.assertIsNone(rb["active_revision"])
        self.assertEqual(rb["holdout_sha256"],promoted["holdout_sha256"])
        self.assertLess(rb["independent_same_benchmark"]["candidate_correct"],372)
        self.assertGreater(rb["exact_case_regressions"],0)
        self.assertEqual(self.active("semver")["status"],"no_active")
        self.assertEqual(self.active("external-recovery")["receipt_sha256"],other["receipt_sha256"])
        self.assertEqual(self.audit("semver")["status"],"no_active")
        self.assertEqual(self.promote("semver")["reason"],"auto_behavior_already_processed")

    def test_malformed_or_unknown_readback_is_not_regression_and_has_no_rollback(self):
        self.setup("semver")
        self.train_source("semver")
        ok=self.promote("semver")
        self.tamper_effective_in_fixture("semver",{"schema":m.ADVICE,"source":"semver","features":["CALL_SHELL"]})
        ans=self.audit("semver")
        self.assertEqual((ans["status"],ans["performed_effect"]),("reconcile_required",False))
        self.assertEqual(ans["active_revision"],ok["active_revision"])
        self.assertEqual(self.snap()["active"]["semver"]["status"],"reconcile_required")
        with closing(sqlite3.connect(self.advisory/m.DB_NAME)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM effects").fetchone()[0],1)

    def test_scope_busy_and_evaluator_unavailable_mark_no_effect(self):
        self.setup("semver")
        self.train_source("semver")
        good=self.promote("semver")
        ledger=m.AutoLedger(self.advisory,scope=self.scope,version=VERSION)
        alternative = self.root/"source-license-not-allowed"
        card=semver.source_card()
        alternative.write_bytes(m.canonical(dict(card,license="unknown-license")))
        with patch.object(semver, "CARD", alternative):
            blocked=ledger.audit(self.mode,source="semver")
            self.assertEqual((blocked["status"],blocked["performed_effect"]),("reconcile_required",False))
        self.assertEqual(self.active("semver")["receipt_sha256"],good["receipt_sha256"])
        import fcntl
        with (self.mode/m.training.LOCK_NAME).open("rb") as f:
            fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaises(m.AutoTrainingError) as e:
                ledger.promote(self.mode,source="semver")
            self.assertEqual(e.exception.code,"auto_training_scope_busy")

    def test_concurrent_real_cli_promote_and_exact_receipt_only_once(self):
        self.setup("semver")
        self.train_source("semver")
        with ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(lambda _: self.promote("semver"),range(4)))
        self.assertEqual(sum(x["status"]=="promoted" for x in results),1)
        self.assertEqual(sum(x["status"]=="already_active" for x in results),3)
        self.assertEqual(len({x["receipt_sha256"] for x in results}),1)
        self.assertEqual(sum(x["performed_effect"] for x in results),1)

    def test_one_broken_source_does_not_block_other_source(self):
        self.train_source("semver")
        bad=self.root/"approved-input-now-invalid"
        bad.write_bytes(m.canonical(dict(semver.source_card(),license="out-of-policy")))
        with patch.object(semver,"CARD",bad):
            m.AutoLedger.init(self.advisory,scope=self.scope,version=VERSION,sources=["semver","external-recovery"])
            local=m.AutoLedger(self.advisory,scope=self.scope,version=VERSION)
            rejected=local.promote(self.mode,source="semver")
            self.assertEqual((rejected["status"],rejected["performed_effect"]),("rejected",False))
            self.train_source("external-recovery")
            forwarded=local.promote(self.mode,source="external-recovery")
            self.assertEqual(forwarded["status"],"promoted")
            self.assertEqual(local.status()["active_count"],1)

    def test_gregorian_uses_existing_anonymous_signed_evidence_without_signer(self):
        legacy=[str(ROOT/"bin/ieh-training")]
        signer=self.root/"quota-fixture-authority"
        receiver=self.root/"anonymous-calendar-receiver"
        self.call(legacy,"authority-init",signer)
        self.call(legacy,"trust-local","--state",receiver,"--public-record",signer/"ieh-training-authority.json")
        self.setup("gregorian")
        self.call(self.train,"select","gregorian","--receiver",receiver)
        self.call(self.train,"run","--authority",signer)
        # Nothing in the autonomous reviewer can need or reach this key path.
        signer.rename(self.root/"removed-from-training-signer-path")
        a=self.promote("gregorian")
        self.assertEqual(a["status"],"promoted",a)
        self.assertEqual(a["evaluation"]["candidate_correct"],9999)
        self.assertFalse(a["owner_signature_used"])
        self.assertEqual(self.audit("gregorian")["status"],"healthy")


if __name__ == "__main__":
    unittest.main()
