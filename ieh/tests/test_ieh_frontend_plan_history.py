"""History stays bound under a real new anonymous Goal round at the Workbench entry."""
import json
from pathlib import Path
import sys
import unittest

PACKAGE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PACKAGE/"tests"))
from test_ieh_frontend_dashboard import Harness, GOAL_ID, READY, NOT_READY
from test_ieh_mode_progress_view import actual_plan_windows,read_checkpoint


class PlanHistoryTests(unittest.TestCase):
    def lab(self):
        h=Harness(goal_seats=(5,))
        self.addCleanup(h.close)
        return h

    def workspace(self,h,*args):
        cli=[PACKAGE/"bin/ieh-workspace","open",*h.read_options(workspace=True),*args,"--snapshot"]
        return h.t._json(h.t._call(cli))

    def evidence(self,frame,status,evidence):
        data=frame["workspace"]
        self.assertEqual((data["plan_phase"],data["plan_evidence"]),(status,evidence))

    def setup(self,h):
        h.prepare_plan()
        h.approve_plan()
        return h.plan_worker

    def roll(self,h,old):
        got=h.t._submit(old,NOT_READY)
        self.assertEqual(got["verdict"],"UNMET")
        self.assertIsNone(got["next_operation"])
        nxt=h.t._review(old,got)["operation"]
        self.assertEqual(nxt["round"],2)
        self.assertNotEqual(nxt["operation_id"],old["operation_id"])
        return nxt

    def test_three_anchored_old_receipts_and_actual_new_worker_remain_separate(self):
        h=self.lab(); old=self.setup(h); completed=h.complete_plan()
        self.evidence(self.workspace(h),"completed","terminal")
        offered=self.roll(h,old)
        no_start=self.workspace(h)
        self.evidence(no_start,"completed","historical_terminal")
        self.assertEqual(no_start["seats"][4]["external"]["checkpoint"]["phase"],"queued")
        new=h.t._claim(5,number=2)
        self.assertEqual(offered["operation_id"],new["operation_id"])
        self.assertEqual(new["goal_id"],GOAL_ID)
        claimed=self.workspace(h)
        self.evidence(claimed,"completed","historical_terminal")
        self.assertEqual(claimed["seats"][4]["external"]["checkpoint"]["phase"],"claimed")
        h.t._started(new)
        before=[h.t._private_snapshot(p) for p in (h.t.state,h.plan)]
        current=read_checkpoint(h,3)
        self.assertEqual(current["work_operation_id"],old["operation_id"])
        self.assertEqual(current["receipt_sha256"],completed["receipt_sha256"])
        seen=self.workspace(h)
        self.evidence(seen,"completed","historical_terminal")
        self.evidence(h.snapshot(),"completed","historical_terminal")  # direct user entry
        self.assertEqual(seen["workspace"]["goal"]["phase"],"active")
        q=seen["seats"][4]["external"]
        self.assertEqual((q["checkpoint"]["phase"],q["checkpoint"]["round"],q["receipt"]["kind"]),
                         ("working","2","STARTED"))
        self.assertEqual([h.t._private_snapshot(p) for p in (h.t.state,h.plan)],before)
        public=json.dumps(seen,ensure_ascii=False)
        for sensitive in (str(h.plan),h.t.owner,old["operation_id"],new["operation_id"],*current["receipt_sha256"]):
            self.assertNotIn(sensitive,public)

    def test_wrong_revision_other_project_and_changed_saved_goal_get_no_history(self):
        h=self.lab(); old=self.setup(h); h.complete_plan(); self.roll(h,old)
        self.evidence(self.workspace(h),"completed","historical_terminal")
        self.evidence(self.workspace(h,"--plan-id","f"*64),"unknown",None)
        other=self.lab()  # same saved Goal text, different actual project volume
        self.assertNotEqual(h.t.project,other.t.project)
        self.evidence(self.workspace(other,"--plan-state",h.plan,"--plan-id",h.plan_id),"unknown",None)
        alternate=h.t.base/"separate-anonymous-home"
        alternate.mkdir(mode=0o700)
        h.t.env["HOME"]=str(alternate)
        h.t._json(h.t._call([PACKAGE/"bin/ieh-goal","另一个匿名目标"] ))
        self.evidence(h.snapshot(),"unknown",None)

    def test_revoked_generation_and_reenrolled_worker_cannot_receive_old_plan(self):
        h=self.lab(); old=self.setup(h); h.complete_plan(); self.roll(h,old)
        self.evidence(self.workspace(h),"completed","historical_terminal")
        h.t._parent("revoke","--seat",5)
        self.evidence(self.workspace(h),"unknown",None)
        new_file=h.t.base/"worker-5"/"qa-new-generation.json"
        # Actual rebind with a new grant. A generic "current row is ACTIVE"
        # condition would now expose an old Plan to a different binding.
        reenrolled=h.t._assign(5,file=new_file,worker="fixture-new-worker",binding="fixture-new-binding")
        self.assertEqual(reenrolled["status"],"worker_granted")
        old_truth=read_checkpoint(h,3)
        self.assertEqual(old_truth["work_operation_id"],old["operation_id"])
        self.evidence(self.workspace(h),"unknown",None)

    def test_unclaimed_or_partially_received_plan_never_becomes_historical_terminal(self):
        for more in (False,True):
            with self.subTest(partial=more):
                h=self.lab(); old=self.setup(h)
                if more:
                    with actual_plan_windows(h) as worker:
                        worker.wait("claim")
                        read_checkpoint(h,1)
                    self.evidence(self.workspace(h),"reconcile_only","claim")
                else:
                    read_checkpoint(h,0)
                    self.evidence(self.workspace(h),"approved_waiting_original_worker",None)
                self.roll(h,old)
                q=read_checkpoint(h,1 if more else 0)
                self.assertIs(q["terminal_observed"],False)
                self.evidence(self.workspace(h),"unknown",None)

    def test_unchanged_grant_can_view_historical_failure_without_claiming_success(self):
        h=self.lab()
        old=h.t._claim(5,number=1); h.t._started(old)
        directory=h.t.base/"anonymous-inputs"; directory.mkdir(mode=0o700)
        h.t._file(directory/"literal.txt",b"This test contains only the existing marker.\n")
        draft=h.plan_call("draft","--external-state",h.t.state,"--goal-id",GOAL_ID,
            "--work-operation",old["operation_id"],"--seat",5,"--room","anonymous-room","--owner","anonymous-owner",
            "--catalog-dir",directory,"--input","literal.txt",owner=True,body={
            "title":"匿名只读否定检查","objective":"查找不存在的固定文案",
            "steps":[{"action":"file-expect-text","input":"literal.txt","value":"intentionally-absent"}]})
        h.plan_id=draft["revision_sha256"]; h.plan_draft=draft; h.plan_cid="anonymous-failure-visible-card"
        h.register_plan(); h.approve_plan()
        token=h.t.seats[5]
        done=h.plan_call("worker-run","--operation",h.plan_op,"--token-file",token,
                         "--claim-file",str(token)+".claim")
        self.assertEqual((done["status"],done["receipt_count"]),("failed",3))
        self.evidence(self.workspace(h),"failed","terminal")
        self.assertEqual(h.t._submit(old,READY)["verdict"],"MET") # no successor required for a historical result
        self.evidence(self.workspace(h),"failed","historical_terminal")


if __name__=="__main__":
    unittest.main(verbosity=2)
