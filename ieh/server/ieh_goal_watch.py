"""One bounded external-scheduler tick for one explicitly retained local Goal.

No daemon, sleep loop, cloud API, provisioning, account or external model actions.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import secrets
import stat
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ieh_goal_boot as boot
from ieh_goal_loop import budget, lock as goal_lock, lookup_receipt, read_state
from ieh_modes import ModeError, State
from ieh_support import IEHError, canonical, loads, sha, small

SCHEMA = "ieh.goal-watch/v1"
STORE = ".ieh-goal-watch.json"
FLIGHT = ".ieh-goal-watch-flight.lock"
DEFAULT_CADENCE = 300
DEFAULT_CHECKS = 288
LIMIT = 32_768
STOP = {"completed", "cancelled", "budget_limited", "revoked", "binding_lost", "tick_limit", "clock_rollback"}
MARKER_WAIT = {"goal_boot_volume_unavailable"}
SOURCE_INVALID = {"goal_boot_volume_must_be_owner_only", "goal_boot_state_missing", "goal_boot_scope_changed",
                  "goal_boot_no_owner_grant", "goal_boot_volume_marker_missing", "goal_boot_volume_marker_unusable",
                  "goal_boot_spec_changed", "loop_state_missing_or_invalid"}


def need(ok, reason):
    if not ok:
        raise IEHError(reason)


def _clock():
    return time.time_ns() // 1_000_000


def _wall(clock_ms):
    v = (clock_ms or _clock)()
    need(small(v,1,9_999_999_999_999),"goal_watch_clock_unavailable")
    return v


def _absolute(path):
    return Path(os.path.abspath(os.fspath(path)))


@contextmanager
def _directory(path, create):
    fd=None
    try:
        if create:
            path.mkdir(mode=0o700,exist_ok=True)
        fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
        st=os.fstat(fd)
        need(st.st_uid==os.geteuid() and stat.S_IMODE(st.st_mode)==0o700,"goal_watch_registry_not_private")
        yield fd
    except FileNotFoundError:
        raise IEHError("goal_watch_registry_missing") from None
    finally:
        if fd is not None:os.close(fd)


@contextmanager
def _gate(fd):
    fcntl.flock(fd,fcntl.LOCK_EX)
    try:yield
    finally:fcntl.flock(fd,fcntl.LOCK_UN)


@contextmanager
def _flight(fd):
    holder=os.open(FLIGHT,os.O_RDWR|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK,dir_fd=fd)
    try:
        need(boot._private_file(os.fstat(holder)),"goal_watch_flight_lock_invalid")
        try:fcntl.flock(holder,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True
    finally:os.close(holder)


def _read(fd):
    raw=os.open(STORE,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK,dir_fd=fd)
    with os.fdopen(raw,"rb") as f:
        info=os.fstat(f.fileno())
        need(boot._private_file(info) and 0<info.st_size<=LIMIT,"goal_watch_registry_invalid")
        r=loads(f.read(LIMIT+1),LIMIT,"goal_watch_registry_invalid")
    need(r.get("schema")==SCHEMA and type(r.get("binding")) is dict
         and r.get("binding_sha256")==sha(canonical(r["binding"]))
         and small(r.get("interval_seconds"),10,3600) and small(r.get("max_ticks"),1,288)
         and small(r.get("checks_used"),0,r["max_ticks"]) and type(r.get("revoked")) is bool,
         "goal_watch_registry_invalid")
    return r


def _save(fd,r):
    payload=canonical(r)
    need(len(payload)<=LIMIT,"goal_watch_registry_invalid")
    temp=".ieh-watch-write-"+secrets.token_hex(10)
    try:
        out=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=fd)
        with os.fdopen(out,"wb") as f:
            f.write(payload);f.flush();os.fsync(f.fileno())
        os.replace(temp,STORE,src_dir_fd=fd,dst_dir_fd=fd)
        os.fsync(fd)
    finally:
        try:os.unlink(temp,dir_fd=fd)
        except FileNotFoundError:pass


def _supervisor_active(state):
    # Reuse the existing runner's lease. Do not create or acquire a lasting worker
    # lock, and never treat PID/scheduler metadata as evidence of model execution.
    d=state._open_root()
    fd=None
    try:
        try:
            fd=os.open("ieh-provider-runner.lock",os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK,dir_fd=d)
        except FileNotFoundError:return False
        need(boot._private_file(os.fstat(fd)),"goal_watch_runner_lock_invalid")
        try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return True
        return False
    finally:
        if fd is not None:os.close(fd)
        os.close(d)


def _source(volume,name,factory):
    try:fs=os.lstat(volume)
    except FileNotFoundError:raise IEHError("goal_boot_volume_unavailable") from None
    need(stat.S_ISDIR(fs.st_mode),"goal_boot_scope_changed")
    with boot._volume(volume,name,factory) as (fd,vol,st,state):
        with goal_lock(state):
            c=read_state(state)
            grant=boot._granted(c,name,fd,vol,st)
            # Projection only. Only the original boot hook owns any boot rebind,
            # Goal mutation, time budget enforcement checkpoint or local launch.
            budget(c,state)
            binding={"volume":str(volume),"state_name":name,"goal_id":c["goal_id"],
                     "boot_grant_id":grant["grant_id"],"boot_scope_sha256":grant["scope_sha256"],
                     "created_ms":c["created_ms"],"deadline_wall_ms":c["deadline_wall_ms"],
                     "max_turns":c["max_turns"],"max_new_model_tokens":0}
            return binding,c,grant,_supervisor_active(state)


def _anchor(c):
    rows=[{k:x[k] for k in ("number","operation_id","passed","artifact_sha256","response_sha256")} for x in c["rounds"]]
    return rows


def _progress(r,binding,c,g):
    need(r["binding"]==binding,"goal_watch_binding_changed")
    rows=_anchor(c)
    past=r["seen_turns"]
    need(small(past,0,len(rows)) and r["checkpoint_prefix_sha256"]==sha(canonical(rows[:past]))
         and r["seen_restarts"]<=g["restarts_used"],"goal_watch_checkpoint_or_grant_rolled_back")
    return {"seen_turns":len(rows),"checkpoint_prefix_sha256":sha(canonical(rows)),"seen_restarts":g["restarts_used"]}


def _stop(r,now):
    if r["status"] in STOP:return (r["status"],r["reason"])
    if r["revoked"]:return ("revoked","owner_watch_revoked")
    if now<r["last_admitted_ms"]:return ("clock_rollback","scheduler_clock_before_last_admitted_tick")
    if now>=r["binding"]["deadline_wall_ms"]:return ("budget_limited","original_goal_wall_deadline_reached")
    if r["checks_used"]>=r["max_ticks"]:return ("tick_limit","watchdog_check_limit_reached")
    return None


def _public(r,*, status=None, reason=None, invoked=False, transition=False, receipt=None):
    b=r["binding"]
    projected=status or r["status"]
    return {"schema":SCHEMA,"status":projected,"reason":reason or r["reason"],
            "goal_id":b["goal_id"],"interval_seconds":r["interval_seconds"],"checks_used":r["checks_used"],
            "max_ticks":r["max_ticks"],"next_due_ms":None if projected in STOP else r["next_due_ms"],
            "last_check_outcome":r.get("last_check_outcome"),
            "original_deadline_wall_ms":b["deadline_wall_ms"],"original_max_turns":b["max_turns"],
            "max_new_model_tokens":0,"verified_turns":r["seen_turns"],
            "hook_invoked":invoked,"boot_transition":transition,
            "existing_receipt":receipt,"independent_scheduler_installed":False,"power_on_requested":False,
            "new_goal_started":False,"model_or_account_used":False}


def _set(r,status,reason):
    r.update(status=status,reason=reason)
    if status in STOP:r["next_due_ms"]=None


def _finish(fd,slot,status,reason,*,updates=None,invoked=False,transition=False,receipt=None):
    with _gate(fd):
        r=_read(fd)
        # A concurrent owner withdrawal wins the watch status and cannot be
        # undone by the result of a previously authorized pure local call.
        if r["revoked"] or r["checks_used"]!=slot:
            return _public(r,invoked=invoked,transition=transition)
        if updates:r.update(updates)
        r["last_check_outcome"]=status
        if status not in STOP and r["checks_used"]>=r["max_ticks"]:
            _set(r,"tick_limit","watchdog_check_limit_reached")
        else:_set(r,status,reason)
        _save(fd,r)
        return _public(r,invoked=invoked,transition=transition,receipt=receipt)


def _tick(fd,compute,factory,clock_ms):
    need(compute in {"ready","unavailable"},"goal_watch_compute_signal_required")
    with _flight(fd) as owned:
        now=_wall(clock_ms)
        with _gate(fd):
            r=_read(fd)
            if not owned:return _public(r,status="monitor_busy",reason="one_tick_already_running")
            stopped=_stop(r,now)
            if stopped:
                if r["status"] not in STOP:
                    _set(r,*stopped);_save(fd,r)
                return _public(r)
            if now<r["next_due_ms"]:return _public(r,status="not_due",reason="no_check_or_launch_before_due")
            r["checks_used"]+=1
            slot=r["checks_used"]
            r["last_admitted_ms"]=now
            r["next_due_ms"]=min(r["binding"]["deadline_wall_ms"],now+r["interval_seconds"]*1000)
            _set(r,"checking","due_check_persisted_before_side_effect")
            _save(fd,r)
        finish=lambda status,reason,**kw:_finish(fd,slot,status,reason,**kw)
        if compute=="unavailable":return finish("waiting_compute","supported_compute_not_ready_no_power_on")
        volume=Path(r["binding"]["volume"])
        name=r["binding"]["state_name"]
        try:
            binding,c,g,busy=_source(volume,name,factory)
            progress=_progress(r,binding,c,g)
        except IEHError as e:
            if e.code in MARKER_WAIT:return finish("waiting_volume","original_retained_volume_temporarily_unreachable")
            if e.code in SOURCE_INVALID or e.code in {"goal_watch_binding_changed","goal_watch_checkpoint_or_grant_rolled_back",
                                                       "goal_watch_runner_lock_invalid"}:
                return finish("binding_lost","original_retained_binding_or_checkpoint_missing_or_changed")
            raise
        except (OSError,ModeError):
            return finish("waiting_volume","original_retained_volume_temporarily_unreachable")
        if c["status"] in {"completed","cancelled","budget_limited"}:
            return finish(c["status"],c["reason"],updates=progress)
        if g["revoked"]:return finish("revoked","owner_boot_grant_revoked",updates=progress)
        if c["status"] in {"paused","blocked"}:return finish("awaiting_user",c["status"],updates=progress)
        if busy:return finish("supervisor_active","existing_local_runner_owns_lease",updates=progress)
        held=r["held_operation"]
        if held:
            prior=lookup_receipt(c,held)  # Last exact operation only, never retrieve or replay its prompt.
            if prior["status"]=="committed":
                return finish("receipt_reconciled","existing_result_already_committed_no_launch_this_tick",
                              updates={**progress,"held_operation":None},receipt="committed")
            if prior["status"]=="in_flight":
                return finish("receipt_only","uncertain_existing_operation_no_submit",updates=progress,receipt="in_flight")
            return finish("binding_lost","prior_uncertain_operation_no_longer_matches",updates=progress)
        current=c.get("current")
        if current and current["claimed"]:
            op=current["id"]
            seen=lookup_receipt(c,op)
            return finish("receipt_only","uncertain_existing_operation_no_submit",
                          updates={**progress,"held_operation":op},receipt=seen["status"])
        # The scheduler only commits its permission to delegate this due tick.
        # A later watch revoke prevents future ticks; the separate boot grant
        # still controls the already authorized hook itself.
        with _gate(fd):
            latest=_read(fd)
            if latest["revoked"] or latest["checks_used"]!=slot:return _public(latest)
            wall=_wall(clock_ms)
            if wall<latest["last_admitted_ms"] or wall>=binding["deadline_wall_ms"]:
                stop="clock_rollback" if wall<latest["last_admitted_ms"] else "budget_limited"
                _set(latest,stop,"scheduler_clock_or_original_deadline_before_hook")
                _save(fd,latest)
                return _public(latest)
            latest.update(progress)
            _set(latest,"checking","scoped_boot_hook_admitted")
            _save(fd,latest)
        guard={"goal_id":binding["goal_id"],"grant_id":binding["boot_grant_id"],
               "scope_sha256":binding["boot_scope_sha256"],"revision":c["revision"],"operation_id":current["id"]}
        try:
            result=boot.execute(volume,name,"boot",state_factory=factory,watch_expectation=guard)
        except IEHError as e:
            if e.code=="goal_boot_watch_checkpoint_changed":
                return finish("checkpoint_changed","new_goal_state_must_be_checked_next_tick_no_retry",
                              updates=progress,invoked=True)
            if e.code=="loop_runner_already_active":
                return finish("supervisor_active","existing_runner_won_launch_race",updates=progress,invoked=True)
            if e.code in MARKER_WAIT:
                return finish("waiting_volume","retained_volume_unreachable_at_hook",updates=progress,invoked=True)
            status="revoked" if e.code=="goal_boot_grant_revoked" else "binding_lost"
            return finish(status,"original_boot_authority_not_usable",updates=progress,invoked=True)
        need(result["goal_id"]==binding["goal_id"] and result["original_deadline_wall_ms"]==binding["deadline_wall_ms"]
             and result["original_max_turns"]==binding["max_turns"] and result["max_new_model_tokens"]==0
             and result["host_or_model_started"] is False,"goal_watch_hook_result_outside_binding")
        # Read back the same binding and history after delegation; do not use process
        # exit alone, or copy any unauthorized output from the hook.
        try:
            bound_after,c_after,g_after,_=_source(volume,name,factory)
            progress=_progress(r,bound_after,c_after,g_after)
        except IEHError:
            return finish("binding_lost","retained_scope_unconfirmed_after_hook",invoked=True)
        phase=result["status"]
        if phase in {"paused","blocked"}:phase="awaiting_user"
        elif phase=="receipt_only":
            progress["held_operation"]=result["operation_id"]
        return finish(phase,"scoped_boot_hook_"+result["reason"],updates=progress,
                      invoked=True,transition=result["boot_transition"])


def execute(registry,action,*,volume=None,relative_state=None,goal=None,interval_seconds=DEFAULT_CADENCE,
            max_ticks=DEFAULT_CHECKS,compute=None,state_factory=State,clock_ms=None):
    need(action in {"arm","status","tick","revoke"},"goal_watch_action_unknown")
    path=_absolute(registry)
    if action=="arm":
        need(volume is not None and relative_state and type(goal) is str and
             small(interval_seconds,10,3600) and small(max_ticks,1,288),"goal_watch_finite_owner_scope_required")
        volume=_absolute(volume)
        common=os.path.commonpath((path,volume))
        need(common not in (str(path),str(volume)),"goal_watch_registry_must_be_separate_from_volume")
        binding,c,g,_=_source(volume,relative_state,state_factory)
        now=_wall(clock_ms)
        need(c["goal_id"]==goal and g["revoked"] is False and c["status"] not in STOP
             and binding["created_ms"]<=now<binding["deadline_wall_ms"],
             "goal_watch_requires_exact_authorized_existing_goal")
        with _directory(path,True) as fd,_gate(fd):
            try:os.stat(STORE,dir_fd=fd,follow_symlinks=False)
            except FileNotFoundError:pass
            else:raise IEHError("goal_watch_already_armed")
            init=os.open(FLIGHT,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK,0o600,dir_fd=fd)
            try:need(boot._private_file(os.fstat(init)),"goal_watch_flight_lock_invalid")
            finally:os.close(init)
            r={"schema":SCHEMA,"binding":binding,"binding_sha256":sha(canonical(binding)),
               "status":"armed","reason":"no_job_started_wait_for_independent_scheduler",
               "interval_seconds":interval_seconds,"max_ticks":max_ticks,"checks_used":0,
               "last_admitted_ms":now,"next_due_ms":min(binding["deadline_wall_ms"],now+interval_seconds*1000),"revoked":False,
               "held_operation":None,"seen_turns":len(c["rounds"]),
               "checkpoint_prefix_sha256":sha(canonical(_anchor(c))),"seen_restarts":g["restarts_used"]}
            _save(fd,r)
            return _public(r)
    with _directory(path,False) as fd:
        if action=="tick":return _tick(fd,compute,state_factory,clock_ms)
        with _gate(fd):
            r=_read(fd)
            if action=="revoke" and not r["revoked"]:
                r["revoked"]=True
                if r["status"] not in STOP:_set(r,"revoked","owner_watch_revoked")
                _save(fd,r)
            stopped=_stop(r,_wall(clock_ms))
            return _public(r,status=stopped[0],reason=stopped[1]) if stopped else _public(r)


class Parser(argparse.ArgumentParser):
    def error(self,_message):
        self.exit(2,"IEH Goal watchdog: invalid arguments; see --help\n")


def main(argv=None):
    p=Parser(description=__doc__,allow_abbrev=False)
    p.add_argument("--registry",type=Path,required=True,help="Owner-only registry separate from the goal volume")
    s=p.add_subparsers(dest="action",required=True)
    arm=s.add_parser("arm")
    arm.add_argument("--volume",type=Path,required=True)
    arm.add_argument("--state",required=True)
    arm.add_argument("--goal",required=True)
    arm.add_argument("--interval-seconds",type=int,default=DEFAULT_CADENCE)
    arm.add_argument("--max-ticks",type=int,default=DEFAULT_CHECKS)
    t=s.add_parser("tick")
    t.add_argument("--compute",choices=("ready","unavailable"),required=True)
    s.add_parser("status")
    s.add_parser("revoke")
    args=p.parse_args(argv)
    old=os.umask(0o077)
    try:
        result=execute(args.registry,args.action,volume=getattr(args,"volume",None),relative_state=getattr(args,"state",None),
                       goal=getattr(args,"goal",None),interval_seconds=getattr(args,"interval_seconds",DEFAULT_CADENCE),
                       max_ticks=getattr(args,"max_ticks",DEFAULT_CHECKS),compute=getattr(args,"compute",None))
        rc=0
    except IEHError as e:
        result,rc={"schema":SCHEMA,"status":"blocked","reason":e.code,"hook_invoked":False},4
    except (OSError,ValueError,RuntimeError,ModeError):
        result,rc={"schema":SCHEMA,"status":"blocked","reason":"goal_watch_private_scope_unavailable","hook_invoked":False},4
    finally:os.umask(old)
    print(canonical(result).decode("ascii"),flush=True)
    return rc

if __name__=="__main__":
    raise SystemExit(main())
