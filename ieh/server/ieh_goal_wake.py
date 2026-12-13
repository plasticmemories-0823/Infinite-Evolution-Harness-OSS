"""Bounded host handoff journal for one Goal. Never installs or calls a scheduler."""
from __future__ import annotations

import hmac
import os
import re
import secrets
import stat
import sys

import ieh_goal_auto as auto
import ieh_goal_dot_root as dot_root
import ieh_goal_units as units
from ieh_support import IEHError, canonical, exact, issha, loads, sha, small

SCHEMA = "ieh.goal-wake/v1"
REPORT = "ieh.goal-wake-report/v1"
NOTIFICATION = "ieh.goal-wake-notification/v1"
NEXT = "ieh.goal-work-unit-request/v1"
MAX_ACK = 6_144
MAX_TIME = 9_999_999_999_999
_HEX = re.compile(r"[a-f0-9]{32}\Z", re.ASCII)
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@+-]{0,127}\Z", re.ASCII)


def need(ok, reason):
    if not ok:
        raise IEHError(reason)


def _id(value):
    return type(value) is str and _ID.fullmatch(value) is not None


def _scope(c, fd):
    st = os.fstat(fd)
    return {
        "volume_device_inode": f"{st.st_dev:x}:{st.st_ino:x}",
        "goal_id": c["goal_id"], "worker": c["worker"], "provider": c["provider"],
        "original_deadline_wall_ms": c["deadline_wall_ms"], "original_deadline_mono_ms": auto.scope_mono(c),
        "original_max_turns": c["max_turns"], "base_spec_sha256": c["spec_sha256"],
        "work_plan_sha256": (c.get("work_plan") or {}).get("sha256"),
    }


def anchor_origin(c, fd):
    c["wake_origin"] = _scope(c, fd)


def require_scope(c, state, fd):
    """Use the original open journal, not an empty/copy fallback after a mount loss."""
    w = c.get("external_wake")
    anchored = c.get("wake_origin")
    observed = _scope(c, fd) if w is not None or anchored is not None else None
    if observed is None:
        return
    plan = c.get("work_plan")
    need(c["spec_sha256"] == sha(canonical(c["spec"])) and
         (plan is None or plan["sha256"] == sha(canonical(plan["frozen"]))),
         "goal_wake_frozen_checks_changed")
    need(anchored is None or anchored == observed,
         "goal_wake_original_volume_or_goal_scope_changed")
    need(w is None or (type(w) is dict and w.get("schema") == SCHEMA and w.get("scope") == observed),
         "goal_wake_original_volume_or_goal_scope_changed")
    try:
        reopened = state._open_root()
        try:
            actual = _scope(c, reopened)
        finally:
            os.close(reopened)
    except (OSError, RuntimeError) as exc:
        raise IEHError("goal_wake_original_volume_unavailable") from exc
    need(actual == observed, "goal_wake_original_volume_or_goal_scope_changed")


def require_dispatch(c, state, dispatch_id):
    w = c.get("external_wake")
    if w is None and c.get("wake_origin") is None and c.get("work_plan") is None:
        need(dispatch_id is None, "goal_wake_no_bound_dispatch")
        return
    need(w is not None and w.get("notification") is not None and w["notification"]["admitted"] is True,
         "goal_wake_authorized_notification_required")
    need(w["dispatch_id"] == dispatch_id, "goal_wake_bound_dispatch_id_required")
    need(c["boot"] == w["boot"] == state._boot, "goal_wake_new_boot_requires_trusted_recovery")


def require_result_scope(c, state, dispatch_id, operation_id):
    require_dispatch(c, state, dispatch_id)
    w = c.get("external_wake")
    need(w is None or any(row["operation_id"] == operation_id for row in w["worker_claims"]),
         "goal_wake_operation_missing_worker_claim_ack")


