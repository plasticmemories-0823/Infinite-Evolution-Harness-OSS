"""Private, bounded provider journal. Never redispatch an existing operation."""
from __future__ import annotations

import os
import re
import secrets

from ieh_goal_loop import lock, stamp, ticks
from ieh_loop_witness import artifacts, check_spec
from ieh_support import IEHError, canonical, exact, issha, loads, read, sha, small

SCHEMA = "ieh.local-provider-ledger/v1"
FILE = "ieh-local-provider.json"
FIXTURE = "artifact-reference"
MAX_BYTES = 3_500_000
MAX_CALLBACKS = 24
MAX_SECONDS = 1800
FLOW = "receipt-gated/v1"
GOAL_ID = re.compile(r"[0-9a-f]{24}\Z")
OPERATION_ID = re.compile(r"[0-9a-f]{32}\Z")
ACTIVE = {"queued", "waiting_reply"}
RECEIPT_STATUSES = ACTIVE | {"completed", "paused", "blocked", "budget_limited", "cancelled"}
BLOCKED = {"paused", "blocked", "budget_limited", "cancelled"}


def require(condition, reason):
    if not condition:
        raise IEHError(reason)


def identity(state):
    fd = state._open_root()
    try:
        info = os.fstat(fd)
        return [info.st_dev, info.st_ino]
    finally:
        os.close(fd)


def scope_matches(scope, controller_root_identity, view):
    return (view["schema"] == "ieh.goal-loop-status/v1" and view["provider"] == "external"
            and scope["controller"] == controller_root_identity
            and view["goal_id"] == scope["goal_id"] and view["worker"] == scope["worker"]
            and view["spec_sha256"] == scope["spec_sha256"])


def validate_request(grant, request):
    require(exact(request, "schema", "operation_id", "goal_id", "number", "worker", "goal",
                  "context", "artifacts", "checks", "previous", "feedback"),
            "invalid_fixture_request")
    scope = grant["scope"]
    require(request["schema"] == "ieh.goal-request/v1"
            and isinstance(request["operation_id"], str) and OPERATION_ID.fullmatch(request["operation_id"])
            and request["goal_id"] == scope["goal_id"] and request["worker"] == scope["worker"]
            and small(request["number"], scope["baseline_rounds"] + 1,
                      scope["baseline_rounds"] + grant["max_callbacks"]),
            "fixture_request_outside_grant")
    public = check_spec({**{k: request[k] for k in ("goal", "context", "artifacts", "checks")}, "holdout": []})
    artifacts(request["previous"], public["artifacts"])
    feedback = request["feedback"]
    require(exact(feedback, "passed", "failed", "holdout_passed", "missing_artifacts")
            and feedback["passed"] is False
            and (feedback["holdout_passed"] is None or feedback["holdout_passed"] is False)
            and type(feedback["failed"]) is list and type(feedback["missing_artifacts"]) is list
            and all(type(x) is str and x in {c["id"] for c in public["checks"]} for x in feedback["failed"])
            and all(type(x) is str and x in public["artifacts"] for x in feedback["missing_artifacts"]),
            "invalid_fixture_feedback")


def validate_reconciliation(frame, item, scope):
    require(exact(frame, "action", "goal_id", "operation_id", "number", "worker")
            and frame["action"] == "lookup_existing_result_only"
            and frame["goal_id"] == scope["goal_id"] and frame["worker"] == scope["worker"]
            and frame["operation_id"] == item["operation_id"] and frame["number"] == item["number"],
            "fixture_reconciliation_scope_mismatch")


def validate_receipt(receipt, item):
    require(exact(receipt, "status", "operation_id", "number", "passed", "response_sha256",
                  "artifact_sha256", "goal_status", "no_dispatch")
            and receipt["status"] == "committed" and receipt["no_dispatch"] is True
            and receipt["operation_id"] == item["operation_id"] and receipt["number"] == item["number"]
            and type(receipt["passed"]) is bool and receipt["goal_status"] in RECEIPT_STATUSES
            and issha(item.get("response_sha256")) and receipt["response_sha256"] == item["response_sha256"]
            and issha(item.get("artifact_sha256")) and receipt["artifact_sha256"] == item["artifact_sha256"],
            "fixture_receipt_mismatch")


