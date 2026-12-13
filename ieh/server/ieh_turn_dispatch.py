"""Owner-local single-turn control. No endpoint to a real host is enabled."""
from ieh_goal import run_goal
from ieh_modes import ModeError
from ieh_support import IEHError

_DENIED = {
    "codex-app-server":"no_approved_thread_or_model_turn_authority",
    "dot-native":"no_registered_dot_dispatch_route",
    "work-task":"no_approved_task_or_usage_budget",
}


def preview(state, route):
    if route in _DENIED:
        return {"route":route,"status":"not_connected","reason":_DENIED[route],"action":"none",
                "host_or_model_dispatched":False}
    if route != "local-fixture":
        raise IEHError("turn_route_unknown")
    return {**state.turn_plan(),"action":"none","host_or_model_dispatched":False}


def dispatch(state, request_id):
    try:
        owner = state.turn_claim(request_id)
    except ModeError:
        raise IEHError("turn_request_unavailable_or_already_spent") from None
    outcome = None
    try:
        outcome = run_goal(state, one_turn=True, expected_generation=owner["generation"], turn_request=request_id)
    except (ModeError, IEHError):
        pass
    finally:
        receipt = state.turn_finish(request_id)
    if receipt.get("id") != request_id:
        raise IEHError("turn_receipt_no_longer_current")
    return {**receipt,"goal_status":(outcome or {}).get("status","unconfirmed"),"no_automatic_redispatch":True}
