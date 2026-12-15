"""Real local frontend/CLI QA. All ledgers and conversation receipts are anonymous."""
from __future__ import annotations

from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import selectors
import subprocess
import sys
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE / "tests"))
sys.path.insert(0, str(PACKAGE / "server"))
import test_parent6_external_integration as external
from test_parent6_external_integration import GOAL, GOAL_ID, NOT_READY, READY
from ieh_frontend import Frontend, Sources, _auto_open
from ieh_seat_feed import SeatFeed, PUBLIC_GOAL, PUBLIC_REPLY, PUBLIC_TURN, WORK_STATE

BIN = PACKAGE / "bin" / "ieh-frontend"
CURRENT_REPLY = "匿名计算结果：1 + 2 = 3。<script>这不是代码</script>"
CURRENT_USER = "经本次匿名测试授权显示：请核对这一项。"
OLDER_REPLY = "QA旧范围，不应进入当前对话。"


class Harness:
    def __init__(self, *, training=False, plan=False, goal_seats=(1,5)):
        t = self.t = external.ExternalIntegration(methodName="test_failed_round_needs_parent_before_new_work_and_only_parent_acceptance_stops_all")
        t.setUp()
        try:
            self.start_scope = t._prepared(seats=goal_seats)
            self.mode = t.base / "training-mode"
            self.plan = t.base / "plan-mode"
            self.binding = t.base / "private-conversation-binding.json"
            self.feed_dir = t.base / "approved-conversation"
            self.training_scope = None
            self.plan_id = None
            self.plan_room_capability = secrets.token_hex(32)
            self.training_auto_options = []
            self.continuity_options = []
            if training:
                self.prepare_training()
            if plan:
                self.prepare_plan()
        except BaseException:
            self.close()
            raise

    def close(self):
        self.t.doCleanups()

    def prepare_training(self):
        self.mode.mkdir(mode=0o700)
        def issue(*args):
            return self.t._json(self.t._call([PACKAGE / "bin/ieh-training-mode", "--state", self.mode, *args]))
        self.training_scope = issue("enable")["scope_id"]
        issue("select", "external-recovery")
        trained = issue("run")
        assert trained["phase"] == "pending_review" and trained["runtime_changed"] is False
        return trained

    def plan_call(self, action, *args, body=None, owner=False):
        argv = [PACKAGE / "bin/ieh-plan-work","--plan-state",self.plan]
        if not argv[0].is_file():
            raise RuntimeError("integrate the sibling generic Plan candidate before Plan browser QA")
        if not owner:
            return self.t._json(self.t._call([*argv,action,*args],body=body))
        with self.t._capability_fd(self.plan_room_capability) as fd:
            cmd = [*argv,"--host-fd",fd,action,*args]
            if action in ("draft", "revise"):
                with self.t._capability_fd(self.t.owner) as parent_fd:
                    return self.t._json(self.t._call([*cmd,"--parent-key-fd",parent_fd],
                                                    fds=(fd,parent_fd),body=body))
            return self.t._json(self.t._call(cmd,fds=(fd,),body=body))

    def prepare_plan(self, *, register=True):
        self.plan_worker=self.t._claim(5,number=1)
        self.t._started(self.plan_worker)
        draft=self.plan_call("draft","--external-state",self.t.state,"--goal-id",GOAL_ID,
                             "--work-operation",self.plan_worker["operation_id"],"--seat",5,
                             "--room","anonymous-room","--owner","anonymous-owner",owner=True,
                             body={"title":"匿名工作台计划","objective":"确切核对只读整数样例",
                                   "steps":[{"action":"sum-integers","values":[2,3,4]}]})
        self.plan_id=draft["revision_sha256"]
        self.plan_draft=draft
        self.plan_cid="anonymous-visible-card"
        return self.register_plan() if register else draft

    def register_plan(self):
        from datetime import datetime,timezone
        draft=self.plan_draft
        return self.plan_call("register",owner=True,
                              body={"receipt":{"channel":"chatgpt","room_id":"anonymous-room",
                                               "message_id":self.plan_cid,"created_at":datetime.now(timezone.utc).isoformat(),
                                               "status":"accepted"},
                                    "sent_question":{"question":draft["question"],"options":draft["options"]}})

    def approve_plan(self):
        label=self.plan_draft["options"][0]
        record = {"revision_sha256":self.plan_id,"verified_reply":{
                     "delivery":{"delivery_channel":"chatgpt","room_id":"anonymous-room","message_id":"anonymous-approved-plan",
                                 "reply_to_message_id":self.plan_cid,"author_id":"anonymous-owner"},
                     "selection":{"index":0,"label":label},"text":label,"current_and_unwithdrawn":True}}
        approved=self.plan_call("approve",owner=True,body=record)
        assert approved["status"]=="approved_waiting_original_worker" and approved["start_observed"] is False
        self.plan_op=approved["operation_id"]
        return approved

    def complete_plan(self):
        token=self.t.seats[5]
        result=self.plan_call("worker-run","--operation",self.plan_op,"--token-file",token,
                              "--claim-file",str(token)+".claim")
        observed=self.plan_call("status","--expect",self.plan_id)
        assert result["status"]==observed["status"]=="completed"
        assert observed["claim_observed"] and observed["start_observed"] and observed["terminal_observed"]
        assert len(observed["receipt_sha256"])==3
        return observed

    def read_options(self, *, workspace=False):
        opts = ["--state", self.t.state,"--conversation-binding",self.binding]
        if not workspace:
            opts += ["--goal-id",GOAL_ID,"--project-id",self.t.project]
        if self.training_scope:
            opts += ["--training-state", self.mode, "--training-scope-id", self.training_scope]
        if self.plan_id:
            opts += ["--plan-state", self.plan, "--plan-id", self.plan_id]
        return opts + self.training_auto_options + self.continuity_options

    def attach_feed(self, *, bound_goal=GOAL, project=None):
        feed = SeatFeed(self.feed_dir, create=True)
        permit = feed.register(1, history=True, share_goal=True, share_user_turns=True)
        feed.emit(1, permit, {"kind":"reply","seq":1,"visibility":PUBLIC_REPLY,"text":OLDER_REPLY})
        feed.emit(1, permit, {"kind":"goal","seq":2,"visibility":PUBLIC_GOAL,"text":bound_goal,
                              "timing":"begin"})
        feed.emit(1, permit, {"kind":"state","seq":3,"state":"working","evidence":WORK_STATE})
        feed.emit(1, permit, {"kind":"user_turn","seq":4,"visibility":PUBLIC_TURN,"text":CURRENT_USER})
        feed.emit(1, permit, {"kind":"reply","seq":5,"visibility":PUBLIC_REPLY,"text":CURRENT_REPLY})
        viewer = feed.viewer()
        binding = {"schema":"ieh.frontend.conversation-binding/v1","goal_id":GOAL_ID,
                   "project_id":project or self.t.project, "feed_dir":str(self.feed_dir),
                   "feed_epoch":feed.revision(viewer).split(".",1)[0],"viewer":viewer}
        self.t._file(self.binding,json.dumps(binding).encode("utf-8"))
        return feed, viewer

    def snapshot(self, *options):
        return self.t._json(self.t._call([BIN, *self.read_options(), *options, "--snapshot"]))

    @contextmanager
    def serve(self, *, auto=True, workspace=False):
        launcher=[PACKAGE/"bin/ieh-workspace","open"] if workspace else [BIN]
        proc = subprocess.Popen([str(v) for v in [*launcher,*self.read_options(workspace=workspace),*([] if auto else ["--no-open"])]],
                     stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=self.t.env,cwd=self.t.cwd,start_new_session=True)
        try:
            state = bytearray()
            with selectors.DefaultSelector() as sel:
                sel.register(proc.stdout,selectors.EVENT_READ)
                end = time.monotonic()+9
                while time.monotonic() < end:
                    if sel.select(.2):
                        chunk = os.read(proc.stdout.fileno(),4096)
                        if not chunk:
                            break
                        state.extend(chunk)
                        match = re.search(rb"http://127\.0\.0\.1:[0-9]+/#token=[A-Za-z0-9_-]{43}",state)
                        if match:
                            yield match[0].decode("ascii"), state.decode("utf-8")
                            return
            raise AssertionError("frontend launch did not publish a loopback address")
        finally:
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate(timeout=3)


