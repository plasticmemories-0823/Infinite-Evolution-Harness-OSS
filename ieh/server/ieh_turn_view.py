"""Narrow producer adapter. No storage readers, log parsing, task dispatch, or network.

Caller supplies ONLY owner-selected, already-authorized facts from the specified live
operation. A claimed/queued job is not enough. These functions only issue receipts;
submit them with SeatBridge.apply. A duplicate reuses the same receipt and sequence.
"""
from __future__ import annotations
import re
from ieh_seat_bridge import APPROVED, BridgeError, issue
from ieh_seat_feed import MODEL_IDS, EFFORTS

def _require(condition):
    if not condition:
        raise BridgeError('project, turn or grant does not match this approved view')

def observed_phase(grant, *, seq, at, event, number, stage):
    """At the observed execution/checker boundary; never for claim alone."""
    return issue(grant, dict(seq=seq,at=at,kind='state',proof={
        'authority':grant['mode'],'event':event,'turn':{'number':number,'stage':stage}}))

def confirmed_output(grant, *, seq, at, selected_goal, source_goal, selected_operation, latest,
                     delivered_text, approval):
    """Project just the already-delivered original. Never sign merely because status returned text.

    `latest` is one result already matched by the source to source_goal. Its operation ID
    must match the exact selected local turn. `delivered_text` is the independently authorized
    release confirmation for this one viewer, not a copy made from private output by this function.
    No IDs, hashes, checks, or input data travel to the view.
    """
    _require(type(selected_goal) is str and re.fullmatch('[0-9a-f]{24}',selected_goal) and
             selected_goal==source_goal and type(selected_operation) is str and
             re.fullmatch('[0-9a-f]{32}',selected_operation) and type(latest) is dict
             and set(latest)<= {'number','operation_id','reply','passed','artifact_sha256'}
             and latest.get('operation_id')==selected_operation and type(latest.get('number')) is int and
             latest['number']>0 and type(delivered_text) is str and delivered_text==latest.get('reply') and
             approval==APPROVED)
    return issue(grant, dict(seq=seq,at=at,kind='reply',proof={
        'approval':APPROVED,'release':'already-visible-user-update','text':delivered_text}))

def _match_id(expected, observed):
    return type(expected) is str and bool(expected) and len(expected)<=256 and expected==observed

def _public_params(model, effort):
    _require((model is None or type(model) is str) and (effort is None or type(effort) is str))
    # A new, unrecognized runtime name can clear a superseded setting without leaking it
    # or leaving an old actual model in the UI. Normalize each field independently.
    return model if model in MODEL_IDS else None, effort if effort in EFFORTS else None

def thread_defaults(grant, *, seq, at, selected_thread, observed_thread, model, reasoning_effort):
    """Requested/thread defaults only (e.g. explicit, covered ThreadStart/Resume result)."""
    _require(_match_id(selected_thread,observed_thread))
    model,reasoning_effort=_public_params(model,reasoning_effort)
    return issue(grant,dict(seq=seq,at=at,kind='model_params',proof={
        'authority':grant['mode'],'basis':'configured','evidence':'explicit-run-configuration',
        'model':model,'effort':reasoning_effort}))

def host_turn_report(grant, *, seq, at, selected_thread, observed_thread, selected_turn,
                     observed_turn, number, model, reasoning_effort=None):
    """Only for direct binding-matched host turn metadata (e.g. a model reroute).

    The caller owns the mapping. A reroute supplies toModel but does NOT supply effort:
    leave it None. No fallback to the configured effort. No model self-report, HTTP or
    stream liveness, or prompt-response fingerprinting is an observation.
    """
    _require(_match_id(selected_thread,observed_thread) and _match_id(selected_turn,observed_turn))
    model,reasoning_effort=_public_params(model,reasoning_effort)
    return issue(grant,dict(seq=seq,at=at,kind='model_params',proof={
        'authority':grant['mode'],'basis':'observed','evidence':'direct-host-receipt',
        'number':number,'model':model,'effort':reasoning_effort}))


def host_launch_report(grant, *, seq, at, selected_thread, observed_thread, selected_launch,
                       observed_launch, model=None, reasoning_effort=None):
    """Trusted direct startup acknowledgment for one already selected run.

    The host must explicitly vouch for launch parameters. Merely requested defaults
    (including thread creation defaults), provider self-report, claims, and a turn's
    metadata are separate. Unknown fields remain None. Private host IDs are bound
    here before signing and never travel to the browser; the bridge itself binds the
    local run, project, source and seat in the signature.
    """
    _require(_match_id(selected_thread, observed_thread) and _match_id(selected_launch, observed_launch))
    model, reasoning_effort = _public_params(model, reasoning_effort)
    return issue(grant, dict(seq=seq, at=at, kind='model_params', proof={
        'authority':grant['mode'],'basis':'launch','evidence':'direct-host-launch-ack',
        'model':model,'effort':reasoning_effort}))