class Ledger:
    def __init__(self, state):
        self.state = state

    def lease(self):
        return lock(self.state, "ieh-local-provider-run.lock", block=False)

    def _read(self):
        c = loads(read(self.state.root / FILE, MAX_BYTES, "fixture_not_armed_or_invalid", private=True),
                  MAX_BYTES, "fixture_not_armed_or_invalid")
        require(exact(c, "schema", "grant", "operations") and c["schema"] == SCHEMA
                and type(c["grant"]) is dict and type(c["operations"]) is list, "fixture_ledger_invalid")
        return c

    def _save(self, fd, c):
        data = canonical(c)
        require(len(data) <= MAX_BYTES, "fixture_ledger_limit")
        tmp = ".ieh-local-provider-" + secrets.token_hex(12)
        try:
            out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                          0o600, dir_fd=fd)
            with os.fdopen(out, "wb") as file:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            os.replace(tmp, FILE, src_dir_fd=fd, dst_dir_fd=fd)
            os.fsync(fd)
        finally:
            try:
                os.unlink(tmp, dir_fd=fd)
            except FileNotFoundError:
                pass

    def _authority(self, grant):
        if grant["revoked"]:
            return "revoked"
        if (grant["boot"] != self.state._boot or stamp() >= grant["deadline_wall_ms"]
                or ticks() >= grant["deadline_mono_ms"]):
            return "expired"
        return "authorized"

    def arm(self, controller_identity, view, goal, worker, fixture, seconds, callbacks):
        require(controller_identity != identity(self.state), "controller_and_fixture_ledger_must_be_separate")
        require(fixture == FIXTURE and small(seconds, 1, MAX_SECONDS) and small(callbacks, 1, MAX_CALLBACKS),
                "invalid_fixture_grant")
        require(isinstance(goal, str) and GOAL_ID.fullmatch(goal)
                and view["goal_id"] == goal and view["worker"] == worker and view["provider"] == "external"
                and view["status"] == "queued" and view["claimed"] is False,
                "fixture_grant_requires_exact_unclaimed_goal")
        saved = stamp()
        window_ms = min(seconds * 1000, view["deadline_wall_ms"] - saved)
        require(window_ms > 0, "fixture_deadline_passed")
        require(view["max_turns"] > view["verified_turns"], "fixture_controller_turn_limit")
        grant = {"id": secrets.token_hex(12), "fixture": fixture, "boot": self.state._boot,
                 "deadline_wall_ms": saved + window_ms, "deadline_mono_ms": ticks() + window_ms,
                 "revoked": False, "max_callbacks": callbacks,
                 "scope": {"goal_id": goal, "worker": worker, "controller": controller_identity,
                           "spec_sha256": view["spec_sha256"], "baseline_rounds": view["verified_turns"]}}
        with lock(self.state, "ieh-local-provider.lock") as fd:
            try:
                os.stat(FILE, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise IEHError("fixture_ledger_already_armed_use_new_goal_and_ledger")
            self._save(fd, {"schema": SCHEMA, "grant": grant, "operations": []})
        return self.status()

    def status(self):
        with lock(self.state, "ieh-local-provider.lock"):
            c = self._read()
            g = c["grant"]
            ops = [{k: v for k, v in row.items() if k != "result"} for row in c["operations"]]
            return {"schema": "ieh.local-provider-status/v1", "goal_id": g["scope"]["goal_id"],
                    "worker": g["scope"]["worker"], "provider": g["fixture"], "authority": self._authority(g),
                    "deadline_wall_ms": g["deadline_wall_ms"], "callbacks_started": sum(row["invoked"] for row in ops),
                    "max_callbacks": g["max_callbacks"], "operations": ops, "native_or_network_provider": False}

    def matches(self, controller_identity, view):
        with lock(self.state, "ieh-local-provider.lock"):
            return scope_matches(self._read()["grant"]["scope"], controller_identity, view)

    def remaining(self):
        with lock(self.state, "ieh-local-provider.lock"):
            c = self._read()
            self._ensure(c["grant"])
            return c["grant"]["max_callbacks"] - len(c["operations"])

    def grant(self):
        with lock(self.state, "ieh-local-provider.lock"):
            grant = self._read()["grant"]
            self._ensure(grant)
            return grant

    def _ensure(self, grant):
        state = self._authority(grant)
        require(state == "authorized", "fixture_grant_" + state)

    def revoke(self):
        with lock(self.state, "ieh-local-provider.lock") as fd:
            c = self._read()
            if not c["grant"]["revoked"]:
                c["grant"]["revoked"] = True
                self._save(fd, c)
        return self.status()

    def pending(self):
        with lock(self.state, "ieh-local-provider.lock"):
            c = self._read()
            self._ensure(c["grant"])
            if c["operations"] and c["operations"][-1]["stage"] != "acknowledged":
                return c["operations"][-1]
            return None

    def reserve(self, request):
        with lock(self.state, "ieh-local-provider.lock") as fd:
            c = self._read()
            g = c["grant"]
            self._ensure(g)
            validate_request(g, request)
            ops = c["operations"]
            require(not any(x["operation_id"] == request["operation_id"] for x in ops),
                    "fixture_operation_already_recorded_reconcile_only")
            require(not ops or ops[-1]["stage"] == "acknowledged", "fixture_previous_operation_unreconciled")
            require(len(ops) < g["max_callbacks"]
                    and request["number"] == g["scope"]["baseline_rounds"] + len(ops) + 1,
                    "fixture_request_outside_grant")
            row = {"operation_id": request["operation_id"], "number": request["number"],
                   "request_sha256": sha(canonical(request)), "stage": "accepted", "invoked": False}
            ops.append(row)
            self._save(fd, c)  # fsync before any provider callback is permitted
            return row

    def _matching(self, grant_id, request, stage, c):
        g = c["grant"]
        self._ensure(g)
        require(g["id"] == grant_id, "fixture_grant_changed")
        validate_request(g, request)
        ops = c["operations"]
        require(bool(ops) and ops[-1]["operation_id"] == request["operation_id"]
                and ops[-1]["request_sha256"] == sha(canonical(request)) and ops[-1]["stage"] == stage,
                "fixture_duplicate_or_stale_callback")
        return ops[-1]

    def record_invocation(self, grant_id, request):
        with lock(self.state, "ieh-local-provider.lock") as fd:
            c = self._read()
            row = self._matching(grant_id, request, "accepted", c)
            row["stage"] = "invoked"
            row["invoked"] = True
            self._save(fd, c)

    def record_result(self, grant_id, request, result):
        require(exact(result, "reply", "artifacts") and type(result["reply"]) is str and result["reply"].strip()
                and len(canonical(result["reply"])) <= 3200, "invalid_fixture_result")
        data = artifacts(result["artifacts"], request["artifacts"])
        with lock(self.state, "ieh-local-provider.lock") as fd:
            c = self._read()
            row = self._matching(grant_id, request, "invoked", c)
            row["result"] = result
            row["response_sha256"] = sha(canonical(result))
            row["artifact_sha256"] = sha(canonical(data))
            row["stage"] = "result_saved"
            self._save(fd, c)  # independent callback persists the answer even if client dies

    def acknowledge(self, receipt):
        with lock(self.state, "ieh-local-provider.lock") as fd:
            c = self._read()
            self._ensure(c["grant"])
            require(bool(c["operations"]), "fixture_no_live_receipt")
            row = c["operations"][-1]
            require(row["stage"] == "result_saved", "fixture_no_live_receipt")
            validate_receipt(receipt, row)
            row["stage"] = "acknowledged"
            row["passed"] = receipt["passed"]
            del row["result"]  # the verifier already has it; retain hashes and provenance only
            self._save(fd, c)