def request(url, path="/api/ieh/seats", *, access=True, headers=None, method="GET"):
    parsed = urlsplit(url)
    auth = {"Authorization":"Bearer "+parsed.fragment.removeprefix("token=")} if access else {}
    with _conn(parsed.port) as sock:
        sock.request(method, path, headers={**auth, **(headers or {})})
        response = sock.getresponse()
        return response.status, response.read()


@contextmanager
def _conn(port):
    conn = http.client.HTTPConnection("127.0.0.1",port,timeout=5)
    try:
        yield conn
    finally:
        conn.close()


class DashboardTests(unittest.TestCase):
    def prepare(self, *, training=False):
        h=Harness(training=training)
        self.addCleanup(h.close)
        return h

    def test_desktop_request_is_opt_in_to_launch_cli_and_headless_is_honest(self):
        calls=[]
        def opener(url):
            calls.append(url)
            return True
        safe="http://127.0.0.1:31711/#token=anonymous"
        self.assertEqual(_auto_open(safe,no_open=True,env={"DISPLAY":":99"},opener=opener),"disabled")
        self.assertEqual(_auto_open(safe,env={},opener=opener),"headless")
        self.assertEqual(calls,[])
        self.assertEqual(_auto_open(safe,env={"DISPLAY":":99"},opener=opener),"requested")
        self.assertEqual(calls,[safe])

    def test_ledger_scope_elapsed_waiting_started_completed_and_read_only(self):
        h=self.prepare(training=True)
        before=h.t._private_snapshot(h.t.state)
        data=h.snapshot()
        self.assertEqual((data["workspace"]["goal"]["phase"], data["workspace"]["goal"]["text"]),
                         ("active",GOAL))
        self.assertGreaterEqual(data["workspace"]["goal"]["elapsed_ms"],0)
        self.assertEqual((data["workspace"]["plan_phase"],data["workspace"]["training_phase"]),
                         ("unknown","pending_review"))
        self.assertEqual([row["id"] for row in data["seats"]],[1,2,3,4,5,6])
        self.assertEqual(data["seats"][0]["state"],"waiting")
        self.assertIsNone(data["seats"][0]["external"]["receipt"])
        self.assertEqual(h.t._private_snapshot(h.t.state),before)
        op=h.t._claim(1,number=1)
        self.assertEqual(h.snapshot()["seats"][0]["external"]["note"],"已领取，等待开工回执")
        h.t._started(op)
        fresh=h.snapshot()["seats"][0]
        self.assertEqual((fresh["state"],fresh["external"]["receipt"]["kind"]),("working","STARTED"))
        self.assertIsNone(fresh["model_params"])
        pending=h.t._submit(op,NOT_READY)
        self.assertEqual((pending["verdict"],pending["next_operation"],pending["needs_parent_review"]),
                         ("UNMET",None,True))
        self.assertEqual(h.snapshot()["seats"][0]["state"],"waiting")
        self.assertEqual(h.t._worker(1,"claim")["status"],"needs_parent_review")
        h.t._review(op,pending)
        op2=h.t._claim(1,number=2)
        h.t._started(op2)
        self.assertEqual(h.t._submit(op2,READY)["verdict"],"MET")
        held=h.t._private_snapshot(h.t.state)
        done=h.snapshot()["seats"][0]
        self.assertEqual((done["state"],done["external"]["note"]),("completed","本席本轮验收通过"))
        self.assertEqual(h.t._private_snapshot(h.t.state),held)
        missing=h.snapshot("--project-id","0"*64)
        self.assertEqual(missing["workspace"]["goal"]["phase"],"unknown")
        self.assertIsNone(missing["workspace"]["goal"]["text"])
        self.assertTrue(all(r["state"]=="unknown" for r in missing["seats"]))
        self.assertEqual(h.t._private_snapshot(h.t.state),held)

    def test_stale_started_unknown_but_exact_same_scope_terminal_is_historical(self):
        h=self.prepare()
        op=h.t._claim(1,number=1)
        h.t._started(op)
        other=h.t._claim(5,number=1)
        h.t._started(other)
        h.t._submit(op,READY)
        sources=Sources(h.t.state,GOAL_ID,h.t.project)
        clock=[time.time_ns()//1_000_000]
        frontend=Frontend(sources,clock_ms=lambda:clock[0])
        def snapshot(local):
            # Direct reader sees only this test's anonymous saved Goal and HOME.
            with patch.dict(os.environ,h.t.env,clear=True):
                return local.snapshot(local.viewer())
        fresh=snapshot(frontend)["seats"]
        self.assertEqual((fresh[0]["state"],fresh[4]["state"]),("completed","working"))
        self.assertIsNone(fresh[0]["external"]["last_terminal"])
        before=h.t._private_snapshot(h.t.state)
        clock[0]+=300_000
        expired=snapshot(frontend)["seats"]
        self.assertEqual((expired[0]["state"],expired[4]["state"]),("unknown","unknown"))
        self.assertIsNone(expired[0]["external"]["receipt"])
        self.assertIsNone(expired[4]["external"]["last_terminal"])
        prior=expired[0]["external"]["last_terminal"]
        self.assertEqual(prior,{"kind":"SUCCEEDED","round":"1","source":"external_pull",
                               "at_ms":fresh[0]["external"]["receipt"]["at_ms"],"outcome":"met"})
        self.assertEqual(h.t._private_snapshot(h.t.state),before)
        wrong=Frontend(Sources(h.t.state,GOAL_ID,"0"*64),clock_ms=lambda:clock[0])
        self.assertTrue(all(s["external"]["last_terminal"] is None
                            for s in snapshot(wrong)["seats"]))
        h.t._parent("revoke","--seat",1)
        rows=snapshot(frontend)["seats"]
        self.assertEqual(rows[0]["state"],"unknown")
        self.assertIsNone(rows[0]["external"]["last_terminal"])

    def test_loopback_cors_readonly_scope_and_exact_conversations(self):
        h=self.prepare()
        feed,cap=h.attach_feed()
        before=h.t._private_snapshot(h.t.state)
        baseline=h.t._private_snapshot(h.feed_dir)
        with h.serve() as (url, intro):
            self.assertIn("未检测到桌面",intro)
            self.assertEqual(request(url,access=False)[0],403)
            self.assertEqual(request(url,headers={"Origin":"https://somewhere.invalid"})[0],403)
            self.assertEqual(request(url,headers={"Host":"foreign.invalid"})[0],403)
            self.assertEqual(request(url,method="POST")[0],405)
            self.assertEqual(request(url,path="/api/ieh/seats?token=x")[0],404)
            self.assertEqual(request(url,path="/../../worker-controls/seat5/grant.json")[0],404)
            status,raw=request(url)
            self.assertEqual(status,200)
            self.assertNotIn(cap.encode("ascii"),raw)
            self.assertNotIn(urlsplit(url).fragment.removeprefix("token=").encode("ascii"),raw)
            self.assertNotIn(str(h.t.state).encode("utf-8"),raw)
            d=json.loads(raw)
            self.assertEqual(d["workspace"]["dialogue"],"authorized")
            self.assertEqual([x["text"] for x in d["seats"][0]["conversation"]],
                             [CURRENT_USER,CURRENT_REPLY])
            self.assertEqual(d["seats"][4]["conversation"],[])
            self.assertEqual(h.t._private_snapshot(h.t.state),before)
            self.assertEqual(h.t._private_snapshot(h.feed_dir),baseline)
            feed.rotate_viewer()
            after=json.loads(request(url)[1])
            self.assertEqual(after["workspace"]["dialogue"],"unavailable")
            self.assertTrue(all(row["conversation"]==[] for row in after["seats"]))
        self.assertEqual(h.t._private_snapshot(h.t.state),before)


if __name__=="__main__":
    unittest.main()