def archive_claim(c, state, cfd, dispatch_id, host_clock_ms):
    require_dispatch(c, state, dispatch_id)
    w = c.get("external_wake")
    if w is None:
        return
    require_scope(c, state, cfd)
    row = c["current"]
    claims = w["worker_claims"]
    need(not any(old["operation_id"] == row["id"] for old in claims)
         and (claims or row["id"] == w["initial_operation_id"]), "goal_wake_operation_already_archived")
    claims.append({"operation_id": row["id"], "number": row["number"],
                   "work_unit": (c.get("work_plan") or {}).get("index", 0) + 1,
                   "host_claim_recorded_utc_ms": host_clock_ms})


def _status(c, *, disposition="read_only", handoff=False):
    w = c.get("external_wake")
    by_operation = {r["operation_id"]: r for r in c["rounds"]}
    claims = []
    for row in w["worker_claims"] if w else ():
        result = by_operation.get(row["operation_id"])
        claims.append({**row, "independent_result":
            None if result is None else {k:result[k] for k in ("passed", "artifact_sha256", "response_sha256")}})
    note = w["notification"] if w else None
    if note is None:
        relay = "bound_no_notification" if w else "unbound"
    elif not note["admitted"]:
        relay = "acknowledged_not_admitted"
    else:
        relay = "worker_claim_acknowledged" if claims else "reserved_worker_claim_unconfirmed"
    eligible = (w is not None and note is not None and note["admitted"] and c["boot"] == w["boot"])
    return {
        "schema": REPORT, "disposition": disposition, "goal_status": c["status"],
        "goal_reason": c["reason"], "revision": c["revision"], "goal_id": c["goal_id"], "worker": c["worker"],
        "operation_id": c["current"]["id"] if c["current"] else None,
        "original_deadline_wall_ms": c["deadline_wall_ms"], "original_max_turns": c["max_turns"],
        "verified_turns": len(c["rounds"]), "relay_state": relay,
        "dispatch_id": w["dispatch_id"] if w else None,
        "original_volume_scope_sha256": sha(canonical(w["scope"])) if w else None,
        "official_root_binding_configured": bool(w and w.get("root_scope_sha256")),
        "notification_ack": note, "handoff_permitted_once": handoff,
        "worker_claim_acknowledged": bool(claims), "operations": claims,
        "next_work_unit_offer": units.offer(c) if eligible else None,
        "work_unit_requests": w["next_requests"] if w else [],
        "clock_assessment": "source_and_host_clocks_not_compared",
        "native_wake_installed": False, "remote_dispatch_observed": False, "model_started": False,
        **units.public(c),
    }


def _key(fd):
    # A key is available only to the deliberately authorized local attestor.
    # It is not loaded from worker state, arguments, config, or env vars.
    need(small(fd, 3, 2_147_483_647), "goal_wake_private_key_fd_required")
    try:
        st = os.fstat(fd)
        need(stat.S_ISREG(st.st_mode) and st.st_size == 32 and st.st_uid == os.geteuid()
             and not st.st_mode & 0o077 and st.st_nlink == 1, "goal_wake_private_key_fd_required")
        key = os.pread(fd, 33, 0)
    except OSError as exc:
        raise IEHError("goal_wake_private_key_fd_required") from exc
    need(len(key) == 32, "goal_wake_private_key_fd_required")
    return key


def _authenticate(w, key, envelope, schema, fields):
    need(w is not None, "goal_wake_not_bound")
    need(exact(envelope, "ack", "hmac_sha256") and
         exact(envelope["ack"], "schema", *fields) and envelope["ack"]["schema"] == schema
         and issha(envelope["hmac_sha256"]), "invalid_goal_wake_ack")
    ack = envelope["ack"]
    body = canonical(ack)
    need(hmac.compare_digest(sha(key), w["key_sha256"])
         and hmac.compare_digest(hmac.new(key, body, "sha256").hexdigest(), envelope["hmac_sha256"]),
         "goal_wake_ack_not_authenticated")
    need(ack["authority_id"] == w["authority_id"] and ack["dispatch_id"] == w["dispatch_id"]
         and ack["goal_id"] == w["scope"]["goal_id"] and ack["worker"] == w["scope"]["worker"]
         and small(ack["observed_host_utc_ms"], 1, MAX_TIME), "goal_wake_ack_binding_mismatch")
    return ack, sha(body)


