"""Observe real local Plan receipts without forging any event or modifying a producer."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import selectors
import subprocess
import sys
import time
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_ieh_frontend_dashboard import Harness, PACKAGE

# The usual shell launcher execs exactly this main(). This test-only shim
# slows observation at two seams outside locks. The actual worker, verified
# receipts, CLI status and two ledgers remain untouched.
_STAGE_WORKER = r"""
import sys
sys.path.insert(0,sys.argv[1])
import ieh_plan_work as plan
sys.argv = ["ieh-plan-work",*sys.argv[2:]]
netns = plan.recipe.netns
parent_event = plan.Pipe.event
received = 0
def hold(stage):
    print("IEH-QA-WINDOW:"+stage, file=sys.stderr, flush=True)
    if sys.stdin.buffer.read(1) != b"1":
        raise RuntimeError("test ended without resuming the checkpoint")
def after_claim():
    namespace=netns()
    hold("claim")
    return namespace
def after_start(pipe):
    global received
    received += 1
    if received == 2:
        hold("start")
    return parent_event(pipe)
plan.recipe.netns = after_claim
plan.Pipe.event = after_start
raise SystemExit(plan.main())
"""


class ReceiptWindows:
    def __init__(self,h,proc):
        self.h=h
        self.proc=proc
        self.output=bytearray()

    def wait(self,kind):
        expected=("IEH-QA-WINDOW:"+kind+"\n").encode()
        end=time.monotonic()+5
        with selectors.DefaultSelector() as ready:
            ready.register(self.proc.stderr,selectors.EVENT_READ)
            while time.monotonic()<end:
                if b"\n" in self.output:
                    found,remaining=self.output.split(b"\n",1)
                    self.output=bytearray(remaining)
                    if found+b"\n"==expected:
                        return
                    raise AssertionError("unexpected anonymous Plan checkpoint: "+found[:180].decode(errors="replace"))
                if ready.select(.1):
                    got=os.read(self.proc.stderr.fileno(),4096)
                    if not got:
                        break
                    self.output.extend(got)
        raise AssertionError("did not reach the requested actual Plan checkpoint: "+kind)

    def resume(self):
        self.proc.stdin.write(b"1")
        self.proc.stdin.flush()

    def finish(self):
        stdout,stderr=self.proc.communicate(timeout=6)
        result=self.h.t._json(subprocess.CompletedProcess(self.proc.args,self.proc.returncode,stdout,stderr))
        assert result["status"]=="completed" and result["terminal_observed"] is True
        return result


@contextmanager
def actual_plan_windows(h):
    token=h.t.seats[5]
    # Slicer/Qt embeds Python but its sys.executable can be the GUI
    # application. Match bin/ieh-plan-work's python3 under the same PATH.
    command=["/usr/bin/env","python3","-I","-B","-c",_STAGE_WORKER,str(PACKAGE/"server"),
             "--plan-state",str(h.plan),"worker-run","--operation",h.plan_op,
             "--token-file",str(token),"--claim-file",str(token)+".claim"]
    proc=subprocess.Popen(command,env=h.t.env,cwd=h.t.cwd,stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
    try:
        yield ReceiptWindows(h,proc)
    finally:
        if proc.poll() is None:
            proc.terminate()
        try:
            proc.communicate(timeout=4)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate(timeout=4)


def read_checkpoint(h, count):
    status=h.plan_call("status","--expect",h.plan_id)
    assert status["receipt_count"]==count and status["source"]=="external_pull_plan"
    assert status["claim_observed"] is (count>=1)
    assert status["start_observed"] is (count>=2)
    assert status["terminal_observed"] is (count==3)
    return status


class ModeProgressTests(unittest.TestCase):
    def test_exact_plan_visibility_approval_claim_start_and_terminal_are_distinct(self):
        h=Harness()
        self.addCleanup(h.close)
        h.prepare_plan(register=False)
        def snapshot():
            argv=[PACKAGE/"bin/ieh-workspace","open",*h.read_options(workspace=True),"--snapshot"]
            return h.t._json(h.t._call(argv))["workspace"]
        first=snapshot()
        self.assertEqual((first["plan_phase"],first["plan_evidence"]),("awaiting_visible_card",None))
        h.register_plan()
        shown=snapshot()
        self.assertEqual((shown["plan_phase"],shown["plan_evidence"]),("awaiting_owner_choice",None))
        h.approve_plan()
        read_checkpoint(h,0)
        approved=snapshot()
        self.assertEqual((approved["plan_phase"],approved["plan_evidence"]),
                         ("approved_waiting_original_worker",None))
        with actual_plan_windows(h) as windows:
            windows.wait("claim")
            read_checkpoint(h,1)
            claim=snapshot()
            self.assertEqual((claim["plan_phase"],claim["plan_evidence"]),("reconcile_only","claim"))
            windows.resume()
            windows.wait("start")
            before=[h.t._private_snapshot(path) for path in (h.t.state,h.plan)]
            actual=read_checkpoint(h,2)
            self.assertGreater(actual["started_at_ms"],0)
            started=snapshot()
            self.assertEqual((started["plan_phase"],started["plan_evidence"]),("reconcile_only","start"))
            self.assertEqual([h.t._private_snapshot(path) for path in (h.t.state,h.plan)],before)
            windows.resume()
            windows.finish()
        read_checkpoint(h,3)
        finished=snapshot()
        self.assertEqual((finished["plan_phase"],finished["plan_evidence"]),("completed","terminal"))
        self.assertEqual(finished["goal"]["phase"],"active")
        wrong=h.snapshot("--plan-id","f"*64)["workspace"]
        self.assertEqual((wrong["plan_phase"],wrong["plan_evidence"]),("unknown",None))
        h.t._parent("revoke","--seat",5)
        revoked=snapshot()
        self.assertEqual((revoked["plan_phase"],revoked["plan_evidence"]),("unknown",None))


if __name__=="__main__":
    unittest.main()
