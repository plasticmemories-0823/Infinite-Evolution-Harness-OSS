"""Black-box high-level workspace startup, local auto-open and exact Plan projection."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_ieh_frontend_dashboard import GOAL, GOAL_ID, Harness, PACKAGE
import test_parent6_external_integration as goal_tests
from ieh_parent6_external_status import DB_NAME, _project_for

WORKSPACE = PACKAGE / "bin/ieh-workspace"


class WorkspaceTests(unittest.TestCase):
    def sandbox(self, saved=True):
        t=goal_tests.ExternalIntegration(methodName="test_failed_round_needs_parent_before_new_work_and_only_parent_acceptance_stops_all")
        t.setUp()
        self.addCleanup(t.doCleanups)
        if saved:
            t._goal_file()
        return t

    def launch(self, t, action, *args, fd=None, env=None):
        argv=[WORKSPACE,action,"--state",t.state,*args]
        if fd is not None:
            argv += ["--parent-key-fd",fd]
        return subprocess.run([str(v) for v in argv],env=env or t.env,cwd=t.cwd,input=b"",
                              capture_output=True,pass_fds=() if fd is None else (fd,),
                              check=False,timeout=10)

    def fake_desktop(self, t, descriptor=None):
        out=t.base/"opening.json"
        binaries=t.base/"private-test-bin"
        binaries.mkdir(mode=0o700)
        identity=(os.fstat(descriptor).st_dev,os.fstat(descriptor).st_ino) if descriptor is not None else None
        path=binaries/"xdg-open"
        path.write_text("""#!/usr/bin/python3 -I
from pathlib import Path
import http.client,json,os,sys
from urllib.parse import urlsplit
u=urlsplit(sys.argv[1])
assert u.scheme=="http" and u.hostname=="127.0.0.1" and u.path=="/" and not u.query
assert u.fragment.startswith("token=")
p=http.client.HTTPConnection(u.hostname,u.port,timeout=3)
p.request("GET","/api/ieh/seats",headers={"Authorization":"Bearer "+u.fragment[6:]})
r=p.getresponse()
assert r.status==200
d=json.loads(r.read())
seen=[]
for entry in os.listdir("/proc/self/fd"):
    try:
        st=os.fstat(int(entry))
    except OSError:
        continue
    seen.append((st.st_dev,st.st_ino))
dest=Path("""+repr(str(out))+""")
proof={"goal":d["workspace"]["goal"]["text"],"phase":d["workspace"]["goal"]["phase"],
       "seats":[[s["id"],s["state"]] for s in d["seats"]],
       "credential_fd_inherited":"""+repr(identity)+""" in seen,
       "private_env_inherited":"IEH_TEST_PRIVATE_MARKER" in os.environ}
attempt=dest.with_suffix(".attempts")
with attempt.open("a",encoding="ascii") as log:
    print("xdg-open",file=log)
