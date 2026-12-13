"""Private offline parent-6 protocol; no Dot/Codex/real account is connected."""
import concurrent.futures
from dataclasses import asdict, replace
import hashlib
import hmac
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SERVER = Path(__file__).resolve().parents[1]
IEH = SERVER.parent
sys.path.insert(0, str(SERVER))

from ieh_parent6_continue import (  # noqa: E402
    FIXTURE, HOST, MANUAL, ContinuationController, ContinueError, FenceReceipt,
    Observation, ParentDecision, Receipt, bootstrap_saved_goal, canonical, sha,
)
from ieh_parent6_state import Parent6State, RECEIPT_SCHEMA, RECONCILIATION_SCHEMA, StateError
from ieh_parent6_route_policy import (  # noqa: E402
    DOT, SIX, FORWARD, REPLY, MONITOR, DeliveredRelay, RelayClaims, RelayPolicy,
    RelayRef, RelayRequest, VerifiedRelay, check_monitor_receipt,
)

NOW = 1770000000000
OWNER = "fixture-parent-capability-not-for-production"
GOAL_TEXT = "匿名验收：同一目标继续，核验通过后停。"
GOAL = sha(GOAL_TEXT.encode("utf-8"))
KEY = b"local-anonymous-fixture-only"


def signature(domain, frame):
    return hmac.new(KEY, domain + b"\x00" + canonical(frame), hashlib.sha256).hexdigest()


def verify_state(frame, proof):
    return type(proof) is str and hmac.compare_digest(signature(b"state", frame), proof)


def event(op, kind, sequence, source=FIXTURE):
    rid = f"event-{op.operation_id}-{sequence}"
    evidence = sha(canonical([op.identity, kind, sequence]))
    frame = dict(schema=RECEIPT_SCHEMA, goal_id=op.goal_id, seat=op.seat,
                 binding_id=op.binding_id, round=op.round, operation_id=op.operation_id,
                 receipt_id=rid, sequence=sequence, kind=kind, source=source,
                 evidence_sha256=evidence, observed_at_ms=NOW)
    return Receipt(rid, sequence, kind, evidence, NOW, signature(b"state", frame))


def fence(op, result="EXACT_NOT_FOUND_AND_FENCED"):
    rid = f"fence-{op.operation_id}"
    evidence = sha(canonical([op.identity, result]))
    frame = dict(schema=RECONCILIATION_SCHEMA, goal_id=op.goal_id, seat=op.seat,
                 binding_id=op.binding_id, round=op.round, operation_id=op.operation_id,
                 receipt_id=rid, result=result, source=FIXTURE, evidence_sha256=evidence,
                 observed_at_ms=NOW)
    return FenceReceipt(rid, result, evidence, NOW, signature(b"state", frame))


def packet(observation):
    return observation, signature(b"fixture-host", asdict(observation))


def verify_host(op, raw):
    value, signed = raw
    return value if hmac.compare_digest(signature(b"fixture-host", asdict(value)), signed) else None


class FixtureHost:
    def __init__(self):
        self.operations, self.lookups, self.submissions = {}, [], []
        self.offline = False
        self.timeout_after_delivery = False
        self.terminal_only = False
        self.lookup_override = None

    def lookup(self, op):
        self.lookups.append(op.identity)
        if self.offline:
            raise ConnectionError("fixture offline")
        if self.lookup_override:
            return self.lookup_override(op)
        return self.operations.get(op.operation_id) or packet(Observation(op.identity, "NOT_FOUND", source=FIXTURE))

    def submit(self, op):
        if op.identity in self.submissions:
            raise AssertionError("duplicate fixture submission")
        self.submissions.append(op.identity)
        events = ((event(op, "SUCCEEDED", 2),) if self.terminal_only else
                  (event(op, "STARTED", 1), event(op, "SUCCEEDED", 2)))
        value = packet(Observation(op.identity, "FOUND", events, FIXTURE))
        self.operations[op.operation_id] = value
        if self.timeout_after_delivery:
            raise TimeoutError("fixture ack lost")
        return value


