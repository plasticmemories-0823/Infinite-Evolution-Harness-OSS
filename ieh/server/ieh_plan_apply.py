"""Consume one exact locally reviewed Plan with explicit owner authority, never a model or native host."""
from __future__ import annotations

import argparse
from contextlib import contextmanager, suppress
import fcntl
import os
from pathlib import Path
import re
import secrets
import stat
import sys
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parent))
import ieh_goal_loop as goal
from ieh_loop_witness import check_spec
from ieh_modes import State
from ieh_plan_conversation import HANDOFF, NO_RUN, _handoff, _locked, _read, _replay, _require_scope
from ieh_support import IEHError,canonical,exact,issha,loads,sha,small

SCHEMA="ieh.plan-apply/v1"
AUTH="ieh.plan-apply.authority/v1"
CHILD=".ieh-plan-application"
FILE="permit.json"
SPEC="frozen-fixture.json"
RUN="same-context-local-fixture"
WORKER="plan-local-fixture"
OUTPUT="scope-review.json"
ID=re.compile(r"[0-9a-f]{32}")
BOOT=re.compile(r"[0-9a-f-]{36}")
ROUTES=("local-fixture","native-same-chat")
TRANSITIONS=("ready","paused","revoked","reserved")
D_FLAGS=os.O_DIRECTORY|os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC
F_FLAGS=os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK
# Readable, independent fixture answers frozen ahead of application. No repo,
# script from a plan, remote layout, automation, setup or renderer is invoked.
WIDTH_WITNESS={320:296,375:351,768:366,1280:410}

def need(ok,reason):
    if not ok:raise IEHError(reason)

def valid_id(value,pattern=ID):
    return type(value) is str and pattern.fullmatch(value) is not None

def _boot():
    with open("/proc/sys/kernel/random/boot_id",encoding="ascii") as f:value=f.read(80).strip()
    need(valid_id(value,BOOT),"plan_apply_local_boot_unavailable")
    return value

def _dir(fd):
    s=os.fstat(fd)
    need(stat.S_ISDIR(s.st_mode) and s.st_uid==os.geteuid() and stat.S_IMODE(s.st_mode)==0o700,
         "plan_apply_private_scope_required")
    return s

@contextmanager
def journal(plan_fd,*,create=False):
    # Derive exactly one ledger from the Plan directory, not a caller-selected
    # alternate execution store. No ledger entry is created by preview/status.
    if create:
        with suppress(FileExistsError):os.mkdir(CHILD,mode=0o700,dir_fd=plan_fd)
    try:
        fd=os.open(CHILD,D_FLAGS,dir_fd=plan_fd)
    except FileNotFoundError:
        yield None
        return
    try:
        _dir(fd);fcntl.flock(fd,fcntl.LOCK_EX)
        try:yield fd
        finally:fcntl.flock(fd,fcntl.LOCK_UN)  # a dup retains the inode, not this owner gate
    finally:os.close(fd)

def _read_local(d,name,limit=32768,missing=False):
    try:fd=os.open(name,F_FLAGS,dir_fd=d)
    except FileNotFoundError:
        if missing:return None
        raise IEHError("plan_apply_private_record_missing") from None
    with os.fdopen(fd,"rb") as f:
        s=os.fstat(f.fileno())
        need(stat.S_ISREG(s.st_mode) and s.st_uid==os.geteuid() and s.st_nlink==1 and
             stat.S_IMODE(s.st_mode)==0o600 and 0<s.st_size<=limit,"plan_apply_private_record_invalid")
        return loads(f.read(limit+1),limit,"plan_apply_private_record_invalid")

def _write_local(d,name,v):
    tmp=".plan-apply-"+secrets.token_hex(16)+".tmp"
    fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=d)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(canonical(v));f.flush();os.fsync(f.fileno())
        os.replace(tmp,name,src_dir_fd=d,dst_dir_fd=d);os.fsync(d)
    finally:
        with suppress(FileNotFoundError):os.unlink(tmp,dir_fd=d)

def _exact_target(plan_fd,choice):
    doc=_read(plan_fd);_require_scope(doc,choice.conversation)
    replay=_replay(doc);handoff=_handoff(doc,replay,choice.revision)
    need(issha(choice.proposal) and handoff["proposal_id"]==choice.proposal and handoff["schema"]==HANDOFF and
         handoff["status"]=="not_running" and all(handoff[k] is False for k in NO_RUN),
         "plan_apply_proposal_mismatch")
    need(choice.context=="same-chat" and handoff["context_preference"]=="same-chat",
         "plan_apply_exact_same_conversation_required")
    folder=_dir(plan_fd)
    bind={k:handoff[k] for k in ("conversation_id","owner_scope_sha256","plan_id","revision_sha256",
                                 "proposal_id","context_preference","fixture_sha256")}
    bind.update(plan_device=folder.st_dev,plan_inode=folder.st_ino,
                plan_snapshot_sha256=sha(canonical(handoff)),context_kind="synthetic-local-conversation")
    return bind,handoff,replay["answers"]

