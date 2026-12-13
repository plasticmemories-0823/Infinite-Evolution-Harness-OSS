"""Opt-in durable continuation; the designated host owns every external send."""
from __future__ import annotations

import hmac
import os
import re
import secrets
import sys
from ieh_support import IEHError, canonical, exact, issha, loads, sha, small

SCHEMA = "ieh.goal-auto/v1"
LEASE = "ieh.goal-auto-event/v1"
REBIND = "ieh.goal-auto-rebind/v1"
REGISTER = "ieh.goal-auto-root-registration/v1"
LIMIT = 64_000
FRESH = 120_000
STOP = {"completed", "cancelled", "budget_limited"}
BOOT_WAIT = "boot_recovery_required"
SAFE = re.compile(r"[A-Za-z0-9/][A-Za-z0-9_.:@+/=~-]{0,255}\Z", re.ASCII)
BOOT = re.compile(r"[a-f0-9-]{36}\Z", re.ASCII)


def need(ok, why):
    if not ok:
        raise IEHError(why)


def _identifier(value):
    return type(value) is str and SAFE.fullmatch(value) is not None


def _alias(key, label, value):
    return hmac.new(key, canonical(["ieh-auto-scope/v1",label,value]),"sha256").hexdigest()


def _sign_data(body):
    return b"ieh/goal-auto-host/v1\x00"+canonical(body)


def _auth(c, body_wire, key, schema, *fields):
    w = c.get("external_wake")
    a = c.get("auto")
    need(a is not None and w is not None, "goal_auto_not_armed")
    need(exact(body_wire,"event","host_hmac_sha256") and issha(body_wire["host_hmac_sha256"])
         and exact(body_wire["event"],"schema","goal_id","dispatch_id",*fields)
         and body_wire["event"]["schema"]==schema, "invalid_goal_auto_host_event")
    e=body_wire["event"]
    need(hmac.compare_digest(sha(key),w["key_sha256"])
         and hmac.compare_digest(hmac.new(key,_sign_data(e),"sha256").hexdigest(),body_wire["host_hmac_sha256"]),
         "goal_auto_host_event_not_authenticated")
    need(e["goal_id"]==c["goal_id"] and e["dispatch_id"]==w["dispatch_id"]
         and a["scope_sha256"]==sha(canonical(w["scope"])), "goal_auto_scope_changed")
    return a,w,e


def arm(c, a, state_boot, wall, mono):
    w=c.get("external_wake")
    cur=c["current"]
    need(w is not None and c.get("auto") is None and c["goal_id"]==a.goal and c["revision"]==a.if_revision
         and w["dispatch_id"]==a.dispatch_id and c["status"]=="queued" and cur and not cur["claimed"]
         and c["boot"]==state_boot and small(a.boot_restarts,0,3), "goal_auto_requires_exact_unclaimed_goal")
    host_scope=getattr(a,"root_host_binding_sha256",None)
    need(host_scope is None or issha(host_scope),"goal_auto_invalid_host_binding")
    session_scope=getattr(a,"root_worker_session_sha256",None)
    need(session_scope is None or (issha(session_scope) and issha(host_scope)), "goal_auto_invalid_worker_session_binding")
    remaining=min(c["deadline_wall_ms"]-wall,c["deadline_mono_ms"]-mono)
    need(remaining>0,"goal_auto_original_budget_exhausted")
    c["auto"]={"schema":SCHEMA,"scope_sha256":sha(canonical(w["scope"])),
               "initial_operation_id":cur["id"],"boot_restarts":a.boot_restarts,"boots":[c["boot"]],
               "remaining_ms":remaining,"last_wall_ms":wall,"original_mono_ms":c["deadline_mono_ms"],
               "leases":[],"revoked":False,"root_registration":None,"root_host_binding_sha256":host_scope,
               "root_worker_session_sha256":session_scope}


def checkpoint(c, state_boot, wall, mono):
    a=c.get("auto")
    if a is not None and c["boot"]==state_boot:
        a["last_wall_ms"]=max(wall,a["last_wall_ms"])
        a["remaining_ms"]=max(0,min(a["remaining_ms"],c["deadline_wall_ms"]-wall,c["deadline_mono_ms"]-mono))


