"""Persistent external-provider goal turns with data-only, owner-frozen verification."""
from __future__ import annotations
import fcntl
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import time
from contextlib import contextmanager
from ieh_loop_witness import artifacts, check_spec, observe
from ieh_support import IEHError, ROOT, canonical, exact, loads, read, sha, small
import ieh_goal_units as units
import ieh_goal_wake as wake
import ieh_goal_auto as auto
import ieh_goal_owned_window as owned_window

SCHEMA="ieh.goal-loop-state/v1"
NAME="ieh-provider-loop.json"
LIMIT=8*1024*1024
TERMINAL={"completed","cancelled","budget_limited"}
BOOT_WAIT="boot_recovery_required"
WORKER=re.compile(r"[a-z][a-z0-9_-]{0,39}\Z")
def fail(code): raise IEHError(code)

def parser(outer):
    top=outer.add_parser("goal-loop",help="Run an owner-defined artifact goal across bounded provider turns")
    verbs=top.add_subparsers(dest="operation",required=True)
    s=verbs.add_parser("start")
    s.add_argument("--spec",type=Path,required=True)
    s.add_argument("--work-units",type=Path,help="Frozen multi-unit plan; requires a trusted external handoff")
    s.add_argument("--require-wake",action="store_true",help="Do not allow a fresh claim before a bound host acknowledgement")
    s.add_argument("--provider",choices=("external","local-reference"),required=True)
    s.add_argument("--worker",help="Pin the approved external worker name (default: external); not identity attestation")
    s.add_argument("--seconds",type=int,required=True)
    s.add_argument("--max-turns",type=int,required=True)
    s.add_argument("--pending",action="store_true",help="Do not start the built-in pure local provider")
    for name in ("status","evidence","pause","resume","cancel","result","run"):
        p=verbs.add_parser(name)
        if name in {"pause","resume","cancel"}:
            p.add_argument("--if-goal");p.add_argument("--if-revision",type=int)
        if name=="resume": p.add_argument("--pending",action="store_true")
    b=verbs.add_parser("block")
    b.add_argument("--if-goal");b.add_argument("--if-revision",type=int)
    b.add_argument("reason",choices=("input","approval","provider_unavailable"))
    c=verbs.add_parser("claim")
    c.add_argument("--worker",required=True)
    c.add_argument("--dispatch-id",help="Exact durable dispatch for a wake-bound Goal")
    c.add_argument("--lease-id",help="Exact reserved operation lease for an automatically continued Goal")
    c.add_argument("--recover",metavar="OPERATION_ID",help="Read this already-claimed operation, never claim again")
    chan=verbs.add_parser("channel",help="Serve one approved provider on framed stdio; no model or task is launched")
    chan.add_argument("--worker",required=True)
    ack=verbs.add_parser("receipt",help="Look up a previously committed operation; starts nothing")
    ack.add_argument("operation_id");ack.add_argument("--worker",required=True)
    r=verbs.add_parser("reply")
    r.add_argument("operation_id")
    r.add_argument("--worker",required=True)
    r.add_argument("--result",required=True,help="A bounded result JSON file, or '-' for stdin")
    r.add_argument("--dispatch-id",help="Exact durable dispatch for a wake-bound Goal")
    r.add_argument("--lease-id",help="Exact reserved operation lease for an automatically continued Goal")
    wake.parser(verbs)
    auto.parser(verbs)
    owned_window.parser(verbs)

def stamp(): return int(time.time()*1000)
def ticks(): return int(time.monotonic()*1000)

@contextmanager
def lock(state, name="ieh-provider-loop.lock", block=True, *, create=None, read_only=False):
    directory=state._open_root()
    fd=None
    try:
        if create is None:
            create = name != "ieh-provider-loop.lock"
        if read_only:create=False
        flags = (os.O_RDONLY if read_only else os.O_RDWR) | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
        try:
            fd = os.open(name, flags | (os.O_CREAT if create else 0), 0o600, dir_fd=directory)
        except FileNotFoundError:
            fail("loop_original_state_or_lock_unavailable")
        st=os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_uid!=os.geteuid() or st.st_mode&0o077:
            fail("invalid_loop_lock")
        try: fcntl.flock(fd,fcntl.LOCK_EX|(0 if block else fcntl.LOCK_NB))
        except BlockingIOError: fail("loop_runner_already_active")
        yield directory
    finally:
        if fd is not None: os.close(fd)
        os.close(directory)

