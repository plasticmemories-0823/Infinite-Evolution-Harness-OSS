"""One duplex external provider channel. It never spawns, dials or authenticates a model."""
from __future__ import annotations
import os
import select
import sys
import time
from ieh_goal_loop import commit, control, fail, fetch, receipt
from ieh_support import IEHError, canonical, exact, loads

class Stopped(Exception):
    def __init__(self,status): self.status=status

def serve(state,worker):
    initial=control(state,"status")
    if initial["worker"]!=worker or initial["provider"]!="external": fail("worker_not_authorized_for_this_goal")
    inp=sys.stdin.fileno(); out=sys.stdout.fileno()
    os.set_blocking(inp,False); os.set_blocking(out,False)
    buf=bytearray()
    def live():
        v=control(state,"status")
        if v["status"] not in {"queued","waiting_reply"}: raise Stopped(v["status"])
        return v
    def send(obj,allow_stopped=False):
        data=memoryview(canonical(obj)+b"\n")
        deadline=time.monotonic()+2
        while data:
            if not allow_stopped: live()
            if time.monotonic()>=deadline: raise EOFError
            if not select.select([],[out],[],.10)[1]: continue
            try: data=data[os.write(out,data):]
            except BlockingIOError: continue
    def take(first=False):
        until=time.monotonic()+2 if first else None
        while True:
            if not first: live()
            elif time.monotonic()>=until:raise EOFError
            pos=buf.find(b"\n")
            if pos>=0:
                raw=bytes(buf[:pos]);del buf[:pos+1]
                return loads(raw,95000,"invalid_provider_frame")
            if len(buf)>95000:fail("provider_frame_too_large")
            if not select.select([inp],[],[],.1)[0]:continue
            try:raw=os.read(inp,8192)
            except BlockingIOError:continue
            if not raw:raise EOFError
            buf.extend(raw)
    try:
        hello=take(first=True)
        gated=exact(hello,"type","flow") and hello=={"type":"ready","flow":"receipt-gated/v1"}
        if (exact(hello,"type") and hello["type"]=="ready") or gated: recover=None
        elif exact(hello,"type","operation_id") and hello["type"]=="recover" and isinstance(hello["operation_id"],str):recover=hello["operation_id"]
        else:fail("invalid_provider_handshake")
        while True:
            if recover is None:live()
            rec=fetch(state,worker,recover)
            recover=None
            if rec["status"]=="committed":
                send({"type":"receipt","receipt":rec["receipt"]},True)
                return None  # ACK lookup never dispatches a new turn.
            req=rec["request"]
            if rec["status"]=="reconcile_only":
                req=rec["reconciliation"]
                send({"type":"reconcile","operation":req})  # No prompt: consult provider ledger, never redispatch.
            elif req is None:
                send({"type":"stop","status":rec["status"]},True);break
            else:send({"type":"request","request":req})
            incoming=take()
            if (not exact(incoming,"type","operation_id","result") or incoming["type"]!="result" or incoming["operation_id"]!=req["operation_id"]):
                fail("unexpected_provider_operation")
            v=commit(state,worker,req["operation_id"],incoming["result"])
            if rec["status"]=="reconcile_only" or v["status"]=="already_committed":
                send({"type":"receipt","receipt":receipt(state,worker,req["operation_id"])},True)
                return None  # Result-only reconciliation; a separate explicit ready is needed for any new work.
            send({"type":"commit","number":req["number"],"operation_id":req["operation_id"],"status":v["status"]},True)
            if gated and v["status"]=="queued":
                # Wait for the durable consumer to finish the previous receipt before
                # claiming the next round. A crash while acknowledging does not
                # strand the unobserved next turn as in flight.
                follow=take()
                if follow!={"type":"continue","operation_id":req["operation_id"]}:
                    fail("invalid_provider_continue")
            # A legacy ready retains its uninterrupted, immediately streaming behavior.
    except Stopped as e:
        try:send({"type":"stop","status":e.status},True)
        except (EOFError,BrokenPipeError):pass
    except (EOFError,BrokenPipeError):
        pass  # In-flight operation remains claimed; the same ID is required to reconcile.
    except IEHError as e:
        try:send({"type":"error","reason":e.code},True)
        except (EOFError,BrokenPipeError): pass
        return None
    return None