def scope_mono(c):
    a=c.get("auto")
    return c["deadline_mono_ms"] if a is None else a["original_mono_ms"]


def has_boot_scope(c):
    a=c.get("auto")
    return bool(a and not a["revoked"] and len(a["boots"])<=a["boot_restarts"] and a["remaining_ms"]>0
                and (not a.get("root_host_binding_sha256") or issha(a.get("root_worker_session_sha256"))))


def _slot(c):
    a,cur=c.get("auto"),c["current"]
    if not a or not cur:
        return None
    return next((x for x in a["leases"] if x["operation_id"]==cur["id"]),None)


def gate_worker(c, lease_id, *, is_reply):
    a=c.get("auto")
    if a is None:
        need(lease_id is None,"goal_auto_not_armed")
        return
    need(not a["revoked"],"goal_auto_revoked")
    slot=_slot(c)
    need(slot is not None and lease_id==slot["lease_id"] and slot["phase"]==("claimed" if is_reply else "reserved"),
         "goal_auto_exact_lease_required")
    if not is_reply:
        need(c.get("boot_uncertain_operation")!=slot["operation_id"],"goal_auto_reconcile_only")
        slot["phase"]="claimed"


def complete(c, op):
    slot=_slot(c)
    if slot is not None:
        need(slot["operation_id"]==op and slot["phase"]=="claimed","goal_auto_lease_completion_mismatch")
        slot["phase"]="committed"


def advance_units(c):
    a=c.get("auto")
    return bool(a and not a["revoked"])


def host_binding_sha256(key,root_ref,runtime_ref,environment_id,volume_scope_sha256):
    need(all(_identifier(x) for x in (root_ref,runtime_ref,environment_id)) and issha(volume_scope_sha256),
         "goal_auto_host_identity_unconfirmed")
    return _alias(key,"existing_host_binding", [root_ref,runtime_ref,environment_id,volume_scope_sha256])


def worker_session_sha256(key,session_ref):
    need(_identifier(session_ref),"goal_auto_exact_worker_session_unconfirmed")
    return _alias(key,"original_worker_session",session_ref)


def _same_bound_host(a,key,h):
    return (h["volume_scope_sha256"]==a["scope_sha256"]
            and host_binding_sha256(key,h["root_ref"],h["runtime_ref"],h["environment_id"],h["volume_scope_sha256"])
                ==a["root_host_binding_sha256"])


def _same_worker_session(a,key,h):
    return issha(a.get("root_worker_session_sha256")) and hmac.compare_digest(
        worker_session_sha256(key,h["worker_session_ref"]),a["root_worker_session_sha256"])


def _host_evidence(a,key,h,wall):
    session=("worker_session_ref",) if a.get("root_worker_session_sha256") else ()
    need(exact(h,"root_ref","runtime_ref","environment_id","volume_scope_sha256","worker_write_checked_host_ms",
               "current_worker_state","compute_selected_attached",*session)
         and h["current_worker_state"]=="completed" and h["compute_selected_attached"] is True
         and small(h["worker_write_checked_host_ms"],max(1,wall-FRESH),wall)
         and _same_bound_host(a,key,h) and (not session or _same_worker_session(a,key,h)),
         "goal_auto_exact_existing_host_and_scope_unconfirmed")


