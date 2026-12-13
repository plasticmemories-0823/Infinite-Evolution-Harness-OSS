"""Bounded synthetic conversation host adapter over an already approved finite stdio port.

No sockets, account lookup, process start/resume, or native App Server or Dot dependency.
The harness reserves local work through the durable provider journal before the host request.
"""
from __future__ import annotations

from ieh_goal_host_adapter_contract import Binding, INTERRUPT, LOOKUP, Operation, START, Transcript, WRAPPER, ack, operation_id
from ieh_goal_loop import control, lock
from ieh_provider_client import Client
from ieh_provider_ledger import FIXTURE, Ledger, require
from ieh_support import IEHError, canonical, exact, sha

_LOCK = "ieh-local-provider.lock"
START_APPROVAL = "explicit-start-synthetic-private-conversation"
INTERRUPT_APPROVAL = "explicit-interrupt-exact-synthetic-turn"


class HostLedger(Ledger):
    """Extend the existing provider journal with a single immutable host generation."""
    def bind(self, selected, *, approval):
        require(type(selected) is Binding and approval == START_APPROVAL, "explicit_fixture_host_start_required")
        with lock(self.state, _LOCK) as fd:
            c = self._read()
            g = c["grant"]
            self._ensure(g)
            require(g["fixture"] == FIXTURE and g["scope"]["goal_id"] == selected.goal_id
                    and not c["operations"] and "host_profile" not in g, "fixture_host_scope_already_bound_or_wrong_goal")
            g["host_profile"] = selected.wire()
            self._save(fd, c)

    def _host(self, selected, c):
        g = c["grant"]
        self._ensure(g)
        require(g.get("host_profile") == selected.wire(), "fixture_host_route_thread_generation_not_approved")
        return g

    def begin(self, selected, request):
        with lock(self.state, _LOCK) as fd:
            c = self._read()
            g = self._host(selected, c)
            row = self._matching(g["id"], request, "accepted", c)
            row["stage"] = "invoked"
            row["invoked"] = True
            row["host"] = {"allowed_artifacts": request["artifacts"], "turn_id": None,
                           "host_terminal": None, "start_observed_live": False,
                           "interrupt_requested": False, "reconciled_existing": False}
            # First durable send boundary. No second begin can pass for this operation.
            self._save(fd, c)
            return Operation(selected, row["operation_id"], row["request_sha256"])

    def _row(self, c, op):
        self._host(op.accepted, c)
        ops = c["operations"]
        require(bool(ops) and ops[-1]["stage"] == "invoked" and "host" in ops[-1]
                and ops[-1]["operation_id"] == op.operation and ops[-1]["request_sha256"] == op.request_sha256,
                "fixture_host_unknown_local_operation")
        return ops[-1]

    def confirm_turn(self, op, turn_id):
        with lock(self.state, _LOCK) as fd:
            c = self._read()
            r = self._row(c, op)
            require(operation_id(turn_id) and r["host"]["turn_id"] in (None, turn_id),
                    "fixture_host_turn_binding_changed")
            if r["host"]["turn_id"] is None:
                r["host"]["turn_id"] = turn_id
                self._save(fd, c)

    def note_start(self, op, turn_id):
        with lock(self.state, _LOCK) as fd:
            c = self._read()
            r = self._row(c, op)
            require(r["host"]["turn_id"] == turn_id and not r["host"]["start_observed_live"],
                    "fixture_host_start_not_exact_or_already_observed")
            r["host"]["start_observed_live"] = True
            self._save(fd, c)

    def note_interrupt(self, op, turn_id):
        with lock(self.state, _LOCK) as fd:
            c = self._read()
            r = self._row(c, op)
            require(r["host"]["turn_id"] == turn_id and r["host"]["start_observed_live"]
                    and not r["host"]["interrupt_requested"],
                    "fixture_host_interrupt_cannot_repeat_or_change_target")
            r["host"]["interrupt_requested"] = True
            self._save(fd, c)

    def file_terminal(self, observed, *, recovery):
        with lock(self.state, _LOCK) as fd:
            c = self._read()
            row = self._row(c, observed.op)
            h = row["host"]
            require(h["turn_id"] in (None, observed.turn_id) and h["host_terminal"] is None
                    and observed.terminal in {"completed", "interrupted", "failed"},
                    "fixture_host_terminal_not_exact_or_already_recorded")
            h.update(turn_id=observed.turn_id, host_terminal=observed.terminal, reconciled_existing=recovery)
            if observed.terminal == "completed":
                row.update(result=observed.reply, response_sha256=sha(canonical(observed.reply)),
                           artifact_sha256=sha(canonical(observed.reply["artifacts"])), stage="result_saved")
            # Host terminal receipt is not Goal validation; Client still submits to the independent checker.
            self._save(fd, c)


