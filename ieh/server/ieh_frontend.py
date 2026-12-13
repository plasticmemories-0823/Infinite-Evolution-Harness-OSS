"""IEH frontend: exact local read projections, no worker or host actions."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import webbrowser

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from ieh_parent6_continue import saved_goal
from ieh_parent6_external_state import Parent6ExternalState
from ieh_parent6_external_status import (DB_NAME, _file_identity, _private_database_identity, _project_for,
                                         project_external_snapshot)
from ieh_seat_feed import CAP, SECRET_SHAPE, Denied, FeedError, LocalView, SeatFeed, _wire
from ieh_support import IEHError, loads
from ieh_workflow_review_view import read_review_view, valid_pin

_SHA = re.compile(r"[a-f0-9]{64}")
_OP = re.compile(r"[a-f0-9]{32}")
_EPOCH = re.compile(r"[a-f0-9]{32}")
_MESSAGE = re.compile(r"([a-f0-9]{16})\.([1-9][0-9]{0,15})")
_ERROR = (IEHError, OSError, ValueError, LookupError, TypeError, RuntimeError, sqlite3.Error, ImportError)
_BINDING = "ieh.frontend.conversation-binding/v1"
_MODES = "ieh.frontend.modes/v1"
_SEAT_CHECKPOINT = "ieh.frontend.seat-checkpoint/v1"
_CONTINUITY_SCHEMA = "ieh.parent6-continuity/v1"
_CONTINUITY_STATES = frozenset(("working","queued","stale_receipt","awaiting_reconciliation",
    "waiting_grant","waiting_approval","waiting_material","waiting_host","ready",
    "no_approved_successor","paused","closed","unknown"))
_TERMINAL = frozenset(("SUCCEEDED","RETRYABLE_FAILED","FAILED"))
_AUTO_TRAIN_SCHEMA = "ieh.training-auto-status/v1"
_AUTO_TRAIN_PHASES = frozenset(("off","enabled","catalog_attached","new_pin_queued","evaluating",
                                "effect_pending","duplicate_behavior","verified_reference_only",
                                "advisory_verified_in_isolation",
                                "waiting_no_new_source","source_rejected","paused","stopped","stopped_on_failure"))
_TRAIN_PHASES = frozenset(("off","enabled","selected","evaluating","pending_review","rejected","reconcile_required"))
_PLAN_SCHEMA = "ieh.plan-external-work/v1"
_PLAN_PHASES = frozenset(("awaiting_visible_card","awaiting_owner_choice","approved_waiting_original_worker",
                          "expired","withdrawn","reconcile_only","completed","failed"))
_NOW_LIMIT = 253402300799000  # Timestamp formatting limit, not an execution deadline.


def _matches(regex, value):
    return type(value) is str and regex.fullmatch(value) is not None


def _milliseconds(value, *, end=_NOW_LIMIT):
    return type(value) is int and 0 < value <= end


def _iso(ms):
    return datetime.fromtimestamp(ms/1000, tz=timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _readonly_dir(path):
    if not isinstance(path, Path) or not path.is_absolute() or path.resolve(strict=True) != path:
        raise ValueError("explicit private directory is required")
    s = path.lstat()
    if s.st_uid != os.geteuid() or not stat.S_ISDIR(s.st_mode) or stat.S_IMODE(s.st_mode) != 0o700:
        raise ValueError("explicit private directory is required")
    return s.st_dev, s.st_ino


def _binding_document(path):
    parent = path.parent
    anchor = _readonly_dir(parent)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
    df = os.open(parent, flags | os.O_DIRECTORY)
    try:
        ds = os.fstat(df)
        if (ds.st_dev, ds.st_ino) != anchor:
            return None
        fd = os.open(path.name, flags, dir_fd=df)
        with os.fdopen(fd, "rb") as f:
            a = os.fstat(f.fileno())
            if (a.st_uid != os.geteuid() or not stat.S_ISREG(a.st_mode) or stat.S_IMODE(a.st_mode) != 0o600
                    or a.st_nlink != 1 or not 0 < a.st_size <= 4096):
                return None
            raw = f.read(4097)
            b = os.fstat(f.fileno())
        if (len(raw) != a.st_size or (a.st_mtime_ns, a.st_ctime_ns, a.st_ino) !=
                (b.st_mtime_ns, b.st_ctime_ns, b.st_ino)):
            return None
    finally:
        os.close(df)
    d = loads(raw, 4096, "invalid_frontend_view_binding")
    if (set(d) != {"schema","goal_id","project_id","feed_dir","feed_epoch","viewer"} or d["schema"] != _BINDING
            or not _matches(_SHA,d["goal_id"]) or not _matches(_SHA,d["project_id"])
            or not _matches(_EPOCH,d["feed_epoch"]) or not _matches(CAP,d["viewer"])
            or type(d["feed_dir"]) is not str):
        return None
    return d


def _safe_text(value, limit, *credentials):
    if type(value) is not str or not value.strip() or len(value.encode("utf-8")) > limit:
        return None
    if (SECRET_SHAPE.search(value) or any(k and k in value for k in credentials)
            or any(ord(c) < 32 and c not in "\t\n" or 127 <= ord(c) <= 159 for c in value)):
        return None
    return value


def _message_key(record):
    match = _MESSAGE.fullmatch(record.get("id", "")) if type(record) is dict and type(record.get("id")) is str else None
    return (match[1],int(match[2])) if match else None


def _record_after(record, start, *secrets_):
    key = _message_key(record)
    if key is None or key[0] != start[0] or key[1] <= start[1]:
        return None
    text = _safe_text(record.get("text"), 16384, *secrets_)
    if text is None or type(record.get("at")) is not str:
        return None
    # Retain original text, order and pseudonymous ID only. Never add instructions/logs.
    return {"id":record["id"], "text":text, "at":record["at"]}


@dataclass(frozen=True)
class Sources:
    state: Path | None
    goal_id: str | None
    project_id: str | None
    messages: Path | None = None
    plan_state: Path | None = None
    plan_id: str | None = None
    training_state: Path | None = None
    training_scope: str | None = None
    training_auto_state: Path | None = None
    training_auto_scope: str | None = None
    continuity_plan: Path | None = None
    continuity_plan_sha: str | None = None
    review_scope_sha256: str | None = None


def _goal_data(config, now):
    if config.state is None or not _matches(_SHA, config.goal_id) or not _matches(_SHA, config.project_id):
        return None, None, None
    path = config.state
    try:
        if _project_for(path, config.goal_id) != config.project_id:
            return None, None, None
        before, original = saved_goal()
        if before != config.goal_id or type(original) is not str:
            return None, None, None
        p = path / DB_NAME
        inode = _file_identity(p)
        view = Parent6ExternalState(p, read_only=True).read_view(config.goal_id, project_id=config.project_id)
        if ((before, original) != saved_goal() or _project_for(path, config.goal_id) != config.project_id
                or _file_identity(p) != inode):
            return None, None, None
        frame = project_external_snapshot(view, config.goal_id, project_id=config.project_id, now_ms=now)
        if (view["goal_id"] != config.goal_id or view["project_id"] != config.project_id
                or view["goal_text_sha256"] != config.goal_id
                or view["status"] not in ("ACTIVE","PAUSED","ACCEPTED","CANCELLED")
                or all(o["reason"] == "scope_mismatch" for o in frame["seats"])):
            return None, None, None
        return view, frame, original
    except _ERROR:
        return None, None, None


def _saved_unbound(config, key):
    # A caller explicitly chose the stored intent without a runtime source.
    # Never turn a missing/disconnected configured ledger into "only saved".
    if config.state is not None or config.project_id is not None or not _matches(_SHA,config.goal_id):
        return None
    try:
        goal,text=saved_goal()
        if goal == config.goal_id and type(text) is str:
            return {"phase":"saved","text":_safe_text(text,2048,key),"created_at_ms":None,"elapsed_ms":None}
    except _ERROR:
        pass
    return None


def _continuity(config, view, frame, now):
    def unavailable():
        return {"state":"unconfirmed","lanes":[],"working_seats":[],"valid_until_ms":None}

    if view is None or frame is None:
        return unavailable() if config.state is not None else None
    if view["status"] != "ACTIVE":
        return None
    has_plan=config.continuity_plan is not None or config.continuity_plan_sha is not None
    if has_plan and (config.continuity_plan is None or not _matches(_SHA,config.continuity_plan_sha)):
        return unavailable()
    try:
        from ieh_parent6_continuity import read_status
        info=read_status(config.state,config.goal_id,project_id=config.project_id,
                         plan=config.continuity_plan,plan_sha256=config.continuity_plan_sha,now_ms=now)
        if (type(info) is not dict or info.get("schema") != _CONTINUITY_SCHEMA
                or info.get("status") != "observed" or info.get("dispatch_performed") is not False
                or info.get("goal_id") != config.goal_id
                or info.get("project_id") != config.project_id or info.get("goal_phase") != "ACTIVE"
                or info.get("goal_epoch") != view["goal_epoch"]
                or not _milliseconds(info.get("observed_at_ms"),end=now+1000)
                or info["observed_at_ms"] < now-3500
                or not _milliseconds(info.get("valid_until_ms"),end=now+5_000)
                or info["valid_until_ms"] <= max(now,info["observed_at_ms"])
                or (has_plan and info.get("plan_state") not in {"pinned_unverified_parent","parent_verified"})
                or type(info.get("lanes")) is not list):
            return unavailable()
        operations={row["seat"]:row["operation"] for row in view["workers"]}
        observations={row["seat"]:row for row in frame["seats"]}
        safe=[]
        deadlines=[]
        seen=set()
        for lane in info["lanes"]:
            if (type(lane) is not dict or type(lane.get("seat")) is not int
                    or lane["seat"] not in range(1,6) or lane["seat"] in seen):
                return unavailable()
            seat=lane["seat"]
            seen.add(seat)
            phase=lane.get("state")
            if phase not in _CONTINUITY_STATES:
                phase="unknown"
            op=operations.get(seat)
            if phase == "working":
                receipt=observations.get(seat) or {}
                verified=receipt.get("receipt") or {}
                expiry=lane.get("valid_until_ms")
                # Read-only phase plus the exact current, still fresh worker
                # receipt. A schedulable/claimed lane does not qualify.
                if (lane.get("active_work_confirmed") is not True
                        or receipt.get("status") != "working"
                        or not op or not _matches(_OP,lane.get("operation_id"))
                        or lane["operation_id"] != op.get("operation_id") or lane["operation_id"] != verified.get("operation_id")
                        or type(lane.get("round")) is not int or lane["round"] != op.get("round")
                        or not _milliseconds(expiry) or now >= expiry
                        or not _milliseconds(receipt.get("valid_until_ms")) or expiry > receipt["valid_until_ms"]):
                    phase="stale_receipt"
                else:
                    deadlines.append(expiry)
            if phase=="queued":
                # A real durable offered operation is executable, not a
                # proposal. Even before a claim, no confirmed work is a gap.
                if (not op or op.get("status")!="AUTHORIZED" or op.get("authorization")!="GRANTED"
                        or op.get("dispatch_state")!="UNCLAIMED" or op.get("operation_id")!=lane.get("operation_id")
                        or type(lane.get("round")) is not int or op.get("round")!=lane.get("round")):
                    phase="unknown"
            # This is a second read of the ledger. Even advisory wait states
            # must be about the operation already projected in this frame,
            # not a successor that appeared (or an old op that disappeared)
            # between the two reads.
            if phase in ("waiting_approval","waiting_material","waiting_host","ready","no_approved_successor"):
                if op is None:
                    if lane.get("operation_id") is not None or lane.get("round") is not None:
                        phase="unknown"
                elif (op.get("operation_id")!=lane.get("operation_id") or type(lane.get("round")) is not int
                      or op.get("round")!=lane["round"]):
                    phase="unknown"
            if phase in ("waiting_approval","waiting_material","waiting_host") and not has_plan:
                if phase=="waiting_approval":
                    phase="ready" if lane.get("reason")=="first_work_requires_existing_enrollment" else "no_approved_successor"
                else:
                    phase="unknown"
            safe.append({"seat":seat,"state":phase})
        if seen != set(range(1,6)):
            return unavailable()
        safe.sort(key=lambda row:row["seat"])
        working=[row["seat"] for row in safe if row["state"]=="working"]
        phases={row["state"] for row in safe}
        if "queued" in phases:
            health="fault_unstarted_work"
        elif working:
            health="running"
        else:
            priority=("awaiting_reconciliation","stale_receipt","waiting_approval",
                      "waiting_material","waiting_host","ready","no_approved_successor","waiting_grant")
            health=next((p for p in priority if p in phases),"unconfirmed")
        return {"state":health,"lanes":safe,"working_seats":working,
                "valid_until_ms":min(*deadlines,info["valid_until_ms"]) if health=="running" else None}
    except _ERROR:
        return unavailable()


def _linked_messages(config, raw_goal, key, now):
    if config.messages is None or raw_goal is None:
        return {}
    try:
        d = _binding_document(config.messages)
        if not d or (d["goal_id"], d["project_id"]) != (config.goal_id, config.project_id):
            return {}
        directory = Path(d["feed_dir"])
        anchor = _readonly_dir(directory)
        feed = SeatFeed(directory, clock=lambda:now/1000)
        inode = _file_identity(feed.path)
        snap = feed.snapshot(d["viewer"])
        if (snap["cursor"].split(".",1)[0] != d["feed_epoch"] or d != _binding_document(config.messages)
                or _readonly_dir(directory) != anchor or _file_identity(feed.path) != inode):
            return {}
        visible = {}
        for row in snap["seats"]:
            goal = row.get("goal")
            start = _message_key(goal)
            if start is None or goal["text"] != raw_goal or row.get("source") != "registered":
                continue
            cap = d["viewer"]
            transcript = []
            for it in row["conversation"]:
                if (it["role"],it["source"]) not in {("user","operator"),("assistant","seat")}:
                    continue
                m = _record_after(it,start,cap,key)
                if m:
                    transcript.append({**m,"role":it["role"],"source":it["source"]})
            last = _record_after(row.get("latest_reply"),start,cap,key)
            params = row.get("model_params")
            # Configured parameters and verified launch receipts remain separately labelled.
            # Do not map a feed turn to an external operation by its number alone.
            models = {k:params.get(k) for k in ("configured","launch")} if type(params) is dict else None
            visible[row["id"]] = {"latest_reply":last,"conversation":transcript,
                                  "history_visible":row["history_visible"],"history_truncated":row["history_truncated"],
                                  "model_params":models,"work_time":row["work_time"],"feed_state":row["state"],
                                  "goal":{"id":goal["id"],"text":raw_goal,"at":goal["at"]}}
        return visible
    except _ERROR:
        return {}


def _historical_plan_round(config, view, worker, data, now):
    """The Plan reader verified all three anchors; confirm their old round still belongs here."""
    # No new Plan commands, owner authority, worker grant files, or raw
    # material. Open only this project's existing ledger in read-only mode.
    path = config.state / DB_NAME
    identity = _private_database_identity(path)
    if (identity is None or _project_for(config.state,config.goal_id)!=config.project_id
            or saved_goal()[0]!=config.goal_id):
        return False
    db = Parent6ExternalState(path,read_only=True)
    seat, work, epoch = data["seat"],data["work_operation_id"],view["goal_epoch"]
    present = worker["operation"]
    with db._base._tx() as tx:
        route=db._route(tx,config.goal_id,config.project_id)
        goal=db._base._goal(tx,config.goal_id)
        grant=db._grant(tx,config.goal_id,seat)
        bound=db._base._worker(tx,config.goal_id,seat)
        head=db._base._latest(tx,bound)
        raw=db._row(tx,work)
        if (db._base._identity!=identity or goal["status"]!="ACTIVE" or goal["goal_epoch"]!=epoch
                or grant is None or grant["grant_status"]!="ACTIVE"
                or worker["worker_generation"]!=grant["generation"]
                or worker["binding_id"]!=bound["binding_id"] or bound["binding_id"]!=grant["binding_id"]
                or raw is None or raw["goal_id"]!=config.goal_id or raw["seat"]!=seat
                or head is None or head["operation_id"]!=present["operation_id"]
                or head["goal_epoch"]!=epoch or head["binding_id"]!=bound["binding_id"]):
            return False
        old=db._op_view(tx,route,raw)
        if (old is None or old["origin"]!="external_pull" or old["project_id"]!=config.project_id
                or old["goal_epoch"]!=epoch or old["binding_id"]!=bound["binding_id"]
                or old["worker_generation"]!=grant["generation"]
                or not (old["round"]<head["round"] or work==head["operation_id"] and old["round"]==head["round"])
                or old["status"] not in _TERMINAL or old["authorization"]!="CLOSED"
                or old["needs_reconciliation"] is not False
                or old["started_source"]!="external_pull" or old["terminal_source"]!="external_pull"
                or not _milliseconds(old["started_at_ms"],end=data["started_at_ms"])
                or not _milliseconds(old["terminal_at_ms"],end=now)
                or old["terminal_at_ms"]<data["terminal_at_ms"]):
            return False
    return (_private_database_identity(path)==identity and _project_for(config.state,config.goal_id)==config.project_id
            and saved_goal()[0]==config.goal_id)


def _plan(config, view, now):
    if (not view or view.get("status") != "ACTIVE" or config.plan_state is None
            or not _matches(_SHA,config.plan_id)):
        return "unknown",None
    try:
        anchor = _readonly_dir(config.plan_state)
        from ieh_plan_work import read_status
        data = read_status(config.plan_state,expected_revision_sha256=config.plan_id)
        phase = data.get("status")
        if (data.get("schema") != _PLAN_SCHEMA or data.get("source") != "external_pull_plan"
                or data.get("goal_id") != config.goal_id or data.get("project_id") != config.project_id
                or data.get("revision_sha256") != config.plan_id or phase not in _PLAN_PHASES
                or _readonly_dir(config.plan_state) != anchor):
            return "unknown",None
        seat, work = data.get("seat"), data.get("work_operation_id")
        if type(seat) is not int or seat not in range(1,6) or not _matches(_OP,work):
            return "unknown",None
        row = next((r for r in view["workers"] if r["seat"] == seat),None)
        op = row.get("operation") if row else None
        if not op or row.get("grant_status")!="ACTIVE":
            return "unknown",None
        current=(op.get("operation_id")==work and op.get("goal_epoch")==view["goal_epoch"]
                 and op.get("status")=="STARTED" and op.get("authorization")=="GRANTED"
                 and op.get("needs_reconciliation") is False)
        count = data.get("receipt_count")
        if (type(count) is not int or not 0 <= count <= 3
                or data.get("claim_observed") is not (count >= 1)
                or data.get("start_observed") is not (count >= 2)
                or data.get("terminal_observed") is not (count == 3)):
            return "unknown",None
        plan_ref = data.get("operation_id")
        if plan_ref is not None and (not _matches(_SHA,plan_ref) or plan_ref == work):
            return "unknown",None
        if count and not plan_ref:
            return "unknown",None
        if count >= 2 and not _milliseconds(data.get("started_at_ms"),end=now):
            return "unknown",None
        if count == 3 and phase not in ("completed","failed"):
            return "unknown",None
        if phase in ("awaiting_visible_card","awaiting_owner_choice","approved_waiting_original_worker") and count != 0:
            return "unknown",None
        if phase in ("completed","failed"):
            hashes = data.get("receipt_sha256")
            started, ended = data.get("started_at_ms"),data.get("terminal_at_ms")
            if (not plan_ref or count != 3 or type(hashes) is not list or len(hashes) != 3
                    or not all(_matches(_SHA,r) for r in hashes) or len(set(hashes)) != 3
                    or not _milliseconds(started,end=now) or not _milliseconds(ended,end=now)
                    or started > ended or not _matches(_SHA,data.get("result_sha256"))
                    or data.get("replay_authorized") is not False):
                return "unknown",None
            if not current:
                # Re-read the same immutable Plan revision after checking the
                # original Goal round. Never use a copied or replaced view.
                if (_historical_plan_round(config,view,row,data,now)
                        and read_status(config.plan_state,expected_revision_sha256=config.plan_id)==data
                        and _readonly_dir(config.plan_state)==anchor and saved_goal()[0]==config.goal_id):
                    return phase,"historical_terminal"
                return "unknown",None
        if not current:
            return "unknown",None
        if phase == "approved_waiting_original_worker" and not plan_ref:
            return "unknown",None
        # The v1 ledger's reconcile_only remains the control state. Record
        # separate witnessed evidence so the view can distinguish claim from
        # actual start without inferring liveness or authorizing continuation.
        return phase,(None,"claim","start","terminal")[count]
    except _ERROR:
        return "unknown",None


def _training(config):
    if config.training_state is None or not _matches(_SHA, config.training_scope):
        return "unknown"
    try:
        from ieh_training_mode_status import read_training_status
        payload = read_training_status(config.training_state, config.training_scope)
        phase = payload.get("phase")
        if payload.get("schema") == "ieh.training-chat0-view/v1" and phase in _TRAIN_PHASES:
            return phase
    except _ERROR:
        pass
    return "unknown"


def _auto_training(config, now):
    target, expected = config.training_auto_state,config.training_auto_scope
    if target is None or not _matches(_SHA,expected):
        return None
    try:
        anchor = _readonly_dir(target)
        from ieh_training_auto import read_status
        payload = read_status(target,expected_scope_id=expected)
        phase = payload.get("phase")
        observed,updated = payload.get("observed_at_ms"),payload.get("updated_at_ms")
        enabled, held = payload.get("enabled"),payload.get("runner_lock_held")
        if (payload.get("schema") != _AUTO_TRAIN_SCHEMA or payload.get("scope_id") != expected
                or phase not in _AUTO_TRAIN_PHASES or payload.get("local_advisory_only") is not True
                or payload.get("runtime_changed") is not False or payload.get("native_background_wake") is not False
                or type(enabled) is not bool or type(held) is not bool
                or not _milliseconds(observed,end=now+5_000) or observed < now-5_000
                or not _milliseconds(updated,end=observed) or _readonly_dir(target) != anchor):
            return None
        count = payload.get("isolated_active_count")
        confirmed = (payload.get("isolated_catalog_confirmed") is True and type(count) is int
                     and 0 <= count <= 2**53-1)
        if phase == "catalog_attached" and not confirmed:
            return None
        if phase == "advisory_verified_in_isolation":
            receipt = payload.get("isolated_last_receipt_sha256")
            if (not confirmed or count == 0 or not _matches(_SHA,receipt)
                    or payload.get("last_receipt_sha256") != receipt):
                return None
        # A durable phase outlives the process. Presence is only the
        # authenticated scope's lock observation, never evidence of work.
        runner_state = "present" if held else "recovery_pending" if enabled else "disconnected"
        return {"phase":phase,"recorded_at_ms":updated,"runner_state":runner_state,
                "isolated_catalog_confirmed":confirmed,"isolated_active_count":count if confirmed else None,
                "active_work_confirmed":False}
    except _ERROR:
        return None


def _expired_terminal(observing, op, now):
    # An expired frame from this projector has already passed current Goal,
    # project, epoch, worker binding and receipt validation. Such a terminal
    # receipt remains a fact about that round, not proof of current presence.
    if observing["reason"] != "expired" or not op:
        return None
    kind, stamp = op.get("terminal_kind"), op.get("terminal_at_ms")
    if (kind not in _TERMINAL or (op.get("status"),op.get("last_kind")) != (kind,kind)
            or (op.get("terminal_source"),op.get("last_source")) != ("external_pull","external_pull")
            or stamp != op.get("last_observed_at_ms") or not _milliseconds(stamp,end=now)
            or not op.get("terminal_receipt_id") or op["terminal_receipt_id"] != op.get("last_receipt_id")
            or not _matches(_SHA,op.get("terminal_evidence_sha256"))
            or op["terminal_evidence_sha256"] != op.get("last_evidence_sha256")):
        return None
    verdict = op.get("verdict")
    outcome = ("met" if kind == "SUCCEEDED" and verdict == "MET" else
               "unmet" if verdict == "UNMET" else
               "failed" if kind in ("FAILED","RETRYABLE_FAILED") else "settled")
    return {"kind":kind,"round":str(op["round"]),"source":"external_pull","at_ms":stamp,"outcome":outcome}


def _seat_checkpoint(view, frame, seat, worker, sight, op, state, receipt, last_terminal, lane, now):
    """An owner-local checkpoint, not a new claim or proof of continuous work."""
    def pulse(phase, *, anchor=None, expiry=None, exact_round=False):
        n=op.get("round") if exact_round and op else None
        number=str(n) if type(n) is int and 0<n<=2**63-1 else None
        return {"phase":phase,"since_ms":anchor,"valid_until_ms":expiry,"round":number}

    if view is None or frame is None or sight is None:
        return pulse("source_unavailable")
    until=frame.get("valid_until_ms")
    if not _milliseconds(until,end=now+5_000) or now>=until:
        return pulse("unconfirmed")
    if view["status"]=="PAUSED":
        return pulse("paused",expiry=until)
    if view["status"] in ("ACCEPTED","CANCELLED"):
        return pulse("closed",expiry=until)
    if seat==6:
        return pulse("parent",expiry=until)
    if worker.get("grant_status")!="ACTIVE":
        return pulse("waiting_grant",expiry=until)

    reason=sight.get("reason")
    if state=="working" and op and receipt:
        started,stamp,stop=sight.get("started_at_ms"),receipt["at_ms"],sight.get("valid_until_ms")
        if (op.get("goal_epoch")==view["goal_epoch"] and receipt.get("source")=="external_pull"
                and receipt.get("kind") in ("STARTED","PROGRESS")
                and _milliseconds(started,end=stamp) and _milliseconds(stop,end=until) and now<stop):
            return pulse("working",anchor=started,expiry=stop,exact_round=True)
        return pulse("unconfirmed")
    if op and op.get("status")=="AUTHORIZED" and op.get("authorization")=="GRANTED":
        if reason=="awaiting_start" and op.get("dispatch_state")=="UNCLAIMED":
            at=op.get("authorized_at_ms")
            if _milliseconds(at,end=now):
                return pulse("queued",anchor=at,expiry=until,exact_round=True)
        if reason=="awaiting_reconciliation" and op.get("dispatch_state")=="ATTEMPTED":
            at=op.get("dispatch_attempted_at_ms")
            if _milliseconds(at,end=now) and now<at+15_000:
                return pulse("claimed",anchor=at,expiry=min(until,at+15_000),exact_round=True)
    if reason=="awaiting_reconciliation":
        return pulse("reconciling",expiry=until,exact_round=True)
    if reason=="expired" and op and op.get("status")=="STARTED":
        return pulse("stale_receipt",expiry=until,exact_round=True)

    # A trusted completed seat is not the Goal's global completion. A dated
    # terminal receipt can be shown separately from its next plan checkpoint.
    next_step = {"no_approved_successor":"waiting_successor","ready":"candidate",
                 "waiting_approval":"waiting_approval","waiting_material":"waiting_material",
                 "waiting_host":"waiting_host"}.get(lane)
    if op is None and lane=="ready" and reason=="missing":
        return pulse("waiting_offer",expiry=until)
    if last_terminal and last_terminal.get("outcome")=="met" and next_step:
        return pulse(next_step,expiry=until,exact_round=True)
    if state=="completed":
        if next_step in ("waiting_approval","waiting_material","waiting_host"):
            return pulse(next_step,expiry=until,exact_round=True)
        return pulse("completed",expiry=until,exact_round=True)
    if receipt and state!="working":
        phase=("failed" if receipt["kind"]=="FAILED" else
               "unmet" if receipt["kind"]=="RETRYABLE_FAILED" or op.get("verdict")=="UNMET" else "settled")
        return pulse(phase,expiry=until,exact_round=True)
    if last_terminal:
        # Historical facts remain in last_terminal, not a current-state badge.
        return pulse("waiting_successor" if last_terminal["outcome"]=="met" else "terminal_history",
                     expiry=until,exact_round=True)
    return pulse("unconfirmed")


def _seats(view, frame, messages, now, continuity=None):
    sight = {o["seat"]:o for o in frame["seats"]} if frame is not None else {}
    workers = {row["seat"]:row for row in view["workers"]} if view is not None else {}
    lanes = {row["seat"]:row["state"] for row in (continuity or {}).get("lanes",())}
    entries = []
    for seat in range(1,7):
        verified_text = messages.get(seat)
        observing = sight.get(seat)
        worker=workers.get(seat,{})
        op=worker.get("operation")
        state, observed, expires, receipt, turn, note = "unknown", None, None, None, None, "待确认"
        last_terminal = None
        if observing:
            last_terminal = _expired_terminal(observing,op,now)
            rec = observing.get("receipt")
            if rec and observing["status"] in ("working","idle"):
                receipt = {"kind":rec["kind"],"round":rec["round"],"source":"external_pull","at_ms":rec["at_ms"]}
                observed = _iso(rec["at_ms"])
                expires = _iso(observing["valid_until_ms"])
                if observing["status"] == "working":
                    state, note = "working", "外置开工回执"
                    n = int(rec["round"])
                    turn = {"number":n,"stage":"executing"} if n <= 2147483647 else None
                elif rec["kind"] == "FAILED":
                    state, note = "failed", "本轮失败"
                elif op.get("verdict") == "MET":
                    state, note = "completed", "本席本轮验收通过"
                elif op.get("verdict") == "UNMET":
                    state, note = "waiting", "本轮未达标"
                else:
                    state, note = "idle", "本轮已结算"
            elif (op and op.get("status") == "AUTHORIZED" and op.get("authorization") == "GRANTED"
                  and observing["reason"] == "awaiting_start" and op.get("dispatch_state") == "UNCLAIMED"):
                state, note = "waiting", "有任务待领取"
                observed, expires = _iso(now), _iso(frame["valid_until_ms"])
            elif (op and op.get("status") == "AUTHORIZED" and op.get("authorization") == "GRANTED"
                  and observing["reason"] == "awaiting_reconciliation" and op.get("dispatch_state") == "ATTEMPTED"
                  and _milliseconds(op.get("dispatch_attempted_at_ms"),end=now)
                  and now-op["dispatch_attempted_at_ms"] < 15_000):
                state, note = "waiting", "已领取，等待开工回执"
                observed, expires = _iso(now), _iso(frame["valid_until_ms"])
            elif observing["reason"] == "awaiting_reconciliation" or (op and op.get("needs_reconciliation") is True):
                note = "等待原操作对账"
        if view is None:
            note = "状态源未连接"
        checkpoint=_seat_checkpoint(view,frame,seat,worker,observing,op,state,receipt,last_terminal,lanes.get(seat),now)
        row = {"id":seat,"source":"registered" if observing or verified_text else "unavailable",
               "state":state,"observed_at":observed,"expires_at":expires,"goal":None,"turn":turn,
               "model_params":None,"conversation":[],"latest_reply":None,"history_visible":False,
               "history_truncated":False,"work_time":None,"external":{"note":note,"receipt":receipt,
               "last_terminal":last_terminal,"conversation_ready":verified_text is not None,
               "checkpoint":checkpoint}}
        if verified_text:
            row.update({k:verified_text[k] for k in ("goal","model_params","conversation","latest_reply",
                                                     "history_visible","history_truncated")})
            # Keep confirmed work durations distinct from elapsed wall time.
            if (state == "working" and verified_text["feed_state"] == "working"
                    or state not in ("working","unknown") and verified_text["feed_state"] != "working"):
                row["work_time"] = verified_text["work_time"]
        entries.append(row)
    return entries


class Frontend:
    def __init__(self, sources, *, clock_ms=None, review_source=None):
        self.sources = sources
        self._review_source = review_source
        self._clock_ms = clock_ms if clock_ms is not None else lambda: time.time_ns() // 1_000_000
        self._key = secrets.token_urlsafe(32)

    def viewer(self):
        return self._key

    def revision(self, viewer):
        return self.snapshot(viewer)["cursor"]

    def _review(self, view):
        config=self.sources
        return read_review_view(config.review_scope_sha256,self._review_source,view,
                                refresh_view=lambda: _goal_data(config,self._clock_ms())[0])

    def review_status(self):
        """Authorized host-only adapter; does not read conversation, Plan or Training."""
        if self._review_source is None or not valid_pin(self.sources.review_scope_sha256):
            return self._review(None)
        view,_,_=_goal_data(self.sources,self._clock_ms())
        return self._review(view)

    def snapshot(self, viewer):
        if type(viewer) is not str or not _matches(CAP,viewer) or not hmac.compare_digest(viewer,self._key):
            raise Denied("frontend viewer not authorized")
        config = self.sources
        now = self._clock_ms()
        view, frame, text = _goal_data(config,now)
        messages = _linked_messages(config,text,self._key,now)
        continuity=_continuity(config,view,frame,now)
        seats = _seats(view,frame,messages,now,continuity)
        global_goal = {"phase":"unknown","text":None,"created_at_ms":None,"elapsed_ms":None}
        if view:
            ended = view["status"] in ("ACCEPTED","CANCELLED")
            opened, updated = view.get("created_at_ms"), view.get("updated_at_ms")
            end = updated if ended else now
            elapsed = end-opened if _milliseconds(opened,end=now) and _milliseconds(end,end=now) and end>=opened else None
            global_goal = {"phase":view["status"].lower(),"text":_safe_text(text,2048,self._key),
                           "created_at_ms":opened if _milliseconds(opened,end=now) else None,"elapsed_ms":elapsed}
        elif (saved := _saved_unbound(config,self._key)) is not None:
            global_goal=saved
        using_auto = config.training_auto_state is not None or config.training_auto_scope is not None
        auto = _auto_training(config,now) if using_auto else None
        phase = auto["phase"] if auto else "unknown" if using_auto else _training(config)
        plan_phase, plan_evidence = _plan(config,view,now)
        review=self._review(view).wire()
        workspace = {"schema":_MODES,"goal":global_goal,"goal_continuity":continuity,
                     "seat_checkpoint_schema":_SEAT_CHECKPOINT,
                     "plan_phase":plan_phase,"plan_evidence":plan_evidence,"review":review,
                     "training_phase":phase,"training_view_source":"auto" if using_auto else "evaluation",
                     "training_auto":auto,"dialogue":"authorized" if messages else "unavailable",
                     "observed_at_ms":now}
        # Advancing the frame reflects a fresh read. It does not renew worker evidence.
        cursor = hashlib.sha256(_wire({"seats":seats,"workspace":workspace})).hexdigest()
        return {"schema":"ieh.seats/v1","seats":seats,"workspace":workspace,"cursor":cursor}


def _auto_open(url, *, no_open=False, env=None, opener=None):
    if no_open:
        return "disabled"
    env = os.environ if env is None else env
    if sys.platform.startswith("linux") and not any(env.get(k) for k in ("DISPLAY","WAYLAND_DISPLAY")):
        return "headless"
    try:
        if opener is None and sys.platform.startswith("linux"):
            default = shutil.which("xdg-open",path=env.get("PATH"))
            if default is not None:
                # On desktops this invokes the user's configured default, without
                # running a shell or sending key material to it.
                subprocess.Popen([default,url],env=env,stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                 close_fds=True,start_new_session=True)
                return "requested"
        open_now = webbrowser.open_new_tab if opener is None else opener
        return "requested" if open_now(url) is True else "unavailable"
    except (OSError, webbrowser.Error):
        return "unavailable"


def main(argv=None, *, review_source=None):
    p=argparse.ArgumentParser(prog="ieh-frontend", allow_abbrev=False,
                              description="IEH 本机只读工作台。打开本机浏览器，不唤醒工位。")
    p.add_argument("--state",type=Path,help="外置 Goal 私有本机状态目录")
    p.add_argument("--goal-id",help="当前已保存 Goal 的确切 SHA-256")
    p.add_argument("--project-id",help="本机外置同一项目的确切绑定")
    p.add_argument("--conversation-binding",type=Path,help="受信发布者明确绑定的本机私有只读会话许可")
    p.add_argument("--plan-state",type=Path,help="明确选定的本机 Plan 私有目录")
    p.add_argument("--plan-id",help="Plan 的确切修订摘要（前端也核对同一 Goal）")
    p.add_argument("--training-state",type=Path,help="明确选定的本机 Training 私有目录")
    p.add_argument("--training-scope-id",help="Training 评测的确切只读作用域")
    p.add_argument("--training-auto-state",type=Path,help="明确绑定自主训练的私有目录；不运行或停止训练")
    p.add_argument("--training-auto-scope-id",help="自主训练的确切只读作用域；无源不回退评测")
    p.add_argument("--continuity-plan",type=Path,help="可选的宿主冻结续做计划，仅只读")
    p.add_argument("--continuity-plan-sha256",help="续做计划原始文件的确切 SHA-256")
    p.add_argument("--review-scope-sha256",help="只读选择确切审片范围；没有可信宿主仍显示未接")
    p.add_argument("--require-active",action="store_true",help=argparse.SUPPRESS)
    p.add_argument("--port",type=int,default=0,help="只监听 127.0.0.1；0 自动分配")
    p.add_argument("--no-open",action="store_true",help="不调用本机浏览器；只打印私有回环链接")
    p.add_argument("--snapshot",action="store_true",help="终端只读一次；不启动浏览器或监听")
    p.add_argument("--watch",action="store_true",help="终端每秒读取；不启动浏览器或监听")
    args=p.parse_args(argv)
    if not 0 <= args.port <= 65535 or args.snapshot and args.watch:
        p.error("端口或终端选项无效")
    if args.review_scope_sha256 is not None and not valid_pin(args.review_scope_sha256):
        p.error("审片作用域摘要无效")
    src=Sources(args.state,args.goal_id,args.project_id,args.conversation_binding,
                args.plan_state,args.plan_id,args.training_state,args.training_scope_id,
                args.training_auto_state,args.training_auto_scope_id,
                args.continuity_plan,args.continuity_plan_sha256,args.review_scope_sha256)
    view=Frontend(src,review_source=review_source)

    def active():
        goal, _, _ = _goal_data(src,time.time_ns()//1_000_000)
        if goal and goal.get("status") == "ACTIVE" and _matches(_SHA,goal.get("rules_sha256")):
            return True
        print("当前目标未进入可查看的外置 ACTIVE 状态；没有打开浏览器。",file=sys.stderr)
        return False

    if args.require_active and not active():
        return 4
    try:
        if args.snapshot or args.watch:
            while True:
                sys.stdout.buffer.write(_wire(view.snapshot(view.viewer()))+b"\n")
                sys.stdout.flush()
                if not args.watch:
                    return 0
                time.sleep(1)
        try:
            server=LocalView(view,args.port,interval=1,ping=3)
        except OSError:
            print("本机浏览器服务未启动。可加 --snapshot 或 --watch 从终端只读查看。",file=sys.stderr)
            return 4
        with server:
            if args.require_active and not active():
                return 4
            url=f"http://127.0.0.1:{server.server_port}/#token={view.viewer()}"
            # Serve before requesting the browser: synchronous desktop handlers
            # may fetch this loopback URL before returning.
            serving=threading.Thread(target=server.serve_forever,daemon=True)
            serving.start()
            try:
                status=_auto_open(url,no_open=args.no_open)
                hints={"requested":"已请求本机浏览器打开。","headless":"未检测到桌面。请在同一台电脑打开，或用 --watch。",
                       "disabled":"未自动打开。","unavailable":"无法自动打开。请在同一台电脑手动打开。"}
                print(hints[status],flush=True)
                print("本机私有查看链接（请勿分享）：",url,flush=True)
                serving.join()
            finally:
                server.shutdown()
                serving.join(timeout=2)
    except KeyboardInterrupt:
        return 0
    except BrokenPipeError:
        return 0
    return 0


if __name__=="__main__":
    raise SystemExit(main())
