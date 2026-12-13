"""Read-only per-seat checkpoints from the actual owner-local IEH user entry."""
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

PACKAGE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PACKAGE/"tests"))
from test_ieh_frontend_dashboard import Harness, GOAL_ID, CURRENT_REPLY, OLDER_REPLY, READY
from test_ieh_continuity_workbench import configure,plan_file,wait_gate
from ieh_frontend import Frontend,Sources
from ieh_parent6_external_status import DB_NAME
from ieh_parent6_external_state import Parent6ExternalState
from ieh_parent6_status import EVIDENCE_TTL_MS


def pivot(frame, seat=1):
    return frame["seats"][seat-1]["external"]["checkpoint"]


def actual_op(h, seat=1):
    db=Parent6ExternalState(h.t.state/DB_NAME,read_only=True)
    view=db.read_view(GOAL_ID,project_id=h.t.project)
    return next(w["operation"] for w in view["workers"] if w["seat"]==seat)


class CheckpointTests(unittest.TestCase):
    def harness(self, seats=(1,)):
        h=Harness(goal_seats=seats)
        self.addCleanup(h.close)
        return h

    def latest(self,h,options=()):
        data=h.t._json(h.t._call([PACKAGE/"bin/ieh-workspace","open",*h.read_options(workspace=True),*options,"--snapshot"]))
        self.assertEqual(data["workspace"]["seat_checkpoint_schema"],"ieh.frontend.seat-checkpoint/v1")
        return data

    def at(self,h,now, **config):
        src=Sources(h.t.state,GOAL_ID,h.t.project,**config)
        app=Frontend(src,clock_ms=lambda:now)
        with patch.dict(os.environ,h.t.env,clear=True):
            return app.snapshot(app.viewer())

    def test_actual_cli_uses_exact_queue_claim_start_and_settle_anchors_without_chat_activity(self):
        h=self.harness()
        h.attach_feed() # any working claim in the approved conversation still cannot start this operation.
        before=h.t._private_snapshot(h.t.state)
        frame=self.latest(h)
        queue=pivot(frame)
        self.assertEqual(queue["phase"],"queued")
        self.assertEqual((queue["round"],queue["since_ms"]),("1",actual_op(h)["authorized_at_ms"]))
        self.assertIsNone(frame["seats"][0]["external"]["receipt"])
        self.assertEqual(frame["seats"][0]["latest_reply"]["text"],CURRENT_REPLY)
        self.assertNotIn(OLDER_REPLY,json.dumps(frame,ensure_ascii=False))
        self.assertEqual(pivot(frame,2)["phase"],"waiting_grant")
        self.assertEqual(pivot(frame,6)["phase"],"parent")
        self.assertEqual(h.t._private_snapshot(h.t.state),before)

        op=h.t._claim(1,number=1)
        claim=pivot(self.latest(h))
        t=actual_op(h)
        self.assertEqual((claim["phase"],claim["since_ms"]),("claimed",t["dispatch_attempted_at_ms"]))
        self.assertLessEqual(claim["valid_until_ms"],claim["since_ms"]+15_000)
        live_state=h.t._private_snapshot(h.t.state)
        timeout=pivot(self.at(h,claim["since_ms"]+15_001))
        self.assertEqual((timeout["phase"],timeout["since_ms"]),("reconciling",None))
        self.assertEqual(h.t._private_snapshot(h.t.state),live_state)

        true=h.t._started(op)["operation"]
        snapshot=self.latest(h)
        start=pivot(snapshot)
        self.assertEqual((start["phase"],start["since_ms"],start["round"]),("working",true["started_at_ms"],"1"))
        self.assertEqual(snapshot["seats"][0]["external"]["receipt"]["kind"],"STARTED")
        self.assertLessEqual(start["valid_until_ms"],true["started_at_ms"]+EVIDENCE_TTL_MS)
        past=self.at(h,true["started_at_ms"]+EVIDENCE_TTL_MS+1)
        self.assertEqual(pivot(past)["phase"],"stale_receipt")
        self.assertIsNone(pivot(past)["since_ms"])

        terminal=h.t._submit(op,READY)
        self.assertEqual(terminal["verdict"],"MET")
        done=self.latest(h)
        self.assertEqual((pivot(done)["phase"],pivot(done)["since_ms"]),("completed",None))
        self.assertEqual(done["workspace"]["goal"]["phase"],"active")
        self.assertEqual(pivot(self.at(h,terminal["operation"]["terminal_at_ms"]+EVIDENCE_TTL_MS+1))["phase"],
                         "waiting_successor")

    def test_disconnection_wrong_binding_and_withdrawal_fail_closed(self):
        h=self.harness()
        op=h.t._claim(1,number=1)
        h.t._started(op)
        self.assertEqual(pivot(self.latest(h))["phase"],"working")
        real=h.t.state/"ieh-parent6-external.sqlite3"
        temp=real.with_suffix(".anonymous-cache")
        os.replace(real,temp)
        try:
            raw=h.snapshot()
            self.assertEqual(pivot(raw),{"phase":"source_unavailable","since_ms":None,"valid_until_ms":None,"round":None})
            self.assertFalse(any(s["state"]=="working" for s in raw["seats"]))
        finally:
            os.replace(temp,real)
        self.assertEqual(pivot(h.snapshot("--goal-id","2"*64))["phase"],"source_unavailable")
        h.t._parent("revoke","--seat",1)
        revoked=pivot(self.latest(h))
        self.assertEqual((revoked["phase"],revoked["round"],revoked["since_ms"]),("waiting_grant",None,None))
        h.t._parent("pause")
        paused=h.snapshot()
        self.assertEqual(pivot(paused)["phase"],"paused")
        self.assertIsNone(pivot(paused)["since_ms"])

    def test_pinned_material_block_is_not_plan_approval_or_a_clock_and_zero_does_not_write(self):
        h=self.harness()
        op=h.t._claim(1,number=1); h.t._started(op)
        h.t._submit(op,READY)
        binding=plan_file(h,"materials-gate-fixture.json",[(1,[wait_gate("waiting_material")])])
        configure(h,binding)
        before=h.t._private_snapshot(h.t.state)
        p=self.latest(h)
        self.assertEqual((p["workspace"]["goal_continuity"]["state"],pivot(p)["phase"]),("waiting_material","waiting_material"))
        self.assertIsNone(pivot(p)["since_ms"])
        self.assertEqual((p["workspace"]["plan_phase"],p["workspace"]["training_phase"]),("unknown","unknown"))
        cam=h.t._chat0("0 进度")
        self.assertEqual(cam["kind"],"progress")
        self.assertNotIn("审片",cam["summary"])
        self.assertEqual(h.t._chat0("0 重新派工")["kind"],"chat")
        self.assertEqual(h.t._private_snapshot(h.t.state),before)
        raw=json.dumps(p,ensure_ascii=False)
        for secret in (str(h.t.state),h.t.owner,op["operation_id"],str(binding[0])):
            self.assertNotIn(secret,raw)


if __name__=="__main__":
    unittest.main(verbosity=2)
