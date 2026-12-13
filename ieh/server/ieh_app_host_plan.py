"""Fail-closed Codex App Server plan. Opens no host, transport, account or task."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hmac
import os
from pathlib import Path
import re
import stat
import sys
import time

# The -I entrypoint permits just the verified package beside this file.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ieh_support import IEHError, canonical, exact, issha, loads, sha, small

SCHEMA = "ieh.app-host-plan/v1"
GRANT = "ieh.app-host-grant/v1"
SELECTION = "ieh.app-host-selection/v1"
APPROVAL = "ieh.app-host-approval/v1"
OWNER = "local-owner"
NAMES = ("owner-grant.json", "selected-thread.json", "owner-approval.json")
MAX_FILE = 4096
MAX_ROUNDS = 12
MAX_USD_MICROS = 1_000_000_000  # input sanity ceiling, not pricing or a suggested allowance
MAX_WINDOW_MS = 30 * 60 * 1000
KIND = "codex-app-server"
TRANSPORT = "owner-private-stdio"
APPROVED = "approve-read-only-plan"
HEX24 = re.compile(r"[a-f0-9]{24}\Z")
SELECTOR = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z", re.ASCII)
BINDING = re.compile(r"[a-z][a-z0-9_-]{0,39}\Z", re.ASCII)
NEXT = "unverified_authorized_private_app_server_read_route"


def must(condition, reason):
    if not condition:
        raise IEHError(reason)


def matches(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None


def ms(value):
    return small(value, 1, 9_999_999_999_999)


def valid_route(value):
    return (exact(value, "kind", "transport", "binding") and value["kind"] == KIND and
            value["transport"] == TRANSPORT and matches(BINDING, value["binding"]))


def core(scope):
    return (scope["owner"] == OWNER and matches(HEX24, scope["grant_id"]) and
            matches(HEX24, scope["goal_id"]) and matches(SELECTOR, scope["thread_id"]) and
            valid_route(scope["route"]))


@contextmanager
def directory(path):
    fd = None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        info = os.fstat(fd)
        must(info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o700,
             "scope_directory_must_be_owner_only")
        yield fd
    except OSError:
        raise IEHError("scope_directory_unavailable") from None
    finally:
        if fd is not None:
            os.close(fd)


def private_json(dirfd, name, cause):
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=dirfd)
        with os.fdopen(fd, "rb") as file:
            info = os.fstat(file.fileno())
            must(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                 and stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1
                 and 0 < info.st_size <= MAX_FILE, cause)
            return loads(file.read(MAX_FILE + 1), MAX_FILE, cause)
    except OSError:
        raise IEHError(cause) from None


def validate(grant, selected, approval, *, now_ms):
    """The current local operator's separate records are necessary, never host attestation."""
    must(exact(grant, "schema", "owner", "grant_id", "goal_id", "route", "thread_id",
               "issued_at_ms", "expires_at_ms", "max_rounds", "max_spend_usd_micros",
               "revoked", "approval_pending") and grant["schema"] == GRANT and core(grant),
         "invalid_exact_owner_grant")
    must(grant["revoked"] is False, "owner_grant_revoked_or_unknown")
    must(grant["approval_pending"] is False, "approval_pending_or_unknown")
    must(ms(now_ms) and ms(grant["issued_at_ms"]) and ms(grant["expires_at_ms"])
         and grant["issued_at_ms"] <= now_ms < grant["expires_at_ms"]
         and grant["expires_at_ms"] - grant["issued_at_ms"] <= MAX_WINDOW_MS, "owner_grant_outside_valid_window")
    must(small(grant["max_rounds"], 1, MAX_ROUNDS) and small(grant["max_spend_usd_micros"], 0, MAX_USD_MICROS),
         "finite_owner_round_and_spend_limits_required")
    must(exact(selected, "schema", "owner", "grant_id", "goal_id", "route", "thread_id",
               "requested_rounds", "spend_limit_usd_micros") and selected["schema"] == SELECTION and core(selected),
         "invalid_exact_thread_selection")
    must(all(selected[k] == grant[k] for k in ("owner", "grant_id", "goal_id", "thread_id", "route")),
         "selection_does_not_match_owner_thread_and_route")
    must(small(selected["requested_rounds"], 1, grant["max_rounds"]) and
         small(selected["spend_limit_usd_micros"], 0, grant["max_spend_usd_micros"]),
         "selection_exceeds_round_or_spend_limit")
    must(exact(approval, "schema", "owner", "decision", "grant_sha256", "selection_sha256",
               "approved_at_ms", "expires_at_ms") and approval["schema"] == APPROVAL
         and approval["owner"] == OWNER and approval["decision"] == APPROVED
         and issha(approval["grant_sha256"]) and issha(approval["selection_sha256"]),
         "separate_owner_read_only_approval_required")
    must(hmac.compare_digest(approval["grant_sha256"], sha(canonical(grant))) and
         hmac.compare_digest(approval["selection_sha256"], sha(canonical(selected))),
         "owner_approval_does_not_cover_exact_reviewed_scope")
    must(ms(approval["approved_at_ms"]) and ms(approval["expires_at_ms"])
         and grant["issued_at_ms"] <= approval["approved_at_ms"] <= now_ms
         < approval["expires_at_ms"] <= grant["expires_at_ms"],
         "owner_approval_outside_valid_window")
    return {"max_rounds": selected["requested_rounds"],
            "declared_max_spend_usd_micros": selected["spend_limit_usd_micros"],
            "expires_at_ms": approval["expires_at_ms"]}


