"""Normalized conversation-host facts; only an approved transport may assert them."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import re

from ieh_loop_witness import artifacts
from ieh_support import canonical, exact, issha, sha
from ieh_provider_ledger import require

HEX24 = re.compile(r"[a-f0-9]{24}\Z")
HEX32 = re.compile(r"[a-f0-9]{32}\Z")
FIXTURE_ROUTE = re.compile(r"fixture-[a-f0-9]{24}\Z")
FIXTURE_THREAD = re.compile(r"fixture-[a-f0-9]{32}\Z")
EVENT = "ieh.goal-host-event/v1"
WRAPPER = "ieh.synthetic-host-frame/v1"
START = "turn/start"
INTERRUPT = "turn/interrupt"
LOOKUP = "operation/lookup-existing-fixture"  # fixture-only; not an App Server RPC
STATUSES = {"completed", "interrupted", "failed"}


def _id(regex, s):
    return type(s) is str and regex.fullmatch(s) is not None


def operation_id(value):
    return _id(HEX32, value)


@dataclass(frozen=True)
class Binding:
    goal_id: str
    generation: str
    route: str
    thread: str

    def __post_init__(self):
        require(_id(HEX24, self.goal_id) and _id(HEX24, self.generation)
                and _id(FIXTURE_ROUTE, self.route) and _id(FIXTURE_THREAD, self.thread),
                "fixture_host_binding_must_be_exact_and_synthetic")

    def wire(self):
        return asdict(self)


@dataclass(frozen=True)
class Operation:
    accepted: Binding
    operation: str
    request_sha256: str

    def __post_init__(self):
        require(type(self.accepted) is Binding and operation_id(self.operation) and issha(self.request_sha256),
                "invalid_fixture_host_operation")

    def fields(self):
        return dict(scope=self.accepted.wire(), operation_id=self.operation, request_sha256=self.request_sha256)

    def packet(self, method, **fields):
        return dict(schema=WRAPPER, method=method, **self.fields(), **fields)

    def exact(self, frame, *fields):
        return (exact(frame, "scope", "operation_id", "request_sha256", *fields)
                and all(frame.get(k) == v for k, v in self.fields().items()))


def ack(op, frame, method, turn=None):
    require(op.exact(frame, "schema", "type", "method", "turn_id") and frame["schema"] == WRAPPER
            and frame["type"] == "ack" and frame["method"] == method and operation_id(frame["turn_id"])
            and (turn is None or turn == frame["turn_id"]), "fixture_host_ack_not_scope_bound")
    return frame["turn_id"]


class Transcript:
    """Require start, a bounded actual reply, then a matching terminal event in that order."""
    def __init__(self, op, turn_id, allowed_artifacts):
        require(operation_id(turn_id), "fixture_host_turn_id_invalid")
        self.op, self.turn_id, self.allowed_artifacts = op, turn_id, allowed_artifacts
        self.started = False
        self.number = 0
        self.reply = None
        self.terminal = None

    def observe(self, f):
        require(self.terminal is None and self.op.exact(f, "schema", "method", "turn_id", "seq", "value")
                and f["schema"] == EVENT and f["turn_id"] == self.turn_id and type(f["seq"]) is int
                and f["seq"] == self.number + 1, "fixture_host_event_scope_generation_or_sequence_mismatch")
        step, value = f["method"], f["value"]
        if step == "turn/started":
            require(not self.started and f["seq"] == 1 and value == {"status": "inProgress"},
                    "fixture_host_start_event_missing")
            self.started = True
        elif step == "turn/reply":
            require(self.started and self.reply is None and exact(value, "reply", "artifacts")
                    and type(value["reply"]) is str and value["reply"].strip()
                    and len(canonical(value["reply"])) <= 3200, "fixture_host_actual_reply_missing")
            artifacts(value["artifacts"], self.allowed_artifacts)
            self.reply = value
        elif step == "turn/completed":
            require(self.started and exact(value, "status", "reply_sha256")
                    and type(value["status"]) is str and value["status"] in STATUSES,
                    "invalid_fixture_host_terminal_event")
            if value["status"] == "completed":
                require(self.reply is not None and value["reply_sha256"] == sha(canonical(self.reply)),
                        "fixture_host_completion_has_no_matching_actual_reply")
            else:
                require(value["reply_sha256"] is None, "fixture_host_unsuccessful_terminal_is_not_a_result")
            self.terminal = value["status"]
        else:
            require(False, "unsupported_fixture_host_event")
        self.number += 1
        return step