def _format_content(picked,answers,measure):
    widths=(320,375) if answers["coverage"]=="mobile" else (320,375,768,1280)
    return {"schema":"ieh.plan-applied-fixture/v1","proposal_id":picked["proposal_id"],
            "revision_sha256":picked["revision_sha256"],"same_context":True,
            "coverage":answers["coverage"],"focus":answers["focus"],"synthetic":True,
            "viewport_observations":[{"viewport_px":w,"card_px":measure(w)} for w in widths]}

def fixture_spec(picked,answers):
    witness=encoded_text(_format_content(picked,answers,WIDTH_WITNESS.__getitem__))
    return check_spec(dict(goal="Verify only the already-approved anonymous Plan fixture.",
        context="This route records anonymous card measurements. It never edits a project, contacts a host, or executes plan text.",
        artifacts=[OUTPUT],checks=[dict(id="exact-approved-scope",artifact=OUTPUT,kind="text-equals",value=witness)],
        holdout=[dict(id="no-snippets",artifact=OUTPUT,kind="text-excludes",value="<script>")]))

def encoded_text(data):
    return canonical(data).decode("ascii")

def run_fixture(picked,answers,request):
    # This is computational example data only; never translate plan prose into
    # code or use runtime/network/source files from an output operation.
    need(request["number"]==1 and request["artifacts"]==[OUTPUT],"plan_apply_fixture_operation_unavailable")
    def observe(width):
        columns=1 if width<768 else 2 if width<1280 else 3
        return (width-2*12-(columns-1)*12)//columns
    data=_format_content(picked,answers,observe)
    return {"reply":"Anonymous local fixture produced one verified scope report.", "artifacts":{OUTPUT:encoded_text(data)}}

def _auth(d,scope):
    a=_read_local(d,FILE,missing=True)
    if a is None:return None
    folder=_dir(d)
    need(exact(a,"schema","scope","route","id","phase","boot","written_ms","written_monotonic_ms",
               "expires_ms","expires_monotonic_ms","budget_seconds","starts","goal_id","apply_inode","apply_device") and
         a["schema"]==AUTH and a["scope"]==scope and a["route"]=="local-fixture" and valid_id(a["id"]) and
         a["phase"] in TRANSITIONS and valid_id(a["boot"],BOOT) and small(a["budget_seconds"],1,120) and
         type(a["starts"]) is int and a["starts"] in {0,1} and
         (a["goal_id"] is None or valid_id(a["goal_id"],re.compile(r"[0-9a-f]{24}"))) and
         a["apply_inode"]==folder.st_ino and a["apply_device"]==folder.st_dev,"plan_apply_authority_scope_changed")
    need(all(type(a[k]) is int for k in ("written_ms","written_monotonic_ms","expires_ms","expires_monotonic_ms")) and
         1000<=a["expires_ms"]-a["written_ms"]<=600000 and
         a["expires_ms"]-a["written_ms"]==a["expires_monotonic_ms"]-a["written_monotonic_ms"] and
         ((a["phase"]=="reserved" and a["starts"]==1) or (a["starts"]==0 and a["goal_id"] is None)),
         "plan_apply_authority_invalid")
    return a

def live(a):
    return (a["boot"]==_boot() and a["written_ms"]<=goal.stamp()<a["expires_ms"] and
            a["written_monotonic_ms"]<=goal.ticks()<a["expires_monotonic_ms"])

def report(h,*,status,reason=None,a=None,g=None,replay=False,new=False,result=None,ready_packet=False):
    value={"schema":SCHEMA,"status":status,"reason":reason,"context":"same-chat",
           "context_kind":"synthetic-local-conversation","conversation_id":h["conversation_id"],
           "revision_sha256":h["revision_sha256"],"proposal_id":h["proposal_id"],
           "native_host_available":False,"no_native_host_or_external_session":True,"no_new_charge_requested":True,
           "goal_created":g is not None,"budget_started":g is not None,
           "fixture_started_now":new,"replayed":replay,"project_modified":False,"model_called":False,
           "network_requested":False}
    if a:value.update(authority_id=a["id"],authority_phase=a["phase"],starts_reserved=a["starts"])
    if g:value.update(goal_id=g["goal_id"],verified_turns=g["verified_turns"],
                      deadline_wall_ms=g["deadline_wall_ms"],max_turns=g["max_turns"])
    if result is not None:value["verified_anonymous_result"]=result
    if ready_packet:
        value.update(proposal=h, is_execution_authority=False, native_action_taken=False, actual_route="plan_only")
    return value

