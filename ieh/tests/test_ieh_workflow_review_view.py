"""Read-only review on real local CLI ledgers. The anonymous test host is not shipped."""
from contextlib import closing,contextmanager,redirect_stdout
from copy import deepcopy
from io import BytesIO,TextIOWrapper
from pathlib import Path
import json
import os
import sqlite3
import sys
import threading
import unittest
from unittest.mock import patch

PACKAGE=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(PACKAGE/"tests"),str(PACKAGE/"server")]
import test_parent6_external_integration as external
from test_parent6_external_integration import DB, GOAL_ID
from ieh_frontend import Frontend,Sources,main as frontend_entry
from ieh_parent6_chat0 import route_chat0
from ieh_seat_feed import LocalView
from ieh_support import canonical,sha
from ieh_workflow_review import REQUEST_SCHEMA,classify,review_spec_sha256
from ieh_workflow_review_view import ReviewEvidenceSource,SCHEMA,scope_sha256

PRIVATE_UNIT="anonymous-shot-B"
PRIVATE_BODY="anonymous-QA-body-not-for-the-view"
FIELDS={"schema","state","missing_count","affected_count","terminal_receipt_observed"}


def frame(rgb):
    return b"P6\n2 1\n255\n"+bytes(rgb*2)


class ReviewLab:
    """Separate authentic local ledger and trusted, executor-only fixture observer.

    Test frames are anonymous generated pixels. Fixture validators measure the
    bytes, bind the outcome to the exact scope, and read the real parent accept
    from mode=ro SQLite; no reader evaluates or opens user media.
    """
    def __init__(self, *, good=True):
        t=self.t=external.ExternalIntegration(methodName="test_failed_round_needs_parent_before_new_work_and_only_parent_acceptance_stops_all")
        t.setUp()
        self.mu=threading.RLock()
        self.container=[frame([42,17,9]),frame([192,20,16] if good else [42,17,9])]
        self.checks=[{"check_id":"delivery-private-check","criterion_sha256":sha(b"two exact RGB PPM frames"),"units":[]},
                     {"check_id":"motion-private-check","criterion_sha256":sha(b"red diff 100+"),"units":[PRIVATE_UNIT]}]
        self.request=self.body=self.review_set=None
        self.prior_seen=False
        self.read_count=0
        self.verify_count=0
        try:
            t._goal_file()
            candidate=sha(b"".join(self.container))
            spec=review_spec_sha256(self.checks)
            t.rules.unlink()
            t._file(t.rules,canonical({"schema":"ieh.parent6-external-rules/v1","artifacts":["proof.json"],
                     "checks":[{"id":"candidate","artifact":"proof.json","kind":"json-equals",
                                 "pointer":"/candidate_sha256","value":candidate},
                               {"id":"review-spec","artifact":"proof.json","kind":"json-equals",
                                 "pointer":"/review_spec_sha256","value":spec}]}))
            setup=t._parent("setup","--rules",t.rules)
            t.project,t.rules_sha=setup["project_id"],setup["rules_sha256"]
            assigned=t._assign(1)["operation"]["operation_id"]
            claim=t._worker(1,"claim","--expect-operation",assigned)
            if claim["status"]!="claimed" or claim["request"]["operation_id"]!=assigned:
                raise AssertionError("expected actual exact test claim")
            self.op=claim["request"]
            t._started(self.op)
            self.scope={"goal_id":GOAL_ID,"project_id":t.project,"goal_epoch":1,"seat":1,
                        "operation_id":assigned,"round":1,"candidate_sha256":candidate,"review_spec_sha256":spec}
            self.pin=scope_sha256(self.scope)
            self.install()
        except BaseException:
            self.close()
            raise

    def close(self):
        self.t.doCleanups()

    def finding(self, label):
        presentation,changed=self.container
        base={"scope":self.scope,"check_id":f"{label}-private-check","failure_code":None,
              "affected_units":[],"outcome":"pass"}
        if label=="delivery":
            for packet in self.container:
                header,bodies=packet[:11],packet[11:]
                if header!=b"P6\n2 1\n255\n" or len(bodies)!=6:
                    raise AssertionError("bad synthetic fixture delivery")
            return {**base,"evidence_sha256":sha(canonical({"physical_lengths":[len(p) for p in self.container]}))}
        if label!="motion":
            raise AssertionError("unsupported synthetic check")
        delta=abs(changed[11]-presentation[11])
        evidence={"evidence_sha256":sha(canonical({"pixel_red_delta":delta,"paired_sample_sha256":sha(presentation+changed)}))}
        if delta<100:
            return {**base,**evidence,"outcome":"defect","failure_code":"no-visible-motion",
                    "affected_units":[PRIVATE_UNIT]}
        return {**base,**evidence}

    def install(self, items=(), *, submission="unsubmitted", parent=None, prior=False):
        with self.mu:
            self.prior_seen=prior
            self.request=deepcopy({"schema":REQUEST_SCHEMA,"scope":self.scope,"required_checks":self.checks,
                          "evidence":[self.finding(x) for x in items],
                          "prior_failures":[self.finding("motion")] if prior else [],
                          "submission_state":submission,"parent_acceptance":parent})

    def read_current(self, pin):
        with self.mu:
            self.read_count+=1
            return deepcopy(self.request) if pin==self.pin else None

    def verify_independent(self, receipt, *, purpose):
        with self.mu:
            self.verify_count+=1
            label=receipt["check_id"].removesuffix("-private-check")
            return (purpose=="current" or (purpose=="prior" and self.prior_seen)) and receipt==self.finding(label)

    def claimed_parent(self, digest, *, review_set=None):
        return {"scope":self.scope,"kind":"ACCEPTED","parent_seat":6,"receipt_sha256":digest,
                "review_set_sha256":self.review_set if review_set is None else review_set}

    def accepted_digest(self):
        if self.body is None or self.review_set is None:
            return None
        proof=json.loads(self.body["artifacts"]["proof.json"])
        if proof!={"candidate_sha256":self.scope["candidate_sha256"],"review_spec_sha256":self.scope["review_spec_sha256"],
                   "review_set_sha256":self.review_set}:
            return None
        with closing(sqlite3.connect((self.t.state/DB).as_uri()+"?mode=ro",uri=True)) as db:
            row=db.execute("""SELECT g.status,g.goal_epoch,g.acceptance_seat,g.acceptance_operation_id,
                        g.acceptance_receipt_id, x.project_id,x.rules_sha256,r.submission_sha256,r.verdict,
                        e.kind,e.evidence_sha256
                        FROM goals g JOIN ieh_external_goals x USING(goal_id)
                        JOIN ieh_external_results r ON g.goal_id=r.goal_id AND r.operation_id=?
                        LEFT JOIN receipts e ON e.goal_id=g.goal_id AND e.receipt_id=g.acceptance_receipt_id
                          AND e.operation_id=g.acceptance_operation_id WHERE g.goal_id=?""",
                        (self.scope["operation_id"],GOAL_ID)).fetchone()
        sent=sha(canonical(self.body))
        if (row is None or row[:4]!=("ACCEPTED",2,1,self.scope["operation_id"])
                or not isinstance(row[4],str)
                or row[5:]!=(self.t.project,self.t.rules_sha,sent,"MET","SUCCEEDED",sent)):
            return None
        return sha(canonical({"scope":self.scope,"review_set_sha256":self.review_set,"durable_parent_record":row}))

    def verify_parent(self, receipt):
        durable=self.accepted_digest()
        return durable is not None and receipt==self.claimed_parent(durable)

    def source(self):
        return ReviewEvidenceSource(self.read_current,self.verify_independent,self.verify_parent)

    def submit(self):
        self.install(("delivery","motion"))
        checked=classify(self.request,verify_independent=self.verify_independent)
        if checked["decision"]!="await_parent_acceptance":
            raise AssertionError("cannot submit the defective fixture as passed")
        self.review_set=checked["review_set_sha256"]
        self.body={"reply":PRIVATE_BODY,"artifacts":{"proof.json":canonical({
            "candidate_sha256":self.scope["candidate_sha256"],"review_spec_sha256":self.scope["review_spec_sha256"],
            "review_set_sha256":self.review_set}).decode("ascii")}}
        reply=self.t._submit(self.op,self.body)
        if reply["verdict"]!="MET" or reply["submission_sha256"]!=sha(canonical(self.body)):
            raise AssertionError("expected actual local independently evaluated submission")
        self.install(("delivery","motion"),submission="recorded")
        return reply

    def accept(self, *, install=True):
        result=self.t._accept(self.op)
        if (result["status"],result["goal_status"])!=("goal_accepted","ACCEPTED"):
            raise AssertionError("expected actual scoped parent acceptance")
        accepted=self.accepted_digest()
        if not accepted:
            raise AssertionError("could not authenticate the anonymous parent terminal")
        if install:
            self.install(("delivery","motion"),submission="recorded",parent=self.claimed_parent(accepted))
        return accepted

    def frontend(self, *, source=None, pin=None, state=None, goal=GOAL_ID, project=None):
        config=Sources(self.t.state if state is None else state,goal,self.t.project if project is None else project,
                       review_scope_sha256=self.pin if pin is None else pin)
        return Frontend(config,review_source=self.source() if source is None else source)

    def readout(self, **kwargs):
        with patch.dict(os.environ,{"HOME":str(self.t.home)}):
            f=self.frontend(**kwargs)
            return f.review_status()

    def args(self, *, workspace=False):
        return ["--state",self.t.state,"--review-scope-sha256",self.pin,
                *(["--expect-goal",GOAL_ID] if workspace else ["--goal-id",GOAL_ID,"--project-id",self.t.project])]

    @contextmanager
    def serve(self, **kwargs):
        with patch.dict(os.environ,{"HOME":str(self.t.home)}):
            view=self.frontend(**kwargs)
            with LocalView(view,0,interval=1,ping=3) as server:
                thread=threading.Thread(target=server.serve_forever,daemon=True)
                thread.start()
                try:
                    yield f"http://127.0.0.1:{server.server_port}/#token={view.viewer()}"
                finally:
                    server.shutdown()
                    thread.join(timeout=3)