pending=dest.with_suffix(".tmp")
pending.write_text(json.dumps(proof),encoding="utf-8")
os.replace(pending,dest)
p.close()
""",encoding="utf-8")
        path.chmod(0o700)
        env={**t.env,"PATH":str(binaries)+":"+t.env["PATH"],"DISPLAY":":99",
             "IEH_TEST_PRIVATE_MARKER":t.owner}
        return env,out

    def test_high_level_start_opens_once_from_actual_new_active_local_setup_without_inheriting_key(self):
        t=self.sandbox()
        self.assertFalse((t.state/DB_NAME).exists())
        with t._capability_fd(t.owner) as fd:
            env,out=self.fake_desktop(t,fd)
            proc=subprocess.Popen([str(x) for x in [WORKSPACE,"start","--state",t.state,
                     "--parent-key-fd",fd,"--rules",t.rules]],env=env,cwd=t.cwd,
                     pass_fds=(fd,),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        try:
            deadline=time.monotonic()+8
            while time.monotonic()<deadline and not out.exists() and proc.poll() is None:
                time.sleep(.04)
            self.assertIsNone(proc.poll(),"workspace viewer ended before desktop-open proof")
            self.assertTrue(out.exists(),"the real desktop launcher did not reach the anonymous xdg-open and loopback")
            checked=json.loads(out.read_bytes())
            self.assertEqual(checked,{"goal":GOAL,"phase":"active","seats":[[s,"unknown"] for s in range(1,7)],
                "credential_fd_inherited":False,"private_env_inherited":False})
            self.assertTrue((t.state/DB_NAME).is_file())
            view=t._parent("status")
            self.assertTrue(all(w["operation"] is None for w in view["workers"]))
            after=t._private_snapshot(t.state)
            again=t._json(self.launch(t,"open","--expect-goal",GOAL_ID,"--snapshot"))
            self.assertEqual(again["workspace"]["goal"]["phase"],"active")
            self.assertEqual(t._private_snapshot(t.state),after)
            self.assertEqual(out.with_suffix(".attempts").read_text().splitlines(),["xdg-open"])
        finally:
            if proc.poll() is None:
                proc.terminate()
            stdout,stderr=proc.communicate(timeout=4)
        self.assertIn("已请求本机浏览器打开".encode(),stdout)
        self.assertNotIn(t.owner.encode(),stdout+stderr)

    def test_open_is_a_read_only_attachment_no_setup_or_wake_and_headless_mode(self):
        t=self.sandbox()
        t._prepared(seats=(1,))
        before=t._private_snapshot(t.state)
        snap=t._json(self.launch(t,"open","--snapshot"))
        self.assertEqual((snap["workspace"]["goal"]["phase"],snap["seats"][0]["state"]),("active","waiting"))
        self.assertIsNone(snap["seats"][0]["external"]["receipt"])
        self.assertEqual(t._private_snapshot(t.state),before)
        p=subprocess.Popen([str(WORKSPACE),"open","--state",str(t.state)],env=t.env,cwd=t.cwd,
                           stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        try:
            first=p.stdout.readline()
            self.assertIn("未检测到桌面".encode(),first)
            self.assertIn(b"http://127.0.0.1:",p.stdout.readline())
            self.assertEqual(t._private_snapshot(t.state),before)
        finally:
            if p.poll() is None:
                p.terminate()
            p.communicate(timeout=4)

    def test_no_source_wrong_active_scope_or_pending_rule_never_requests_gui(self):
        t=self.sandbox(saved=False)
        env,out=self.fake_desktop(t)
        before=t._private_snapshot(t.state)
        self.assertEqual(self.launch(t,"open",env=env).returncode,4)
        self.assertEqual(t._private_snapshot(t.state),before)
        t._goal_file()
        with t._capability_fd(t.owner) as fd:
            pending=self.launch(t,"start",fd=fd,env=env)
        self.assertEqual(pending.returncode,4)
        self.assertIn("验收规则尚未冻结".encode(),pending.stderr)
        self.assertFalse(out.exists())
        self.assertTrue((t.state/DB_NAME).exists())  # explicit setup stores pending scope only
        held=t._private_snapshot(t.state)
        self.assertEqual(self.launch(t,"open",env=env).returncode,4)
        self.assertEqual(t._private_snapshot(t.state),held)
        with t._capability_fd(t.owner) as fd:
            wrong=self.launch(t,"start","--rules",t.rules,"--expect-goal","0"*64,fd=fd,env=env)
        self.assertEqual(wrong.returncode,4)
        self.assertEqual(t._private_snapshot(t.state),held)
        t._prepared(seats=(1,))
        t._parent("pause")
        paused=t._private_snapshot(t.state)
        self.assertEqual(self.launch(t,"open",env=env).returncode,4)
        self.assertFalse(out.exists())
        self.assertEqual(t._private_snapshot(t.state),paused)

    def test_public_workspace_refuses_a_copied_project_even_if_goal_bytes_match(self):
        t=self.sandbox()
        t._prepared()
        copied=t.base/"copied-lane"
        shutil.copytree(t.state,copied)
        before=t._private_snapshot(copied)
        process=t._call([WORKSPACE,"open","--state",copied,"--snapshot"])
        self.assertEqual(process.returncode,4)
        self.assertEqual(process.stdout,b"")
        self.assertEqual(t._private_snapshot(copied),before)

    def test_explicit_setup_scope_guard_denies_direct_wrong_goal_or_project_without_writes(self):
        t=self.sandbox()
        project=_project_for(t.state,GOAL_ID)
        for fields in (("--expect-goal","0"*64,"--expect-project",project),
                       ("--expect-goal",GOAL_ID,"--expect-project","0"*64)):
            with t._capability_fd(t.owner) as fd:
                command=[sys.executable,"-I","-B",PACKAGE/"server/ieh_workspace_setup.py",
                         "--state",t.state,"--parent-key-fd",fd,"--rules",t.rules,*fields]
                denied=t._json(t._call(command,fds=(fd,)),rc=4)
            self.assertEqual(denied["reason"],"setup_expected_scope_mismatch")
            self.assertFalse((t.state/DB_NAME).exists())

    def test_high_level_cas_refuses_scope_replacement_at_actual_setup_subprocess_boundary(self):
        # Only insert a deterministic writer between preflight and subprocess
        # launch. No result, proof, capability or CLI is simulated.
        script=r"""
