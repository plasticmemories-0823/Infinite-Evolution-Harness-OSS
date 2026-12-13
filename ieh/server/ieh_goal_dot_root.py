"""Adapter contract for the authenticated Dot root notification, not a trigger or host service."""
from __future__ import annotations

from datetime import datetime, timezone
import hmac
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from ieh_support import IEHError, canonical, exact, issha, loads, sha, small

SCHEMA = "ieh.dot-root-notification-observation/v1"
SOURCE = "official_dot_root_tool_event"
ROUTE = "authorized_existing_collaboration_followup"
HMAC_PREFIX = b"ieh/dot-root-observation/v1\x00"
LIMIT = 96_000
MAX_MS = 9_999_999_999_999
MAX_FRESH_MS = 120_000
_ISO = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,3})?(?:Z|[+-]\d\d:\d\d)\Z", re.ASCII)
_EVENT_SUFFIX = re.compile(r":(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,3})?(?:Z|[+-]\d\d:\d\d))\Z", re.ASCII)
_START = re.compile(r"(?:DTSTART:(\d{8}T\d{6})Z|DTSTART;TZID=(?:UTC|Etc/UTC):(\d{8}T\d{6}))\Z", re.ASCII)
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def need(ok, reason):
    if not ok:
        raise IEHError(reason)


def _ref(value, limit=512):
    return type(value) is str and 0 < len(value) <= limit and all(ord(c) >= 33 and ord(c) <= 126 for c in value)


def _text(value, limit):
    return type(value) is str and 0 < len(value) <= limit and "\x00" not in value


def _typed_ms(value):
    return small(value, 1, MAX_MS)


def _milliseconds(parsed):
    delta = parsed - _EPOCH
    value = delta.days * 86_400_000 + delta.seconds * 1000 + delta.microseconds // 1000
    return value if _typed_ms(value) else None