def _bind(c, state, fd, a):
    cur = c["current"]
    need(c["provider"] == "external" and c.get("boot_grant") is None and c["status"] == "queued"
         and c["goal_id"] == a.goal
         and c["revision"] == a.if_revision and cur is not None and not cur["claimed"]
         and cur["id"] == a.operation_id and c["boot"] == state._boot,
         "goal_wake_bind_requires_exact_queued_operation")
    need(c.get("external_wake") is None, "goal_wake_already_bound")
    need(_id(a.schedule_id) and _id(a.context_version) and _id(a.authority_id) and issha(a.key_sha256)
         and small(a.scheduled_utc_ms, 1, MAX_TIME)
         and (a.root_scope_sha256 is None or issha(a.root_scope_sha256)), "invalid_goal_wake_binding")
    c["external_wake"] = {
        "schema": SCHEMA, "scope": _scope(c, fd), "boot": c["boot"], "dispatch_id": secrets.token_hex(16),
        "initial_operation_id": cur["id"], "schedule_id": a.schedule_id, "context_version": a.context_version,
        "authority_id": a.authority_id, "scheduled_utc_ms": a.scheduled_utc_ms, "key_sha256": a.key_sha256,
        "root_scope_sha256": a.root_scope_sha256,
        "notification": None, "worker_claims": [], "next_requests": [],
    }


_COMMON = ("authority_id", "dispatch_id", "goal_id", "worker", "observed_host_utc_ms")


def _ack(c, state, key, envelope, now, *, official_root=False):
    w = c.get("external_wake")
    if official_root:
        envelope = dot_root.prepare_approved_notification(w,key,envelope,now,c["revision"])
    else:
        need(w is None or w.get("root_scope_sha256") is None, "dot_root_verified_notification_required")
    fields = (*_COMMON, "operation_id", "schedule_id", "context_version", "delivery_id", "scheduled_utc_ms")
    ack, digest = _authenticate(w, key, envelope, NOTIFICATION, fields)
    need(ack["operation_id"] == w["initial_operation_id"] and ack["schedule_id"] == w["schedule_id"]
         and ack["context_version"] == w["context_version"] and _id(ack["delivery_id"])
         and small(ack["scheduled_utc_ms"], 1, MAX_TIME) and ack["scheduled_utc_ms"] == w["scheduled_utc_ms"],
         "goal_wake_ack_binding_mismatch")
    prior = w["notification"]
    if prior is not None:
        need(digest == prior["receipt_sha256"], "goal_wake_conflicting_notification_ack")
        return "duplicate_notification_no_handoff", False, False
    cur = c["current"]
    admitted = bool(c["status"] == "queued" and c["boot"] == w["boot"] == state._boot
                    and cur is not None and cur["id"] == w["initial_operation_id"] and not cur["claimed"])
    w["notification"] = {"receipt_sha256": digest, "authority_id": ack["authority_id"],
        "schedule_id": ack["schedule_id"], "context_version": ack["context_version"],
        "delivery_id": ack["delivery_id"], "source_scheduled_utc_ms": ack["scheduled_utc_ms"],
        "attestor_observed_host_utc_ms": ack["observed_host_utc_ms"], "journal_recorded_host_utc_ms": now,
        "admitted": admitted, "goal_status_at_ack": c["status"],
        "receipt_origin": "designated_root_attested_official_event" if official_root else "designated_local_attestor"}
    return ("new_handoff_reserved_before_dispatch" if admitted else "notification_recorded_without_handoff",
            admitted, True)


