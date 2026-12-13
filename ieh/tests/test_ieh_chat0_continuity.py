"""Chat 0 continuity is a read-only formatter for the exact current Goal."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_ieh_frontend_dashboard import Harness, GOAL, GOAL_ID, PACKAGE
from test_ieh_continuity_workbench import NEW_RESULT, driver, plan_file, successor, terminal_initial
from ieh_continuity_qaharness import work_round
from ieh_parent6_chat0 import _read_external_current, route_chat0
from ieh_parent6_status import EVIDENCE_TTL_MS


TOOL = "ieh_chat0_status"
CHAT = PACKAGE/"bin/ieh-chat0"


class Chat0Continuity(unittest.TestCase):
    def create(self):
        h=Harness(goal_seats=(1,))
        self.addCleanup(h.close)
        return h

    def query(self,h,*,project=None):
        return h.t._json(h.t._call([CHAT,"--text","0 进度","--goal-id",GOAL_ID,"--external-state",
                                     h.t.state,"--external-project-id",project or h.t.project]))["summary"]

    def mcp(self,h):
        requests=[
            {"id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25"}},
            {"id":2,"method":"tools/list"},
            {"id":3,"method":"tools/call","params":{"name":TOOL,"arguments":{}}},
            {"id":4,"method":"tools/call","params":{"name":TOOL,"arguments":{"wake":True}}},
        ]
        stdin="".join(json.dumps({"jsonrpc":"2.0",**r})+"\n" for r in requests)
        env={**h.t.env,"IEH_CHAT0_GOAL_ID":GOAL_ID,"IEH_CHAT0_EXTERNAL_STATE":str(h.t.state),
             "IEH_CHAT0_EXTERNAL_PROJECT_ID":h.t.project}
        proc=subprocess.run([sys.executable,"-I","-B",str(PACKAGE/"server/ieh_main.py"),"mcp-stdio"],
                            cwd=h.t.cwd,env=env,input=stdin,text=True,capture_output=True,check=True,timeout=8)
        self.assertNotIn(h.t.owner,proc.stdout+proc.stderr)
        responses=[json.loads(line) for line in proc.stdout.splitlines()]
        tools={t["name"]:t for t in responses[1]["result"]["tools"]}
        self.assertTrue(tools[TOOL]["annotations"]["readOnlyHint"])
        self.assertEqual(tools[TOOL]["inputSchema"],{"type":"object","properties":{},"additionalProperties":False})
        self.assertEqual(responses[3]["error"]["message"],"invalid_tool_arguments")
        return json.loads(responses[2]["result"]["content"][0]["text"])["summary"]

    def test_real_continuity_queue_wait_start_expiry_terminal_no_writes_in_chat_or_mcp(self):
        h=self.create()
        predecessor=terminal_initial(h)
        binding=plan_file(h,"authorized-by-anonymous-test.json",[(1,[successor()])])
        result=driver(h,binding,tick=True)
        self.assertEqual(len(result["offers"]),1)
        op=result["offers"][0]["operation_id"]
        self.assertNotEqual(op,predecessor)
        before=h.t._private_snapshot(h.t.state)
        queue=self.query(h)
        self.assertIn("第 2 轮已排队但未开工（续做故障）",queue)
        self.assertNotIn("号工作中",queue)
        self.assertEqual(self.mcp(h),queue)
        self.assertEqual(h.t._private_snapshot(h.t.state),before)
        self.assertNotIn(op,queue)
        self.assertNotIn(str(h.t.state),queue)
        self.assertNotIn(GOAL.strip(),queue)

        with work_round(h,2,expected=op) as worker:
            worker.expect("claim")
            waiting=self.query(h)
            self.assertIn("等待原操作对账，当前未确认运行",waiting)
            self.assertNotIn("号工作中",waiting)
            worker.start()
            held=h.t._private_snapshot(h.t.state)
            fresh=self.query(h)
            self.assertIn("1 号工作中（第 2 轮开工，外置回执）",fresh)
            self.assertEqual(h.t._private_snapshot(h.t.state),held)
            future=time.time_ns()//1_000_000+EVIDENCE_TTL_MS+1000
            with patch.dict(os.environ,h.t.env,clear=True):
                # Same real receipt, projected using an explicit expiry clock.
                old=route_chat0("0 进度",goal_id=GOAL_ID,now_ms=future,
                                load_status=lambda goal:_read_external_current(h.t.state,h.t.project,goal,now_ms=future))
            self.assertIn("第 2 轮开工回执已过期",old["summary"])
            self.assertNotIn("号工作中",old["summary"])
            self.assertEqual(h.t._private_snapshot(h.t.state),held)
            self.assertEqual(worker.submit(payload=NEW_RESULT)["verdict"],"MET")
        self.assertIn("尚无获准的下一轮",self.query(h))
        self.assertNotIn("号工作中",self.query(h,project="0"*64))

    def test_control_chat_never_calls_a_reader_or_follows_a_worker_message(self):
        read=[]
        def load(goal):
            read.append(goal)
            raise AssertionError("non-progress chat must not load any work state")
        for text in ("0 进度，然后重新派工","0 今天好","0 重启原工位","01 进度"):
            answer=route_chat0(text,goal_id=GOAL_ID,load_status=load)
            self.assertNotEqual(answer["kind"],"progress")
        self.assertEqual(read,[])
        h=self.create()
        from ieh_parent6_external_status import read_external_status
        now=time.time_ns()//1_000_000
        with patch.dict(os.environ,h.t.env,clear=True):
            frame=read_external_status(h.t.state,GOAL_ID,project_id=h.t.project,now_ms=now)
        frame["continuity"]={"state":"queued","text":"bad-untrusted-injected-status","seat":1}
        got=route_chat0("0 状态",goal_id=GOAL_ID,now_ms=now,load_status=lambda _:frame)
        self.assertNotIn("bad-untrusted-injected-status",got["summary"])
        self.assertNotIn("续做证据",got["summary"])

    def test_source_disconnect_uses_no_alternate_goal_or_queued_phrase(self):
        h=self.create()
        self.assertIn("已排队但未开工",self.query(h))
        db=h.t.state/"ieh-parent6-external.sqlite3"
        absent=h.t.state/"anonymous-absent.sqlite3"
        os.replace(db,absent)
        try:
            out=self.query(h)
            self.assertIn("无法确认",out)
            self.assertNotIn("续做证据",out)
            self.assertNotIn("号工作中",out)
        finally:
            os.replace(absent,db)


if __name__=="__main__":
    unittest.main()