def register(c, key, wire, now):
    """Pin a signed direct create/update response, not inference from later get."""
    a,w,e=_auth(c,wire,key,REGISTER,"action","official_response","verified_lookup","root_ref","at_host_ms",
                "observed_direct","host_evidence")
    need(issha(a.get("root_host_binding_sha256")),"goal_auto_official_host_binding_required")
    _host_evidence(a,key,e["host_evidence"],now)
    need(e["host_evidence"]["root_ref"]==e["root_ref"],"goal_auto_official_root_identity_unconfirmed")
    response,lookup=e["official_response"],e["verified_lookup"]
    need(a["root_registration"] is None and a["leases"]==[] and c["status"]=="queued"
         and not a["revoked"] and e["observed_direct"] is True and e["action"] in ("create","update")
         and _identifier(e["root_ref"]) and small(e["at_host_ms"],max(1,now-FRESH),now)
         and type(response) is dict and type(lookup) is dict,"goal_auto_root_registration_not_available")
    fields=("id","thread_mode","thread_id","schedule","prompt","updated_at")
    version=lookup.get("contextVersion")
    direct=response.get("automation")
    got=lookup.get("automation")
    need(type(direct) is dict and type(got) is dict and response.get("status")!="ERROR" and lookup.get("status")!="ERROR"
         and direct.get("is_self_owned_automation") is True and direct.get("team_id") is None
         and got.get("is_self_owned_automation") is not False and got.get("team_id") is None
         and direct.get("thread_mode")=="existing_chat" and direct.get("thread_id")==e["root_ref"]
         and direct.get("is_enabled") is True and direct.get("schedule_status")=="active"
         and _identifier(direct.get("id")) and type(direct.get("schedule")) is str and
             any(line.strip()=="RRULE:FREQ=MINUTELY;INTERVAL=5" for line in direct["schedule"].splitlines())
         and type(direct.get("prompt")) is str and bool(direct["prompt"]) and _identifier(direct.get("updated_at"))
         and _identifier(version) and all(k in direct and direct[k]==got.get(k) for k in fields)
         and (response.get("contextVersion") is None or response["contextVersion"]==version),
         "goal_auto_root_creation_owner_or_definition_unconfirmed")
    aliases={k:_alias(key,k,direct[k]) for k in fields}
    a["root_registration"]={"source":"direct_official_"+e["action"]+"_then_matched_lookup",
         "context":_alias(key,"contextVersion",version),"definition":aliases,"registered_host_ms":e["at_host_ms"]}


def _delivery(c, a, w, e, key, wall):
    """Verify a later official occurrence against the pinned ownership/definition."""
    d=e["delivery"]
    r=a["root_registration"]
    need(r is not None and exact(d,"notification","current_lookup","root_ref"),"goal_auto_no_registered_root_delivery")
    n,l=d["notification"],d["current_lookup"]
    auto=l.get("automation") if type(l) is dict and l.get("status")!="ERROR" else None
    from ieh_goal_dot_root import _isoms, _EVENT_SUFFIX
    planned=_isoms(n.get("scheduledFor")) if type(n) is dict else None
    suffix=_EVENT_SUFFIX.search(n["id"]) if type(n) is dict and type(n.get("id")) is str else None
    need(exact(n,"id","kind","activityId","automationId","contextVersion","scheduledFor","instruction")
         and type(n["id"]) is str and n["id"].startswith("automation-prompt:") and 18<len(n["id"])<=1024
         and _identifier(n["activityId"]) and n["kind"]=="automationTriggered" and planned is not None
         and suffix is not None and _isoms(suffix.group(1))==planned
         and type(auto) is dict and auto.get("is_enabled") is True and auto.get("schedule_status")=="active"
         and auto.get("is_self_owned_automation") is not False and auto.get("team_id") is None
         and n["automationId"]==auto.get("id") and n["contextVersion"]==l.get("contextVersion")
         and r["context"]==_alias(key,"contextVersion",n["contextVersion"]) and d["root_ref"]==auto.get("thread_id")
         and all(k in auto and digest==_alias(key,k,auto[k]) for k,digest in r["definition"].items()),
         "goal_auto_official_delivery_identity_unconfirmed")
    stable="official-"+_alias(key,"notification_id",n["id"])
    need(e["event_id"]==stable,"goal_auto_official_event_id_mismatch")
    if w["notification"] is None:
        w["notification"]={"receipt_sha256":sha(canonical([stable,r["context"]])),"delivery_id":stable,
             "source_scheduled_utc_ms":planned,"journal_recorded_host_utc_ms":wall,
             "attestor_observed_host_utc_ms":e["at_host_ms"],"admitted":True,"goal_status_at_ack":c["status"],
             "receipt_origin":"registered_official_root_delivery"}


