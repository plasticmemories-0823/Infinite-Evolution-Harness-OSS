"""Anonymous real external worker process for continuity QA; no fabricated receipts."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import selectors
import subprocess
import time

from test_ieh_frontend_dashboard import PACKAGE, GOAL_ID, NOT_READY, READY

# This separate process is the assigned, anonymous pull worker. It invokes the
# production CLI with its one grant, not state-store internals or a fake ledger.
# Gates only give the read-only observers enough time to see the actual steps.
_WORKER = r"""
import hashlib,json,subprocess,sys
from pathlib import Path
script,state,grant,project,goal,round_number,seat,expected=sys.argv[1:]
round_number=int(round_number)
seat=int(seat)
argv=[script,"--state",state,"--token-file",grant]

def run(*args,body=None):
    p=subprocess.run(argv+list(args),input=(None if body is None else json.dumps(body).encode()),
                     capture_output=True,check=True,timeout=12)
    data=json.loads(p.stdout)
    assert (data["schema"],data["source"])==("ieh.parent6-external-cli/v1","external_pull")
    return data

def emit(stage,tag,**details):
    print(json.dumps({"stage":stage,"id":tag,"round":round_number,**details}),flush=True)

got=run("claim","--expect-operation",expected) if expected else run("claim")
r=got["request"]
assert (got["status"],r["goal_id"],r["project_id"],r["seat"],r["round"])==("claimed",goal,project,seat,round_number)
assert not expected or expected==r["operation_id"]
op=r["operation_id"]
work=r.get("work")
emit("claim",op,after=r.get("after_operation_id"),work_id=work.get("work_id") if isinstance(work,dict) else None)
assert sys.stdin.buffer.read(1)==b"s"
# A real bounded job in this worker process. No network or model.
checksum=hashlib.sha256(("qa-continuity-"+str(round_number)).encode()).hexdigest()
ack=run("started","--operation",op)
assert ack["operation"]["last_kind"]=="STARTED" and ack["operation"]["operation_id"]==op
emit("start",op,scope=goal,receipt=ack["operation"]["last_kind"])
assert sys.stdin.buffer.read(1)==b"f"
assert len(checksum)==64
payload=json.loads(sys.stdin.buffer.readline())
done=run("submit","--operation",op,"--result","-",body=payload)
assert done["goal_id"]==goal and done["operation"]["operation_id"]==op
nxt=done.get("next_operation")
emit("terminal",op,source=done["source"],verdict=done["verdict"],
     next=(nxt.get("operation_id") if isinstance(nxt,dict) else None))
"""


class RealWorker:
    def __init__(self,process):
        self.process=process
        self.buf=bytearray()

    def expect(self, stage):
        with selectors.DefaultSelector() as poll:
            poll.register(self.process.stdout,selectors.EVENT_READ)
            end=time.monotonic()+8
            while time.monotonic()<end:
                if b"\n" in self.buf:
                    packet,remain=self.buf.split(b"\n",1)
                    self.buf=bytearray(remain)
                    got=json.loads(packet)
                    if got.get("stage")!=stage:
                        raise AssertionError("unexpected external-worker stage")
                    if stage in ("claim","start") and self.process.poll() is not None:
                        raise AssertionError("the anonymous worker unexpectedly exited")
                    return got
                if poll.select(.15):
                    s=os.read(self.process.stdout.fileno(),8192)
                    if not s:
                        break
                    self.buf.extend(s)
        raise AssertionError("no actual anonymous worker receipt: "+stage)

    def start(self):
        self.process.stdin.write(b"s")
        self.process.stdin.flush()
        return self.expect("start")

    def submit(self, *, met=False, payload=None):
        body=payload if payload is not None else READY if met else NOT_READY
        self.process.stdin.write(b"f"+json.dumps(body).encode("utf-8")+b"\n")
        self.process.stdin.flush()
        reply=self.expect("terminal")
        assert self.process.wait(timeout=5)==0
        return reply


@contextmanager
def work_round(h, number, *, seat=1, worker_bin=None, expected=""):
    args=["/usr/bin/env","python3","-I","-B","-c",_WORKER,
          str(worker_bin or PACKAGE/"bin/ieh-parent6-external"),str(h.t.state),str(h.t.seats[seat]),
          h.t.project,GOAL_ID,str(number),str(seat),expected]
    proc=subprocess.Popen(args,env=h.t.env,cwd=h.t.cwd,stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
    try:
        yield RealWorker(proc)
    finally:
        if proc.poll() is None:
            proc.terminate()
        try:
            proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate(timeout=3)
