"""Private, passive bridge from the user's stable goal.txt to an enrolled Goal.

This module does not register a backend, schedule a wake, start a Goal,
reissue a sent operation, change limits or declare activity. Its lookup must be
provided by the already-authorized owner host in-process, not by JSON, CLI,
an untrusted agent, environment variables or self-attestation.
"""
from __future__ import annotations

from dataclasses import dataclass
import hmac

from ieh_goal_user_entry import (
    GoalInputError, MAX_TEXT, desired_directory, hex_string, read_desired_bytes, sha,
    text_intent, wire,
)

DOMAIN="ieh/goal-txt-stable-intent/v1"
SCHEMA="ieh.goal-txt-background-bridge/v1"
STOPPED=("completed","paused","withdrawn","canceled")
OBSERVE=("sent_unconfirmed","in_flight","awaiting_reconciliation")

class BackendUnavailable(RuntimeError):
    """An enrolled reader did not yield authority-safe state this time."""

@dataclass(frozen=True)
class Scope:
    """Two stable, purpose-specific digests enrolled by the real host."""
    owner_binding_sha256: str
    lane_binding_sha256: str

@dataclass(frozen=True)
class IntentKey:
    scope: Scope
    goal_text_sha256: str
    intent_id: str

@dataclass(frozen=True)
class ExistingGoal:
    """Trusted read-side return, never a permission, receipt or execution grant."""
    key: IntentKey
    goal_id: str
    registry_revision: int
    goal_control: str
    operation_phase: str

def make_key(saved, scope):
    if type(scope) is not Scope or not all(hex_string(x) for x in
            (scope.owner_binding_sha256,scope.lane_binding_sha256)):
        raise GoalInputError("stable_owner_lane_not_verified")
    if type(saved) is not bytes or not 0 < len(saved) <= MAX_TEXT:
        raise GoalInputError("literal_goal_bytes_required")
    try:
        text_intent(saved.decode("utf-8"))
    except (UnicodeError,GoalInputError):
        raise GoalInputError("invalid_saved_goal_text") from None
    digest=sha(saved)
    intent=sha(wire([DOMAIN,scope.owner_binding_sha256,scope.lane_binding_sha256,digest]))
    return IntentKey(scope,digest,intent)

def view(status, *, present, key=None, desired=None, route_hint=None, observation_hint=None):
    state={"schema":SCHEMA,"status":status,"goal_record_present":present,
           "desired_work":present if desired is None else desired,
           "active_now_confirmed":False,"runtime_authority":False,
           "new_goal_started":False,"same_operation_resend_allowed":False,
           "user_must_supply_time_turn_or_restart_budget":False,
           "route_hint":route_hint,"observation_hint":observation_hint}
    if key is not None:
        state["intent_id"]=key.intent_id
    return state

def resolve_saved(saved, scope, *, get_existing=None, saved_event_sha256=None):
    """One optional read-only lookup by exact IntentKey; does not hand out leases."""
    if saved is None:
        return view("no_saved_goal",present=False)
    try:
        key=make_key(saved,scope)
    except GoalInputError:
        return view("saved_goal_requires_current_host_binding",present=True)
    if saved_event_sha256 is not None and (
       not hex_string(saved_event_sha256) or not hmac.compare_digest(saved_event_sha256,key.goal_text_sha256)):
        return view("saved_goal_changed_before_lookup",present=True,key=key)
    if get_existing is None:
        return view("saved_pending_backend",present=True,key=key)
    if not callable(get_existing):
        return view("saved_pending_verified_lookup",present=True,key=key)
    try:
        existing=get_existing(key)
    except Exception:  # A broken adapter supplies no provider evidence; never retry here.
        return view("saved_pending_verified_lookup",present=True,key=key)
    # None is not a host-negative acknowledgement or permission to create another Goal.
    if existing is None:
        return view("saved_pending_existing_goal_binding",present=True,key=key)
    if (type(existing) is not ExistingGoal or type(existing.key) is not IntentKey or existing.key!=key
        or not hex_string(existing.goal_id,24) or type(existing.registry_revision) is not int
        or not 0 < existing.registry_revision <= (1<<53)-1 or type(existing.goal_control) is not str
        or type(existing.operation_phase) is not str or existing.goal_control not in STOPPED+("active",)):
        return view("existing_goal_binding_not_verified",present=True,key=key)
    if existing.goal_control in STOPPED:
        return view("existing_goal_"+existing.goal_control,present=True,key=key,desired=False)
    if existing.operation_phase in OBSERVE:
        observation={"kind":"existing_goal_observe_only","goal_id":existing.goal_id,
                     "expected_registry_revision":existing.registry_revision,"intent_id":key.intent_id}
        return view("original_operation_reconcile_only",present=True,key=key,observation_hint=observation)
    if existing.operation_phase=="unknown":
        return view("original_operation_reconcile_only",present=True,key=key)
    if existing.operation_phase!="ready":
        return view("unrecognized_operation_phase_hold",present=True,key=key)
    # The owner backend owns spec, control revision, original receipt and operation fence.
    # This is only a read-side pointer to an existing goal, never an execution token.
    ref={"kind":"existing_goal_review_only","goal_id":existing.goal_id,
         "expected_registry_revision":existing.registry_revision,"intent_id":key.intent_id}
    return view("existing_goal_available_for_backend_review",present=True,key=key,route_hint=ref)

def inspect_saved_once(scope, *, get_existing=None, saved_event_sha256=None):
    """The launcher may call once, or an already-enrolled host may call on reconnect."""
    try:
        with desired_directory(create=False) as directory:
            raw=read_desired_bytes(directory)
            result=resolve_saved(raw,scope,get_existing=get_existing,saved_event_sha256=saved_event_sha256)
        if result["route_hint"] is not None or result["observation_hint"] is not None:
            # Do not hand the old pointer off if the owner changed or removed the file
            # during lookup. The backend independently verifies current scope/revision again.
            with desired_directory(create=False) as directory:
                fresh=read_desired_bytes(directory)
                if raw!=fresh:
                    return view("saved_goal_changed_during_lookup",present=fresh is not None)
        return result
    except (GoalInputError,OSError):
        return view("saved_goal_read_not_verified",present=False)
