"""Factual subprocess tests of the automatic runner and independent advisory DB."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Event
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
VERSION = "97b6c609078e803964f4d230207c8cdf3725992c"


def h(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def canonical(x):
    return json.dumps(x, ensure_ascii=True, sort_keys=True,separators=(",",":")).encode("ascii")


class ContinuousTraining(unittest.TestCase):
    def setUp(self):
        w=tempfile.TemporaryDirectory(prefix="ieh-continuous-training-")
        self.addCleanup(w.cleanup)
        self.d=Path(w.name)
        self.state=self.d/"state"
        self.state.mkdir(mode=0o700)
        self.pkg=ROOT
        self.n=0
        self.env={"HOME":str(self.d),"PATH":"/usr/bin:/bin","LANG":"C.UTF-8"}

    def command(self, *parts):
        return [str(self.pkg/"bin/ieh-training-auto"),"--state",str(self.state),*map(str,parts)]

    def call(self, *parts, expected=0):
        p=subprocess.run(self.command(*parts), cwd=self.d, env=self.env, capture_output=True,timeout=15)
        self.assertEqual(p.returncode,expected,(parts,p.stdout,p.stderr))
        return json.loads(p.stdout)

    def clone(self):
        self.pkg=self.d/"copy"
        shutil.copytree(ROOT,self.pkg)
        return self.pkg

    def enable(self):
        v=self.call("enable","--version",VERSION)
        self.assertTrue(v["enabled"])
        self.assertEqual(len(v["scope_id"]),64)
        return v["scope_id"]

    def start(self, scope):
        self.n+=1
        log=self.d/("runner-%d.jsonl"%self.n)
        with log.open("wb") as sink:
            p=subprocess.Popen(self.command("run","--scope-id",scope,"--idle-seconds","1"),
                               cwd=self.d,env=self.env,stdout=sink,stderr=sink)
        def cleanup():
            if p.poll() is None:
                p.kill();p.wait(4)
        self.addCleanup(cleanup)
        return p,log

    def wait_phase(self,p,phase,*,completed=None):
        deadline=time.monotonic()+8
        while time.monotonic()<deadline:
            s=self.call("status")
            if s["phase"]==phase and (completed is None or s["completed_pins"]==completed):
                return s
            if p.poll() is not None:
                self.fail(("runner exited",p.returncode,s))
            time.sleep(.08)
        self.fail(("test wait timed out",phase,s))

    def rows(self,log):
        return [json.loads(x) for x in log.read_text().splitlines()]

    def test_real_resident_wait_two_intervals_kill_reopen_no_repeat_then_stop(self):
        off=self.call("status");self.assertFalse(off["enabled"])
        self.assertEqual(list(self.state.iterdir()),[])
        scope=self.enable()
        p,log=self.start(scope)
        begin=self.wait_phase(p,"waiting_no_new_source",completed=3)
        self.assertEqual((begin["distinct_behaviors"],begin["isolated_active_count"]),(3,3))
        self.assertTrue(begin["isolated_catalog_confirmed"])
        self.assertTrue(begin["runner_lock_held"]);self.assertFalse(begin["active_work_confirmed"])
        db=self.state/"ieh-training-auto.sqlite3"
        cat=self.state/"advisory/ieh-training-auto-advisory.sqlite"
        before=(h(db),h(cat))
        for _ in range(2):
            time.sleep(1.12)
            steady=self.call("status","--scope-id",scope)
            self.assertIsNone(p.poll())
            self.assertEqual(steady["revision"],begin["revision"])
            self.assertEqual((h(db),h(cat)),before)
        three=[r for r in self.rows(log) if r["event"]=="checkpoint_verified"]
        self.assertEqual(len(three),3)
        self.assertTrue(all(r["review_status"]=="promoted" for r in three))
        denied=subprocess.run(self.command("run","--scope-id",scope),cwd=self.d, env=self.env,
                              capture_output=True,timeout=5)
        self.assertEqual((denied.returncode,json.loads(denied.stdout)["reason"]),
                         (4,"automatic_runner_already_connected"))
        p.kill();p.wait(5)        # actual process exit, scope stays enabled
        self.assertTrue(self.call("status")["enabled"])
        self.assertEqual((h(db),h(cat)),before)
        reopened,log2=self.start(scope)
        reopened_status=self.wait_phase(reopened,"waiting_no_new_source",completed=3)
        time.sleep(1.1)
        self.assertIsNone(reopened.poll())
        self.assertEqual((h(db),h(cat)),before)
        self.assertEqual(reopened_status["last_receipt_sha256"],begin["last_receipt_sha256"])
        self.assertFalse(any(r["event"]=="checkpoint_verified" for r in self.rows(log2)))
        stopped=self.call("stop")
        self.assertEqual((stopped["phase"],stopped["enabled"],stopped["epoch"]),("stopped",False,begin["epoch"]+1))
        self.assertEqual(reopened.wait(5),0)  # no external signal to this runner
        self.assertEqual(self.rows(log2)[-1]["event"],"runner_stopped")
        self.assertFalse(self.call("status")["runner_lock_held"])
        self.assertEqual(h(cat),before[1])
        self.assertEqual(self.call("run",expected=4)["reason"],"automatic_training_off")
        self.assertEqual(self.call("pin","semver",expected=4)["reason"],"automatic_training_off")

    def test_new_approved_evidence_seen_debounced_and_same_advice_not_applied_twice(self):
        scope=self.enable();p,log=self.start(scope)
        begin=self.wait_phase(p,"waiting_no_new_source",completed=3)
        seal=self.pkg/"config/ieh-training-external-recovery-holdout.json"
        folded=json.loads(seal.read_bytes())
        clone=self.d/"copy-holdout.json"
        clone.write_bytes(canonical(folded));clone.chmod(0o600)
        identity=hashlib.sha256(canonical(folded)).hexdigest()
        same=self.call("pin","external-recovery","--holdout",clone,"--holdout-sha256",identity)
        self.assertFalse(same["new_pin"])
        self.assertEqual(same["revision"],begin["revision"])
        occupied={canonical(x["facts"]) for x in folded["cases"]}
        extra=None
        for row in folded["cases"]:
            # The new case is not an order change: an unverified scope and an
            # unknown Goal together must refuse on both old and new policies.
            f={**row["facts"],"scope":"UNVERIFIED","goal_status":"UNKNOWN"}
            if canonical(f) not in occupied:
                extra={"case_id":"new-prospectively-authorized-reopen","facts":f,"expected":"REFUSE_SCOPE"}
                break
        self.assertIsNotNone(extra)
        amended={**folded,"cases":[*folded["cases"],extra]}
        fixture=self.d/"new-data-holdout.json"
        fixture.write_bytes(canonical(amended));fixture.chmod(0o600)
        pin=self.call("pin","external-recovery","--holdout",fixture,
                      "--holdout-sha256",hashlib.sha256(canonical(amended)).hexdigest())
        self.assertTrue(pin["new_pin"])
        done=self.wait_phase(p,"waiting_no_new_source",completed=4)
        self.assertEqual((done["distinct_behaviors"],done["isolated_active_count"]),(3,3))
        known=[r for r in self.rows(log) if r.get("status")=="duplicate_behavior"]
        self.assertEqual(len(known),1)
        self.call("stop");self.assertEqual(p.wait(5),0)

    def test_single_known_rejection_does_not_end_other_sources_or_hot_retry(self):
        root=self.clone()
        scope=self.enable()
        manifest=root/"config/ieh-training-source-semver.json"
        src=json.loads(manifest.read_bytes())
        src["license"]="UNREGISTERED"
        manifest.write_bytes(canonical(src))
        p,log=self.start(scope)
        s=self.wait_phase(p,"waiting_no_new_source",completed=2)
        self.assertEqual((s["rejected_pins"],s["isolated_active_count"]),(1,2))
        self.assertTrue(s["enabled"])
        denied=[r for r in self.rows(log) if r["event"]=="source_rejected"]
        self.assertEqual([(r["source"]) for r in denied],["semver"])
        rev=s["revision"];time.sleep(1.1);self.assertEqual(self.call("status")["revision"],rev)
        self.call("stop");self.assertEqual(p.wait(5),0)

    def test_crash_after_real_isolated_effect_before_runner_receipt_only_reconciles(self):
        scope=self.enable()
        program=r"""