def save(dirfd,c,state=None):
    if state is not None:auto.checkpoint(c,state._boot,stamp(),ticks())
    g=c.get("boot_grant")
    if state is not None and type(g) is dict and c["boot"] == state._boot:
        wall=stamp()
        g["max_remaining_ms"]=max(0,min(g["max_remaining_ms"],c["deadline_wall_ms"]-wall,c["deadline_mono_ms"]-ticks()))
        g["last_wall_ms"]=max(g["last_wall_ms"],wall)
    temp=".ieh-provider-loop-"+secrets.token_hex(12)
    c["revision"]=c.get("revision",0)+1
    raw=canonical(c)
    if len(raw)>LIMIT: fail("loop_store_limit")
    try:
        fd=os.open(temp,os.O_EXCL|os.O_CREAT|os.O_WRONLY|os.O_NOFOLLOW,0o600,dir_fd=dirfd)
        with os.fdopen(fd,"wb") as f:
            f.write(raw);f.flush();os.fsync(f.fileno())
        os.replace(temp,NAME,src_dir_fd=dirfd,dst_dir_fd=dirfd)
        os.fsync(dirfd)
    finally:
        try: os.unlink(temp,dir_fd=dirfd)
        except FileNotFoundError: pass

def read_state(state, directory=None):
    if directory is None:
        fd = state._open_root()
        try:
            return read_state(state, directory=fd)
        finally:
            os.close(fd)
    try:
        fd = os.open(NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_nlink != 1
                    or st.st_mode & 0o077 or not 0 < st.st_size <= LIMIT):
                fail("loop_state_missing_or_invalid")
            c = loads(f.read(LIMIT+1), LIMIT, "loop_state_missing_or_invalid")
    except OSError:
        fail("loop_state_missing_or_invalid")
    if c.get("schema") != SCHEMA: fail("loop_state_missing_or_invalid")
    wake.require_scope(c, state, directory)
    return c

def budget(c,state):
    if c["status"] in TERMINAL:return False
    wall=stamp()
    g=c.get("boot_grant")
    same=state._boot==c["boot"]
    if wall>=c["deadline_wall_ms"] or (same and ticks()>=c["deadline_mono_ms"]):
        c["status"]="budget_limited";c["reason"]="deadline_or_boot_changed";return True
    if type(g) is dict and wall<g["last_wall_ms"]:
        c["status"]="budget_limited";c["reason"]="boot_wall_clock_rollback";return True
    if same:return False
    if auto.has_boot_scope(c):
        if c["status"] not in {BOOT_WAIT,"paused","blocked"}:
            c["status"]=BOOT_WAIT;c["reason"]="requires_original_auto_boot_authority";return True
        return False
    if type(g) is not dict:
        c["status"]="budget_limited";c["reason"]="deadline_or_boot_changed";return True
    if c["status"] not in {BOOT_WAIT,"paused","blocked"}:
        c["status"]=BOOT_WAIT;c["reason"]="requires_scoped_host_boot_resume";return True
    return False

def _boot_ticket(c,state,ticket):
    if ticket is None:return
    g=c.get("boot_grant")
    if (type(g) is not dict or g.get("grant_id")!=ticket or g.get("revoked") is not False
            or c["boot"]!=state._boot or c["status"] not in {"queued","waiting_reply"}):
        fail("boot_launcher_authority_unavailable")

def next_turn(c):
    return {"id":secrets.token_hex(16),"number":len(c["rounds"])+1,"claimed":False}

def start(state,a):
    if not small(a.seconds,1,86400) or not small(a.max_turns,1,1000): fail("invalid_loop_budget")
    worker=a.worker or ("external" if a.provider=="external" else "local-reference")
    if not WORKER.fullmatch(worker) or (a.provider=="local-reference" and worker!="local-reference"):
        fail("invalid_provider_worker")
    spec=check_spec(loads(read(a.spec,60000,"invalid_loop_spec"),60000,"invalid_loop_spec"))
    plan=None
    if a.work_units is not None:
        if a.provider!="external": fail("goal_work_units_require_trusted_external_provider")
        plan=units.prepare(a.work_units,spec,a.max_turns)
    if a.require_wake and a.provider!="external": fail("goal_wake_requires_external_provider")
    with lock(state, create=True) as d:
        try: os.stat(NAME,dir_fd=d,follow_symlinks=False)
        except FileNotFoundError: pass
        else: fail("loop_exists_use_fresh_private_directory")
        now=stamp()
        c={"schema":SCHEMA,"goal_id":secrets.token_hex(12),"provider":a.provider,"worker":worker,
           "spec":spec,"spec_sha256":sha(canonical(spec)),"status":"queued","reason":"awaiting_provider",
           "boot":state._boot,"created_ms":now,"deadline_wall_ms":now+a.seconds*1000,"deadline_mono_ms":ticks()+a.seconds*1000,
           "max_turns":a.max_turns,"rounds":[],"previous":{},"feedback":observe(spec,{}),"current":None}
        if plan is not None:c["work_plan"]=plan
        if plan is not None or a.require_wake:wake.anchor_origin(c,d)
        c["current"]=next_turn(c);save(d,c,state)
    if c["provider"]=="local-reference" and not a.pending: return run(state)
    return view(c)

