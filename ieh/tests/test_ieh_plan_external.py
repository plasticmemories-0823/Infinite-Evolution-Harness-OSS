"""Real offline worker integration for a new anonymous same-room plan."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
from tempfile import TemporaryDirectory
import unittest

PACKAGE = Path(__file__).resolve().parents[1]
BIN = PACKAGE / "bin/ieh-plan-external"
WORK = {"goal_id": "3b"*32, "seat": 4, "work_operation_id": "fe"*16}
FILES = [PACKAGE/"README.md", PACKAGE/"docs/ieh-help.zh-CN.md"]


class ExternalPlanTest(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory(prefix="ieh-external-plan-proof-")
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name).resolve()
        self.state=self.path/"plan"
        self.cap=secrets.token_hex(32)
        self.card=self.run_cli("draft","--room","anonymous-room","--owner","anonymous-owner",
                               "--goal-id",WORK["goal_id"],"--work-operation",WORK["work_operation_id"],"--seat","4")

    def run_cli(self, action, *args, data=None, rc=0, cap=None):
        fd=os.memfd_create("anonymous-plan-operator")
        try:
            os.write(fd,(self.cap if cap is None else cap).encode("ascii"))
            os.lseek(fd,0,os.SEEK_SET)
            p=subprocess.run([str(BIN),"--plan-state",str(self.state),"--host-fd",str(fd),action,*args],
                             input=json.dumps(data) if data is not None else None,cwd=self.path,
                             capture_output=True,text=True,pass_fds=(fd,),timeout=12)
        finally:
            os.close(fd)
        self.assertEqual(p.returncode,rc,p.stdout)
        self.assertNotIn(self.cap,p.stdout+p.stderr)
        return json.loads(p.stdout)

    def packet_card(self, card_id="a-card"):
        return {"receipt":{"channel":"chatgpt","room_id":"anonymous-room","message_id":card_id,
                           "created_at":datetime.now(timezone.utc).isoformat(),"status":"accepted"},
                "sent_question":{"question":self.card["question"],"options":self.card["options"]}}

    def packet_approval(self, *, card_id="a-card", actor="anonymous-owner", room="anonymous-room", work=None):
        return {"verified_reply":{"delivery":{"delivery_channel":"chatgpt","room_id":room,
                                            "message_id":"user-approval","reply_to_message_id":card_id,"author_id":actor},
                                 "selection":{"index":0,"label":self.card["options"][0]},
                                 "text":self.card["options"][0],"current_and_unwithdrawn":True},
                "current_work":WORK if work is None else work,
                "revision_sha256":self.card["revision_sha256"]}

    def host_record(self):
        return self.state/"ieh-plan-external-events.json"

    def test_real_child_runs_once_after_exact_choice_with_dual_receipts(self):
        before=[(f.read_bytes(),f.stat().st_mtime_ns) for f in FILES]
        self.run_cli("register",data=self.packet_card())
        self.assertFalse(self.run_cli("status")["start_observed"])
        self.assertFalse(self.host_record().exists())
        choice=self.packet_approval()
        with ThreadPoolExecutor(max_workers=2) as queue:
            first=queue.submit(self.run_cli,"apply",data=choice)
            second=queue.submit(self.run_cli,"apply",data=choice)
            results=[first.result(),second.result()]
        self.assertEqual(sum(bool(x["start_invoked_now"]) for x in results),1)
        actual=results[0]
        self.assertTrue(all(x["status"]=="completed" and x["start_observed"] is True for x in results))
        self.assertEqual(actual["operation_id"],results[1]["operation_id"])
        self.assertNotEqual(actual["operation_id"],WORK["work_operation_id"])
        self.assertEqual(actual["work_operation_id"],WORK["work_operation_id"])
        self.assertEqual(actual["revision_sha256"],self.card["revision_sha256"])
        self.assertEqual(actual["source"],"external_local_readonly")
        self.assertFalse(actual["native_codex_or_work_proven"])
        self.assertEqual(len(actual["worker_receipt_sha256"]),2)
        self.assertEqual(len(set(actual["worker_receipt_sha256"])),2)
        rows=[{"file":str(f.relative_to(PACKAGE)),"bytes":len(content),
               "sha256":hashlib.sha256(content).hexdigest()} for f,(content,_) in zip(FILES,before)]
        self.assertEqual(actual["checked_files"],rows)
        expected=hashlib.sha256(json.dumps(rows,sort_keys=True,ensure_ascii=True,separators=(",",":")).encode("ascii")).hexdigest()
        self.assertEqual(actual["exact_result"]["artifact_sha256"],expected)
        self.assertEqual(actual["frozen_inputs_sha256"],expected)
        self.assertEqual(before,[(f.read_bytes(),f.stat().st_mtime_ns) for f in FILES])
        persisted=(self.host_record().read_bytes(),self.host_record().stat().st_mtime_ns)
        self.assertEqual(self.run_cli("status")["operation_id"],actual["operation_id"])
        self.assertEqual(persisted,(self.host_record().read_bytes(),self.host_record().stat().st_mtime_ns))

    def test_requires_trusted_current_owner_room_and_work(self):
        self.assertEqual(self.run_cli("register",data=self.packet_card(),cap="1d"*32,rc=4)["reason"],
                         "plan_external_trusted_root_authority_required")
        self.run_cli("register",data=self.packet_card())
        for answer in (self.packet_approval(actor="someone-else"),self.packet_approval(room="other-room"),
                       self.packet_approval(card_id="other-card"),self.packet_approval(work=dict(WORK,seat=5))):
            with self.subTest(answer=answer):
                self.run_cli("apply",data=answer,rc=4)
                self.assertFalse(self.host_record().exists())
                self.assertFalse(self.run_cli("status")["start_observed"])

    def test_revision_changes_even_if_files_are_unchanged_and_old_card_denied(self):
        self.run_cli("register",data=self.packet_card())
        stale=self.packet_approval()
        last=self.card
        self.card=self.run_cli("revise","--expect",self.card["revision_sha256"])
        self.assertNotEqual(last["revision_sha256"],self.card["revision_sha256"])
        self.assertEqual(self.run_cli("apply",data=stale,rc=4)["reason"],"plan_external_live_goal_revision_mismatch")
        self.assertFalse(self.host_record().exists())
        self.run_cli("register",data=self.packet_card("replacement-card"))
        self.assertFalse(self.host_record().exists())
        changed=self.run_cli("apply",data=self.packet_approval(card_id="replacement-card"))
        self.assertEqual(changed["status"],"completed")
        self.assertEqual(changed["revision_sha256"],self.card["revision_sha256"])


if __name__=="__main__":
    unittest.main(verbosity=2)
