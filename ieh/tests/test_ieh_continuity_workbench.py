"""Actual continuity/worker plus the user's read-only workspace command."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_ieh_frontend_dashboard import Harness, PACKAGE, GOAL_ID
import test_parent6_external_integration as goal_tests
from ieh_continuity_qaharness import work_round
from ieh_frontend import Frontend, Sources
from ieh_parent6_status import EVIDENCE_TTL_MS

PLAN = "ieh.parent6-continuity-plan/v1"
NEW_WORK = "qa-check-scope-annotations"
NEW_ACCEPTANCE = {"schema":"ieh.parent6-external-rules/v1","artifacts":["scope-check.json"],
                  "checks":[{"id":"verify-fresh","artifact":"scope-check.json","kind":"json-equals",
                             "pointer":"/scope","value":"new successor"}]}
NEW_RESULT = {"reply":"匿名新工作专属验收","artifacts":{"scope-check.json":'{"scope":"new successor"}'}}
CONTINUITY = PACKAGE/"bin/ieh-parent6-continuity"
WORKSPACE = PACKAGE/"bin/ieh-workspace"
LOCAL_FRONTEND = PACKAGE/"bin/ieh-frontend"


def successor():
    return {"condition":"ready","work":{"schema":"ieh.parent6-successor-work/v1","work_id":NEW_WORK,
            "text":"Audit exact-room annotations and independently confirm the new scope.",
            "acceptance":NEW_ACCEPTANCE}}


def wait_gate(kind):
    return {"condition":kind,"work":None}


def plan_file(h, name, rows):
    path=h.t.base/name
    wire=json.dumps({"schema":PLAN,"goal_id":GOAL_ID,"project_id":h.t.project,"goal_epoch":1,
                     "lanes":[{"seat":seat,"items":items} for seat,items in rows]},
                    sort_keys=True,separators=(",",":")).encode("ascii")
    h.t._file(path,wire)
    return path,hashlib.sha256(wire).hexdigest()


def configure(h, binding):
    path,sha=binding
    h.continuity_options=["--continuity-plan",path,"--continuity-plan-sha256",sha]


def driver(h, binding=None, *, tick=False):
    argv=[CONTINUITY,"--state",h.t.state,"--goal-id",GOAL_ID,"--project-id",h.t.project]
    if binding:
        path,sha=binding
        argv.extend(("--plan",path,"--plan-sha256",sha))
    if tick:
        # This is only the anonymous owner/test driver. Web readers never
        # receive an owner capability and never call tick.
        with h.t._capability_fd(h.t.owner) as fd:
            result=h.t._json(h.t._call([*argv,"--parent-key-fd",fd,"tick"],fds=(fd,)))
    else:
        result=h.t._json(h.t._call([*argv,"status"]))
    assert result["schema"]=="ieh.parent6-continuity/v1" and result["dispatch_performed"] is False
    assert result["native_host_connected"] is False and result["messages_sent"]==0
    return result


def inspect(h, *extra):
    return h.t._json(h.t._call([WORKSPACE,"open",*h.read_options(workspace=True),*extra,"--snapshot"]))


def lane(frame, seat=1):
    return next(row for row in frame["lanes"] if row["seat"]==seat)


def terminal_initial(h, seat=1):
    with work_round(h,1,seat=seat) as worker:
        p=worker.expect("claim")
        worker.start()
        result=worker.submit(met=True)
    assert result["verdict"]=="MET" and result["next"] is None
    return p["id"]


class ContinuityWorkbenchTests(unittest.TestCase):
    def new(self, seats=(1,)):
        h=Harness(goal_seats=seats)
        self.addCleanup(h.close)
        return h

    def test_saved_goal_without_bound_runtime_is_never_running(self):
        t=goal_tests.ExternalIntegration(methodName="test_failed_round_needs_parent_before_new_work_and_only_parent_acceptance_stops_all")
        t.setUp()
        self.addCleanup(t.doCleanups)
        self.assertEqual(t._goal_file()["status"],"saved_pending_backend")
        before=t._private_snapshot(t.state)
        view=t._json(t._call([LOCAL_FRONTEND,"--goal-id",GOAL_ID,"--snapshot"]))
        self.assertEqual(view["workspace"]["goal"]["phase"],"saved")
        self.assertFalse(any(s["state"]=="working" for s in view["seats"]))
        self.assertEqual(before,t._private_snapshot(t.state))

    def test_actual_new_successor_offer_without_worker_is_fault_and_real_start_goes_stale(self):
        h=self.new()
        previous=terminal_initial(h)
        binding=plan_file(h,"approved-continuity-outline.json",[(1,[successor()])])
        configure(h,binding)
        before=h.t._private_snapshot(h.t.state)
        observed=driver(h,binding)
        self.assertEqual(lane(observed)["state"],"ready")
        self.assertFalse(lane(observed)["can_offer"])
        self.assertEqual(inspect(h)["workspace"]["goal_continuity"]["state"],"ready")
        self.assertEqual(before,h.t._private_snapshot(h.t.state))
        acted=driver(h,binding,tick=True)
        self.assertEqual(len(acted["offers"]),1)
        offered=acted["offers"][0]
        self.assertEqual((offered["round"],offered["disposition"],offered["worker_started"]),(2,"created",False))
        self.assertNotEqual(offered["operation_id"],previous)
        stage=inspect(h)
        self.assertEqual(stage["workspace"]["goal"]["phase"],"active")
        self.assertEqual(stage["workspace"]["goal_continuity"]["state"],"fault_unstarted_work")
        self.assertEqual(stage["workspace"]["goal_continuity"]["working_seats"],[])
        self.assertEqual(stage["seats"][0]["state"],"waiting")
        self.assertIsNone(stage["seats"][0]["external"]["receipt"])
        stable=h.t._private_snapshot(h.t.state)
        self.assertEqual(driver(h,binding,tick=True)["offers"],[])
        self.assertEqual(stable,h.t._private_snapshot(h.t.state))

        with work_round(h,2,expected=offered["operation_id"]) as worker:
            claimed=worker.expect("claim")
            self.assertEqual((claimed["after"],claimed["work_id"]),(previous,NEW_WORK))
            claimed_frame=inspect(h)["workspace"]["goal_continuity"]
            self.assertEqual(claimed_frame["state"],"awaiting_reconciliation")
            self.assertEqual(claimed_frame["working_seats"],[])
            up=worker.start()
            self.assertEqual((up["scope"],up["receipt"]),(GOAL_ID,"STARTED"))
            fresh=inspect(h)
            self.assertEqual(fresh["workspace"]["goal_continuity"]["state"],"running")
            self.assertEqual(fresh["workspace"]["goal_continuity"]["working_seats"],[1])
            self.assertEqual(fresh["seats"][0]["external"]["receipt"]["round"],"2")
            expiry=time.time_ns()//1_000_000+EVIDENCE_TTL_MS+1000
            api=Frontend(Sources(h.t.state,GOAL_ID,h.t.project,continuity_plan=binding[0],continuity_plan_sha=binding[1]),
                         clock_ms=lambda: expiry)
            with patch.dict(os.environ,h.t.env,clear=True):
                stale=api.snapshot(api.viewer())
            self.assertEqual(stale["workspace"]["goal_continuity"]["state"],"stale_receipt")
            self.assertEqual(stale["workspace"]["goal_continuity"]["working_seats"],[])
            self.assertEqual(stale["seats"][0]["state"],"unknown")
            done=worker.submit(payload=NEW_RESULT)
            self.assertEqual((done["verdict"],done["next"]),("MET",None))

    def test_wait_gates_are_actual_pinned_policy_states_not_worker_presence(self):
        for gate in ("waiting_approval","waiting_material","waiting_host"):
            with self.subTest(gate=gate):
                h=self.new()
                terminal_initial(h)
                bound=plan_file(h,gate+".json",[(1,[wait_gate(gate)])])
                configure(h,bound)
                before=h.t._private_snapshot(h.t.state)
                raw=driver(h,bound)
                self.assertFalse(raw["plan_parent_verified"])
                self.assertEqual((lane(raw)["state"],lane(raw)["active_work_confirmed"]),(gate,False))
                observed=inspect(h)
                status=observed["workspace"]["goal_continuity"]
                self.assertEqual((status["state"],status["working_seats"]),(gate,[]))
                self.assertFalse(any(r["state"]=="working" for r in observed["seats"]))
                wrong=inspect(h,"--continuity-plan-sha256","0"*64)
                self.assertEqual(wrong["workspace"]["goal_continuity"]["state"],"unconfirmed")
                self.assertEqual(h.t._private_snapshot(h.t.state),before)


if __name__=="__main__":
    unittest.main()