def view(c):
    last=c["rounds"][-1] if c["rounds"] else None
    return {"schema":"ieh.goal-loop-status/v1","goal_id":c["goal_id"],"goal":units.spec(c)["goal"],"provider":c["provider"],
        "worker":c["worker"],"revision":c.get("revision",0),"status":c["status"],"reason":c["reason"],"round":c["current"]["number"] if c["current"] else max(1,len(c["rounds"])),
        "verified_turns":len(c["rounds"]),"passed":c["status"]=="completed","latest":last,
        "operation_id":c["current"]["id"] if c["current"] else None,"claimed":bool(c["current"] and c["current"]["claimed"]),
        "boot_reconcile_only":bool(c.get("boot_uncertain_operation")),
        "created_ms":c["created_ms"],"deadline_wall_ms":c["deadline_wall_ms"],"max_turns":c["max_turns"],"spec_sha256":c["spec_sha256"],
        **units.public(c)}

def public_request(c):
    s=units.spec(c); cur=c["current"]
    return {"schema":"ieh.goal-request/v1","operation_id":cur["id"],"goal_id":c["goal_id"],"number":cur["number"],
        "worker":c["worker"],"goal":s["goal"],"context":s["context"],"artifacts":s["artifacts"],"checks":s["checks"],
        "previous":c["previous"],"feedback":c["feedback"],**units.public(c)}
def fetch(state,worker,recover=None,local=False,boot_ticket=None,start_unclaimed_operation=None,dispatch_id=None,lease_id=None):
    with lock(state) as d:
        c=read_state(state,directory=d)
        if budget(c,state): save(d,c,state)
        _boot_ticket(c,state,boot_ticket)
        if c["worker"]!=worker or (c["provider"]=="local-reference")!=local:
            fail("worker_not_authorized_for_this_goal")
        if recover is not None and not local:
            ack=lookup_receipt(c,recover)
            if ack["status"]=="committed":return {"status":"committed","request":None,"receipt":ack}
        if c["status"] not in {"queued","waiting_reply"}: return {"status":c["status"],"request":None}
        cur=c["current"]
        if start_unclaimed_operation is not None and (cur["claimed"] or cur["id"]!=start_unclaimed_operation):
            fail("goal_boot_watch_checkpoint_changed")
        if local and c.get("boot_uncertain_operation")==cur["id"]:
            return {"status":"reconcile_only","request":None}
        if recover is not None:
            if not cur["claimed"] or recover!=cur["id"]: fail("recovery_id_not_current")
            if local: return {"status":"recovered_existing","request":public_request(c)}
            return {"status":"reconcile_only","request":None,"reconciliation":{"goal_id":c["goal_id"],"operation_id":cur["id"],
                "number":cur["number"],"worker":worker,"action":"lookup_existing_result_only"}}
        if cur["claimed"]: return {"status":"in_flight","request":None}
        auto.gate_worker(c,lease_id,is_reply=False)
        wake.archive_claim(c,state,d,dispatch_id,stamp())
        cur["claimed"]=True;c["status"]="waiting_reply";c["reason"]="awaiting_same_operation_result"
        save(d,c,state)
        wake.require_scope(c,state,d)
        if c.get("external_wake") and budget(c,state):
            save(d,c,state)
            return {"status":c["status"],"request":None}
        return {"status":"claimed","request":public_request(c)}
def lookup_receipt(c,op_id):
    row=next((x for x in c["rounds"] if x["operation_id"]==op_id),None)
    if row is not None:
        return {"status":"committed","operation_id":op_id,"number":row["number"],"passed":row["passed"],
                "response_sha256":row["response_sha256"],"artifact_sha256":row["artifact_sha256"],
                "goal_status":c["status"],"no_dispatch":True}
    cur=c["current"]
    return {"status":"in_flight" if cur and cur["claimed"] and cur["id"]==op_id else "no_committed_receipt",
            "goal_status":c["status"],"no_dispatch":True}