def _isoms(value):
    if type(value) is not str or _ISO.fullmatch(value) is None:
        return None
    try:
        return _milliseconds(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except (ValueError, OverflowError):
        return None


def _onetime(schedule):
    """Only the UTC single VEVENT supported by the scheduled test is trusted."""
    if not _text(schedule, 12_000):
        return None
    lines = []
    for part in schedule.replace("\r\n", "\n").split("\n"):
        if part.startswith((" ", "\t")):
            if not lines:
                return None
            lines[-1] += part[1:]
        elif part:
            lines.append(part)
    # A wrapper is optional; a second event, or arbitrary timezone/recurrence,
    # is not accepted as the same one-time authorization.
    if lines and lines[0] == "BEGIN:VCALENDAR" and lines[-1] == "END:VCALENDAR":
        lines = lines[1:-1]
    if lines.count("BEGIN:VEVENT") != 1 or lines.count("END:VEVENT") != 1:
        return None
    begin, end = lines.index("BEGIN:VEVENT"), lines.index("END:VEVENT")
    if end <= begin or any(l.startswith(("BEGIN:", "END:")) for i,l in enumerate(lines) if i not in (begin,end)):
        return None
    starters = []
    for i,l in enumerate(lines):
        key = l.split(":", 1)[0].split(";", 1)[0].upper()
        if key in {"RRULE", "RDATE", "EXRULE", "EXDATE", "RECURRENCE-ID"}:
            return None
        if key == "DTSTART":
            parsed = _START.fullmatch(l)
            if parsed is None or not begin < i < end:
                return None
            starters.append(parsed.group(1) or parsed.group(2))
    if len(starters) != 1:
        return None
    try:
        return _milliseconds(datetime.strptime(starters[0], "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc))
    except (ValueError, OverflowError):
        return None


def _dict(value):
    return value if type(value) is dict else {}


def _host_phase(value):
    if exact(value, "completed") and type(value["completed"]) is str:
        return "observed_completed_turn"
    if type(value) is str and value == "running":
        return "reported_running"
    if type(value) is str and value == "pending_init":
        return "reported_pending_init"
    return "unconfirmed"


def assess(snapshot):
    """Pure, redacted diagnostics; even a completely valid object is not live authority."""
    need(exact(snapshot,"schema","source","event","lookup","observation") and snapshot["schema"] == SCHEMA,
         "invalid_dot_root_observation")
    event, lookup, obs = map(_dict,(snapshot["event"], snapshot["lookup"],snapshot["observation"]))
    auto = _dict(lookup.get("automation"))
    compute = _dict(obs.get("environment"))
    worker = _dict(obs.get("worker"))
    reasons = []
    planned = _isoms(event.get("scheduledFor"))
    valid_event = (exact(event, "id", "automationId", "activityId", "kind", "contextVersion", "scheduledFor", "instruction")
        and event["kind"] == "automationTriggered" and _ref(event["automationId"]) and _ref(event["contextVersion"])
        and _ref(event["activityId"]) and _ref(event["id"], 1_024) and event["id"].startswith("automation-prompt:")
        and type(event["instruction"]) is str and len(event["instruction"]) <= 16_000 and planned is not None)
    suffix = _EVENT_SUFFIX.search(event["id"]) if valid_event else None
    id_time = _isoms(suffix.group(1)) if suffix else None
    valid_event = bool(valid_event and suffix is not None and suffix.start() > len("automation-prompt:")
                       and id_time == planned)
    if not valid_event:
        reasons.append("official_notification_shape_or_time_unconfirmed")
    same_definition = bool(valid_event and lookup.get("status") != "ERROR"
            and auto.get("id") == event["automationId"] and lookup.get("contextVersion") == event["contextVersion"])
    if not same_definition:
        reasons.append("official_definition_id_or_context_mismatch")
    ownership = auto.get("is_self_owned_automation")
    owns = ownership is True and auto.get("team_id") is None
    if not owns:
        reasons.append("official_self_ownership_unconfirmed" if ownership is None else "official_owner_scope_not_approved")
    if not _text(auto.get("prompt"),16_000):
        reasons.append("approved_saved_instructions_unconfirmed")
    one_time = _onetime(auto.get("schedule"))
    schedule_matches = planned is not None and one_time == planned
    if not schedule_matches:
        reasons.append("official_one_time_schedule_mismatch_or_unconfirmed")
    schedule_state = auto.get("schedule_status")
    active = ((schedule_state in (None,"active") and auto.get("is_enabled") is True)
              or (schedule_state == "finished" and schedule_matches))
    if not active:
        reasons.append("official_schedule_not_active_or_finished_one_shot")
    definition_env = auto.get("environments")
    primary = _dict(definition_env[0]) if type(definition_env) is list and definition_env else {}
    attached = bool(_ref(compute.get("environment_id")) and compute.get("selected_for_turn") is True
                    and compute.get("status") == "attached" and primary.get("environmentId") == compute["environment_id"])
    if not attached:
        reasons.append("original_execution_environment_not_confirmed_attached")
    idle = _host_phase(worker.get("status"))
    if idle != "observed_completed_turn" or not _ref(worker.get("runtime_ref")) or not _ref(worker.get("logical_worker"),40):
        reasons.append("existing_worker_not_confirmed_idle")
    if not _ref(obs.get("root_ref")) or obs.get("existing_worker_route") != ROUTE:
        reasons.append("supported_root_existing_worker_route_unavailable")
    seen, checked = obs.get("observed_host_utc_ms"), obs.get("checked_host_utc_ms")
    if not (_typed_ms(seen) and _typed_ms(checked) and seen <= checked):
        reasons.append("host_notification_observation_time_unconfirmed")
    probe = _dict(obs.get("worker_write_probe"))
    if not (exact(probe, "goal_id", "operation_id", "goal_revision", "volume_scope_sha256", "runtime_ref", "checked_host_utc_ms","method")
            and probe["method"] == "worker_private_write_readback" and _typed_ms(probe["checked_host_utc_ms"])
            and small(probe["goal_revision"],1,1_000_000_000)
            and _ref(probe["goal_id"]) and _ref(probe["operation_id"]) and issha(probe["volume_scope_sha256"])
            and probe["runtime_ref"] == worker.get("runtime_ref")):
        reasons.append("original_state_worker_write_evidence_unconfirmed")
    if snapshot["source"] != SOURCE:
        reasons.append("historical_replay_or_unverified_source_read_only")
    return {"schema":"ieh.dot-root-notification-review/v1","input_review_only":True,"handoff_permitted_once":False,
            "source_kind":"official_source_claim_unverified" if snapshot["source"] == SOURCE else "replay_or_unknown",
            "self_ownership_reported":owns,"owner_scope_claim":"self_owned_personal" if owns else "unconfirmed_or_outside_scope",
            "definition_id_context_match":same_definition,"source_time_matches_saved_one_shot":schedule_matches,
            "reported_worker_host_phase":idle,
            "source_scheduled_utc_ms":planned,"observed_host_utc_ms":seen if _typed_ms(seen) else None,
            "clock_assessment":"source_and_host_clocks_not_compared","blockers":reasons,
            "live_transport_attested":False,"native_wake_installed":False}


def _tag(key, domain, value):
    return hmac.new(key, canonical(["ieh-dot-root/v1",domain,value]),"sha256").hexdigest()


def binding_fields(key, *, root_ref, environment_id, runtime_ref, automation_id, context_version, approved_prompt,
                   planned_ms, worker):
    """Derive aliases while enrolling the scope from separately authorized *official* evidence."""
    need(type(key) is bytes and len(key)==32 and all(_ref(v) for v in
        (root_ref,environment_id,runtime_ref,automation_id,context_version,worker))
        and _text(approved_prompt,16_000) and _typed_ms(planned_ms), "dot_root_binding_incomplete")
    authority = "dot-root-" + _tag(key,"root_ref",root_ref)
    schedule_id = "draw-" + _tag(key,"automation_id",automation_id)
    version = "ctx-" + _tag(key,"context_version",context_version)
    private_scope = {"authority_id":authority,"environment":_tag(key,"environment_id",environment_id),
        "runtime":_tag(key,"runtime_ref",runtime_ref),"schedule_id":schedule_id,"context_version":version,
        "approved_prompt":_tag(key,"approved_prompt",approved_prompt),"scheduled_utc_ms":planned_ms,
        "worker":worker,"route":ROUTE}
    return {"authority_id":authority,"schedule_id":schedule_id,"context_version":version,
            "scheduled_utc_ms":planned_ms,"root_scope_sha256":sha(canonical(private_scope))}


def prepare_approved_notification(w, key, envelope, now, revision):
    """Called only by locked wake ingress. Verifies designated root, never the service itself."""
    need(w is not None and issha(w.get("root_scope_sha256")), "dot_root_transport_not_bound")
    need(type(key) is bytes and len(key)==32 and hmac.compare_digest(sha(key),w["key_sha256"])
         and exact(envelope,"observation","root_hmac_sha256") and issha(envelope["root_hmac_sha256"]),
         "dot_root_attestation_missing_or_invalid")
    snapshot = envelope["observation"]
    digest = hmac.new(key, HMAC_PREFIX+canonical(snapshot),"sha256").hexdigest()
    need(hmac.compare_digest(digest, envelope["root_hmac_sha256"]), "dot_root_attestation_not_authenticated")
    v=assess(snapshot)
    need(not v["blockers"],v["blockers"][0] if v["blockers"] else "dot_root_readiness_unconfirmed")
    obs,event,auto=snapshot["observation"],snapshot["event"],snapshot["lookup"]["automation"]
    worker,env=obs["worker"],obs["environment"]
    b=binding_fields(key,root_ref=obs["root_ref"],environment_id=env["environment_id"],runtime_ref=worker["runtime_ref"],
          automation_id=event["automationId"],context_version=event["contextVersion"],approved_prompt=auto["prompt"],
          planned_ms=v["source_scheduled_utc_ms"],worker=worker["logical_worker"])
    need(all(w[k]==val for k,val in b.items()),"dot_root_original_authority_or_definition_changed")
    probe=obs["worker_write_probe"]
    need(probe["goal_id"]==w["scope"]["goal_id"] and probe["operation_id"]==w["initial_operation_id"]
         and probe["volume_scope_sha256"]==sha(canonical(w["scope"]))
         and worker["logical_worker"]==w["scope"]["worker"],"dot_root_original_goal_or_writable_scope_unconfirmed")
    seen,checked=obs["observed_host_utc_ms"],obs["checked_host_utc_ms"]
    need(max(seen,probe["checked_host_utc_ms"]) <= checked <= now
         and now-min(seen,probe["checked_host_utc_ms"]) <= MAX_FRESH_MS, "dot_root_observation_or_write_probe_not_fresh")
    # Raw event IDs, environment IDs, work agent refs, principal refs, saved
    # instructions and completed text never enter the Goal journal.
    event_tag="received-"+_tag(key,"notification_event_id",event["id"])
    previous=w["notification"]
    if previous is not None and previous["delivery_id"]==event_tag:
        seen=previous["attestor_observed_host_utc_ms"]
    else:
        need(probe["goal_revision"]==revision,"dot_root_goal_checkpoint_changed")
    ack={"schema":"ieh.goal-wake-notification/v1","authority_id":w["authority_id"],"dispatch_id":w["dispatch_id"],
         "goal_id":w["scope"]["goal_id"],"worker":w["scope"]["worker"],"operation_id":w["initial_operation_id"],
         "schedule_id":w["schedule_id"],"context_version":w["context_version"],"delivery_id":event_tag,
         "scheduled_utc_ms":w["scheduled_utc_ms"],"observed_host_utc_ms":seen}
    return {"ack":ack,"hmac_sha256":hmac.new(key,canonical(ack),"sha256").hexdigest()}


def main():
    # Deliberately no key, --live switch, state path or ability to launch.
    need(len(sys.argv)==1,"dot_root_read_only_check_takes_stdin")
    data=loads(sys.stdin.buffer.read(LIMIT+1),LIMIT,"invalid_dot_root_observation")
    return assess(data)


if __name__ == "__main__":
    try:
        r, code=main(),0
    except IEHError as e:
        r, code={"status":"blocked","reason":e.code,"handoff_permitted_once":False},4
    sys.stdout.buffer.write(canonical(r)+b"\n")
    raise SystemExit(code)