class Parent6Flow(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="ieh-parent6-fixture-")
        self.addCleanup(work.cleanup)
        self.base = Path(work.name)
        self.database = self.base / "parent6.sqlite3"
        self.host = FixtureHost()
        self.state = self.open()
        self.state.initialize(GOAL, GOAL_TEXT, parent_authority=OWNER)
        for seat in (1, 2):
            self.state.bind_worker(GOAL, seat=seat, binding_id=f"fixture-binding-{seat}",
                                   parent_authority=OWNER)

    def open(self):
        return Parent6State(self.database, receipt_verifier=verify_state, clock_ms=lambda: NOW)

    def controller(self, *, state=None, host="fixture", assess=None):
        return ContinuationController(
            state or self.open(), parent_authority=OWNER,
            assess=assess or (lambda ref: ParentDecision(ref, "UNMET")),
            host=self.host if host == "fixture" else host,
            verify_observation=verify_host, evidence_source=FIXTURE,
        )

    def row(self, seat=1):
        return self.state.snapshot(GOAL)["workers"][seat - 1]["operation"]

    def test_true_goal_and_continuation_cli_share_saved_sha_without_official_start(self):
        home = self.base / "anonymous-home"
        home.mkdir(mode=0o700)
        env = {**os.environ, "HOME": str(home)}
        goal = subprocess.run([str(IEH/"bin/ieh-goal"), GOAL_TEXT], env=env,
                              capture_output=True, check=True, text=True)
        saved = json.loads(goal.stdout)
        self.assertEqual((saved["goal_text_sha256"], saved["status"], saved["started"]),
                         (GOAL, "saved_pending_backend", False))
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            self.assertEqual(bootstrap_saved_goal(self.state, parent_authority=OWNER)["goal_id"], GOAL)
            with self.assertRaisesRegex(ContinueError, "saved_goal_mismatch"):
                bootstrap_saved_goal(self.state, parent_authority=OWNER, expected_goal_id="f"*64)
        status = subprocess.run([str(IEH/"bin/ieh-parent6"), "status", "--state", str(self.database)],
                                env=env, capture_output=True, check=True, text=True)
        self.assertEqual(json.loads(status.stdout)["goal_id"], GOAL)
        blocked = subprocess.run([str(IEH/"bin/ieh-parent6"), "step", "--state", str(self.database),
                                  "--seat", "1"], env=env, capture_output=True, text=True)
        view = json.loads(blocked.stdout)
        self.assertEqual((blocked.returncode, view["status"], view["official_host_connected"]),
                         (3, "host_unavailable", False))
        self.assertNotIn(GOAL_TEXT, blocked.stdout)
        self.assertIsNone(self.row())

    def test_terminal_to_next_on_same_goal_no_overall_round_budget_and_global_met(self):
        rounds = 37
        c = self.controller(assess=lambda ref: ParentDecision(ref, "MET" if ref.round >= rounds else "UNMET"))
        other = c.reserve_initial(GOAL, seat=2, lane=FIXTURE)
        op = c.reserve_initial(GOAL, seat=1, lane=FIXTURE)
        self.assertEqual(c.reserve_initial(GOAL, seat=1, lane=FIXTURE), op)
        self.assertEqual(self.host.submissions, [])
        for ix in range(1, rounds + 1):
            received = c.step(GOAL, seat=1)
            self.assertEqual(received["new_receipt_kinds"], ["STARTED", "SUCCEEDED"])
            self.assertEqual(received["evidence_source"], FIXTURE)
            self.assertFalse(received["active_now_confirmed"])
            self.assertEqual(self.row()["round"], ix)
            next_step = c.step(GOAL, seat=1)
            self.assertEqual(next_step["status"], "goal_accepted" if ix == rounds else "handoff_reserved")
            if ix != rounds:
                self.assertEqual((self.row()["after_operation_id"], self.row()["dispatch_state"]),
                                 (received["operation_id"], "UNCLAIMED"))
        self.assertEqual(len(self.host.submissions), rounds)
        self.assertEqual(len(set(self.host.submissions)), rounds)
        self.assertTrue(all(s[0] == GOAL and s[1] == 1 for s in self.host.submissions))
        self.assertEqual(self.state.snapshot(GOAL)["status"], "ACCEPTED")
        self.assertEqual((self.row(2)["operation_id"], self.row(2)["status"]), (other.operation_id, "CANCELLED"))
        self.assertEqual(c.step(GOAL, seat=2)["status"], "goal_not_active")

    def test_restart_between_reservation_and_dispatch_uses_identical_operation(self):
        c = self.controller()
        c.reserve_initial(GOAL, seat=1, lane=FIXTURE)
        c.step(GOAL, seat=1)
        pre = c.step(GOAL, seat=1)
        self.assertEqual(pre["status"], "handoff_reserved")
        h = self.controller(host=None).step(GOAL, seat=1)
        self.assertEqual((h["status"], h["operation_id"], h["attempted"]), ("host_unavailable", pre["operation_id"], False))
        self.assertEqual(self.row()["dispatch_state"], "UNCLAIMED")
        self.assertEqual(self.controller().step(GOAL, seat=1)["operation_id"], pre["operation_id"])
        self.assertEqual(self.host.submissions[-1][-1], pre["request_id"])

    def test_timeout_uses_exact_readback_not_resend(self):
        c = self.controller()
        op = c.reserve_initial(GOAL, seat=1, lane=FIXTURE)
        self.host.timeout_after_delivery = True
        self.assertEqual(c.step(GOAL, seat=1)["status"], "awaiting_reconciliation")
        self.assertEqual((self.row()["status"], self.row()["dispatch_state"]), ("AUTHORIZED", "ATTEMPTED"))
        self.assertEqual(self.controller().step(GOAL, seat=1)["new_receipt_kinds"], ["STARTED", "SUCCEEDED"])
        self.assertEqual(self.host.submissions, [op.identity])
        self.assertEqual(self.host.lookups, [op.identity, op.identity])

    def test_crash_after_claim_does_not_blindly_retry_even_if_empty_and_resume(self):
        c = self.controller()
        op = c.reserve_initial(GOAL, seat=1, lane=FIXTURE)
        self.assertTrue(c._claim(op))  # process dies before calling the host
        self.assertEqual(self.controller().step(GOAL, seat=1)["status"], "reconcile_only")
        self.state.pause(GOAL, parent_authority=OWNER)
        self.assertEqual(c.step(GOAL, seat=1)["status"], "goal_not_active")
        self.state.resume(GOAL, parent_authority=OWNER)
        self.assertEqual(c.step(GOAL, seat=1)["status"], "reconcile_only")
        self.assertEqual(self.host.submissions, [])
        with self.assertRaisesRegex(ContinueError, "replacement_requires_exact_closed_dispatch"):
            c.reserve_replacement(GOAL, seat=1, lane=FIXTURE)
        self.host.operations[op.operation_id] = packet(
            Observation(op.identity, "FENCED", source=FIXTURE, fence=fence(op)))
        self.assertEqual(c.step(GOAL, seat=1)["status"], "old_operation_fenced")
        self.assertEqual(self.host.submissions, [])
        replacement = c.reserve_replacement(GOAL, seat=1, lane=FIXTURE)
        self.assertNotEqual(replacement.operation_id, op.operation_id)
        self.assertEqual((replacement.round, replacement.goal_id), (2, GOAL))
        c.step(GOAL, seat=1)
        self.assertEqual(self.host.submissions, [replacement.identity])

    def test_real_process_exit_after_durable_claim_preserves_same_operation(self):
        c = self.controller()
        op = c.reserve_initial(GOAL, seat=1, lane=FIXTURE)
        child = "import os,sys;sys.path.insert(0,sys.argv[1]);"
        child += "from ieh_parent6_state import Parent6State;"
        child += "s=Parent6State(sys.argv[2], clock_ms=lambda: int(sys.argv[9]));"
        child += ("v=s.claim_dispatch(sys.argv[3],seat=int(sys.argv[4]),binding_id=sys.argv[5],"
                  "round=int(sys.argv[6]),operation_id=sys.argv[7],request_id=sys.argv[8],"
                  "parent_authority=sys.argv[10],expected_epoch=1);"
                  "os._exit(77 if v['disposition']=='claimed' else 1)")
        exited = subprocess.run([sys.executable, "-I", "-B", "-c", child, str(SERVER),
                                 str(self.database), op.goal_id, str(op.seat), op.binding_id,
                                 str(op.round), op.operation_id, op.request_id, str(NOW), OWNER],
                                capture_output=True, text=True)
        self.assertEqual(exited.returncode, 77, exited.stderr)
        self.assertEqual(self.row()["dispatch_state"], "ATTEMPTED")
        self.assertEqual(self.controller().reconcile_exact(GOAL, seat=1,
                         operation_id=op.operation_id, request_id=op.request_id)["status"], "reconcile_only")
        self.assertEqual(self.host.submissions, [])

    def test_stale_queue_duplicate_never_touches_a_newer_operation_or_submits(self):
        c = self.controller()
        op = c.reserve_initial(GOAL, seat=1, lane=FIXTURE)
        status = c.reconcile_exact(GOAL, seat=1, operation_id=op.operation_id, request_id=op.request_id)
        self.assertEqual(status["status"], "reconcile_only")
        self.assertEqual(self.host.submissions, [])
        c.step(GOAL, seat=1)
        status = c.reconcile_exact(GOAL, seat=1, operation_id=op.operation_id, request_id=op.request_id)
        self.assertEqual(status["status"], "queue_operation_already_terminal")
        self.assertEqual(c.step(GOAL, seat=1)["status"], "handoff_reserved")
        step = c.reconcile_exact(GOAL, seat=1, operation_id=op.operation_id, request_id=op.request_id)
        self.assertEqual(step["status"], "queue_operation_not_current")
        self.assertEqual(self.host.submissions, [op.identity])
        self.assertEqual(self.row()["round"], 2)

    def test_host_ack_is_not_started_and_throttle_does_not_bypass_policy(self):
        c = self.controller()
        op = c.reserve_initial(GOAL, seat=1, lane=FIXTURE)
        self.host.lookup_override = lambda _: packet(Observation(op.identity, "THROTTLED", source=FIXTURE))
        self.assertEqual(c.step(GOAL, seat=1)["status"], "host_policy_blocked")
        self.assertEqual(self.row()["dispatch_state"], "UNCLAIMED")
        self.host.lookup_override = None
        with mock.patch.object(self.host, "submit", return_value=
                               packet(Observation(op.identity, "FOUND", source=FIXTURE))) as submit:
            self.assertEqual(c.step(GOAL, seat=1)["status"], "awaiting_started_receipt")
            self.assertEqual(submit.call_count, 1)
        self.assertEqual((self.row()["status"], self.row()["started_receipt_id"]), ("AUTHORIZED", None))
        self.assertEqual(c.step(GOAL, seat=1)["status"], "reconcile_only")

    def test_offline_while_reserved_persists_before_return_no_spurious_claim(self):
        c = self.controller()
        op = c.reserve_initial(GOAL, seat=1, lane=FIXTURE)
        self.host.offline = True
        v = c.step(GOAL, seat=1)
        self.assertEqual((v["status"], v["attempted"], self.row()["operation_id"]),
                         ("host_unavailable", False, op.operation_id))
        self.assertEqual(self.host.submissions, [])
        self.assertEqual(self.row()["dispatch_state"], "UNCLAIMED")

    def test_pause_after_claim_before_host_submit_never_sends(self):
        state = self.open()
        c = self.controller(state=state)
        op = c.reserve_initial(GOAL, seat=1, lane=FIXTURE)
        claim = state.claim_dispatch
        def claim_then_pause(*args, **kwargs):
            result = claim(*args, **kwargs)
            state.pause(GOAL, parent_authority=OWNER)
            return result
        with mock.patch.object(state, "claim_dispatch", side_effect=claim_then_pause):
            self.assertEqual(c.step(GOAL, seat=1)["status"], "dispatch_fence_moved")
        self.assertEqual(self.host.submissions, [])
        self.assertEqual((self.row()["operation_id"], self.row()["needs_reconciliation"]),
                         (op.operation_id, True))

    def test_duplicate_concurrent_steps_only_one_send(self):
        c = self.controller()
        op = c.reserve_initial(GOAL, seat=1, lane=FIXTURE)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self.controller().step, GOAL, seat=1) for _ in range(2)]
            for f in futures:
                f.result()
        self.assertEqual(self.host.submissions, [op.identity])

    def test_terminal_without_started_cannot_carry_next(self):
        c = self.controller()
        c.reserve_initial(GOAL, seat=1, lane=FIXTURE)
        self.host.terminal_only = True
        self.assertEqual(c.step(GOAL, seat=1)["status"], "host_receipt_rejected")
        self.assertEqual(c.step(GOAL, seat=1)["status"], "host_receipt_rejected")
        self.assertEqual((len(self.host.submissions), self.row()["round"], self.row()["status"]),
                         (1, 1, "AUTHORIZED"))

    def test_wrong_scope_or_untrusted_host_identity_cannot_submit(self):
        c = self.controller()
        op = c.reserve_initial(GOAL, seat=1, lane=FIXTURE)
        wrong = replace(op, goal_id="f"*64)
        self.host.lookup_override = lambda _: packet(Observation(wrong.identity, "NOT_FOUND", source=FIXTURE))
        self.assertEqual(c.step(GOAL, seat=1)["status"], "host_evidence_unverified")
        self.host.lookup_override = lambda _: packet(Observation(op.identity, "NOT_FOUND", source=HOST))
        self.assertEqual(c.step(GOAL, seat=1)["status"], "host_evidence_unverified")
        self.assertEqual(self.host.submissions, [])

    def test_parent_verdict_is_exact_and_cancelled_goal_never_continues(self):
        c = self.controller()
        c.reserve_initial(GOAL, seat=1, lane=FIXTURE)
        c.step(GOAL, seat=1)
        bad = self.controller(assess=lambda ref: ParentDecision(replace(ref, goal_epoch=9), "UNMET"))
        self.assertEqual(bad.step(GOAL, seat=1)["status"], "awaiting_current_parent_verdict")
        self.state.cancel(GOAL, parent_authority=OWNER)
        self.assertEqual(c.step(GOAL, seat=1)["status"], "goal_not_active")
        self.assertEqual(len(self.host.submissions), 1)

    def test_manual_source_never_automatically_submits_and_needs_real_proof(self):
        c = self.controller()
        op = c.reserve_initial(GOAL, seat=1, lane=MANUAL)
        self.assertEqual(c.step(GOAL, seat=1)["status"], "manual_relay_only")
        self.assertTrue(c.claim_manual(op))
        self.assertFalse(c.claim_manual(op))
        with self.assertRaisesRegex(StateError, "receipt_unverified"):
            c.record_manual_receipt(op, replace(event(op, "STARTED", 1, MANUAL), proof={"visible": True}))
        c.record_manual_receipt(op, event(op, "STARTED", 1, MANUAL))
        c.record_manual_receipt(op, event(op, "SUCCEEDED", 2, MANUAL))
        self.assertEqual((self.row()["started_source"], self.row()["terminal_source"]), (MANUAL, MANUAL))
        self.assertEqual(c.step(GOAL, seat=1)["status"], "manual_relay_only")
        new = c.reserve_manual_next(GOAL, seat=1)
        self.assertEqual((new.round, new.handoff.lane), (2, MANUAL))
        self.assertEqual(c.step(GOAL, seat=1)["status"], "manual_relay_only")
        self.assertEqual((self.host.submissions, self.host.lookups), ([], []))