def receipt(state,worker,op_id):
    with lock(state) as d:
        c=read_state(state,directory=d)
        if budget(c,state):save(d,c,state)
        if c["worker"]!=worker or c["provider"]!="external":fail("worker_not_authorized_for_this_goal")
        return lookup_receipt(c,op_id)

def commit(state,worker,op_id,r,local=False,boot_ticket=None,dispatch_id=None,lease_id=None):
    if not exact(r,"reply","artifacts") or type(r["reply"]) is not str or not r["reply"].strip() or len(canonical(r["reply"]))>3200:
        fail("invalid_loop_response")
    payload_sha=sha(canonical(r))
    with lock(state) as d:
        c=read_state(state,directory=d)
        if budget(c,state):save(d,c,state)
        _boot_ticket(c,state,boot_ticket)
        if local and c.get("boot_uncertain_operation")==op_id:
            fail("boot_in_flight_requires_existing_result")
        if c["worker"]!=worker or (c["provider"]=="local-reference")!=local: fail("worker_not_authorized_for_this_goal")
        # Replay is acknowledgement only. A duplicate can never queue, apply or re-count work.
        old=next((x for x in c["rounds"] if x["operation_id"]==op_id),None)
        if old:
            if old["response_sha256"]!=payload_sha: fail("conflicting_reply_to_committed_operation")
            return {"status":"already_committed","number":old["number"],"goal_status":c["status"]}
        cur=c["current"]
        if c["status"]!="waiting_reply" or not cur or cur["id"]!=op_id or not cur["claimed"]:
            fail("operation_not_accepting_results")
        wake.require_result_scope(c,state,dispatch_id,op_id)
        auto.gate_worker(c,lease_id,is_reply=True)
        spec=units.spec(c)
        data=artifacts(r["artifacts"],spec["artifacts"])
        feedback=observe(spec,data)
        obs={"number":cur["number"],"operation_id":op_id,"reply":r["reply"],"passed":feedback["passed"],
            "artifact_sha256":sha(canonical(data)),"response_sha256":payload_sha,"feedback":feedback}
        if c.get("work_plan") is not None: obs["work_unit"]=c["work_plan"]["index"]+1
        auto.complete(c,op_id)
        c["rounds"].append(obs);c["previous"]=data;c["feedback"]=feedback;c["current"]=None
        if c.get("boot_uncertain_operation")==op_id:c.pop("boot_uncertain_operation")
        last_unit=feedback["passed"] and units.record_accepted(c,obs)
        if last_unit: c["status"]="completed";c["reason"]="independent_checks_passed"
        elif len(c["rounds"])>=c["max_turns"]: c["status"]="budget_limited";c["reason"]="turn_limit"
        elif feedback["passed"]:
            c["status"]=units.AWAITING;c["reason"]="work_unit_verified_waiting_for_trusted_host"
            if auto.advance_units(c):units.advance(c,next_turn)
        else: c["status"]="queued";c["reason"]="independent_checks_failed_next_turn_queued";c["current"]=next_turn(c)
        wake.require_scope(c,state,d)
        save(d,c,state);return view(c)

def control(state,op,reason=None,if_goal=None,if_rev=None):
    with lock(state) as d:
        c=read_state(state,directory=d)
        if budget(c,state):save(d,c,state)
        if if_goal is not None or if_rev is not None:
            if if_goal!=c["goal_id"] or type(if_rev) is not int or if_rev!=c.get("revision",0):
                fail("goal_or_revision_has_changed")
        if op in ("status","evidence","result"):
            v=view(c)
            if op=="evidence":v["rounds"]=c["rounds"]
            elif op=="result":
                if not v["passed"]: fail("verified_artifact_not_available")
                v["artifacts"]=c["previous"]
                if c.get("work_plan") is not None: v["accepted_work_units"]=c["work_plan"]["accepted"]
            return v
        if c["status"] in TERMINAL: return view(c)
        if op=="resume":
            if c["boot"]!=state._boot:fail("scoped_boot_launcher_required")
            if c["status"] not in {"paused","blocked"}:return view(c)
            if units.ready(c):
                c["status"]=units.AWAITING;c["reason"]="work_unit_verified_waiting_for_trusted_host"
            else:
                c["status"]="waiting_reply" if c["current"]["claimed"] else "queued"
                c["reason"]="awaiting_same_operation_result" if c["current"]["claimed"] else "awaiting_provider"
        elif op in ("pause","block"):
            c["status"]="paused" if op=="pause" else "blocked";c["reason"]=reason or "owner_paused"
        elif op=="cancel": c["status"]="cancelled";c["reason"]="owner_cancelled";c["current"]=None
        else: fail("invalid_loop_operation")
        save(d,c,state);return view(c)