def lease(c, key, wire, dispatch_id, event_id, boot, wall):
    signed=wire.get("event") if type(wire) is dict else None
    pinned=bool((c.get("auto") or {}).get("root_host_binding_sha256"))
    strong=pinned or (type(signed) is dict and "after_response_sha256" in signed)
    extra=(("after_response_sha256",) if strong else ()) + (("host_evidence",) if pinned else ())
    a,w,e=_auth(c,wire,key,LEASE,"event_id","operation_id","number","if_revision","after_operation_id","at_host_ms",
                "worker","existing_worker_idle","source","delivery",*extra)
    need(dispatch_id==e["dispatch_id"] and event_id==e["event_id"] and _identifier(event_id)
         and e["worker"]==c["worker"],"goal_auto_event_binding_mismatch")
    prior=next((x for x in a["leases"] if x["event_id"]==event_id),None)
    if prior is not None:
        need(e["operation_id"]==prior["operation_id"] and e["number"]==prior["number"],
             "goal_auto_event_id_conflict")
        return None
    cur=c["current"]
    latest=c["rounds"][-1] if c["rounds"] else None
    last_id=latest["operation_id"] if latest else None
    if a["revoked"] or c["status"]!="queued" or c["boot"]!=boot or not cur or cur["claimed"] or _slot(c):
        return None
    need(e["operation_id"]==cur["id"] and small(e["number"],1,1000) and e["number"]==cur["number"]
         and small(e["if_revision"],1,1_000_000_000) and e["if_revision"]==c["revision"]
         and e["after_operation_id"]==last_id and e["existing_worker_idle"] is True
         and (not strong or e["after_response_sha256"]==(latest["response_sha256"] if latest else None))
         and small(e["at_host_ms"],max(1,wall-FRESH),wall),"goal_auto_completion_or_checkpoint_unconfirmed")
    if pinned:
        _host_evidence(a,key,e["host_evidence"],wall)
    if e["source"]=="registered_official_delivery":
        need(pinned and type(e["delivery"]) is dict and e["host_evidence"]["root_ref"]==e["delivery"].get("root_ref"),
             "goal_auto_official_root_identity_unconfirmed")
        _delivery(c,a,w,e,key,wall)
    elif e["source"] in ("initial_handoff","worker_turn_completed","reattached_host_idle"):
        need(e["delivery"] is None and w.get("notification") is not None and w["notification"]["admitted"] is True,
             "goal_auto_initial_trusted_delivery_required")
        if pinned:
            need(w["notification"].get("receipt_origin") in ("registered_official_root_delivery","designated_root_attested_official_event"),
                 "goal_auto_initial_trusted_root_required")
        if not a["leases"]:
            need(e["source"] in {"initial_handoff","reattached_host_idle"},"goal_auto_first_handoff_source_mismatch")
        else:
            need(e["source"] in {"worker_turn_completed","reattached_host_idle"} and
                 latest is not None and a["leases"][-1]["phase"]=="committed"
                 and a["leases"][-1]["operation_id"]==last_id,"goal_auto_prior_worker_turn_unconfirmed")
    else:
        raise IEHError("goal_auto_unsupported_event_source")
    slot={"event_id":event_id,"operation_id":cur["id"],"number":cur["number"],"lease_id":secrets.token_hex(16),
          "phase":"reserved","reserved_host_ms":wall}
    a["leases"].append(slot)
    return {"goal_id":c["goal_id"],"operation_id":cur["id"],"number":cur["number"],"lease_id":slot["lease_id"]}


