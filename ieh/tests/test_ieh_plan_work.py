"""Black-box external Plan: real private Goal and worker; anonymous Chat relay."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

PACKAGE = Path(__file__).resolve().parents[1]
GOAL_TEXT = "匿名可编辑计划：只核验交割说明、统计整数"
ROOM = "anon-plan-room"
OWNER = "anon-plan-owner"
LABEL = "实施这版（当前会话）"
DECLINE = "暂不实施"


class ExternalPlanWorkTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="ieh-anonymous-plan-worker-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home, self.goal_dir, self.creds, self.catalog = (
            self.root / n for n in ("home", "goal", "auth", "catalog"))
        for d in (self.home, self.goal_dir, self.creds, self.catalog):
            d.mkdir(mode=0o700)
        self.plan = self.root / "plan"
        self.db = self.goal_dir/"ieh-parent6-external.sqlite3"
        self.env = {**os.environ, "HOME": str(self.home)}
        self.cap = secrets.token_hex(32)
        self.parent = self.private(self.creds/"parent", secrets.token_hex(32))
        self.rules = self.private(self.creds/"rules", json.dumps({
            "schema":"ieh.parent6-external-rules/v1", "artifacts":["proof.md"],
            "checks":[{"id":"bounded-task","artifact":"proof.md","kind":"text-contains","value":"ok"}]}))
        self.note = self.private(self.catalog/"candidate.md", "# Candidate\n已记录 rollback\n")
        self.spec = self.private(self.catalog/"checklist.txt", "screenshot not required\n")
        self.base_recipe = {"title":"核对匿名候选", "objective":"确认交割说明中含回滚步骤，记录其它检查与整数统计",
                            "steps":[{"action":"file-fingerprint","input":"candidate.md"},
                                     {"action":"file-expect-text","input":"candidate.md","value":"changed-for-review"},
                                     {"action":"sum-integers","values":[2,3]}]}
        self.goal = self.cmd("ieh-goal", GOAL_TEXT)["goal_text_sha256"]
        self.goal_proc("setup","--rules",self.rules)
        self.grant, self.ticket, self.op = self.assign(4)
        self.assertEqual(self.goal_proc("claim", grant=self.grant)["status"],"claimed")
        self.assertEqual(self.goal_proc("started","--operation",self.op,grant=self.grant)["status"],"started")

    def private(self, p, value):
        with p.open("w", encoding="utf-8") as f:
            f.write(value)
        p.chmod(0o600)
        return p

    def cmd(self, command, *args, packet=None, cap=None, rc=0, parent_for_plan=None):
        fd, parent = None, None
        try:
            if cap is not None:
                fd, writer = os.pipe()
                try:
                    os.write(writer, cap.encode())
                finally:
                    os.close(writer)
                args = (*args[:2],"--host-fd",str(fd),*args[2:])
            if parent_for_plan is not None:
                parent = os.open(parent_for_plan, os.O_RDONLY)
                args = (*args, "--parent-key-fd", str(parent))
            proc = subprocess.run([str(PACKAGE/"bin"/command),*map(str,args)], env=self.env, cwd=self.root,
                                  input=None if packet is None else json.dumps(packet, ensure_ascii=False),
                                  text=True,capture_output=True, timeout=20,
                                  pass_fds=tuple(i for i in (fd,parent) if i is not None))
        finally:
            for i in (fd,parent):
                if i is not None:
                    os.close(i)
        if rc is not None:
            self.assertEqual(proc.returncode,rc,proc.stdout+proc.stderr)
        self.assertNotIn(self.cap,proc.stdout+proc.stderr)
        return json.loads(proc.stdout)

    def goal_proc(self, command, *args, grant=None):
        args = ("--state",self.goal_dir,*(
            ("--parent-key-file",self.parent) if grant is None else ("--token-file",grant)), command,*args)
        return self.cmd("ieh-parent6-external",*args)

    def assign(self, seat):
        grant=self.creds/("seat"+str(seat)+".json")
        data=self.goal_proc("assign","--seat",seat,"--worker","anonymous-seat"+str(seat),
                            "--binding","anonymous-lane"+str(seat),"--token-out",grant)
        return grant,Path(str(grant)+".claim"),data["operation"]["operation_id"]

    def plan_proc(self, a, *args, packet=None, root=False, rc=0, cap=None, parent=True):
        want = (self.parent if parent is True else parent) if a in ("draft", "revise") else None
        return self.cmd("ieh-plan-work","--plan-state",self.plan,a,*args,packet=packet,
                        cap=(self.cap if cap is None else cap) if root else None,rc=rc,parent_for_plan=want or None)

    def draft(self, body=None, rc=0, seat=4, operation=None, cap=None, parent=True):
        return self.plan_proc("draft","--external-state",self.goal_dir,"--goal-id",self.goal,"--room",ROOM,
                              "--owner",OWNER,"--seat",seat,"--work-operation",operation or self.op,
                              "--catalog-dir",self.catalog,"--input","candidate.md","--input","checklist.txt",
                              packet=self.base_recipe if body is None else body,root=True,rc=rc,cap=cap,parent=parent)

    def test_room_capability_is_not_original_parent6_revision_authority(self):
        self.assertEqual(self.draft(parent=None,rc=4)["reason"], "plan_work_separate_parent6_authority_required")
        wrong = self.private(self.creds/"unrelated-parent",secrets.token_hex(32))
        self.assertEqual(self.draft(parent=wrong,rc=4)["reason"], "parent_authority_denied")
        self.assertFalse(self.plan.exists())
        first=self.draft()
        revision=first["revision_sha256"]
        self.assertEqual(self.plan_proc("revise","--expect",revision,packet=self.base_recipe,root=True,parent=None,rc=4)["reason"],
                         "plan_work_separate_parent6_authority_required")
        status=self.plan_proc("status","--expect",revision)
        self.assertEqual(status["parent6_review"], "bound")

    def offer(self,result,card):
        return {"receipt":{"channel":"chatgpt","room_id":ROOM,"message_id":card,"status":"accepted",
                           "created_at":datetime.now(timezone.utc).isoformat()},
                "sent_question":{"question":result["question"],"options":result["options"]}}

    def owner_choice(self, card, rev, *, who=OWNER, where=ROOM, decline=False, actionable=True):
        return {"revision_sha256":rev, "verified_reply":{"delivery":{"delivery_channel":"chatgpt",
                "room_id":where,"message_id":"answer-" + card + ("-no" if decline else "-yes"),
                "reply_to_message_id":card,"author_id":who},"selection":{"index":1 if decline else 0,
                "label": DECLINE if decline else LABEL},"text":DECLINE if decline else LABEL,
                "current_and_unwithdrawn":actionable}}

    def accepted(self, body=None):
        d=self.draft(body)
        self.plan_proc("register",packet=self.offer(d,"plan-card"),root=True)
        return d,self.plan_proc("approve",packet=self.owner_choice("plan-card",d["revision_sha256"]),root=True)

    def worker(self, op, *, grant=None, ticket=None, rc=0):
        return self.plan_proc("worker-run","--operation",op,"--token-file",grant or self.grant,
                              "--claim-file",ticket or self.ticket,rc=rc)

    def file_state(self,*files):
        return [(p.read_bytes(),p.stat().st_mtime_ns) for p in files]

    def goal_rows(self):
        with closing(sqlite3.connect(self.db.as_uri()+"?mode=ro", uri=True)) as conn:
            return conn.execute("SELECT operation_id, sequence,kind,evidence_sha256 FROM receipts ORDER BY sequence").fetchall()

    def test_edit_show_anonymous_approval_actual_original_worker_once_and_two_way_evidence(self):
        unchanged_inputs=self.file_state(self.note,self.spec)
        pre_approval=self.file_state(self.db)
        self.assertEqual(len(self.goal_rows()),1)
        d=self.draft()
        self.assertEqual(self.plan_proc("show",root=True),d)
        self.plan_proc("register",packet=self.offer(d,"old-card"),root=True)
        new={**self.base_recipe,"objective":"当前修订改查 rollback，新增另一个原工作区文件",
             "steps":[{"action":"file-fingerprint","input":"checklist.txt"},
                      {"action":"file-expect-text","input":"candidate.md","value":"rollback"},
                      {"action":"sum-integers","values":[17,-8,14]}]}
        d2=self.plan_proc("revise","--expect",d["revision_sha256"],packet=new,root=True)
        self.assertNotEqual(d["revision_sha256"],d2["revision_sha256"])
        self.assertNotEqual(d["intent_sha256"],d2["intent_sha256"])
        self.assertIn("17, -8, 14",d2["question"])
        self.assertNotIn("changed-for-review",d2["question"])
        self.plan_proc("approve",packet=self.owner_choice("old-card",d["revision_sha256"]),root=True,rc=4)
        self.plan_proc("register",packet=self.offer(d2,"new-card"),root=True)
        for kwargs in ({"who":"other-owner"},{"where":"other-room"},{"actionable":False}):
            self.plan_proc("approve",packet=self.owner_choice("new-card",d2["revision_sha256"],**kwargs),root=True,rc=4)
        self.assertFalse(self.plan_proc("status")["claim_observed"])
        choice=self.owner_choice("new-card",d2["revision_sha256"])
        with ThreadPoolExecutor(max_workers=2) as callers:
            a,b=[f.result() for f in [callers.submit(self.plan_proc,"approve",packet=choice,root=True) for _ in range(2)]]
        self.assertEqual(a,b)
        self.assertEqual(a["status"],"approved_waiting_original_worker")
        self.assertFalse(a["start_observed"])
        self.assertEqual(pre_approval,self.file_state(self.db))
        self.assertNotEqual(self.op,a["operation_id"])
        self.assertEqual(a["work_operation_id"],self.op)
        with ThreadPoolExecutor(max_workers=2) as callers:
            rs=[f.result() for f in [callers.submit(self.worker,a["operation_id"],rc=None) for _ in range(2)]]
        self.assertEqual(sorted(r["status"] for r in rs),["completed","denied_or_unconfirmed"])
        out=next(r for r in rs if r["status"]=="completed")
        self.assertTrue(out["executed_by_original_worker"])
        self.assertEqual([r["value"] for r in out["result"]],
                         [{"bytes":len(self.spec.read_bytes()),"sha256":hashlib.sha256(self.spec.read_bytes()).hexdigest()},
                          True,23])
        self.assertEqual(out["revision_sha256"],d2["revision_sha256"])
        self.assertEqual(out["receipt_count"],3)
        self.assertEqual(unchanged_inputs,self.file_state(self.note,self.spec))
        self.assertEqual(self.goal_rows()[1:],[(self.op,i,"PROGRESS",h) for i,h in enumerate(out["receipt_sha256"],2)])
        g=self.goal_proc("status",grant=self.grant)
        self.assertEqual([g["goal_status"],g["operation"]["status"],g["operation"]["round"]],["ACTIVE","STARTED",1])
        self.assertFalse(out["woke_workstation"] or out["goal_operation_settled"] or out["native_host_connected"])
        persisted=self.file_state(self.db,*self.plan.iterdir())
        st=self.plan_proc("status","--expect",d2["revision_sha256"])
        self.assertEqual(st["status"],"completed")
        self.assertNotIn("result",st)
        self.assertEqual(persisted,self.file_state(self.db,*self.plan.iterdir()))
        self.plan_proc("status","--expect",d["revision_sha256"],rc=4)

    def test_other_worker_wrong_ticket_and_changed_inputs_cannot_claim(self):
        d,a=self.accepted()
        op=a["operation_id"]
        other_grant, other_ticket, other_op=self.assign(3)
        self.goal_proc("claim",grant=other_grant)
        self.goal_proc("started","--operation",other_op,grant=other_grant)
        self.worker(op,grant=other_grant,ticket=other_ticket,rc=4)
        tampered=json.loads(self.ticket.read_text())
        tampered["claim_ticket"]=secrets.token_hex(32)
        wrong=self.private(self.creds/"wrong.claim",json.dumps(tampered))
        self.worker(op,ticket=wrong,rc=4)
        self.private(self.note,"changed after exact card\n")
        self.assertEqual(self.worker(op,rc=4)["reason"],"plan_work_approved_input_changed_no_execution")
        self.assertEqual(self.plan_proc("status")["receipt_count"],0)
        self.assertFalse((self.plan/"ieh-plan-work-frames.json").exists())

    def test_decline_then_no_run_and_unsafe_recipe_rejected(self):
        for step in ({"action":"shell","command":"false"},
                     {"action":"file-fingerprint","input":"../auth/key.txt"},
                     {"action":"file-fingerprint","input":"https://host/x.txt"},
                     {"action":"sum-integers","values":[True]}):
            self.draft({**self.base_recipe,"steps":[step]},rc=4)
        d,a=self.accepted()
        rejected=self.plan_proc("withdraw",packet=self.owner_choice("plan-card",d["revision_sha256"],decline=True),root=True)
        self.assertEqual(rejected["status"],"withdrawn")
        self.worker(a["operation_id"],rc=4)
        self.assertFalse(self.plan_proc("status")["start_observed"])
        self.assertEqual(len(self.goal_rows()),1)

    def test_false_literal_is_a_real_plan_failed_terminal_but_original_round_remains_open(self):
        d,a=self.accepted()
        out=self.worker(a["operation_id"])
        self.assertEqual(out["status"],"failed")
        self.assertFalse(out["result"][1]["value"])
        self.assertTrue(out["terminal_observed"])
        self.assertEqual(out["receipt_count"],3)
        self.assertEqual(self.goal_proc("status",grant=self.grant)["operation"]["status"],"STARTED")
        other_home = self.root/"other-home"
        other_home.mkdir(mode=0o700)
        self.env["HOME"]=str(other_home)
        self.cmd("ieh-goal","匿名不同目标")
        state=self.plan_proc("status")
        self.assertEqual(state["status"],"reconcile_only")
        self.assertFalse(state["start_observed"] or state["terminal_observed"])
        self.worker(a["operation_id"],rc=4)
        self.assertEqual(len(self.goal_rows()),4)

    def test_loss_between_real_claim_and_start_cannot_be_replayed(self):
        _,a=self.accepted()
        sys.path.insert(0,str(PACKAGE/"server"))
        self.addCleanup(sys.path.remove,str(PACKAGE/"server"))
        import ieh_plan_work as impl
        # A fault-injection only: the real authenticated Goal claim progress
        # commits; a pipe peer was not witnessed, never a fake terminal.
        with patch.dict(os.environ,{"HOME":str(self.home)}), patch.object(
                impl.Pipe,"event",side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                impl.work(self.plan,a["operation_id"],self.grant,self.ticket)
        check=self.plan_proc("status")
        self.assertEqual(check["status"],"reconcile_only")
        self.assertTrue(check["claim_observed"])
        self.assertFalse(check["start_observed"])
        self.assertEqual(check["receipt_count"],1)
        before=self.file_state(self.db,*self.plan.iterdir())
        self.worker(a["operation_id"],rc=4)
        self.assertEqual(before,self.file_state(self.db,*self.plan.iterdir()))

    def test_queued_original_or_copied_review_scope_is_not_authority(self):
        _,_,queued=self.assign(3)
        self.draft(seat=3,operation=queued,rc=4)
        d=self.draft()
        packet=self.offer(d,"tampered-card")
        packet["sent_question"]["question"] += " modify"
        self.plan_proc("register",packet=packet,root=True,rc=4)
        self.assertEqual(self.plan_proc("register",packet=self.offer(d,"auth"),root=True,
                                       cap="1a"*32,rc=4)["reason"],"plan_work_trusted_room_authority_required")
        self.assertFalse(self.plan_proc("status")["claim_observed"])
        copied = self.root/"copied-plan"
        shutil.copytree(self.plan, copied)
        self.plan = copied
        self.assertEqual(self.plan_proc("status",rc=4)["reason"],"plan_work_exact_display_changed")

    def test_revoked_round_or_replaced_same_goal_ledger_never_gives_plan_receipts(self):
        _,a=self.accepted()
        original = self.goal_dir/"original.sqlite3"
        self.db.rename(original)
        shutil.copy2(original,self.db)
        replaced=self.plan_proc("status")
        self.assertEqual(replaced["status"],"reconcile_only")
        self.worker(a["operation_id"],rc=4)
        self.assertEqual(len(self.goal_rows()),1)
        original.replace(self.db)
        self.goal_proc("pause")
        self.assertEqual(self.plan_proc("status")["status"],"reconcile_only")
        self.worker(a["operation_id"],rc=4)
        self.assertEqual(len(self.goal_rows()),1)

    def test_expired_review_cannot_reserve_or_call_original_worker(self):
        d=self.draft()
        self.plan_proc("register",packet=self.offer(d,"expiry-card"),root=True)
        sys.path.insert(0,str(PACKAGE/"server"))
        self.addCleanup(sys.path.remove,str(PACKAGE/"server"))
        import ieh_plan_work as impl
        future=impl.bind.clock_ms()+impl.room.TTL_MS+1000
        with patch.dict(os.environ,{"HOME":str(self.home)}), patch.object(impl.bind,"clock_ms",return_value=future):
            with self.assertRaises(impl.IEHError):
                impl.approve(self.plan,self.cap,self.owner_choice("expiry-card",d["revision_sha256"]))
            s=impl.read_status(self.plan)
            self.assertEqual(s["status"],"expired")
            self.assertNotIn("operation_id",s)
        self.assertEqual(len(self.goal_rows()),1)


if __name__=="__main__":
    unittest.main(verbosity=2)