class ReviewViewTests(unittest.TestCase):
    def lab(self, **kwargs):
        lab=ReviewLab(**kwargs)
        self.addCleanup(lab.close)
        return lab

    def assert_view(self, lab, state, *, missing=None, affected=None, **opts):
        got=lab.readout(**opts).wire()
        self.assertEqual(got,{"schema":SCHEMA,"state":state,"missing_count":missing,"affected_count":affected,
                              "terminal_receipt_observed":state=="complete"})
        return got

    def test_shell_entry_works_but_can_never_inject_a_trusted_source(self):
        lab=self.lab()
        before=lab.t._private_snapshot(lab.t.state)
        for command,workspace in ((["ieh-frontend"],False),(["ieh-workspace","open"],True)):
            out=lab.t._json(lab.t._call([PACKAGE/"bin"/command[0],*command[1:],*lab.args(workspace=workspace),"--snapshot"]))
            self.assertEqual(out["workspace"]["review"]["state"],"unconnected")
        ignored=lab.t._call([PACKAGE/"bin/ieh-frontend",*lab.args(),"--snapshot",
                              "--review-request","manual-fake-pass"])
        self.assertEqual(ignored.returncode,2)
        for text in ("0 审片进度","0审片进度","0号，审片的状态？"):
            actual=lab.t._chat0(text)
            self.assertEqual((actual["kind"],actual["summary"]),("progress","审片源未接，无法确认。"))
        self.assertEqual(lab.t._chat0("0 进度")["kind"],"progress")
        self.assertEqual(lab.t._chat0("0 审片进度，然后重新渲染")["kind"],"chat")
        self.assertEqual(lab.t._private_snapshot(lab.t.state),before)

    def test_authorized_host_snapshot_uses_the_actual_frontend_main_and_never_listens(self):
        lab=self.lab()
        lab.submit()
        lab.accept()
        before=lab.t._private_snapshot(lab.t.state)
        with TextIOWrapper(BytesIO(),encoding="utf-8") as capture:
            with patch.dict(os.environ,{"HOME":str(lab.t.home)}), redirect_stdout(capture):
                with patch("ieh_frontend.LocalView",side_effect=AssertionError("snapshot must not listen")):
                    rc=frontend_entry([str(x) for x in [*lab.args(),"--snapshot"]],review_source=lab.source())
            capture.flush()
            data=json.loads(capture.buffer.getvalue())
        self.assertEqual(rc,0)
        self.assertEqual(data["workspace"]["review"]["state"],"complete")
        self.assertEqual(lab.t._private_snapshot(lab.t.state),before)

    def test_missing_vs_real_defect_and_two_reconciliation_reasons(self):
        lab=self.lab(good=False)
        before=lab.t._private_snapshot(lab.t.state)
        self.assert_view(lab,"sample_more",missing=2)
        lab.install(("delivery",))
        self.assert_view(lab,"sample_more",missing=1)
        lab.install(("delivery","motion"))
        self.assert_view(lab,"rework_affected",affected=1)
        lab.install(("delivery","motion"),prior=True)
        self.assert_view(lab,"parent_reconcile")
        lab.install(("delivery","motion"),submission="unknown")
        self.assert_view(lab,"reconcile_submission")
        self.assertEqual(lab.t._private_snapshot(lab.t.state),before)

    def test_forged_check_claim_never_marks_verified_defect_or_pass(self):
        lab=self.lab(good=False)
        lab.install(("delivery","motion"))
        with lab.mu:
            lab.request["evidence"][1]["evidence_sha256"]="9"*64
        self.assert_view(lab,"sample_more",missing=1)
        with lab.mu:
            lab.request["evidence"][1].update(outcome="pass",failure_code=None,affected_units=[])
        self.assert_view(lab,"sample_more",missing=1)

    def test_worker_success_is_not_final_and_real_parent_receipt_must_be_exact(self):
        lab=self.lab()
        lab.submit()
        self.assert_view(lab,"await_parent_acceptance")
        lab.install(("delivery","motion"),submission="recorded",parent=lab.claimed_parent("f"*64))
        self.assert_view(lab,"await_parent_acceptance")
        accepted=lab.accept(install=False)
        self.assert_view(lab,"unverified")  # real parent ledger, wrong claimed receipt
        lab.install(("delivery","motion"),submission="recorded",
                    parent=lab.claimed_parent(accepted,review_set="2"*64))
        self.assert_view(lab,"unverified")  # current ledger alone does not authenticate wrong review set
        lab.install(("delivery","motion"),submission="recorded",parent=lab.claimed_parent(accepted))
        before=lab.t._private_snapshot(lab.t.state)
        self.assert_view(lab,"complete")
        with patch.dict(os.environ,{"HOME":str(lab.t.home)}):
            f=lab.frontend()
            frame=canonical(f.snapshot(f.viewer()))
        for secret in (PRIVATE_BODY,PRIVATE_UNIT,lab.t.owner,str(lab.t.state),lab.pin,accepted,lab.review_set,
                       lab.scope["candidate_sha256"],lab.scope["review_spec_sha256"]):
            self.assertNotIn(secret.encode(),frame)
        self.assertEqual(lab.t._private_snapshot(lab.t.state),before)

    def test_wrong_pin_goal_project_candidate_scope_and_old_epoch_clear(self):
        lab=self.lab()
        lab.install(("delivery","motion"))
        self.assert_view(lab,"await_parent_acceptance")
        read_at=lab.read_count
        self.assert_view(lab,"unverified",project="3"*64)
        self.assert_view(lab,"unverified",goal="4"*64)
        self.assertEqual(lab.read_count,read_at)
        self.assert_view(lab,"unverified",pin="5"*64)
        with lab.mu:
            old=deepcopy(lab.request)
            lab.request["scope"]["candidate_sha256"]="6"*64
        self.assert_view(lab,"unverified")
        with lab.mu:
            lab.request=old
        lab.t._parent("pause")
        self.assert_view(lab,"unverified")
        lab.t._parent("resume")
        self.assert_view(lab,"unverified")

    def test_real_revocation_and_new_binding_do_not_leave_old_review_visible(self):
        lab=self.lab()
        lab.submit()
        self.assert_view(lab,"await_parent_acceptance")
        lab.t._parent("revoke","--seat",1)
        self.assert_view(lab,"unverified")
        replacement=lab.t.base/"worker-1"/"new-grant.json"
        enrolled=lab.t._assign(1,file=replacement,worker="anonymous-review-next-worker",
                              binding="anonymous-review-next-binding")
        self.assertEqual((enrolled["status"],enrolled["operation"],enrolled["scope_requires_parent_review"]),
                         ("worker_granted",None,True))
        self.assertEqual(lab.t._worker(1,"claim")["status"],"no_new_operation")
        self.assert_view(lab,"unverified")

    def test_changes_during_read_and_temporary_source_loss_never_cache_decision(self):
        lab=self.lab()
        lab.install(("delivery","motion"))
        self.assert_view(lab,"await_parent_acceptance")
        second=False
        def lost(pin):
            nonlocal second
            if second:
                return None
            second=True
            return lab.read_current(pin)
        self.assert_view(lab,"unverified",source=ReviewEvidenceSource(lost,lab.verify_independent,lab.verify_parent))
        db=lab.t.state/DB
        moved=db.with_suffix(".aside")
        os.replace(db,moved)
        try:
            self.assert_view(lab,"unverified")
        finally:
            os.replace(moved,db)
        self.assert_view(lab,"await_parent_acceptance")

    def test_zero_explicit_uses_only_same_typed_view_and_never_opens_other_sources(self):
        lab=self.lab(good=False)
        lab.install(("delivery","motion"))
        seen=[]
        def read_review():
            seen.append("review")
            return lab.readout()
        def read_ordinary(_goal):
            seen.append("ordinary")
        def read_training():
            seen.append("training")
        def ask(text,*,goal=GOAL_ID,reader=read_review):
            return route_chat0(text,goal_id=goal,load_status=read_ordinary,
                              load_training_status=read_training,load_review_status=reader)
        before=lab.t._private_snapshot(lab.t.state)
        self.assertEqual(ask("0 审片进度")["summary"],"发现缺陷，局部返工（1 项）。")
        self.assertEqual(seen,["review"])
        self.assertEqual(ask("0 进度")["kind"],"progress")
        self.assertEqual(seen,["review","ordinary"])
        for variant in ("0 审片进度，然后执行渲染","0 审片进度并批准","0 去看审片素材","0 审片评审今天聊聊","01 审片进度"):
            self.assertIn(ask(variant)["kind"],("chat","not_addressed"))
        self.assertEqual(seen,["review","ordinary"])
        fake={"schema":SCHEMA,"state":"complete","missing_count":None,"affected_count":None,
              "terminal_receipt_observed":True}
        self.assertEqual(ask("0 审片进度",reader=lambda:fake)["summary"],"审片源未接，无法确认。")
        self.assertEqual(ask("0 审片进度",goal="1"*64)["summary"],"审片源未接，无法确认。")
        self.assertEqual(lab.t._private_snapshot(lab.t.state),before)


if __name__=="__main__":
    unittest.main(verbosity=2)
