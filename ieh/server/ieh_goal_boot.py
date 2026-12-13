"""Explicit bounded Goal continuation from an operator-selected retained volume.

There is no service installation or platform autostart here. A supported, separately
approved startup hook can call this command. No model, account, or external task is started.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import secrets
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ieh_goal_loop import BOOT_WAIT, NAME, TERMINAL, budget, lock, read_state, run, save, stamp, ticks, view
from ieh_modes import ModeError, State
from ieh_support import IEHError, canonical, exact, loads, sha, small

VOLUME_MARKER = ".ieh-goal-volume.json"
VOLUME_SCHEMA = "ieh.goal-retained-volume/v1"
GRANT_SCHEMA = "ieh.goal-boot-grant/v1"
STATUS_SCHEMA = "ieh.goal-boot-status/v1"
STATE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z", re.ASCII)
HEX24 = re.compile(r"[a-f0-9]{24}\Z")
BOOT = re.compile(r"[a-f0-9-]{36}\Z")
ACTIVE = {"queued", "waiting_reply", BOOT_WAIT}


def require(ok, reason):
    if not ok:
        raise IEHError(reason)


def _id(p, v):
    return type(v) is str and p.fullmatch(v) is not None


def _private_folder(fd, reason):
    s = os.fstat(fd)
    require(stat.S_ISDIR(s.st_mode) and s.st_uid == os.geteuid() and stat.S_IMODE(s.st_mode) == 0o700, reason)
    return s


def _private_file(s):
    return (stat.S_ISREG(s.st_mode) and s.st_uid == os.geteuid() and s.st_nlink == 1
            and stat.S_IMODE(s.st_mode) == 0o600)


@contextmanager
def _volume(path, name, factory):
    require(_id(STATE_NAME, name) and name not in (".", ".."), "goal_boot_state_must_be_one_private_child")
    vfd = sfd = None
    path = Path(path).absolute()
    try:
        try:
            vfd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        except OSError:
            raise IEHError("goal_boot_volume_unavailable") from None
        vol = _private_folder(vfd, "goal_boot_volume_must_be_owner_only")
        fcntl.flock(vfd, fcntl.LOCK_EX)
        try:
            sfd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=vfd)
            st = _private_folder(sfd, "goal_boot_state_missing")
            journal = os.stat(NAME, dir_fd=sfd, follow_symlinks=False)
        except OSError:
            raise IEHError("goal_boot_state_missing") from None
        require(_private_file(journal), "goal_boot_state_missing")
        state = factory(path / name)  # only after verifying the original state already exists
        current = state._open_root()
        try:
            observed = os.fstat(current)
            require(st.st_ino == observed.st_ino and st.st_dev == observed.st_dev and _id(BOOT,state._boot),
                    "goal_boot_scope_changed")
        finally:
            os.close(current)
        yield vfd, vol, st, state
    finally:
        if sfd is not None:
            os.close(sfd)
        if vfd is not None:
            os.close(vfd)


def _marker(fd, *, create=False):
    try:
        marker = os.open(VOLUME_MARKER, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError:
        require(create, "goal_boot_volume_marker_missing")
        marker = os.open(VOLUME_MARKER, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                         0o600, dir_fd=fd)
        with os.fdopen(marker, "wb") as f:
            f.write(canonical({"schema": VOLUME_SCHEMA, "volume_id": secrets.token_hex(12)}))
            f.flush()
            os.fsync(f.fileno())
        os.fsync(fd)
        return _marker(fd)
    except OSError:
        raise IEHError("goal_boot_volume_marker_unusable") from None
    with os.fdopen(marker, "rb") as f:
        info = os.fstat(f.fileno())
        require(_private_file(info) and 0 < info.st_size <= 1000, "goal_boot_volume_marker_unusable")
        row = loads(f.read(1001), 1000, "goal_boot_volume_marker_unusable")
        require(exact(row,"schema","volume_id") and row["schema"] == VOLUME_SCHEMA and _id(HEX24,row["volume_id"]),
                "goal_boot_volume_marker_unusable")
        return row["volume_id"], info.st_ino


def _scope(c, name, vol, st, volume_id, marker_ino):
    require(c["spec_sha256"] == sha(canonical(c["spec"])), "goal_boot_spec_changed")
    # st_dev may change at remount; the retained directory inodes and random marker bind the filesystem scope.
    return {"goal_id":c["goal_id"], "spec_sha256":c["spec_sha256"], "provider":c["provider"], "worker":c["worker"],
            "state_name":name, "volume_id":volume_id, "volume_ino":vol.st_ino, "state_ino":st.st_ino,
            "marker_ino":marker_ino, "deadline_wall_ms":c["deadline_wall_ms"], "max_turns":c["max_turns"],
            "max_new_model_tokens":0}


def _granted(c, name, fd, vol, st):
    g = c.get("boot_grant")
    require(type(g) is dict and g.get("schema") == GRANT_SCHEMA and _id(HEX24,g.get("grant_id")),
            "goal_boot_no_owner_grant")
    ident, marker_ino = _marker(fd)
    wanted = _scope(c, name, vol, st, ident, marker_ino)
    require(g.get("scope") == wanted and g.get("scope_sha256") == sha(canonical(wanted))
            and small(g.get("max_restarts"),1,3) and small(g.get("restarts_used"),0,g["max_restarts"])
            and small(g.get("last_wall_ms"),c["created_ms"],9_999_999_999_999)
            and small(g.get("max_remaining_ms"),0,86_400_000) and type(g.get("revoked")) is bool
            and type(g.get("boots")) is list and len(g["boots"])==1+g["restarts_used"]
            and all(_id(BOOT,x) for x in g["boots"]) and len(set(g["boots"]))==len(g["boots"])
            and g["boots"][-1]==c["boot"], "goal_boot_scope_changed")
    return g


def _report(c, g, *, status=None, transitioned=False, reason=None, runner=False):
    v = view(c)
    return {"schema":STATUS_SCHEMA,"status":status or v["status"],"reason":reason or v["reason"],
            "goal_id":v["goal_id"],"original_deadline_wall_ms":g["scope"]["deadline_wall_ms"],
            "original_max_turns":g["scope"]["max_turns"],"max_new_model_tokens":0,
            "restarts_used":g["restarts_used"],"restarts_remaining":g["max_restarts"]-g["restarts_used"],
            "boot_transition":transitioned,"verified_turns":v["verified_turns"],"operation_id":v["operation_id"],
            "claimed":v["claimed"],"local_runner_started":runner,"host_or_model_started":False,
            "platform_autostart_installed":False}


def execute(volume, relative_state, action, *, goal=None, restarts=None, state_factory=State, watch_expectation=None):
    require(action in {"arm","status","revoke","boot"}, "goal_boot_unknown_command")
    require(watch_expectation is None or (action == "boot" and exact(watch_expectation, "goal_id", "grant_id",
            "scope_sha256", "revision", "operation_id")), "goal_boot_invalid_watch_expectation")
    transition = False
    reason = None
    with _volume(volume, relative_state, state_factory) as (fd, vol, st, state):
        with lock(state) as d:
            c = read_state(state)
            if action == "arm":
                require(c.get("boot_grant") is None and c.get("external_wake") is None
                        and c.get("work_plan") is None and c.get("wake_origin") is None
                        and c["goal_id"] == goal and small(restarts,1,3)
                        and c["boot"]==state._boot and c["status"] in {"queued","waiting_reply","paused","blocked"},
                        "goal_boot_arm_requires_exact_current_goal")
                wall=stamp()
                remain=min(c["deadline_wall_ms"]-wall,c["deadline_mono_ms"]-ticks())
                require(c["created_ms"]<=wall and remain>0,"goal_boot_deadline_or_clock_invalid")
                ident, marker_ino = _marker(fd, create=True)
                scope = _scope(c, relative_state, vol, st, ident, marker_ino)
                g = {"schema":GRANT_SCHEMA,"grant_id":secrets.token_hex(12),"scope":scope,
                     "scope_sha256":sha(canonical(scope)),"max_restarts":restarts,"restarts_used":0,
                     "revoked":False,"last_wall_ms":wall,"max_remaining_ms":remain,"boots":[c["boot"]]}
                c["boot_grant"] = g
                save(d,c,state)
                return _report(c,g,status="armed",reason="scoped_boot_grant_persisted")
            g = _granted(c, relative_state, fd, vol, st)
            if action == "revoke":
                if not g["revoked"]:
                    g["revoked"]=True
                    save(d,c,state)
                return _report(c,g,status="revoked",reason="no_new_automatic_resume")
            if action == "status":
                if c["status"] not in TERMINAL and g["revoked"]:
                    return _report(c,g,status="revoked",reason="no_new_automatic_resume")
                budget(c,state)  # projection only; status is not an authority refresh
                return _report(c,g)
            if watch_expectation is not None:
                require(c["goal_id"] == watch_expectation["goal_id"] and g["grant_id"] == watch_expectation["grant_id"]
                        and g["scope_sha256"] == watch_expectation["scope_sha256"], "goal_boot_watch_binding_changed")
            if c["status"] in TERMINAL:
                return _report(c,g)
            require(not g["revoked"],"goal_boot_grant_revoked")
            if watch_expectation is not None:
                cur = c["current"]
                require(c["revision"] == watch_expectation["revision"] and cur is not None and not cur["claimed"]
                        and cur["id"] == watch_expectation["operation_id"], "goal_boot_watch_checkpoint_changed")
            if budget(c,state):save(d,c,state)
            if c["status"] in TERMINAL:
                return _report(c,g)
            if c["boot"]!=state._boot:
                require(g["restarts_used"]<g["max_restarts"] and state._boot not in g["boots"],
                        "goal_boot_restart_limit_or_old_boot")
                wall=stamp()
                remaining=min(c["deadline_wall_ms"]-wall,g["max_remaining_ms"])
                require(wall>=g["last_wall_ms"] and remaining>0,"goal_boot_deadline_or_clock_invalid")
                c["boot"]=state._boot
                c["deadline_mono_ms"]=ticks()+remaining
                g["restarts_used"]+=1
                g["boots"].append(c["boot"])
                cur=c["current"]
                if cur and cur["claimed"]:
                    c["boot_uncertain_operation"]=cur["id"]
                if c["status"]==BOOT_WAIT:
                    c["status"]="waiting_reply" if c.get("boot_uncertain_operation") else "queued"
                    c["reason"]="boot_original_operation_reconcile_only" if c.get("boot_uncertain_operation") else "boot_resume_checkpoint"
                transition=True
                save(d,c,state)
            if c["status"] in {"paused","blocked"}:
                return _report(c,g,transitioned=transition)
            if c.get("boot_uncertain_operation"):
                return _report(c,g,status="receipt_only",transitioned=transition,reason="boot_original_operation_reconcile_only")
            if c["provider"]!="local-reference":
                return _report(c,g,status="awaiting_provider",transitioned=transition,reason="external_binding_not_launched")
            ticket=g["grant_id"]
    # Preserve the existing single-runner lease and enforce the same owner grant at every send/commit.
    guard_kw={"start_unclaimed_operation":watch_expectation["operation_id"]} if watch_expectation is not None else {}
    run(state,boot_ticket=ticket,**guard_kw)
    with _volume(volume, relative_state, state_factory) as (fd, vol, st, owned):
        with lock(owned) as d:
            c=read_state(owned)
            g=_granted(c,relative_state,fd,vol,st)
            if budget(c,owned):save(d,c,owned)
            return _report(c,g,transitioned=transition,runner=True)


class Parser(argparse.ArgumentParser):
    def error(self, _message):
        self.exit(2,"IEH Goal boot: invalid arguments; see --help\n")


def main(argv=None):
    parser=Parser(description=__doc__,allow_abbrev=False)
    parser.add_argument("--volume",type=Path,required=True)
    parser.add_argument("--state",required=True,help="Name of an existing private child of the retained volume")
    sub=parser.add_subparsers(dest="action",required=True)
    arm=sub.add_parser("arm")
    arm.add_argument("--goal",required=True)
    arm.add_argument("--restarts",type=int,required=True)
    for name in ("status","revoke","boot"):
        sub.add_parser(name)
    args=parser.parse_args(argv)
    old=os.umask(0o077)
    try:
        out=execute(args.volume,args.state,args.action,goal=getattr(args,"goal",None),restarts=getattr(args,"restarts",None))
        rc=0
    except IEHError as e:
        out,rc={"schema":STATUS_SCHEMA,"status":"blocked","reason":e.code,"host_or_model_started":False},4
    except (OSError,ValueError,RuntimeError,ModeError):
        out,rc={"schema":STATUS_SCHEMA,"status":"blocked","reason":"goal_boot_private_state_unavailable",
                "host_or_model_started":False},4
    finally:
        os.umask(old)
    print(canonical(out).decode("ascii"),flush=True)
    return rc

if __name__=="__main__":
    raise SystemExit(main())
