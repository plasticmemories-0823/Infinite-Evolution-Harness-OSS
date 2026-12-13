"""Private IEH Goal text-to-intent and progress-only migration preflight.

This is an owner-facing adapter, not a scheduler or an authority source. Only
an enrolled host may bind an exact acceptance spec or start an approved Goal.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager,suppress
import ctypes
import errno
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys

INTENT = "ieh.goal-text-intent/v1"
VIEW = "ieh.goal-user-preflight/v1"
OWNED = "ieh.goal-owned-window-fixture/v1"
ROLLING = "ieh.owned-local-rolling-checkpoint/v1"
MAX_TEXT = 2048
MAX_META = 512 * 1024
DENIED = "owned_window_official_exact_receiver_unavailable"
HEX = re.compile(r"[0-9a-f]+\Z")

class GoalInputError(ValueError):
    pass

def require(ok, reason):
    if not ok:
        raise GoalInputError(reason)

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def hex_string(v, length=64):
    return type(v) is str and len(v) == length and HEX.fullmatch(v) is not None

def count(v, *, minimum=0, maximum=(1<<53)-1):
    return type(v) is int and minimum <= v <= maximum

def wire(obj):
    return json.dumps(obj, ensure_ascii=True, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("ascii")

def read_snapshot(path, expected_digest, *, limit=MAX_META):
    """One exact owner-private JSON file; no directory traversal, DB or journal discovery."""
    require(hex_string(expected_digest), "exact_snapshot_sha256_required")
    p = Path(path)
    require(p.anchor == "/" and len(p.parts) >= 3 and ".." not in p.parts,
            "snapshot_absolute_private_path_required")
    flags = os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC
    fd = os.open("/", flags)
    try:
        for part in p.parts[1:-1]:
            opened = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = opened
        parent = os.fstat(fd)
        require(parent.st_uid == os.geteuid() and stat.S_IMODE(parent.st_mode) == 0o700,
                "snapshot_private_scope_required")
        leaf = os.open(p.name, os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC, dir_fd=fd)
        with os.fdopen(leaf, "rb") as f:
            a = os.fstat(f.fileno())
            require(stat.S_ISREG(a.st_mode) and a.st_uid == os.geteuid() and a.st_nlink == 1 and
                    stat.S_IMODE(a.st_mode) == 0o600 and 0 < a.st_size <= limit,
                    "snapshot_private_regular_file_required")
            raw = f.read(a.st_size+1)
            b = os.fstat(f.fileno())
        fp = lambda s:(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns,s.st_uid,s.st_nlink,s.st_mode)
        require(fp(a)==fp(b) and len(raw)==a.st_size, "snapshot_changed_while_reading")
    except OSError:
        raise GoalInputError("snapshot_not_available") from None
    finally:
        os.close(fd)
    require(hmac.compare_digest(sha(raw), expected_digest), "snapshot_sha256_mismatch")
    return raw

def decode(raw):
    def pairs(v):
        out = {}
        for k, x in v:
            require(k not in out, "duplicate_snapshot_field")
            out[k] = x
        return out
    def invalid(_):
        raise GoalInputError("non_finite_snapshot_value")
    try:
        d = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=invalid)
    except GoalInputError:
        raise
    except (UnicodeError, ValueError, RecursionError):
        raise GoalInputError("snapshot_not_valid_json") from None
    require(type(d) is dict, "snapshot_not_a_json_object")
    return d

def text_intent(goal):
    require(type(goal) is str and bool(goal.strip()) and not any(
        (ord(c)<32 and c not in "\n\t") or 0x7f<=ord(c)<0xa0 or 0xd800<=ord(c)<=0xdfff for c in goal
    ), "goal_plain_text_required")
    require(len(goal.strip()) <= 512 and len(goal.encode("utf-8")) <= MAX_TEXT, "goal_text_too_long")
    # Omit all overall caps rather than weakening or extending a pre-existing grant.
    return {"schema":INTENT, "goal":goal, "backend":"official",
            "route":"goal-loop owned-window start", "needs_current_verified_spec":True}

GOAL_DIRECTORY = ".ieh-goal"
GOAL_FILE = "goal.txt"
RENAME_NOREPLACE = 1

@contextmanager
def desired_directory(*, create):
    p=Path.home()
    require(p.anchor=="/" and len(p.parts)>1 and ".." not in p.parts,"local_owner_home_required")
    flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC
    fd=os.open("/",flags)
    child=None
    try:
        for name in p.parts[1:]:
            nextfd=os.open(name,flags,dir_fd=fd)
            os.close(fd)
            fd=nextfd
        st=os.fstat(fd)
        require(st.st_uid==os.geteuid() and not (stat.S_IMODE(st.st_mode)&0o022),"local_owner_home_required")
        try:
            child=os.open(GOAL_DIRECTORY,flags,dir_fd=fd)
        except FileNotFoundError:
            if not create:
                yield None
                return
            try:
                os.mkdir(GOAL_DIRECTORY,mode=0o700,dir_fd=fd)
            except FileExistsError:
                pass
            child=os.open(GOAL_DIRECTORY,flags,dir_fd=fd)
            os.fsync(fd)
        st=os.fstat(child)
        require(st.st_uid==os.geteuid() and stat.S_IMODE(st.st_mode)==0o700,"local_goal_directory_not_private")
        yield child
    except OSError:
        raise GoalInputError("local_goal_record_unavailable") from None
    finally:
        if child is not None:
            os.close(child)
        os.close(fd)

def read_desired_bytes(directory):
    if directory is None:
        return None
    try:
        fd=os.open(GOAL_FILE,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=directory)
    except FileNotFoundError:
        return None
    with os.fdopen(fd,"rb") as f:
        a=os.fstat(f.fileno())
        require(stat.S_ISREG(a.st_mode) and a.st_uid==os.geteuid() and a.st_nlink==1
                and stat.S_IMODE(a.st_mode)==0o600 and 0<a.st_size<=MAX_TEXT,"local_goal_txt_not_private")
        data=f.read(a.st_size+1)
        b=os.fstat(f.fileno())
    require(len(data)==a.st_size==b.st_size and a.st_mtime_ns==b.st_mtime_ns and a.st_ctime_ns==b.st_ctime_ns,
            "local_goal_txt_changed_during_read")
    try:
        text_intent(data.decode("utf-8"))
    except UnicodeError:
        raise GoalInputError("local_goal_txt_must_be_utf8") from None
    return data

def goal_view(data, *, new_record=False):
    """TXT is persistent desire, not a live claim, verification or authority."""
    view={"schema":VIEW,"kind":"goal_text","user_must_provide_goal_budget":False,
          "request_route":"goal-loop owned-window start","runtime_authority":False,
          "old_terminal_replay_allowed":False,"active_now_confirmed":False,"started":False,
          "desired_work":data is not None,"saved":data is not None,"created":new_record}
    if data is None:
        return {**view,"status":"no_saved_goal","message":"还没有保存目标。"}
    msg="目标已保存；等待获准的后台接续，没有启动执行。"
    return {**view,"status":"saved_pending_backend","reason":DENIED,
            "goal_text_sha256":sha(data),"verification":"no_official_engine_connected",
            "message":msg,"requires_current_authoritative_reconciliation":True}

def rename_no_replace(directory, tmp):
    lib=ctypes.CDLL(None,use_errno=True)
    try:
        call=lib.renameat2
    except AttributeError:
        raise GoalInputError("safe_goal_record_creation_unavailable") from None
    call.argtypes=(ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint)
    call.restype=ctypes.c_int
    if call(directory,os.fsencode(tmp),directory,os.fsencode(GOAL_FILE),RENAME_NOREPLACE):
        err=ctypes.get_errno()
        if err==errno.EEXIST:
            raise FileExistsError(err,os.strerror(err))
        if err in (errno.ENOSYS,errno.EINVAL,errno.EOPNOTSUPP):
            raise GoalInputError("safe_goal_record_creation_unavailable")
        raise OSError(err,os.strerror(err))

def persist_goal(goal):
    requested=text_intent(goal)["goal"].encode("utf-8")
    with desired_directory(create=True) as scope:
        prior=read_desired_bytes(scope)
        if prior is not None:
            require(prior==requested,"different_saved_goal_kept")
            os.fsync(scope)
            return goal_view(prior)
        name="._goal_stage_"+secrets.token_hex(12)
        fd=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=scope)
        try:
            with os.fdopen(fd,"wb") as f:
                f.write(requested)
                f.flush()
                os.fsync(f.fileno())
            try:
                rename_no_replace(scope,name)
            except FileExistsError:
                prior=read_desired_bytes(scope)
                require(prior==requested,"different_saved_goal_kept")
                os.fsync(scope)
                return goal_view(prior)
            os.fsync(scope)
        finally:
            with suppress(FileNotFoundError):
                os.unlink(name,dir_fd=scope)
        return goal_view(requested,new_record=True)

def show_goal():
    with desired_directory(create=False) as scope:
        return goal_view(read_desired_bytes(scope))

def map_prepared_spec(goal_intent, prepared):
    """Build argv only. The real root host must supply and independently verify prepared."""
    require(type(goal_intent) is dict and type(goal_intent.get("goal")) is str and
            goal_intent == text_intent(goal_intent["goal"]), "exact_goal_intent_required")
    require(type(prepared) is dict and set(prepared)=={"bound_intent_sha256","absolute_spec","spec_sha256"}
            and prepared["bound_intent_sha256"]==sha(wire(goal_intent)), "current_preparation_required")
    require(type(prepared["absolute_spec"]) is str, "prepared_spec_path_required")
    path=Path(prepared["absolute_spec"])
    raw=read_snapshot(path,prepared["spec_sha256"],limit=60000)
    spec=decode(raw)
    # This cross-check is not a substitute for the engine's separate exact spec/admissibility check.
    require(set(spec)=={"goal","context","artifacts","checks","holdout"} and spec["goal"]==goal_intent["goal"]
            and type(spec["context"]) is str and type(spec["artifacts"]) is list and spec["artifacts"]
            and type(spec["checks"]) is list and spec["checks"]
            and type(spec["holdout"]) is list, "spec_not_for_current_goal")
    return {"schema":"ieh.goal-owned-window-mapping/v1","status":"mapped_not_started",
            "argv":["goal-loop","owned-window","start","--spec",str(path)],
            "intent_sha256":prepared["bound_intent_sha256"],"spec_sha256":prepared["spec_sha256"],
            "official_dispatch_proven":False,"runtime_authority":False,"started":False}

def project_rolling(s):
    require(set(s)=={"protocol","active","terminal_marker_retained","marker_expires_wall_ms","runtime_authority"}
            and s["protocol"]==ROLLING and s["runtime_authority"] is False
            and type(s["terminal_marker_retained"]) is bool, "not_an_authority_free_rolling_projection")
    terminal=s["terminal_marker_retained"]
    require(count(s["marker_expires_wall_ms"], minimum=1) if terminal
            else s["marker_expires_wall_ms"] is None, "invalid_terminal_marker_shape")
    a=s["active"]
    if a is None:
        return ("closed_marker_reference_only" if terminal else "no_live_cursor_confirmed"), []
    require(not terminal and type(a) is dict and set(a)=={"revision","cursor"} and
            count(a["revision"],minimum=1), "invalid_rolling_cursor")
    c=a["cursor"]
    fields={"goal_id","operation_id","round","phase","next_input_size","spec_sha256","original_deadline_wall_ms"}
    require(type(c) is dict and c.get("phase") in ("ready","in_flight","awaiting_reconciliation"),
            "invalid_rolling_cursor")
    phase=c["phase"]
    if phase!="ready":
        fields.add("attempt_id")
    if phase=="awaiting_reconciliation":
        fields.update(("response_sha256","terminal_sha256"))
    require(set(c)==fields and hex_string(c["goal_id"],24) and hex_string(c["operation_id"],32)
            and count(c["round"],minimum=1) and count(c["next_input_size"],minimum=1,maximum=1000)
            and count(c["original_deadline_wall_ms"],minimum=1) and hex_string(c["spec_sha256"]),
            "invalid_rolling_cursor")
    if phase!="ready":
        require(hex_string(c["attempt_id"],32),"invalid_rolling_cursor")
    if phase=="awaiting_reconciliation":
        require(hex_string(c["response_sha256"]) and hex_string(c["terminal_sha256"]),"invalid_rolling_cursor")
    # The active row never proves acceptance. Never forward op, attempt, time, authorization or replay fields.
    return ("original_receiver_reconcile_only" if phase!="ready" else "original_scope_review_only"), []

def project_window(s):
    mandatory={"schema","goal_id","status","control_epoch","current_operation_id","goal_deadline","max_goal_turns",
       "goal_restart_cap","logical_parent_sha256","checkpoint_sha256","original_boot_matched","operations",
       "windows","native_actor_started","external_wake_used","official_backend_registered","product_release_ready"}
    require(set(s)==mandatory and s["schema"]==OWNED and s["official_backend_registered"] is False and
            s["native_actor_started"] is False and s["external_wake_used"] is False and
            s["product_release_ready"] is False and type(s["original_boot_matched"]) is bool,
            "not_an_authority_free_window_projection")
    require(hex_string(s["goal_id"],24) and count(s["control_epoch"],minimum=1) and
            s["status"] in ("active","paused","withdrawn","completed") and
            (s["current_operation_id"] is None or hex_string(s["current_operation_id"],32)) and
            all(s[k] is None for k in ("goal_deadline","max_goal_turns","goal_restart_cap")) and
            all(s[k] is None or hex_string(s[k]) for k in ("logical_parent_sha256","checkpoint_sha256")),
            "invalid_window_projection")
    require(s["status"]!="completed" or s["current_operation_id"] is None,"invalid_window_projection")
    require(type(s["operations"]) is list and len(s["operations"])<=4096 and
            type(s["windows"]) is list and len(s["windows"])<=8192,"invalid_window_projection")
    refs=[]
    seen=set()
    row_fields={"seq","op","idem","phase","generation","window_id","value","artifact_sha","passed","local_effect_count"}
    for item in s["operations"]:
        require(type(item) is dict and set(item)==row_fields and count(item["seq"],minimum=1) and
                item["seq"] not in seen and hex_string(item["op"],32) and hex_string(item["idem"]) and
                count(item["generation"]) and type(item["phase"]) is str and
                type(item["local_effect_count"]) is int and item["local_effect_count"] in (0,1),
                "invalid_window_operation_projection")
        seen.add(item["seq"])
        if item["phase"]=="committed_once" and type(item["passed"]) is int and item["passed"]==1:
            require(item["local_effect_count"]==1 and hex_string(item["artifact_sha"]),
                    "inconsistent_reported_checkpoint_progress")
            refs.append({"ordinal":item["seq"],"artifact_sha256":item["artifact_sha"]})
    terminal=s["status"] in ("completed","withdrawn")
    return ("terminal_history_reference_only" if terminal else "original_receiver_reconcile_only"), sorted(
        refs,key=lambda item:item["ordinal"])

def checkpoint_view(path, expected_digest):
    raw=read_snapshot(path,expected_digest)
    s=decode(raw)
    if s.get("protocol")==ROLLING:
        schema=ROLLING; disposition,refs=project_rolling(s)
    elif s.get("schema")==OWNED:
        schema=OWNED; disposition,refs=project_window(s)
    else:
        raise GoalInputError("unsupported_checkpoint_projection")
    return {"schema":VIEW,"kind":"migration_check","status":"report_only","source_schema":schema,
            "checkpoint_sha256":sha(raw),"disposition":disposition,"reported_progress_digest_refs":refs,
            "progress_independently_verified":False,"progress_refs_can_be_reviewed_by_current_host":True,
            "requires_current_host_reconciliation":True,"new_scope_started":False,
            "prior_terminal_replay_allowed":False,"runtime_authority":False,"writes_or_leases_claimed":False,
            "message":"只保留进度摘要供原范围核对。没有恢复授权，也不会重放旧任务。"}

class Parser(argparse.ArgumentParser):
    def error(self,_message):
        raise GoalInputError("invalid_goal_arguments")

def cli(argv=None):
    p=Parser(prog="ieh-goal",allow_abbrev=False,
             description="Save one unfinished Goal as private text; read status or review a checkpoint without replay.")
    p.add_argument("goal",nargs="?",help="plain goal text (no overall time, turn or restart options)")
    p.add_argument("--status",action="store_true",help="read the saved goal, without starting a task")
    p.add_argument("--migration-checkpoint",type=Path,help="exact privately exported progress projection (read only)")
    p.add_argument("--checkpoint-sha256",help="expected digest of this one migration checkpoint")
    try:
        a=p.parse_args(argv)
        if a.migration_checkpoint is not None or a.checkpoint_sha256 is not None:
            require(not a.status and a.goal is None and a.migration_checkpoint is not None and a.checkpoint_sha256 is not None,
                    "choose_either_goal_text_or_migration_preflight")
            value=checkpoint_view(a.migration_checkpoint,a.checkpoint_sha256)
            status=0
        elif a.status:
            require(a.goal is None,"choose_goal_text_or_status")
            value=show_goal()
            status=0
        else:
            value=persist_goal(a.goal)
            status=0
    except GoalInputError as exc:
        value={"schema":VIEW,"status":"denied","reason":str(exc),"started":False,"runtime_authority":False}
        status=2
    sys.stdout.write(json.dumps(value,ensure_ascii=False,sort_keys=True)+"\n")
    return status

if __name__=="__main__":
    raise SystemExit(cli())