class ConversationClient(Client):
    """Consumes a selected synthetic pipe implementing put(JSON), get() with bounded deadlines.

    `on_started` is a local owner control hook, not sourced from messages from the host.
    It may request local pause; only a separate exact interruption approval permits a send.
    """
    def __init__(self, controller, ledger, selected, port, *, approval, on_started=None):
        require(type(selected) is Binding and approval == START_APPROVAL, "explicit_fixture_host_start_required")
        super().__init__(controller, ledger)
        require(self.grant.get("host_profile") == selected.wire(), "fixture_host_route_thread_generation_not_approved")
        self.selected, self.port, self.on_started = selected, port, on_started

    def _pause(self):
        v = self._controller()
        require(v["status"] == "waiting_reply", "goal_host_not_active_locally")
        control(self.controller, "pause", if_goal=self.selected.goal_id, if_rev=v["revision"])

    def _drive_transcript(self, op, turn, names):
        t = Transcript(op, turn, names)
        while t.terminal is None:
            self._live()
            step = t.observe(self.port.get())
            if step != "turn/started":
                continue
            self.ledger.note_start(op, turn)
            if self.on_started is None:
                continue
            signal = self.on_started(op, turn)
            if signal is None:
                continue
            require(exact(signal, "pause", "interrupt") and signal["pause"] is True,
                    "invalid_fixture_owner_control")
            self._pause()
            if signal["interrupt"] is None:
                # Local Pause did not request termination. Do not emit a host status.
                raise IEHError("local_pause_host_interruption_unconfirmed")
            expected = {"approval": INTERRUPT_APPROVAL, **op.fields(), "turn_id": turn}
            require(signal["interrupt"] == expected, "exact_owner_interruption_approval_required")
            self._live()
            self.ledger.note_interrupt(op, turn)
            self.port.put(op.packet(INTERRUPT, turn_id=turn))
            # Matching RPC acknowledgement alone is not remote terminal evidence.
            ack(op, self.port.get(), INTERRUPT, turn=turn)
        return t

    def _invoke(self, request):
        self._current_request(request)
        op = self.ledger.begin(self.selected, request)
        # A pause/expiry while committing local send intent must still prevent submission.
        self._current_request(request)
        self.port.put(op.packet(START, request=request))
        turn = ack(op, self.port.get(), START)
        self.ledger.confirm_turn(op, turn)
        observed = self._drive_transcript(op, turn, request["artifacts"])
        self.ledger.file_terminal(observed, recovery=False)
        if observed.terminal != "completed":
            if self._controller()["status"] == "waiting_reply":
                v = self._controller()
                control(self.controller, "block", "provider_unavailable", if_goal=self.selected.goal_id, if_rev=v["revision"])
            raise IEHError("matched_host_terminal_" + observed.terminal)

    def _reconcile(self, item):
        host = item.get("host")
        # A locally persisted accepted result is always reconciled by Client without contacting the host.
        if item["stage"] == "result_saved" or item["stage"] != "invoked" or host is None:
            return super()._reconcile(item)
        if host["host_terminal"] in {"interrupted", "failed"}:
            return {"status": "unconfirmed", "reason": "previous_host_terminal_" + host["host_terminal"]}
        local = self._controller()["status"]
        # An explicit, already-sent interrupt can be reconciled while local
        # intake remains paused. Other paused work is not sent or resumed here.
        if (local in {"blocked", "budget_limited", "cancelled"} or
                (local == "paused" and not host["interrupt_requested"])):
            return {"status": "blocked", "reason": "local_goal_not_accepting_results"}
        op = Operation(self.selected, item["operation_id"], item["request_sha256"])
        self._live()
        # Not a replay: deliberately send no original request or prompt.
        self.port.put(op.packet(LOOKUP))
        found = self.port.get()
        require(op.exact(found, "schema", "type", "turn_id", "events", "status") and found["schema"] == WRAPPER
                and found["type"] == "receipt", "fixture_host_existing_receipt_identity_unconfirmed")
        if found["status"] not in ("completed", "interrupted", "failed"):
            return {"status": "unconfirmed", "reason": "host_result_unavailable_no_resubmit"}
        require(host["turn_id"] is None or found["turn_id"] == host["turn_id"],
                "fixture_host_existing_receipt_turn_mismatch")
        require(type(found["events"]) is list and 2 <= len(found["events"]) <= 3, "invalid_fixture_host_receipt_events")
        observed = Transcript(op, found["turn_id"], host["allowed_artifacts"])
        for frame in found["events"]:
            observed.observe(frame)
        require(observed.terminal == found["status"], "fixture_host_existing_receipt_is_not_terminal")
        self.ledger.file_terminal(observed, recovery=True)
        if observed.terminal != "completed":
            return {"status": "paused" if local == "paused" else "unconfirmed",
                    "reason": "matched_existing_host_terminal_" + observed.terminal}
        return super()._reconcile(self.ledger.pending())