def base(status, reason):
    # No private labels, raw thread IDs, digests, directory paths or event payloads.
    return {"schema": SCHEMA, "status": status, "reason": reason, "route": KIND,
            "host_connection": "unverified", "observed_seat_state": "unknown",
            "network_used": False, "host_started": False, "requests_sent": 0,
            "native_dot": False, "model_dispatched": False, "spend_incurred_usd_micros": 0,
            "live_turn_authorized_by_this_plan": False}


def plan(limits):
    return {**base("offline_read_only_plan", NEXT), "limits": limits,
            "target": {"thread": "exact privately selected thread only", "identifier_in_output": False},
            "wire_plan": [
                {"kind": "request", "method": "initialize",
                 "params": {"clientInfo": {"name": "ieh_read_only_preflight", "version": "0.1.0"},
                            "capabilities": {"experimentalApi": False}}},
                {"kind": "notification", "method": "initialized", "params": {}},
                {"kind": "request", "method": "thread/read",
                 "params": {"threadId": "<exact identifier from private selection>", "includeTurns": False},
                 "accept": "returned thread.id must exactly match the approved selector",
                 "project_only": ["matched", "thread.status.type"],
                 "drop": ["preview", "turns", "paths", "account identifiers", "other thread fields"]},
            ],
            "notification_policy": {
                "thread/status/changed": "metadata_only_never_evidence_of_selected_turn_work",
                "turn/started": {"match": ["authorized_route", "selected_threadId", "persisted_turn.id"],
                                 "expected_turn_status": "inProgress",
                                 "meaning": "matched_host_turn_start_not_token_or_model_proof"},
                "turn/completed": {"match": ["authorized_route", "selected_threadId", "persisted_turn.id"],
                                   "terminal_turn_status": ["completed", "interrupted", "failed"],
                                   "meaning": "host_turn_terminal_not_independent_goal_success"},
                "model/rerouted": {"match": ["authorized_route", "selected_threadId", "persisted_turnId"],
                                   "meaning": "reported_target_model_only_no_effort_attestation"},
                "item/agentMessage/delta": "do_not_export_or_infer_work_or_approval_from_raw_text",
                "server_requests": "stop_and_request_separate_owner_approval_or_mark_unknown_never_auto_respond",
                "unmatched_or_unavailable": "unknown",
            },
            "startup_model_evidence": "requires_separate_authoritative_launch_ack_for_same_private_binding",
            "pause": {"action": "hold_local_dispatch_and_intake", "not_performed": "turn/interrupt",
                      "if_no_direct_host_evidence": "unknown_not_host_paused"},
            "reconciliation": {"action": "lookup_existing_bound_operation_receipt_only",
                               "if_missing_or_ambiguous": "stop_unknown_no_replay",
                               "history_read_permitted": False,
                               "clientUserMessageId": "correlation_not_verified_billing_idempotency"},
            "excluded_methods": ["thread/start", "thread/resume", "thread/fork", "thread/list", "thread/turns/list",
                                 "thread/goal/set", "turn/start", "turn/interrupt", "send approval responses"],
            "next_required_evidence": {"code": NEXT,
                "description": "Owner/workspace authorize an already existing private Codex App Server channel; "
                               "observe exact thread/read with includeTurns false and verify the returned thread ID. "
                               "Do not create, resume, list, or dispatch anything."}}


def from_directory(path):
    with directory(path) as fd:
        grant = private_json(fd, NAMES[0], "owner_grant_missing_or_not_private")
        selection = private_json(fd, NAMES[1], "thread_selection_missing_or_not_private")
        approval = private_json(fd, NAMES[2], "owner_approval_missing_or_not_private")
    limits = validate(grant, selection, approval, now_ms=time.time_ns() // 1_000_000)
    return plan(limits)


class Parser(argparse.ArgumentParser):
    def error(self, _message):
        self.exit(2, "IEH App Server plan: invalid arguments; see --help\n")


def main(argv=None):
    p = Parser(description=__doc__, allow_abbrev=False)
    p.add_argument("--scope-dir", type=Path, required=True, help="Explicit owner-only folder; no path discovery")
    args = p.parse_args(argv)
    try:
        result = from_directory(args.scope_dir)
        rc = 0
    except IEHError as e:
        result, rc = base("blocked", e.code), 4
    print(canonical(result).decode("ascii"), flush=True)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
