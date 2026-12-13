"""Anonymous real Training runner to read-only IEH frontend, without outbound IO."""
from __future__ import annotations

from contextlib import closing, contextmanager
import sqlite3
import hashlib
import json
import os
from pathlib import Path
import selectors
import shutil
import subprocess
import sys
import time
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_ieh_frontend_dashboard import Harness, PACKAGE

VERSION = "97b6c609078e803964f4d230207c8cdf3725992c"
RUNNER = PACKAGE/"bin/ieh-training-auto"
CATALOG = PACKAGE/"server/ieh_training_auto_promote.py"
DB = "ieh-training-auto.sqlite3"


class AutoLab:
    """Creates and drives one disclosed anonymous fixture, never via the viewer."""

    def __init__(self,t):
        if not RUNNER.is_file() or not CATALOG.is_file():
            raise RuntimeError("integrate the actual Training auto CLI and isolation ledger for this test")
        self.t=t
        self.path=t.base/"anonymous-training-auto"
        self.path.mkdir(mode=0o700)
        enabled=self.call("enable","--version",VERSION)
        assert enabled.get("schema")=="ieh.training-auto-status/v1" and enabled.get("enabled") is True
        self.scope=enabled["scope_id"]

    def call(self,*args):
        return self.t._json(self.t._call([RUNNER,"--state",self.path,*args]))

    def view_args(self):
        return ["--training-auto-state",self.path,"--training-auto-scope-id",self.scope]

    def status(self):
        result=self.call("status","--scope-id",self.scope)
        assert (result["scope_id"],result["version"])==(self.scope,VERSION)
        return result

    def independent_catalog(self):
        args=[sys.executable,"-I","-B",CATALOG,"--state",self.path/"advisory",
              "--scope",self.scope,"--version",VERSION,"status"]
        return self.t._json(self.t._call(args))

    def fingerprint(self):
        result={}
        for item in self.path.rglob("*"):
            info=item.lstat()
            # Artifact bodies and any test provenance secrets are not read.
            relevant=item.is_file() and ("sqlite" in item.name or item.suffix==".lock")
            digest=hashlib.sha256(item.read_bytes()).hexdigest() if relevant else None
            result[str(item.relative_to(self.path))]=(info.st_mode,info.st_ino,info.st_size,info.st_ctime_ns,digest)
        return result

    @contextmanager
    def run_until_idle(self):
        argv=[str(v) for v in [RUNNER,"--state",self.path,"run","--scope-id",self.scope,"--idle-seconds",1]]
        p=subprocess.Popen(argv,cwd=self.t.cwd,env=self.t.env,stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
        try:
            seen=[]
            raw=b""
            with selectors.DefaultSelector() as ready:
                ready.register(p.stdout,selectors.EVENT_READ)
                expires=time.monotonic()+42
                while time.monotonic()<expires:
                    if not ready.select(.25):
                        continue
                    data=os.read(p.stdout.fileno(),8192)
                    if not data:
                        break
                    raw+=data
                    while b"\n" in raw:
                        first,raw=raw.split(b"\n",1)
                        row=json.loads(first)
                        assert row.get("schema")=="ieh.training-auto-event/v1"
                        event=row["event"]
                        seen.append(event)
                        if event=="waiting_no_new_source":
                            assert row.get("scope_id")==self.scope
                            yield seen
                            return
            raise AssertionError("anonymous Training did not reach actual idle: "+repr(seen[-15:]))
        finally:
            if p.poll() is None:
                p.terminate()
            try:
                p.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
                p.communicate(timeout=3)


class TrainingAutoFrontendTests(unittest.TestCase):
    def prepare(self, *, legacy=False):
        h=Harness(training=legacy)
        self.addCleanup(h.close)
        return h,AutoLab(h.t)

    def test_reference_only_checkpoint_is_not_a_promotion_or_liveness_receipt(self):
        h, lab = self.prepare()
        # Freeze the short-lived phase between an evaluation and idle. The
        # runner's actual withdrawal path is covered by training_auto_evidence.
        with closing(sqlite3.connect(lab.path / DB)) as db, db:
            db.execute("UPDATE control SET phase='verified_reference_only'")
        before = lab.fingerprint()
        view = h.snapshot(*lab.view_args())["workspace"]
        self.assertEqual(view["training_phase"], "verified_reference_only")
        self.assertFalse(view["training_auto"]["active_work_confirmed"])
        self.assertIn(view["training_auto"]["isolated_active_count"], (0, None))
        self.assertEqual(lab.fingerprint(), before)

    def test_explicit_legacy_source_still_reads_and_bad_auto_never_falls_back(self):
        h,lab=self.prepare(legacy=True)
        old=h.snapshot()["workspace"]
        self.assertEqual((old["training_phase"],old["training_view_source"],old["training_auto"]),
                         ("pending_review","evaluation",None))
        before=lab.fingerprint()
        active=h.snapshot(*lab.view_args())["workspace"]
        self.assertEqual(active["training_view_source"],"auto")
        self.assertIn(active["training_phase"],("enabled","catalog_attached","new_pin_queued"))
        self.assertEqual(active["training_auto"]["runner_state"],"recovery_pending")
        self.assertFalse(active["training_auto"]["active_work_confirmed"])
        for flags in (("--training-auto-state",lab.path,"--training-auto-scope-id","0"*64),
                      ("--training-auto-scope-id",lab.scope),
                      ("--training-auto-state",lab.path/"absent","--training-auto-scope-id",lab.scope)):
            withheld=h.snapshot(*flags)["workspace"]
            self.assertEqual((withheld["training_view_source"],withheld["training_phase"],withheld["training_auto"]),
                             ("auto","unknown",None))
        self.assertEqual(lab.fingerprint(),before)

    def test_copied_scope_is_not_accepted_and_missing_state_is_not_created(self):
        h,lab=self.prepare()
        cloned=h.t.base/"copied-scope"
        cloned.mkdir(mode=0o700)
        shutil.copy2(lab.path/DB,cloned/DB)
        before=h.t._private_snapshot(cloned)
        false=h.snapshot("--training-auto-state",cloned,"--training-auto-scope-id",lab.scope)["workspace"]
        self.assertEqual((false["training_phase"],false["training_auto"]),("unknown",None))
        self.assertEqual(h.t._private_snapshot(cloned),before)
        missing=h.t.base/"missing-scope"
        other=h.snapshot("--training-auto-state",missing,"--training-auto-scope-id",lab.scope)["workspace"]
        self.assertEqual(other["training_phase"],"unknown")
        self.assertFalse(missing.exists())

    def test_real_runner_idle_and_independent_advice_are_truthful_no_write_and_no_work(self):
        h,lab=self.prepare()
        with lab.run_until_idle():
            real=lab.status()
            isolated=lab.independent_catalog()
            self.assertTrue(real["runner_lock_held"])
            self.assertEqual((real["phase"],real["completed_pins"],real["distinct_behaviors"]),
                             ("waiting_no_new_source",3,3))
            self.assertEqual(isolated["active_count"],3)
            self.assertTrue(real["isolated_catalog_confirmed"])
            self.assertFalse(real["active_work_confirmed"])
            before=lab.fingerprint()
            goals=h.t._private_snapshot(h.t.state)
            response=h.t._json(h.t._call([PACKAGE/"bin/ieh-workspace","open","--state",h.t.state,
                                          *lab.view_args(),"--snapshot"]))
            reduced=response["workspace"]["training_auto"]
            self.assertEqual(reduced,{"phase":"waiting_no_new_source","recorded_at_ms":real["updated_at_ms"],
                                      "runner_state":"present",
                                      "isolated_catalog_confirmed":True,"isolated_active_count":isolated["active_count"],
                                      "active_work_confirmed":False})
            self.assertEqual(response["workspace"]["training_phase"],"waiting_no_new_source")
            self.assertEqual(response["seats"][0]["state"],"waiting")
            self.assertEqual(lab.fingerprint(),before)
            self.assertEqual(h.t._private_snapshot(h.t.state),goals)
            self.assertNotIn(str(lab.path),json.dumps(response,ensure_ascii=False))
            self.assertNotIn(lab.scope,json.dumps(response,ensure_ascii=False))
        detached=lab.status()
        self.assertFalse(detached["runner_lock_held"])
        self.assertTrue(detached["enabled"])
        held=lab.fingerprint()
        frame=h.snapshot(*lab.view_args())["workspace"]
        self.assertEqual(frame["goal"]["phase"],"active")
        last=frame["training_auto"]
        self.assertEqual((last["phase"],last["runner_state"]),("waiting_no_new_source","recovery_pending"))
        self.assertFalse(last["active_work_confirmed"])
        self.assertEqual(lab.fingerprint(),held)
        with lab.run_until_idle() as events:
            self.assertNotIn("evaluating_pinned_source",events)
            resumed=h.snapshot(*lab.view_args())["workspace"]["training_auto"]
            self.assertEqual((resumed["phase"],resumed["runner_state"],resumed["isolated_active_count"]),
                             ("waiting_no_new_source","present",3))
            self.assertFalse(resumed["active_work_confirmed"])
        advisory,dropped=lab.path/"advisory",lab.path/"qa-disconnected-advisory"
        os.replace(advisory,dropped)  # simulate loss only after anonymous runner has exited
        try:
            limited=h.snapshot(*lab.view_args())["workspace"]["training_auto"]
            self.assertEqual((limited["phase"],limited["runner_state"]),("waiting_no_new_source","recovery_pending"))
            self.assertFalse(limited["isolated_catalog_confirmed"])
            self.assertIsNone(limited["isolated_active_count"])
            self.assertFalse(advisory.exists())
        finally:
            os.replace(dropped,advisory)
        lab.call("stop")  # fixture-only explicit owner action, never through the frontend
        final=h.snapshot(*lab.view_args())["workspace"]
        self.assertEqual(final["training_phase"],"stopped")
        self.assertEqual(final["training_auto"]["runner_state"],"disconnected")
        self.assertFalse(final["training_auto"]["active_work_confirmed"])


if __name__=="__main__":
    unittest.main()