def _existing_goal(base,auth,spec):
    path=base/RUN
    try:fd=os.open(path,D_FLAGS)
    except FileNotFoundError:return None,None
    try:_dir(fd)
    finally:os.close(fd)
    # Do not let State create a missing or unknown run as a side effect of status.
    if not os.path.lexists(path/goal.NAME):return None,None
    s=State(path)
    with goal.lock(s):
        c=goal.read_state(s)
        need(c["provider"]=="external" and c["worker"]==WORKER and
             c["spec_sha256"]==sha(canonical(spec)) and c["spec"]==spec and
             c["deadline_wall_ms"]-c["created_ms"]==auth["budget_seconds"]*1000 and c["max_turns"]==1 and
             auth["written_ms"]<=c["created_ms"]<auth["expires_ms"] and
             (auth["goal_id"] is None or c["goal_id"]==auth["goal_id"]),"plan_apply_result_scope_mismatch")
        goal.budget(c,s)  # status projects existing expiry; no new runtime or budget
        return s,c

def _after(base,a,h,spec,replayed,action):
    s,c=_existing_goal(base,a,spec)
    if c is None:
        return report(h,status="reconcile_only",reason="reserved_but_original_start_unconfirmed",a=a,replay=replayed)
    v=goal.view(c)
    if action in ("pause","revoke") and v["status"] not in goal.TERMINAL:
        v=goal.control(s,"pause" if action=="pause" else "cancel",if_goal=v["goal_id"],if_rev=v["revision"])
    result=c["previous"] if v["passed"] else None
    statut=v["status"] if v["status"] in goal.TERMINAL or v["status"]=="paused" else "reconcile_only"
    return report(h,status=statut,reason="existing_selected_fixture_only",a=a,g=v,replay=replayed,result=result)