import os,subprocess,sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,sys.argv[1])
import ieh_workspace
field,home,state,rules,fd=sys.argv[2:]
home,state=Path(home),Path(state)
go=subprocess.run
def insert_race(argv,**kwargs):
    assert Path(argv[3]).name=="ieh_workspace_setup.py"
    assert "--expect-goal" in argv and "--expect-project" in argv
    if field=="goal":
        os.replace(home/".ieh-goal"/"alternate.txt",home/".ieh-goal"/"goal.txt")
    else:
        os.replace(state,state.with_name("moved-while-opening"))
        state.mkdir(mode=0o700)
    return go(argv,**kwargs)
with patch.object(subprocess,"run",insert_race):
    sys.exit(ieh_workspace.main(["start","--state",str(state),
                                       "--rules",rules,"--parent-key-fd",fd]))
"""
        for field in ("goal","directory"):
            with self.subTest(field=field):
                t=self.sandbox()
                env,out=self.fake_desktop(t)
                if field=="goal":
                    t._file(t.home/".ieh-goal"/"alternate.txt","另一份匿名目标".encode())
                with t._capability_fd(t.owner) as fd:
                    proc=subprocess.run([sys.executable,"-I","-B","-c",script,str(PACKAGE/"server"),
                                         field,str(t.home),str(t.state),str(t.rules),str(fd)],env=env,cwd=t.cwd,
                                        pass_fds=(fd,),capture_output=True,timeout=8,check=False)
                self.assertEqual(proc.returncode,4,(proc.stdout,proc.stderr))
                self.assertFalse(out.exists())
                self.assertFalse((t.state/DB_NAME).exists())
                if field=="directory":
                    self.assertFalse((t.base/"moved-while-opening"/DB_NAME).exists())
                self.assertNotIn(t.owner.encode(),proc.stdout+proc.stderr)

    def test_generic_plan_is_read_exactly_and_only_correct_owner_goal_project_revision(self):
        h=Harness(plan=True)
        self.addCleanup(h.close)
        self.assertEqual(h.snapshot()["workspace"]["plan_phase"],"awaiting_owner_choice")
        self.assertEqual(h.snapshot("--plan-id","f"*64)["workspace"]["plan_phase"],"unknown")
        other=Harness(plan=True)
        self.addCleanup(other.close)
        self.assertNotEqual(h.t.project,other.t.project)
        cross=h.snapshot("--plan-state",other.plan,"--plan-id",other.plan_id)
        self.assertEqual(cross["workspace"]["plan_phase"],"unknown")
        before_goal=h.t._private_snapshot(h.t.state)
        h.approve_plan()
        self.assertEqual(h.t._private_snapshot(h.t.state),before_goal)
        approved=h.snapshot()["workspace"]
        self.assertEqual(approved["plan_phase"],"approved_waiting_original_worker")
        h.complete_plan()
        once={path:h.t._private_snapshot(path) for path in (h.t.state,h.plan)}
        checked=h.snapshot()["workspace"]
        self.assertEqual(checked["plan_phase"],"completed")
        self.assertEqual({path:h.t._private_snapshot(path) for path in once},once)
        h.t._parent("revoke","--seat",5)
        self.assertEqual(h.snapshot()["workspace"]["plan_phase"],"unknown")


if __name__=="__main__":
    unittest.main()
