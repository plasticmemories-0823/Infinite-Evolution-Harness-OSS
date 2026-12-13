"""Frozen data-only work units; only an admitted host can queue the next one."""
from __future__ import annotations

import re
from ieh_loop_witness import check_spec, observe
from ieh_support import IEHError, canonical, exact, loads, read, sha

SCHEMA = "ieh.goal-work-units/v1"
AWAITING = "awaiting_work_unit"
LIMIT = 60_000
_UNIT = re.compile(r"[a-z][a-z0-9_-]{0,47}\Z")


def need(ok, reason):
    if not ok:
        raise IEHError(reason)


def prepare(path, first, max_turns):
    plan = loads(read(path, LIMIT, "invalid_goal_work_plan"), LIMIT, "invalid_goal_work_plan")
    need(exact(plan, "schema", "goal", "first_unit", "additional_units") and plan["schema"] == SCHEMA
         and type(plan["goal"]) is str and 0 < len(plan["goal"].strip()) <= 512
         and type(plan["additional_units"]) is list and 1 <= len(plan["additional_units"]) <= 15,
         "invalid_goal_work_plan")
    units = [{"name": plan["first_unit"], "spec": first}, *plan["additional_units"]]
    need(len(units) <= max_turns, "global_turn_budget_below_work_unit_count")
    seen = set()
    for unit in units:
        need(exact(unit, "name", "spec") and type(unit["name"]) is str and _UNIT.fullmatch(unit["name"])
             and unit["name"] not in seen and type(unit["spec"]) is dict
             and len(canonical(unit["spec"])) <= LIMIT, "invalid_goal_work_unit")
        seen.add(unit["name"])
        check_spec(unit["spec"])
    frozen = {"goal": plan["goal"], "units": units}
    return {"frozen": frozen, "sha256": sha(canonical(frozen)), "index": 0, "accepted": []}


def spec(c):
    plan = c.get("work_plan")
    return c["spec"] if plan is None else plan["frozen"]["units"][plan["index"]]["spec"]


def public(c):
    plan = c.get("work_plan")
    if plan is None:
        return {}
    return {"overall_goal": plan["frozen"]["goal"], "work_unit": plan["index"] + 1,
            "work_unit_name": plan["frozen"]["units"][plan["index"]]["name"],
            "work_unit_count": len(plan["frozen"]["units"]),
            "verified_work_units": len(plan["accepted"]), "work_plan_sha256": plan["sha256"]}


def record_accepted(c, obs):
    # Called only after all independent checks on this unit have passed.
    plan = c.get("work_plan")
    if plan is None:
        return True
    fields = ("operation_id", "artifact_sha256", "response_sha256")
    plan["accepted"].append({"work_unit": plan["index"] + 1, **{k: obs[k] for k in fields}})
    return len(plan["accepted"]) == len(plan["frozen"]["units"])


def ready(c):
    p = c.get("work_plan")
    return (type(p) is dict and c["current"] is None
            and len(p["accepted"]) == p["index"] + 1 < len(p["frozen"]["units"]))


def offer(c):
    if c["status"] != AWAITING or not ready(c):
        return None
    p = c["work_plan"]
    nxt = p["frozen"]["units"][p["index"] + 1]
    last = p["accepted"][-1]
    return {"work_unit": p["index"] + 2, "work_unit_name": nxt["name"],
            "unit_spec_sha256": sha(canonical(nxt["spec"])), "if_revision": c["revision"],
            "after_operation_id": last["operation_id"],
            "after_response_sha256": last["response_sha256"]}


def advance(c, new_turn):
    # Only the authenticated ingress calls this. It cannot modify the frozen
    # work plan or refresh the Goal's original turn count or deadline.
    need(ready(c) and c["status"] == AWAITING and len(c["rounds"]) < c["max_turns"],
         "goal_work_unit_not_eligible")
    c["work_plan"]["index"] += 1
    c["previous"] = {}
    c["feedback"] = observe(spec(c), {})
    c["current"] = new_turn(c)
    c["status"] = "queued"
    c["reason"] = "trusted_host_requested_next_work_unit"
