"""Standalone external parent-6 state tests. All work, rules and keys are anonymous."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest

from ieh_parent6_external_state import Parent6ExternalState, RULES_SCHEMA, SOURCE, VIEW_SCHEMA
from ieh_parent6_state import Parent6State, StateError


GOAL, OTHER = "01" * 32, "02" * 32
PROJECT, OTHER_PROJECT = "project-own-exact-route", "unrelated-project"
OWNER, WRONG_OWNER = "dummy-parent-private-authority-not-shared-with-workers", "dummy-incorrect-parent-authority-xxxxxxxxxx"
TEXT = " 原始 Goal，不自行重写 \n保留空白\t；工位 6 > 1–5 "
RULES = {"schema": RULES_SCHEMA, "artifacts": ["report.txt"], "checks": [{"equals": "PASS\n"}]}
T0 = 1_800_000_000_000
TEST_FENCE = object()


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def case_evaluate(rules, submission):
    # Ignores the worker's claims and checks the frozen public criterion.
    actual = submission["artifacts"]["report.txt"]
    expected = rules["checks"][0]["equals"]
    return {"verdict": "MET" if actual == expected else "UNMET", "evidence_sha256": digest(actual)}


def external_fence(frame, proof):
    return (proof is TEST_FENCE and frame["project_id"] == PROJECT and frame["origin"] == SOURCE
            and frame["result"] in {"EXACT_NOT_FOUND_AND_FENCED", "EXACT_TERMINAL_AND_FENCED"})


def worker_args(n=1):
    return dict(goal_id=GOAL, project_id=PROJECT, seat=n, worker_id=f"external-worker-{n}",
                binding_id=f"binding-{n}", worker_grant=f"dummy-worker-auth-token-only-its-seat-number-{n}")


def op_args(operation):
    return dict(operation_id=operation["operation_id"], round=operation["round"],
                expected_epoch=operation["goal_epoch"])


def data(text, success=False):
    return {"artifacts": {"report.txt": text}, "self_reported_success": success}


class ExternalStateTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="ieh-external-state-test-")
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name).absolute() / "state.sqlite"
        self.now = T0
        self.ledger = self.open()
        self.initialize()
        self.owner = dict(project_id=PROJECT, parent_authority=OWNER)

    def open(self, **kwargs):
        kwargs.setdefault("evaluate", case_evaluate)
        kwargs.setdefault("reconciliation_verifier", external_fence)
        return Parent6ExternalState(self.path, clock_ms=lambda: self.now, **kwargs)

    def initialize(self, **kwargs):
        args = dict(goal_id=GOAL, goal_text=TEXT, goal_text_sha256=digest(TEXT), project_id=PROJECT,
                    parent_authority=OWNER, rules=RULES, parent_start_evidence_sha256=digest("test startup proof"))
        return self.ledger.initialize(**dict(args, **kwargs))

    def refuse(self, code, f, *args, **kwargs):
        with self.assertRaises(StateError) as e:
            f(*args, **kwargs)
        self.assertEqual(e.exception.code, code)

    def grant(self, seat=1, *, automatic=True, **kwargs):
        scope = worker_args(seat)
        sha = self.ledger.snapshot(GOAL, **self.owner)["rules_sha256"] if automatic else None
        out = self.ledger.grant_worker(**dict(scope, parent_authority=OWNER, continuation_rule_sha256=sha, **kwargs))
        return scope, out

    def offer(self, seat=1, n=1, **kwargs):
        args = dict(self.owner, seat=seat, binding_id=f"binding-{seat}", expected_round=n,
                    request_id=f"owner-offer-{seat}-{n}")
        return self.ledger.offer_round(GOAL, **dict(args, **kwargs))

    def pull(self, operation, scope, ticket=None, state=None):
        args = dict(scope, **op_args(operation), request_id=operation["request_id"])
        if ticket is not None:
            args["claim_ticket"] = ticket
        return (state or self.ledger).claim(**args)

    def start(self, op, scope, ticket, **kwargs):
        packet = dict(scope, **op_args(op), claim_ticket=ticket, sequence=1, kind="STARTED",
                      receipt_id=f"started-{scope['seat']}-{op['round']}", evidence_sha256=digest("work really invoked"),
                      observed_at_ms=self.now)
        return self.ledger.record_worker_receipt(**dict(packet, **kwargs))

    def submit(self, op, scope, ticket, submission):
        return self.ledger.submit_worker_result(**scope, **op_args(op), claim_ticket=ticket, submission=submission)

    def complete(self, op, scope, text, *, success=False):
        claim = self.pull(op, scope)
        self.start(op, scope, claim["claim_ticket"])
        return self.submit(op, scope, claim["claim_ticket"], data(text, success))

    def test_exact_text_project_and_immutable_rules(self):
        state = self.initialize()
        self.assertEqual(state["goal_text"], TEXT)
        self.assertEqual(state["goal_text_sha256"], digest(TEXT))
        self.assertEqual(state["parent_start_evidence_sha256"], digest("test startup proof"))
        self.assertEqual(state["rules"], RULES)
        self.assertEqual((state["parent_seat"], state["child_seats"]), (6, [1, 2, 3, 4, 5]))
        self.refuse("external_goal_digest_mismatch", self.initialize, goal_text=TEXT.strip())
        self.refuse("external_project_mismatch", self.initialize, project_id=OTHER_PROJECT)
        self.refuse("external_parent_start_evidence_conflict", self.initialize, parent_start_evidence_sha256="3f"*32)
        self.refuse("external_rules_already_frozen", self.initialize,
                    rules=dict(RULES, checks=[{"equals": "different"}]))
        self.refuse("invalid_external_rules", self.initialize, rules=dict(RULES, messages=["not a message route"]))
        self.ledger.initialize(OTHER, "another scoped goal", goal_text_sha256=digest("another scoped goal"),
                               project_id=OTHER_PROJECT, parent_authority=WRONG_OWNER, rules=RULES)
        scope, _ = self.grant()
        self.refuse("external_project_mismatch", self.ledger.poll, **dict(scope, project_id=OTHER_PROJECT))
        self.refuse("worker_grant_denied", self.ledger.poll, **dict(scope, goal_id=OTHER, project_id=OTHER_PROJECT))

    def test_initial_pending_can_freeze_rules_only_before_use(self):
        self.ledger.initialize(OTHER, "parent pending", project_id=OTHER_PROJECT,
                               goal_text_sha256=digest("parent pending"), parent_authority=WRONG_OWNER)
        seat = dict(worker_args(3), goal_id=OTHER, project_id=OTHER_PROJECT)
        self.ledger.grant_worker(**seat, parent_authority=WRONG_OWNER)
        self.assertIsNone(self.ledger.poll(**seat)["rules"])
        offered = self.ledger.initialize(OTHER, "parent pending", project_id=OTHER_PROJECT,
                                         goal_text_sha256=digest("parent pending"),
                                         parent_authority=WRONG_OWNER, rules=RULES)
        pin = offered["rules_sha256"]
        out = self.ledger.grant_worker(**seat, parent_authority=WRONG_OWNER, continuation_rule_sha256=pin)
        self.assertEqual(out["continuation_rule_sha256"], pin)
        self.assertEqual(self.ledger.poll(**seat)["rules"], RULES)

    def test_grants_are_seat_worker_binding_and_project_specific(self):
        one, _ = self.grant()
        two, _ = self.grant(2)
        self.refuse("external_child_seat_required", self.ledger.grant_worker,
                    **worker_args(6), parent_authority=OWNER)
        self.refuse("worker_grant_must_not_be_parent_authority", self.ledger.grant_worker,
                    **dict(worker_args(3), worker_grant=OWNER), parent_authority=OWNER)
        self.refuse("worker_grant_previously_used", self.ledger.grant_worker,
                    **dict(worker_args(3), worker_grant=one["worker_grant"]), parent_authority=OWNER)
        self.refuse("worker_already_bound_to_other_seat", self.ledger.grant_worker,
                    **dict(worker_args(3), worker_id=one["worker_id"]), parent_authority=OWNER)
        self.refuse("worker_grant_denied", self.ledger.poll, **dict(two, worker_grant=one["worker_grant"]))
        self.refuse("worker_grant_denied", self.ledger.poll, **dict(one, worker_id=two["worker_id"]))
        self.refuse("worker_grant_denied", self.ledger.poll, **dict(one, binding_id=two["binding_id"]))
        self.refuse("parent_authority_denied", self.offer, parent_authority=one["worker_grant"])
        self.refuse("parent_authority_denied", self.ledger.snapshot, GOAL, project_id=PROJECT,
                    parent_authority=one["worker_grant"])

    def test_existing_base_operation_cannot_be_adopted_as_an_external_offer(self):
        scope, _ = self.grant()
        base = Parent6State(self.path, clock_ms=lambda: self.now)
        base.authorize_round(GOAL, seat=1, binding_id=scope["binding_id"], expected_round=1,
                             request_id="base-native-operation", parent_authority=OWNER)
        self.assertIsNone(self.ledger.poll(**scope)["operation"])
        self.refuse("operation_not_offered_to_this_worker", self.offer, request_id="attempt-to-adopt")
        projected = self.ledger.read_view(GOAL, project_id=PROJECT)
        self.assertIsNone(projected["workers"][0]["operation"])

    def test_ticket_exact_order_and_provenance(self):
        scope, _ = self.grant()
        op = self.offer()
        self.refuse("worker_claim_ticket_denied", self.start, op, scope, "dummy-invalid-ticket-not-the-operation-x")
        self.refuse("dispatch_request_mismatch", self.ledger.claim, **scope, **op_args(op), request_id="wrong")
        self.assertTrue(self.ledger.poll(**scope)["can_claim"])
        claim = self.pull(op, scope)
        ticket = claim["claim_ticket"]
        self.assertEqual((claim["status"], claim["goal_status"], claim["disposition"]),
                         ("AUTHORIZED", "ACTIVE", "claimed"))
        self.assertNotIn("claim_ticket", self.pull(op, scope))
        self.assertIsNone(claim["started_source"])
        self.refuse("worker_claim_ticket_denied", self.start, op, scope, "dummy-invalid-ticket-not-the-operation-x")
        self.refuse("stale_goal_epoch", self.start, op, scope, ticket, expected_epoch=2)
        self.refuse("receipt_requires_verified_start", self.start, op, scope, ticket, kind="PROGRESS")
        self.refuse("external_terminal_requires_result", self.start, op, scope, ticket, kind="SUCCEEDED")
        self.refuse("stale_or_out_of_order_receipt", self.start, op, scope, ticket, sequence=2)
        self.assertEqual(self.start(op, scope, ticket)["started_source"], SOURCE)
        self.assertEqual(self.start(op, scope, ticket)["disposition"], "replayed")
        self.now += 10
        update = self.start(op, scope, ticket, kind="PROGRESS", sequence=2, receipt_id="progress-1")
        self.assertEqual((update["last_source"], update["last_observed_at_ms"]), (SOURCE, self.now))
        source = Parent6State(self.path, read_only=True).snapshot(GOAL)["workers"][0]["operation"]
        self.assertEqual(source["started_source"], "manual_relay")  # base records; not displayed as native
        redacted = self.open(read_only=True).read_view(GOAL, project_id=PROJECT)
        self.assertEqual(redacted["schema"], VIEW_SCHEMA)
        for private in ("goal_text", "rules", "control_reason"):
            self.assertNotIn(private, redacted)
        public = json.dumps(redacted, ensure_ascii=False)
        for value in (TEXT, ticket, OWNER, scope["worker_grant"], scope["worker_id"]):
            self.assertNotIn(value, public)
        for secret in (ticket, OWNER, scope["worker_grant"]):
            self.assertNotIn(secret.encode(), self.path.read_bytes())
        self.refuse("state_read_only", self.open(read_only=True).pause, GOAL, **self.owner)

    def test_atomic_unmet_autonext_and_stable_retry(self):
        scope, _ = self.grant()
        op = self.offer()
        claim = self.pull(op, scope)
        ticket = claim["claim_ticket"]
        artifact = data("this fails the pinned rule", True)
        self.refuse("external_result_requires_started", self.submit, op, scope, ticket, artifact)
        self.start(op, scope, ticket)
        out = self.submit(op, scope, ticket, artifact)
        self.assertEqual((out["verdict"], out["operation"]["terminal_source"]), ("UNMET", SOURCE))
        wire = json.dumps(artifact, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
        self.assertEqual(out["submission_sha256"], digest(wire))
        nxt = out["next_operation"]
        self.assertEqual((nxt["round"], nxt["status"], nxt["after_operation_id"]), (2, "AUTHORIZED", op["operation_id"]))
        self.assertIsNone(nxt["started_receipt_id"])
        persisted = self.open().poll(**scope)["operation"]
        self.assertEqual(persisted["operation_id"], nxt["operation_id"])
        self.assertEqual(self.submit(op, scope, ticket, artifact)["disposition"], "replayed")
        self.refuse("external_result_conflict", self.submit, op, scope, ticket, data("different bytes"))
        self.assertEqual(self.ledger.result(**scope, round=1, operation_id=op["operation_id"])["next_operation"]["round"], 2)
        other, _ = self.grant(2)
        self.refuse("stale_or_wrong_external_operation", self.ledger.result,
                    **other, round=1, operation_id=op["operation_id"])
        self.refuse("stale_or_wrong_external_operation", self.start, op, scope, ticket)
        self.assertNotIn(b"this fails the pinned rule", self.path.read_bytes())

    def test_identical_independent_failure_stops_retry_pending_parent(self):
        scope, _ = self.grant()
        first = self.complete(self.offer(), scope, "same bad output", success=False)
        second = self.complete(first["next_operation"], scope, "same bad output", success=True)
        self.assertNotEqual(first["submission_sha256"], second["submission_sha256"])
        self.assertEqual(first["verdict_evidence_sha256"], second["verdict_evidence_sha256"])
        self.assertTrue(second["needs_parent_review"])
        self.assertIsNone(second["next_operation"])
        self.assertEqual(self.ledger.poll(**scope)["status"], "ACTIVE")
        explicit = self.offer(n=3, expected_epoch=1, after_operation_id=second["operation"]["operation_id"])
        third = self.complete(explicit, scope, "different evidence", success=True)
        self.assertEqual(third["next_operation"]["round"], 4)

    def test_missing_evaluator_or_parent_pin_has_no_automatic_authority(self):
        scope, _ = self.grant(automatic=False)
        op = self.offer()
        tested = self.complete(op, scope, "different output", success=True)
        self.assertEqual(tested["verdict"], "UNMET")
        self.assertIsNone(tested["next_operation"])
        n2 = self.offer(n=2)
        claim = self.pull(n2, scope)
        self.start(n2, scope, claim["claim_ticket"])
        other = self.open(evaluate=None)
        out = other.submit_worker_result(**scope, **op_args(n2), claim_ticket=claim["claim_ticket"],
                                         submission=data("PASS\n", True))
        self.assertEqual(out["verdict"], "UNEVALUATED")
        self.refuse("external_acceptance_not_verified", self.ledger.accept, GOAL, **self.owner,
                    expected_epoch=1, seat=1, after_operation_id=n2["operation_id"])

    def test_evaluation_refusal_rolls_back_terminal_and_successor(self):
        scope, _ = self.grant()
        op = self.offer()
        claim = self.pull(op, scope)
        self.start(op, scope, claim["claim_ticket"])
        bad = self.open(evaluate=lambda r, s: {"verdict": True, "evidence_sha256": digest("invalid")})
        self.refuse("invalid_external_verdict", bad.submit_worker_result, **scope, **op_args(op),
                    claim_ticket=claim["claim_ticket"], submission=data("bad"))
        rejected = self.open(acceptance_verifier=lambda f, p: False)
        self.refuse("independent_verdict_unverified", rejected.submit_worker_result, **scope, **op_args(op),
                    claim_ticket=claim["claim_ticket"], submission=data("bad"))
        self.assertEqual(self.ledger.poll(**scope)["operation"]["status"], "STARTED")
        self.assertIsNone(self.ledger.result(**scope, round=1, operation_id=op["operation_id"])["submission_sha256"])

    def test_two_workers_and_parent_global_acceptance_cas(self):
        one, _ = self.grant()
        two, _ = self.grant(2)
        a, b = self.offer(), self.offer(seat=2)
        yes = self.complete(a, one, "PASS\n")
        evidence = dict(expected_epoch=1, seat=1, binding_id=one["binding_id"],
                        after_operation_id=a["operation_id"],
                        terminal_receipt_id=yes["operation"]["terminal_receipt_id"],
                        verdict_evidence_sha256=yes["verdict_evidence_sha256"])
        self.assertEqual((yes["verdict"], yes["next_operation"]), ("MET", None))
        self.refuse("external_global_acceptance_pending", self.ledger.accept, GOAL, **self.owner, **evidence)
        self.refuse("external_global_acceptance_pending", self.ledger.accept, GOAL, **self.owner)
        self.assertEqual(self.ledger.read_view(GOAL, project_id=PROJECT)["status"], "ACTIVE")
        self.complete(b, two, "PASS\n")
        self.refuse("external_acceptance_not_verified", self.ledger.accept, GOAL, **self.owner,
                    **dict(evidence, verdict_evidence_sha256=digest("forged-or-stale")))
        final = self.ledger.accept(GOAL, **self.owner, **evidence)
        self.assertEqual(final["status"], "ACCEPTED")
        self.assertEqual(self.ledger.accept(GOAL, **self.owner, **evidence), final)
        self.refuse("goal_not_active", self.offer, n=2)
        self.assertFalse(self.ledger.poll(**two)["can_claim"])

    def test_pause_and_revoke_keep_old_attempt_waiting_for_independent_fence(self):
        scope, _ = self.grant()
        op = self.offer()
        held = self.pull(op, scope)
        ticket = held["claim_ticket"]
        paused = self.ledger.pause(GOAL, **self.owner, expected_epoch=1)
        self.assertTrue(paused["workers"][0]["operation"]["needs_reconciliation"])
        self.refuse("goal_not_active", self.start, op, scope, ticket)
        resumed = self.ledger.resume(GOAL, **self.owner, expected_epoch=2)
        self.assertEqual(resumed["goal_epoch"], 3)
        self.refuse("stale_goal_epoch", self.start, op, scope, ticket)
        self.refuse("operation_needs_reconciliation", self.offer, n=2, expected_epoch=3)
        self.ledger.revoke_worker(GOAL, **self.owner, seat=1, binding_id=scope["binding_id"],
                                  expected_epoch=3, expected_generation=1)
        self.refuse("worker_grant_denied", self.ledger.poll, **scope)
        self.refuse("operation_needs_reconciliation", self.grant, worker_grant="dummy-new-grant-for-same-worker-xxxx")
        args = dict(self.owner, seat=1, binding_id=scope["binding_id"], operation_id=op["operation_id"], round=1,
                    receipt_id="exact-fenced", evidence_sha256=digest("tested host fence"), observed_at_ms=self.now,
                    result="EXACT_NOT_FOUND_AND_FENCED", proof=TEST_FENCE)
        self.refuse("exact_dispatch_fence_required", self.ledger.record_reconciliation, GOAL, **dict(args, result="NOT_FOUND"))
        self.refuse("receipt_unverified", self.open(reconciliation_verifier=None).record_reconciliation,
                    GOAL, **args)
        fence = self.ledger.record_reconciliation(GOAL, **args)
        self.assertFalse(fence["needs_reconciliation"])
        self.assertIsNone(fence["started_receipt_id"])
        self.refuse("worker_grant_previously_used", self.grant)
        new_scope = dict(scope, worker_grant="dummy-new-grant-for-same-worker-xxxx")
        new = self.ledger.grant_worker(**new_scope, parent_authority=OWNER)
        self.assertEqual(new["generation"], 2)
        second = self.offer(n=2, expected_epoch=3, after_operation_id=op["operation_id"])
        self.assertNotEqual(second["operation_id"], op["operation_id"])
        self.refuse("worker_grant_denied", self.ledger.poll, **scope)
        self.assertTrue(self.ledger.poll(**new_scope)["can_claim"])
        self.refuse("stale_or_wrong_external_operation", self.ledger.result,
                    **new_scope, round=1, operation_id=op["operation_id"])

    def test_cancel_disables_all_work_even_if_rule_wanted_another_round(self):
        scope, _ = self.grant()
        op = self.offer()
        held = self.pull(op, scope)
        self.start(op, scope, held["claim_ticket"])
        final = self.ledger.cancel(GOAL, **self.owner, expected_epoch=1)
        self.assertEqual(final["status"], "CANCELLED")
        self.refuse("goal_not_active", self.submit, op, scope, held["claim_ticket"], data("bad"))
        self.refuse("goal_not_active", self.offer, n=2)
        self.assertFalse(self.ledger.poll(**scope)["can_claim"])

    def test_parallel_tries_issue_one_ticket(self):
        scope, _ = self.grant()
        op = self.offer()
        first = threading.Barrier(12)

        def attempt(n):
            state = self.open()
            first.wait(timeout=20)
            return self.pull(op, scope, ticket=f"dummy-distinct-claim-ticket-for-this-op-{n}", state=state)

        with ThreadPoolExecutor(max_workers=12) as pool:
            items = list(pool.map(attempt, range(12)))
        winners = [i for i in items if i["disposition"] == "claimed"]
        self.assertEqual(len(winners), 1)
        self.assertEqual(sum("claim_ticket" in i for i in items), 1)
        self.assertEqual(sum(i["disposition"] == "already_attempted" for i in items), 11)
        self.assertIsNone(winners[0]["started_at_ms"])

    def test_real_process_crash_after_claim_stays_uncertain(self):
        scope, _ = self.grant()
        op = self.offer()
        args = dict(scope, **op_args(op), request_id=op["request_id"],
                    claim_ticket="dummy-external-owner-prepersisted-unique-attempt-ticket")
        body = (
            "import json, os, sys\n"
            "from ieh_parent6_external_state import Parent6ExternalState\n"
            "path, now, kwargs, crash = json.load(sys.stdin)\n"
            "x=Parent6ExternalState(path,clock_ms=lambda:now)\n"
            "print(json.dumps(x.claim(**kwargs)), flush=True)\n"
            "if crash: os._exit(23)\n"
        )
        for crash, expect, code in ((True, "claimed", 23), (False, "already_attempted", 0)):
            child = subprocess.run([sys.executable, "-B", "-c", body], cwd=Path(__file__).parent.resolve(),
                                   input=json.dumps([str(self.path), self.now, args, crash]), timeout=30,
                                   capture_output=True, text=True, check=False)
            self.assertEqual(child.returncode, code, child.stderr)
            self.assertEqual(json.loads(child.stdout)["disposition"], expect)
        op_now = self.ledger.poll(**scope)["operation"]
        self.assertTrue(op_now["needs_reconciliation"])
        self.assertIsNone(op_now["started_at_ms"])
        self.refuse("round_in_flight", self.offer, n=2)

    def test_next_round_beyond_1000_and_no_project_clock_budget(self):
        scope, _ = self.grant()
        current = self.offer()
        for n in range(1, 1002):
            self.assertEqual(current["round"], n)
            self.now += 2 * 86_400_000  # the queue has no project-total time cap
            done = self.complete(current, scope, f"distinct reviewed attempt {n}")
            current = done["next_operation"]
        self.assertEqual(current["round"], 1002)
        self.assertEqual(self.ledger.poll(**scope)["status"], "ACTIVE")


if __name__ == "__main__":
    unittest.main()