def _reference_process(state,request,ticket):
    command=[sys.executable,"-I","-B",str(ROOT/"server"/"ieh_loop_reference.py")]
    env={"PATH":"/usr/bin:/bin","LC_ALL":"C"}
    data=canonical(request)
    if ticket is None:
        return subprocess.run(command,input=data,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                              timeout=3,cwd="/",env=env,check=False)
    # The existing state lock serializes this new child launch against revoke
    # and pause. Its output still requires the grant when committing; any child
    # already launched under authority is finite and does not contact a model.
    with lock(state) as d:
        c=read_state(state)
        if budget(c,state):save(d,c,state)
        _boot_ticket(c,state,ticket)
        current=c["current"]
        if not current or not current["claimed"] or current["id"]!=request["operation_id"]:
            fail("boot_launcher_authority_unavailable")
        child=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                               cwd="/",env=env,close_fds=True)
    try:
        out,_=child.communicate(input=data,timeout=3)
    except BaseException:
        if child.poll() is None:child.kill()
        child.communicate(timeout=2)
        raise
    return subprocess.CompletedProcess(command,child.returncode,out)

def run(state,*,boot_ticket=None,start_unclaimed_operation=None):
    if control(state,"status")["provider"]!="local-reference": fail("external_provider_must_claim_requests")
    with lock(state,"ieh-provider-runner.lock",block=False):
        while True:
            v=control(state,"status")
            if v["provider"]!="local-reference": fail("external_provider_must_claim_requests")
            if v["status"] not in {"queued","waiting_reply"}: return v
            # A crashed local runner may recompute only this pure, fixed, side-effect-free provider.
            # External providers must separately reconcile one existing operation before any retry.
            guard_kw={"start_unclaimed_operation":start_unclaimed_operation} if start_unclaimed_operation is not None else {}
            request=fetch(state,v["worker"],v["operation_id"] if v["claimed"] else None,local=True,boot_ticket=boot_ticket,
                          **guard_kw)["request"]
            if request is None:return control(state,"status")
            start_unclaimed_operation=None  # exactly one fresh first claim under the existing runner lease
            try:
                p=_reference_process(state,request,boot_ticket)
                if p.returncode or len(p.stdout)>90000: raise ValueError
                r=loads(p.stdout,90000,"invalid_local_provider_response")
            except IEHError as e:
                if e.code=="boot_launcher_authority_unavailable":raise
                return control(state,"block","provider_unavailable")
            except (OSError,subprocess.TimeoutExpired,ValueError):
                return control(state,"block","provider_unavailable")
            try: commit(state,v["worker"],request["operation_id"],r,local=True,boot_ticket=boot_ticket)
            except IEHError as e:
                if e.code!="operation_not_accepting_results": raise
                return control(state,"status")

def execute(state,a):
    op=a.operation
    if op=="owned-window":return owned_window.execute(state,a)
    if op=="start":return start(state,a)
    if op=="run":return run(state)
    if op=="claim":return fetch(state,a.worker,a.recover,dispatch_id=a.dispatch_id,lease_id=a.lease_id)
    if op.startswith("auto-"):return auto.execute(state,a)
    if op.startswith("wake-"):return wake.execute(state,a)
    if op=="receipt":return receipt(state,a.worker,a.operation_id)
    if op=="channel":
        from ieh_loop_channel import serve
        return serve(state,a.worker)
    if op=="reply":
        raw=sys.stdin.buffer.read(90001) if a.result=="-" else read(Path(a.result),90000,"invalid_loop_response")
        return commit(state,a.worker,a.operation_id,loads(raw,90000,"invalid_loop_response"),dispatch_id=a.dispatch_id,lease_id=a.lease_id)
    v=control(state,op,getattr(a,"reason",None),getattr(a,"if_goal",None),getattr(a,"if_revision",None))
    if op=="resume" and v["provider"]=="local-reference" and not a.pending:return run(state)
    return v