from pathlib import Path
import json,os,sys
sys.path.insert(0,sys.argv[1])
import ieh_training_auto as a
p=Path(sys.argv[2]); s=a.read_status(p); e=s['epoch']
with a._runner(p):
    assert a._attach_catalog(p,e)
    c,b=a._job_snapshot(p,e)
    assert b['source']=='gregorian'
    assert a._note_evaluation(p,e,b,a._evaluate(p,c,b))['status']=='effect_pending'
    v=a._promotion(p,control=c).promote(p/'mode',source=b['source'])
    assert v['status']=='promoted'
    print(json.dumps({'receipt':v['receipt_sha256']}),flush=True)
    os._exit(78)
"""
        crashed=subprocess.run([sys.executable,"-I","-B","-c",program,str(self.pkg/"server"),str(self.state)],
                               cwd=self.d,env=self.env,capture_output=True,timeout=12)
        self.assertEqual(crashed.returncode,78,crashed.stderr)
        initial=json.loads(crashed.stdout)["receipt"]
        after=self.call("status")
        self.assertEqual((after["completed_pins"],after["isolated_active_count"]),(0,1))
        p,log=self.start(scope)
        self.wait_phase(p,"waiting_no_new_source",completed=3)
        earliest=[r for r in self.rows(log) if r.get("source")=="gregorian"]
        self.assertEqual(len(earliest),1)
        self.assertEqual((earliest[0]["review_status"],earliest[0]["receipt_sha256"]),("already_active",initial))
        self.call("stop");self.assertEqual(p.wait(5),0)

    def test_replaced_catalog_is_not_reinitialized_or_replayed(self):
        scope=self.enable();p,log=self.start(scope)
        observed=self.wait_phase(p,"waiting_no_new_source",completed=3)
        p.terminate();self.assertEqual(p.wait(5),0)
        saved=self.state/"advisory"
        kept=self.state/"quarantined-advisory"
        saved.rename(kept)
        p2,l2=self.start(scope)
        self.assertEqual(p2.wait(5),4)
        after=self.call("status")
        self.assertFalse(after["enabled"])
        self.assertFalse(after["isolated_catalog_confirmed"])
        self.assertEqual((after["distinct_behaviors"],after["last_receipt_sha256"]),
                         (3,observed["last_receipt_sha256"]))
        self.assertFalse(saved.exists())


if __name__=="__main__":
    unittest.main()
