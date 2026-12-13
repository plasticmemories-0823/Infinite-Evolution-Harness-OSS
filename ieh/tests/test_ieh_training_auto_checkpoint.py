"""Real offline training CLI recovery across its two local ledgers.

Fault injection only changes when a disposable process exits. The source
evaluation, isolated effect, recovered receipt, and final CLI are real.
No actual user materials, signing keys or contributor destinations are read.
"""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
VERSION = "16ba1be6896ca9a15091da2c90c736da843bf05d"
CRASH = """
import os,sys
sys.path.insert(0,sys.argv[1])
import ieh_training_auto as runner, ieh_training_auto_promote as ledger
actual=ledger.AutoLedger.promote
where=sys.argv[2]
def crash_at_aperture(self,*args,**kwargs):
    target=kwargs.get('source')=='semver'
    if target and where=='before':
        os._exit(86)
    result=actual(self,*args,**kwargs)
    if target and where=='after':
        assert result['status']=='promoted',result
        os._exit(86)
    return result
ledger.AutoLedger.promote=crash_at_aperture
raise SystemExit(runner.cli(sys.argv[3:]))
"""


def canonical(v):
    return json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False)


class TrainingCheckpointCLI(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="ieh-exact-checkpoint-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.pkg = self.root/"ieh"
        shutil.copytree(ROOT, self.pkg)
        self.state = self.root/"state"
        self.state.mkdir(mode=0o700)
        self.home = self.root/"home"
        self.home.mkdir(mode=0o700)
        self.env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
        self.runner = self.pkg/"bin/ieh-training-auto"
        self.mode = self.pkg/"bin/ieh-training-mode"
        self.autodb = self.state/"ieh-training-auto.sqlite3"
        self.catalog = self.state/"advisory/ieh-training-auto-advisory.sqlite"

    def call(self, *args, rc=0):
        cp = subprocess.run([str(self.runner),"--state",str(self.state),*args],
                            env=self.env,cwd=self.root,capture_output=True,text=True,timeout=18)
        self.assertEqual(cp.returncode,rc,(args,cp.stdout,cp.stderr))
        return [json.loads(row) for row in cp.stdout.splitlines()]

    def enable(self):
        q=self.call("enable","--version",VERSION)[0]
        self.scope=q["scope_id"]
        self.assertEqual(q["next_step"]["action"],"connect_runner")
        self.assertEqual(q["next_step"]["reason"],"automatic_runner_not_connected")
        self.assertEqual(q["contribution_status"],"external_permission_not_verified_by_local_training")
        self.assertFalse(q["active_work_confirmed"])
        return q

    def status(self):
        return self.call("status","--scope-id",self.scope)[0]

    def digest(self, p):
        s=p.stat()
        return (s.st_ino,s.st_mtime_ns,s.st_size,sha256(p.read_bytes()).hexdigest())

    def dbread(self, filename, sql, params=()):
        with closing(sqlite3.connect(filename.as_uri()+"?mode=ro",uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            return db.execute(sql,params).fetchall()

    def prior_receipt(self):
        val=self.dbread(self.catalog,"""SELECT r.receipt_sha256 FROM heads h JOIN revisions r
                                               ON h.revision=r.revision WHERE h.source='semver'""")
        return val[0][0] if val else None

    def crash(self, where):
        c=subprocess.run([sys.executable,"-I","-B","-c",CRASH,str(self.pkg/"server"),where,
                          "--state",str(self.state),"run","--scope-id",self.scope,"--idle-seconds","1"],
                          env=self.env,cwd=self.root,capture_output=True,text=True,timeout=30)
        self.assertEqual(c.returncode,86,(c.stdout,c.stderr))
        q=self.status()
        self.assertEqual((q["phase"],q["pending_pins"],q["distinct_behaviors"]),
                         ("effect_pending",1,2))
        self.assertEqual(q["isolated_active_count"],3 if where=="after" else 2)
        self.assertEqual(q["next_step"]["reason"],"pending_isolated_effect_receipt")
        self.assertEqual(q["next_step"]["action"],"connect_runner")
        self.assertEqual(q["next_step"]["source"],"semver")
        self.assertFalse(q["runner_lock_held"])
        self.assertFalse(q["active_work_confirmed"])
        return q

    def continue_to_idle(self):
        child=subprocess.Popen([str(self.runner),"--state",str(self.state),"run","--scope-id",
                                self.scope,"--idle-seconds","1"],env=self.env,cwd=self.root,
                               stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            deadline=time.monotonic()+15
            while time.monotonic()<deadline:
                q=self.status()
                if q["phase"]=="waiting_no_new_source" and q["runner_lock_held"]:
                    self.assertEqual(q["next_step"]["action"],"await_authorized_input")
                    self.assertFalse(q["active_work_confirmed"])
                    self.assertFalse(q["network_used"])
                    break
                if child.poll() is not None:
                    break
                time.sleep(.10)
        finally:
            if child.poll() is None:
                child.terminate()
            stdout,stderr=child.communicate(timeout=8)
        self.assertEqual(child.returncode,0,(stdout,stderr))
        self.assertEqual(q["phase"],"waiting_no_new_source")
        return q,[json.loads(line) for line in stdout.splitlines()]

    def test_exact_persisted_receipt_reopens_even_without_its_old_public_reference(self):
        self.enable()
        before=self.crash("after")
        card=self.pkg/"config/ieh-training-source-semver.json"
        card.rename(card.with_suffix(".intentionally-unavailable"))
        saved_receipt=self.prior_receipt()
        self.assertEqual(saved_receipt,before["isolated_last_receipt_sha256"])
        advisory_file=self.digest(self.catalog)
        owner_control_file=self.digest(self.autodb)
        self.assertEqual(self.status()["next_step"],before["next_step"])
        wrong=self.call("status","--scope-id","a"*64,rc=4)[0]
        self.assertEqual(wrong["reason"],"training_auto_scope_mismatch")
        self.assertNotIn("next_step",wrong)
        self.assertEqual((self.digest(self.autodb),self.digest(self.catalog)),
                         (owner_control_file,advisory_file))
        q,events=self.continue_to_idle()
        self.assertEqual((q["distinct_behaviors"],q["isolated_active_count"],q["pending_pins"],
                          q["rejected_pins"],q["epoch"]),(3,3,0,0,before["epoch"]))
        self.assertEqual(q["last_receipt_sha256"],saved_receipt)
        only=[e for e in events if e.get("source")=="semver"]
        self.assertEqual(len(only),1)
        e=only[0]
        self.assertEqual((e["event"],e["review_status"],e["receipt_sha256"],e["operation_id"],e["pin_sha256"]),
             ("checkpoint_reconciled","already_active",saved_receipt,before["next_step"]["operation_id"],
              before["next_step"]["pin_sha256"]))
        self.assertTrue(e["reconciled_from_receipt"])
        self.assertFalse(e["performed_effect"])
        self.assertEqual(self.digest(self.catalog),advisory_file)
        self.assertEqual(self.prior_receipt(),saved_receipt)
        saved=self.digest(self.autodb)
        replay,events=self.continue_to_idle()
        self.assertEqual(replay["last_receipt_sha256"],saved_receipt)
        self.assertFalse(any(x["event"] in ("checkpoint_reconciled","checkpoint_verified") for x in events))
        self.assertEqual((self.digest(self.autodb),self.digest(self.catalog)),(saved,advisory_file))

    def test_crash_before_effect_preserves_the_existing_independent_apply_gate(self):
        self.enable()
        c=self.crash("before")
        self.assertIsNone(self.prior_receipt())
        q,events=self.continue_to_idle()
        action=[e for e in events if e.get("source")=="semver"]
        self.assertEqual(len(action),1)
        e=action[0]
        self.assertEqual((e["event"],e["review_status"],e["operation_id"],e["performed_effect"]),
                         ("checkpoint_verified","promoted",c["next_step"]["operation_id"],True))
        self.assertFalse(e["reconciled_from_receipt"])
        self.assertEqual((q["distinct_behaviors"],q["isolated_active_count"],q["pending_pins"]),(3,3,0))
        self.assertEqual(q["last_receipt_sha256"],self.prior_receipt())

    def test_missing_effect_body_is_indeterminate_and_safe_stops_without_reapply(self):
        self.enable()
        pre=self.crash("after")
        receipt=self.prior_receipt()
        with closing(sqlite3.connect(self.catalog)) as db:
            db.execute("DELETE FROM effects WHERE receipt_sha256=?", (receipt,))
            db.commit()
        fence=self.digest(self.catalog)
        notes=self.call("run","--scope-id",self.scope,"--idle-seconds","1",rc=4)
        self.assertEqual(notes[-1]["reason"],"auto_advisory_checkpoint_receipt_missing")
        end=self.status()
        self.assertEqual((end["next_step"]["action"],end["next_step"]["reason"],end["phase"],end["pending_pins"],
                          end["distinct_behaviors"],end["epoch"]),
                         ("resolve_blocker","auto_advisory_checkpoint_receipt_missing","stopped_on_failure",1,2,pre["epoch"]+1))
        self.assertFalse(end["enabled"])
        self.assertEqual(self.digest(self.catalog),fence)
        self.assertEqual(self.prior_receipt(),receipt)
        self.assertFalse(any(x["event"].startswith("checkpoint_") for x in notes))

    def test_changed_evaluation_in_same_receipt_is_not_trusted(self):
        self.enable()
        self.crash("after")
        receipt=self.prior_receipt()
        with closing(sqlite3.connect(self.catalog)) as db:
            old=db.execute("SELECT effect_json FROM effects WHERE receipt_sha256=?",(receipt,)).fetchone()[0]
            obj=json.loads(old)
            obj["evaluation_sha256"]="e"*64
            db.execute("UPDATE effects SET effect_json=? WHERE receipt_sha256=?",(canonical(obj),receipt))
            db.commit()
        fence=self.digest(self.catalog)
        out=self.call("run","--scope-id",self.scope,"--idle-seconds","1",rc=4)
        self.assertEqual(out[-1]["reason"],"auto_advisory_checkpoint_receipt_unverified")
        self.assertEqual(self.status()["pending_pins"],1)
        self.assertFalse(self.status()["enabled"])
        self.assertEqual(self.digest(self.catalog),fence)

    def test_independently_rolled_back_effect_remains_history_not_a_replay(self):
        self.enable()
        self.crash("after")
        receipt=self.prior_receipt()
        # In the disposable catalog only, an auditor observes an effective
        # profile with demonstrable independent regressions and rolls it back.
        # The real audited rollback, not direct head editing, removes the head.
        with closing(sqlite3.connect(self.catalog)) as db:
            encoded=db.execute("SELECT effective_json FROM heads WHERE source='semver'").fetchone()[0]
            profile=json.loads(encoded)
            profile["features"]=[]
            db.execute("UPDATE heads SET effective_json=? WHERE source='semver'",(canonical(profile),))
            db.commit()
        program = """
from pathlib import Path
import json,sys
sys.path.insert(0,sys.argv[1])
from ieh_training_auto_promote import AutoLedger
state=Path(sys.argv[2])
db=AutoLedger(state/'advisory',scope=sys.argv[3],version=sys.argv[4])
print(json.dumps(db.audit(state/'mode',source='semver')))
"""
        audited=subprocess.run([sys.executable,"-I","-B","-c",program,str(self.pkg/"server"),
                                str(self.state),self.scope,VERSION],cwd=self.root,env=self.env,
                               capture_output=True,text=True,timeout=20)
        self.assertEqual(audited.returncode,0,audited.stderr)
        verdict=json.loads(audited.stdout)
        self.assertEqual(verdict["status"],"rolled_back")
        self.assertTrue(verdict["performed_effect"])
        self.assertIsNone(self.prior_receipt())
        frozen=self.digest(self.catalog)
        notes=self.call("run","--scope-id",self.scope,"--idle-seconds","1",rc=4)
        self.assertEqual(notes[-1]["reason"],"auto_advisory_checkpoint_no_longer_current")
        self.assertEqual(self.digest(self.catalog),frozen)
        self.assertIsNone(self.prior_receipt())
        self.assertEqual(self.dbread(self.catalog,"SELECT count(*) FROM effects WHERE receipt_sha256=?",
                                      (receipt,)),[(1,)])
        end=self.status()
        self.assertEqual((end["pending_pins"],end["distinct_behaviors"],end["isolated_active_count"]),(1,2,2))
        self.assertEqual(end["next_step"]["action"],"resolve_blocker")

    def test_actual_underlying_mode_disable_does_not_finish_a_pending_checkpoint(self):
        self.enable()
        self.crash("after")
        frozen=self.digest(self.catalog)
        cp=subprocess.run([str(self.mode),"--state",str(self.state/"mode"),"disable"], env=self.env,
                          cwd=self.root,capture_output=True,text=True,timeout=12)
        self.assertEqual(cp.returncode,0,cp.stderr)
        self.assertFalse(json.loads(cp.stdout)["enabled"])
        action=self.status()["next_step"]
        self.assertEqual((action["action"],action["reason"]),("resolve_blocker","automatic_training_mode_disabled"))
        notes=self.call("run","--scope-id",self.scope,"--idle-seconds","1",rc=4)
        self.assertEqual(notes[-1]["reason"],"automatic_training_mode_disabled")
        self.assertEqual((self.status()["pending_pins"],self.status()["distinct_behaviors"]),(1,2))
        self.assertEqual(self.digest(self.catalog),frozen)


if __name__=="__main__":
    unittest.main()