def _rebind_host_evidence(c,a,key,h,boot,at,wall):
    need(issha(a.get("root_worker_session_sha256")),"goal_auto_original_worker_session_not_prebound")
    need(exact(h,"root_ref","runtime_ref","worker_session_ref","environment_id","executor_connection_ref",
               "volume_scope_sha256","compute_selected_attached","boot_id","verified_host_utc_ms",
               "journal_access","worker_access","worker_write_checked_host_ms","worker_state","operation_id","operation_state"),
         "goal_auto_new_boot_host_evidence_missing")
    need(h["boot_id"]==boot and h["compute_selected_attached"] is True and _identifier(h["executor_connection_ref"])
         and _same_bound_host(a,key,h) and _same_worker_session(a,key,h),
         "goal_auto_new_boot_original_host_scope_unconfirmed")
    need(h["journal_access"]==h["worker_access"]=="writable_verified",
         "goal_auto_new_boot_original_state_not_confirmed_writable")
    earliest=max(1,wall-FRESH,a["last_wall_ms"])
    need(small(h["verified_host_utc_ms"],earliest,at) and
         small(h["worker_write_checked_host_ms"],earliest,at),
         "goal_auto_new_boot_host_observation_not_fresh")
    cur=c["current"]
    inflight=bool(cur is not None and (_slot(c) is not None or cur["claimed"]))
    if inflight:
        mode=h["operation_state"]
        need(h["operation_id"]==cur["id"] and
             ((mode=="original_operation_running" and h["worker_state"]=="running")
              or (mode=="original_operation_receipt" and h["worker_state"]=="completed")
              or (mode=="original_operation_uncertain" and h["worker_state"] in ("running","completed"))),
             "goal_auto_new_boot_original_operation_unconfirmed")
    else:
        need(h["operation_id"] is None and h["operation_state"]=="none_confirmed"
             and h["worker_state"]=="completed","goal_auto_new_boot_worker_not_confirmed_idle")
    return {"executor_connection_sha256":_alias(key,"executor_connection",h["executor_connection_ref"]),
            "verified_host_utc_ms":h["verified_host_utc_ms"],"worker_write_checked_host_ms":h["worker_write_checked_host_ms"],
            "operation_state":h["operation_state"]}


def rebind(c, key, wire, dispatch_id, boot, wall, mono):
    formal=bool((c.get("auto") or {}).get("root_host_binding_sha256"))
    if formal:
        need(issha(c["auto"].get("root_worker_session_sha256")),"goal_auto_original_worker_session_not_prebound")
    extra=("host_evidence",) if formal else ()
    a,w,e=_auth(c,wire,key,REBIND,"old_boot","new_boot","clock","at_host_ms","volume_scope_sha256","if_revision",*extra)
    need(dispatch_id==e["dispatch_id"] and c["boot"]!=boot and e["old_boot"]==c["boot"] and e["new_boot"]==boot
         and type(boot) is str and BOOT.fullmatch(boot) and boot not in a["boots"] and
         has_boot_scope(c) and c["status"] in {BOOT_WAIT,"paused","blocked"} and e["clock"]=="trusted_utc_checked"
         and e["volume_scope_sha256"]==a["scope_sha256"] and e["if_revision"]==c["revision"]
         and small(e["at_host_ms"],max(1,a["last_wall_ms"],wall-FRESH),wall),
         "goal_auto_boot_recovery_unconfirmed")
    evidence=(_rebind_host_evidence(c,a,key,e["host_evidence"],boot,e["at_host_ms"],wall) if formal else None)
    remaining=min(a["remaining_ms"],c["deadline_wall_ms"]-wall)
    need(remaining>0,"goal_auto_original_budget_exhausted")
    cur=c["current"]
    if cur is not None and (_slot(c) is not None or cur["claimed"]):
        c["boot_uncertain_operation"]=cur["id"]
    c["boot"]=w["boot"]=boot
    c["deadline_mono_ms"]=mono+remaining
    a["boots"].append(boot)
    a["last_wall_ms"],a["remaining_ms"]=wall,remaining
    if evidence is not None:a["last_verified_rebind"]=evidence
    if c["status"]==BOOT_WAIT:
        c["status"]="waiting_reply" if cur and cur["claimed"] else ("queued" if cur else "awaiting_work_unit")
        c["reason"]="same_goal_restored_existing_operation_only" if c.get("boot_uncertain_operation") else "same_goal_restored"