def _next(c, state, key, envelope, now, new_turn):
    w = c.get("external_wake")
    fields = (*_COMMON, "request_id", "work_unit", "unit_spec_sha256", "if_revision",
              "after_operation_id", "after_response_sha256")
    ack, digest = _authenticate(w, key, envelope, NEXT, fields)
    need(_id(ack["request_id"]) and small(ack["work_unit"], 2, 16)
         and small(ack["if_revision"], 1, 1_000_000_000) and issha(ack["unit_spec_sha256"])
         and type(ack["after_operation_id"]) is str and _HEX.fullmatch(ack["after_operation_id"])
         and issha(ack["after_response_sha256"]), "invalid_goal_work_unit_request")
    prior = next((x for x in w["next_requests"] if x["request_id"] == ack["request_id"]), None)
    if prior is not None:
        need(digest == prior["receipt_sha256"], "goal_wake_conflicting_work_unit_request")
        return "duplicate_work_unit_request_no_enqueue", False
    require_dispatch(c, state, ack["dispatch_id"])
    offer = units.offer(c)
    need(offer is not None and all(offer[k] == ack[k] for k in fields if k in offer)
         and any(x["operation_id"] == ack["after_operation_id"] for x in w["worker_claims"]),
         "goal_work_unit_offer_missing_or_stale")
    need(c.get("auto") is None,"goal_auto_owns_work_unit_continuation")
    units.advance(c, new_turn)
    w["next_requests"].append({"request_id": ack["request_id"], "receipt_sha256": digest,
                               "work_unit": ack["work_unit"], "after_operation_id": ack["after_operation_id"],
                               "new_operation_id": c["current"]["id"], "journal_recorded_host_utc_ms": now})
    return "next_work_unit_queued_no_external_dispatch", True


def parser(verbs):
    b = verbs.add_parser("wake-bind", help="Bind one external schedule and a designated attestor, starts nothing")
    b.add_argument("--goal", required=True)
    b.add_argument("--if-revision", type=int, required=True)
    b.add_argument("--operation-id", required=True)
    b.add_argument("--schedule-id", required=True)
    b.add_argument("--context-version", required=True)
    b.add_argument("--authority-id", required=True)
    b.add_argument("--scheduled-utc-ms", required=True, type=int)
    b.add_argument("--key-sha256", required=True)
    b.add_argument("--root-scope-sha256", help="Require signed Dot-root observation bound to the approved official scope")
    for command, what in (("wake-ack", "Read one attested scheduler notification from stdin"),
                          ("wake-root-ack", "Read a signed observation from the designated Dot root, never creates the route"),
                          ("wake-next", "Read one trusted-host request for the exact next work unit from stdin")):
        p = verbs.add_parser(command, help=what)
        p.add_argument("--key-fd", required=True, type=int, help="Already-open owner-private raw 32-byte attestor key file")
    verbs.add_parser("wake-status", help="Inspect durable delivery, operations and next work-unit offer; dispatches nothing")


def execute(state, a):
    from ieh_goal_loop import budget, lock, next_turn, read_state, save, stamp

    op = a.operation
    key = _key(a.key_fd) if op in {"wake-ack", "wake-root-ack", "wake-next"} else None
    limit = dot_root.LIMIT if op == "wake-root-ack" else MAX_ACK
    envelope = (loads(sys.stdin.buffer.read(limit+1), limit, "invalid_goal_wake_ack") if key is not None else None)
    with lock(state) as fd:
        c = read_state(state, directory=fd)
        if budget(c, state):
            save(fd, c, state)
        if op == "wake-status":
            return _status(c)
        if op == "wake-bind":
            _bind(c, state, fd, a)
            disposition, handoff, changed = "bound_no_dispatch", False, True
        elif op in {"wake-ack", "wake-root-ack"}:
            disposition, handoff, changed = _ack(c,state,key,envelope,stamp(),official_root=op=="wake-root-ack")
        elif op == "wake-next":
            disposition, changed = _next(c, state, key, envelope, stamp(), next_turn)
            handoff = False
        else:
            raise IEHError("unknown_goal_wake_operation")
        if changed:
            require_scope(c, state, fd)
            save(fd, c, state)
            require_scope(c, state, fd)
            if budget(c, state):
                save(fd, c, state)
                handoff = False
                disposition = "original_goal_stopped_after_journal_write"
        return _status(c, disposition=disposition, handoff=handoff)