class PrivateRelayPolicy(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="ieh-parent6-relay-fixture-")
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.payload = b"the exact owner-requested message"
        self.forward = RelayRef(GOAL, "r-one", DOT, SIX, FORWARD, "owner-room-A", "owner-msg-A",
                                sha(self.payload), "dot-bind-A", "seat6-bind-A")
        self.sent = []

    def permit(self, ref, *, expiry=NOW+1000):
        return expiry, signature(b"owner-route", [asdict(ref), expiry])

    def verify(self, ref, proof):
        if type(proof) is tuple and len(proof) == 2:
            expiry, signed = proof
            return VerifiedRelay(ref, expiry) if hmac.compare_digest(self.permit(ref, expiry=expiry)[1], signed) else None
        return None

    def deliver(self, ref, body):
        self.sent.append((ref, body))
        return DeliveredRelay(ref, "visible-delivery-" + ref.route_id)

    def policy(self, deliver=None):
        return RelayPolicy(RelayClaims(self.directory), verify=self.verify,
                           deliver=deliver or self.deliver, clock_ms=lambda: NOW)

    def test_default_deny_and_fake_owner_visibility_is_not_evidence(self):
        req = RelayRequest(self.forward, self.payload)
        self.assertEqual(RelayPolicy(RelayClaims(self.directory)).relay(req, proof={"visible": True})["status"],
                         "trusted_owner_visible_route_unavailable")
        self.assertEqual(self.policy().relay(req, proof=VerifiedRelay(self.forward, NOW+1000))["status"],
                         "owner_forward_or_reply_unverified")
        self.assertEqual(self.sent, [])

    def test_proof_is_exact_role_room_actor_goal_owner_message_and_payload(self):
        proof = self.permit(self.forward)
        cases = [
            replace(self.forward, goal_id="f"*64),
            replace(self.forward, route_id="another-route"),
            replace(self.forward, conversation_ref="other-room"),
            replace(self.forward, owner_message_ref="other-owner-message"),
            replace(self.forward, target_binding_ref="other-seat6-binding"),
            replace(self.forward, source_binding_ref="other-dot-binding"),
            replace(self.forward, source=SIX, target=DOT),
        ]
        for ref in cases:
            self.assertFalse(self.policy().relay(RelayRequest(ref, self.payload), proof=proof)["delivered"])
        altered = self.payload + b" with an unauthorized field"
        self.assertFalse(self.policy().relay(RelayRequest(self.forward, altered), proof=proof)["delivered"])
        self.assertFalse(self.policy().relay(RelayRequest(replace(self.forward, payload_sha256=sha(altered)),
                                                         altered), proof=proof)["delivered"])
        self.assertFalse(self.policy().relay(RelayRequest(self.forward, self.payload),
                                            proof=self.permit(self.forward, expiry=NOW-1))["delivered"])
        self.assertEqual(self.sent, [])

    def test_exact_one_use_forward_and_matching_owner_visible_reply(self):
        req = RelayRequest(self.forward, self.payload)
        p = self.policy()
        self.assertTrue(p.relay(req, proof=self.permit(self.forward))["delivered"])
        self.assertEqual(self.policy().relay(req, proof=self.permit(self.forward))["status"], "route_already_claimed")
        duplicate = replace(self.forward, route_id="new-id-same-owner-directive")
        self.assertEqual(self.policy().relay(RelayRequest(duplicate, self.payload), proof=self.permit(duplicate))["status"],
                         "owner_action_already_claimed")
        reply = replace(self.forward, route_id="r-two", source=SIX, target=DOT, kind=REPLY,
                        source_binding_ref=self.forward.target_binding_ref,
                        target_binding_ref=self.forward.source_binding_ref,
                        reply_to_route_id=self.forward.route_id, payload_sha256=sha(b"exact reply"))
        for bad in (replace(reply, conversation_ref="other-room"), replace(reply, goal_id="0"*64),
                    replace(reply, owner_message_ref="other-owner-message"),
                    replace(reply, source_binding_ref="fake-seat6")):
            result = p.relay(RelayRequest(bad, b"exact reply"), proof=self.permit(bad))
            self.assertEqual(result["status"], "missing_exact_forward_delivery")
        self.assertTrue(p.relay(RelayRequest(reply, b"exact reply"), proof=self.permit(reply))["delivered"])
        duplicate_reply = replace(reply, route_id="r-three")
        self.assertEqual(p.relay(RelayRequest(duplicate_reply, b"exact reply"), proof=self.permit(duplicate_reply))["status"],
                         "owner_action_already_claimed")
        stored = b"".join(x.read_bytes() for x in Path(self.directory).iterdir())
        self.assertNotIn(self.payload, stored)
        self.assertNotIn(b"exact reply", stored)
        self.assertEqual(len(self.sent), 2)

    def test_uncertain_delivery_is_not_replayed(self):
        req = RelayRequest(self.forward, self.payload)
        def lost_receipt(ref, raw):
            self.sent.append((ref, raw))
            raise TimeoutError("fixture")
        self.assertEqual(self.policy(lost_receipt).relay(req, proof=self.permit(self.forward))["status"],
                         "delivery_unconfirmed_do_not_replay")
        self.assertEqual(self.policy().relay(req, proof=self.permit(self.forward))["status"], "route_already_claimed")
        self.assertEqual(len(self.sent), 1)

    def test_structured_monitor_has_no_arbitrary_body_and_does_not_grant_chat(self):
        monitor = dict(schema=MONITOR, goal_id=GOAL, parent_seat=6, child_seat=1,
                       binding_sha256="1"*64, operation_sha256="2"*64, receipt_sha256="3"*64,
                       sequence=1, kind="STARTED", evidence_sha256="4"*64, observed_at_ms=NOW)
        verify = lambda frame, token: signature(b"monitor", frame) == token
        proof = signature(b"monitor", monitor)
        self.assertTrue(check_monitor_receipt(monitor, proof=proof, verify=verify))
        self.assertFalse(check_monitor_receipt(monitor, proof=proof))
        self.assertFalse(check_monitor_receipt({**monitor, "body": "arbitrary text"}, proof=proof, verify=verify))
        self.assertFalse(check_monitor_receipt({**monitor, "operation_sha256": "plain text"}, proof=proof, verify=verify))
        self.assertFalse(self.policy().relay(RelayRequest(self.forward, self.payload), proof=proof)["delivered"])


if __name__ == "__main__":
    unittest.main()