def view(c, launch=None):
    a,cur=c.get("auto"),c["current"]
    slot=_slot(c)
    last=c["rounds"][-1] if c["rounds"] else None
    if a is None: phase="idle_no_event"
    elif a["revoked"]: phase="stopped_revoked"
    elif c["status"] in STOP|{"paused","blocked"}: phase="stopped_"+c["status"]
    elif c["status"]==BOOT_WAIT: phase="waiting_trusted_boot"
    elif c.get("boot_uncertain_operation"): phase="reconcile_only"
    elif slot and cur["claimed"]: phase="worker_claimed_in_flight"
    elif slot: phase="leased_unconfirmed"
    elif cur: phase="ready_to_lease"
    else: phase="idle_no_event"
    return {"schema":"ieh.goal-auto-status/v1","goal_id":c["goal_id"],"revision":c["revision"],
          "goal_status":c["status"],"goal_reason":c["reason"],"operation_id":cur["id"] if cur else None,
          "round":cur["number"] if cur else max(1,len(c["rounds"])),"claimed":bool(cur and cur["claimed"]),
          "last_completion":({k:last[k] for k in ("operation_id","number","passed","response_sha256")} if last else None),
          "continuation":{"phase":phase,"operation_id":cur["id"] if cur else None,
            "number":cur["number"] if cur else None,
            "lease_state":slot["phase"] if slot else None},
          "launch":launch,"runtime_observation":None,"native_dispatch_observed":False}


def parser(verbs):
    p=verbs.add_parser("auto-arm",help="Authorize durable continuation for an existing wake-bound Goal")
    p.add_argument("--goal",required=True);p.add_argument("--if-revision",required=True,type=int)
    p.add_argument("--dispatch-id",required=True);p.add_argument("--boot-restarts",default=0,type=int)
    p.add_argument("--root-host-binding-sha256")
    p.add_argument("--root-worker-session-sha256")
    p=verbs.add_parser("auto-revoke",help="Stop future automatic continuation")
    p.add_argument("--goal",required=True);p.add_argument("--if-revision",required=True,type=int)
    for label in ("auto-lease","auto-rebind","auto-register"):
        p=verbs.add_parser(label);p.add_argument("--key-fd",required=True,type=int)
        p.add_argument("--dispatch-id",required=True)
        if label=="auto-lease":p.add_argument("--event-id",required=True)
    verbs.add_parser("auto-status",help="Read continuation state without starting anything")


def execute(state, args):
    from ieh_goal_loop import budget, lock, read_state, save, stamp, ticks
    from ieh_goal_wake import _key, require_scope
    op=args.operation
    key=_key(args.key_fd) if op in {"auto-lease","auto-rebind","auto-register"} else None
    envelope=loads(sys.stdin.buffer.read(LIMIT+1),LIMIT,"invalid_goal_auto_host_event") if key is not None else None
    with lock(state,read_only=op=="auto-status") as fd:
        c=read_state(state,directory=fd)
        dirty=budget(c,state)
        if op=="auto-status":
            return view(c)
        if dirty and op!="auto-rebind":save(fd,c,state)
        if op=="auto-rebind" and c["status"] in STOP:
            if dirty:save(fd,c,state)
            return view(c)
        launch=None
        if op=="auto-arm":arm(c,args,state._boot,stamp(),ticks())
        elif op=="auto-revoke":
            need(c.get("auto") is not None and c["goal_id"]==args.goal and c["revision"]==args.if_revision,
                 "goal_auto_goal_or_revision_changed")
            c["auto"]["revoked"]=True
        elif op=="auto-lease":
            launch=lease(c,key,envelope,args.dispatch_id,args.event_id,state._boot,stamp())
            if launch is None:return view(c)
        elif op=="auto-rebind":
            rebind(c,key,envelope,args.dispatch_id,state._boot,stamp(),ticks())
            need(not os.fstatvfs(fd).f_flag & os.ST_RDONLY,"goal_auto_new_boot_execution_attachment_read_only")
        elif op=="auto-register":
            need(c.get("external_wake") is not None and args.dispatch_id==c["external_wake"]["dispatch_id"],
                "goal_auto_scope_changed")
            register(c,key,envelope,stamp())
        else:raise IEHError("goal_auto_unknown_operation")
        require_scope(c,state,fd)
        save(fd,c,state)
        require_scope(c,state,fd)
        if launch is not None and budget(c,state):
            save(fd,c,state);launch=None
        return view(c,launch)