def execute(args):
    folder=args.plan_state.absolute()
    with _locked(folder) as planfd:
        sc,h,answers=_exact_target(planfd,args)
        if args.action=="prepare":
            return report(h,status="ready_to_consume" if args.route=="local-fixture" else "host_unavailable",
                          reason="separate_execution_authority_required" if args.route=="local-fixture" else "no_authorized_native_bridge",
                          ready_packet=True)
        arming=args.action=="authorize"
        if arming:
            need(args.decision=="implement","plan_apply_explicit_implement_required")
            need(small(args.lease,1,600) and small(args.seconds,1,120),"plan_apply_bounded_authority_required")
            if args.route!="local-fixture":
                return report(h,status="host_unavailable",reason="no_authorized_native_bridge",ready_packet=True)
        spec=fixture_spec(h,answers)
        with journal(planfd,create=arming) as d:
            base=Path("/proc/self/fd")/str(d) if d is not None else None
            a=_auth(d,sc) if d is not None else None
            if arming:
                if a is not None:
                    need(a["budget_seconds"]==args.seconds and a["expires_ms"]-a["written_ms"]==args.lease*1000,
                         "plan_apply_existing_authority_cannot_change")
                    if a["phase"]=="reserved":
                        return _after(base,a,h,spec,True,"status")
                    return report(h,status=a["phase"] if live(a) else "expired",a=a,replay=True)
                # Calling this on the trusted local owner boundary records the one
                # explicit user selection. Generic text or copyable handoff never can.
                r=_dir(d);ms,mn=goal.stamp(),goal.ticks()
                a={"schema":AUTH,"scope":sc,"route":"local-fixture","id":secrets.token_hex(16),"phase":"ready",
                   "boot":_boot(),"written_ms":ms,"written_monotonic_ms":mn,
                   "expires_ms":ms+1000*args.lease,"expires_monotonic_ms":mn+1000*args.lease,
                   "budget_seconds":args.seconds,"starts":0,"goal_id":None,"apply_device":r.st_dev,"apply_inode":r.st_ino}
                _write_local(d,FILE,a)
                return report(h,status="ready",reason="owner_implement_recorded_no_work",a=a)
            need(a is not None,"plan_apply_missing_explicit_authority")
            if args.action!="status":
                need(valid_id(args.authority) and args.authority==a["id"],"plan_apply_authority_mismatch")
            if a["phase"]=="reserved":return _after(base,a,h,spec,args.action=="consume",args.action)
            if args.action=="status":
                return report(h,status=a["phase"] if live(a) else "expired",a=a)
            if args.action=="revoke":
                a["phase"]="revoked";_write_local(d,FILE,a)
                return report(h,status="revoked",a=a)
            need(a["phase"]!="revoked" and live(a),"plan_apply_authority_expired_or_revoked")
            if args.action in ("pause","unpause"):
                need(a["phase"]==("ready" if args.action=="pause" else "paused"),"plan_apply_wrong_authority_phase")
                a["phase"]="paused" if args.action=="pause" else "ready"
                _write_local(d,FILE,a)
                return report(h,status=a["phase"],a=a)
            need(args.action=="consume" and a["phase"]=="ready","plan_apply_authority_paused")
            need(not os.path.lexists(base/RUN),"plan_apply_existing_goal_not_ours")
            # Reserve durably BEFORE creating a budget or Goal. A broken process
            # cannot resubmit because replay only reads the original exact store.
            a.update(phase="reserved",starts=1)
            _write_local(d,FILE,a)
            need(live(a),"plan_apply_expired_before_start")
            _write_local(d,SPEC,spec)
            need(live(a),"plan_apply_expired_before_start")
            # Pin the exact private inode, even after dropping the ledger lock so
            # a concurrent operator can pause or revoke. No path relocation can
            # retarget writes to a sibling user's or project's run.
            keep_fd=os.dup(d)
            try:
                s=State(Path("/proc/self/fd")/str(keep_fd)/RUN)
                started=goal.start(s,SimpleNamespace(spec=base/SPEC,provider="external",worker=WORKER,
                        seconds=a["budget_seconds"],max_turns=1,pending=True))
                a["goal_id"]=started["goal_id"];_write_local(d,FILE,a)
                if started["created_ms"]>=a["expires_ms"]:
                    goal.control(s,"cancel",if_goal=started["goal_id"],if_rev=started["revision"])
                    raise IEHError("plan_apply_authority_expired_during_start")
            except BaseException:
                os.close(keep_fd)
                raise
    # There is still no model/host. The existing Goal's locks gate pause or cancel
    # before claim and before commit, and its original expiration is never reset.
    try:
        req=goal.fetch(s,WORKER)
        if req["request"] is None:
            return report(h,status="reconcile_only",reason="paused_expired_or_claimed_before_fixture",a=a,g=goal.control(s,"status"))
        packet=run_fixture(h,answers,req["request"])
        try:
            finished=goal.commit(s,WORKER,req["request"]["operation_id"],packet)
        except IEHError as e:
            if e.code!="operation_not_accepting_results":raise
            return report(h,status="reconcile_only",reason="pause_or_budget_refused_submission",a=a,g=goal.control(s,"status"),new=True)
        return report(h,status=finished["status"],reason="independent_anonymous_fixture_verification",
                      a=a,g=finished,new=True,result=packet["artifacts"] if finished["passed"] else None)
    finally:
        os.close(keep_fd)

class Parser(argparse.ArgumentParser):
    def error(self,_):
        self.exit(2,"ieh-plan-apply: invalid arguments; see --help\n")

def main():
    p=Parser(prog="ieh-plan-apply",description=__doc__,allow_abbrev=False)
    p.add_argument("--plan-state",type=Path,required=True)
    p.add_argument("--conversation",required=True)
    p.add_argument("--revision",required=True)
    p.add_argument("--proposal",required=True)
    p.add_argument("--context",choices=["same-chat"],required=True)
    sub=p.add_subparsers(dest="action",required=True,parser_class=Parser)
    prev=sub.add_parser("prepare");prev.add_argument("--route",choices=ROUTES,required=True)
    arm=sub.add_parser("authorize");arm.add_argument("--decision",required=True)
    arm.add_argument("--route",choices=ROUTES,required=True)
    arm.add_argument("--seconds",required=True,type=int,help="bounded anonymous fixture seconds, at most 120")
    arm.add_argument("--lease",required=True,type=int,help="time to use this one launch grant, at most 600 sec")
    sub.add_parser("status")
    for k in ("consume","pause","unpause","revoke"):
        x=sub.add_parser(k);x.add_argument("--authority",required=True)
    a=p.parse_args();os.umask(0o077)
    try:
        value=execute(a);rc=0
    except IEHError as exc:
        value={"schema":SCHEMA,"status":"blocked","reason":exc.code,"native_host_available":False};rc=4
    except (OSError,ValueError,RuntimeError,KeyError,TypeError):
        value={"schema":SCHEMA,"status":"blocked","reason":"plan_apply_private_state_unavailable",
               "native_host_available":False};rc=4
    print(encoded_text(value),flush=True)
    return rc

if __name__=="__main__":
    raise SystemExit(main())
