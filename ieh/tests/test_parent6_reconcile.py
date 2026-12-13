"""Regression tests for reconnect/accept via the shipped launcher, anonymous HOME only."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import unittest

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
import test_ieh_goal_continuity_acceptance as fixture


class GoalReconciliation(fixture.ContinuityFixture):
    def audit(self, *, epoch=1, expected=0, project=None):
        before = self.snapshot()
        out = self.parent("reconcile", "--goal-id", fixture.GOAL_ID,
                          "--project-id", project or self.project, "--expected-epoch", epoch, expected=expected)
        self.assertEqual(before, self.snapshot())
        if expected == 0:
            self.assertEqual(out["status"], "reconciliation_observed")
            self.assertIs(out["redispatch_authorized"], False)
            self.assertEqual([w["seat"] for w in out["workers"]], list(range(1, 6)))
            text = json.dumps(out, ensure_ascii=False)
            for private in (self.secret, "fixture-lane", "fixture-worker", fixture.GOAL_TEXT, str(self.root),
                            "proof.json", "anonymous Guide"):
                self.assertNotIn(private, text)
        return out

    def accept(self, op, *, digest=None, expected=0, seat=1):
        args = [] if digest is None else ["--reconciliation-sha256", digest]
        return self.parent("accept", "--seat", seat, "--operation", op, *args, expected=expected)

    def complete(self, seat):
        self.assign(seat)
        req = self.worker(seat, "claim")["request"]
        op = req["operation_id"]
        self.worker(seat, "started", "--operation", op)
        body = fixture.artifact(f"seat-{seat}", seat)
        receipt = self.worker(seat, "submit", "--operation", op, "--result", "-", body=body)
        self.assertEqual(receipt["verdict"], "MET")
        return op, receipt, body

    def artifact_path(self, op, receipt):
        return self.state / "ieh-parent6-external-artifacts" / f"{op}.{receipt['submission_sha256']}.json"

    def test_lost_body_on_another_seat_exact_restore_and_lost_accept_ack(self):
        first, _, _ = self.complete(1)
        second, receipt, body = self.complete(2)
        ready = self.audit()
        digest = ready["reconciliation_sha256"]
        self.assertRegex(digest, r"^[0-9a-f]{64}$")
        self.assertTrue(ready["parent_acceptance_ready"])
        self.assertEqual(self.audit()["reconciliation_sha256"], digest)
        self.assertFalse(any(w["active_work_confirmed"] for w in ready["workers"]))
        path = self.artifact_path(second, receipt)
        raw = path.read_bytes()
        path.rename(self.root / "unpublished-private-body")
        before = self.snapshot()
        missing = self.audit()
        self.assertEqual(missing["pending_seats"], [2])
        self.assertEqual(missing["workers"][1]["reason"], "committed_artifacts_not_published")
        self.assertIsNone(missing["reconciliation_sha256"])
        for proof in (digest, None):
            self.assertEqual(self.accept(first, digest=proof, expected=4)["reason"],
                             "committed_artifacts_not_published")
        self.assertEqual(self.snapshot(), before)
        self.assertIsNone(self.worker(2, "claim")["request"])
        restore = ("result", "--operation", second, "--round", 1, "--restore-from", "-")
        self.worker(2, *restore, body={**body, "reply": "different"}, expected=4)
        self.worker(2, *restore, body=body)
        self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(self.accept(first, digest=digest)["status"], "goal_accepted")
        # Simulate a lost acknowledgement by reopening, not reissuing accept.
        self.assertEqual(self.audit(epoch=1, expected=4)["reason"], "stale_goal_epoch")
        closed = self.audit(epoch=2)
        self.assertTrue(closed["accepted_evidence_verified"])
        self.assertFalse(closed["parent_acceptance_ready"])
        self.assertFalse(any(w["active_work_confirmed"] for w in closed["workers"]))
        self.assertEqual(len(self.rows(2)), 1)

    def test_revalidate_every_chain_and_verdict_inside_accept_transaction(self):
        first, _, _ = self.complete(1)
        second, receipt, _ = self.complete(2)
        digest = self.audit()["reconciliation_sha256"]
        original = self.db.read_bytes()
        mutations = [
            ("DELETE FROM ieh_external_receipts WHERE operation_id=?", (second,)),
            ("UPDATE receipts SET frame_sha256=? WHERE operation_id=? AND sequence=1", ("1"*64, second)),
            ("UPDATE receipts SET received_at_ms=0 WHERE operation_id=? AND sequence=2", (second,)),
            ("UPDATE ieh_external_results SET verdict_evidence_sha256=? WHERE operation_id=?", ("2"*64, second)),
            ("UPDATE ieh_external_results SET terminal_receipt_id=? WHERE operation_id=?", ("other-result", second)),
        ]
        for query, args in mutations:
            with self.subTest(query=query):
                # Damage one isolated ledger copy after preview, not the original source or user state.
                with closing(sqlite3.connect(self.db)) as db:
                    db.execute(query, args)
                    db.commit()
                before = self.snapshot()
                self.assertFalse(self.audit()["parent_acceptance_ready"])
                self.assertEqual(self.accept(first, digest=digest, expected=4)["status"], "denied")
                self.assertEqual(before, self.snapshot())
                self.db.write_bytes(original)
        path = self.artifact_path(second, receipt)
        path.write_bytes(path.read_bytes() + b" ")
        self.assertEqual(self.accept(first, expected=4)["reason"], "external_committed_artifacts_unverified")
        self.assertEqual(self.parent("status")["goal_status"], "ACTIVE")

    def test_revoked_anchor_and_review_from_a_different_set_of_seats(self):
        first, _, _ = self.complete(1)
        old = self.audit()["reconciliation_sha256"]
        second, _, _ = self.complete(2)
        changed = self.audit()["reconciliation_sha256"]
        self.assertNotEqual(old, changed)
        self.assertEqual(self.accept(first, digest=old, expected=4)["reason"], "reconciliation_digest_mismatch")
        self.parent("revoke", "--seat", 1)
        self.assertEqual(self.accept(first, expected=4)["reason"], "active_acceptance_anchor_required")
        self.assertEqual(self.accept(second, seat=2, digest=changed, expected=4)["reason"],
                         "reconciliation_digest_mismatch")
        self.assertEqual(self.accept(second, seat=2, digest=self.audit()["reconciliation_sha256"])["status"],
                         "goal_accepted")

    def test_existing_worker_goal_cannot_be_switched_by_an_old_token(self):
        self.assign(1)
        before = self.snapshot()
        other = self.root / "other-home"
        other.mkdir(mode=0o700)
        env = {**self.env, "HOME": str(other)}
        self.call(fixture.BIN / "ieh-goal", "Another private Goal", env=env)
        self.assertEqual(self.worker(1, "claim", env=env, expected=4)["reason"], "saved_goal_changed")
        self.assertEqual(self.snapshot(), before)
        saved = self.home / ".ieh-goal" / "goal.txt"
        missing = saved.rename(self.home / "temporarily-missing")
        self.assertEqual(self.worker(1, "claim", expected=4)["reason"], "saved_goal_changed")
        self.assertEqual(before, self.snapshot())
        missing.rename(saved)
        request = self.worker(1, "claim")["request"]
        old = self.snapshot()
        self.worker(1, "started", "--operation", request["operation_id"], env=env, expected=4)
        self.assertEqual(old, self.snapshot())
        self.assertEqual(self.audit(project="3"*64, expected=4)["reason"], "reconciliation_scope_mismatch")
        self.worker(1, "reconcile", "--goal-id", fixture.GOAL_ID, "--project-id", self.project,
                    "--expected-epoch", 1, expected=4)

    def test_uncertain_ticket_cannot_be_overwritten_when_ledger_lags(self):
        op = self.assign(1)["operation_id"]
        before_claim = self.db.read_bytes()
        self.worker(1, "claim")
        ticket_path = Path(str(self.grants[1]) + ".claim")
        ticket = json.loads(ticket_path.read_bytes())
        self.db.write_bytes(before_claim)  # copied pre-claim checkpoint in the isolated test only
        for phase in ("prepared", "claimed"):
            data = fixture.encode({**ticket, "phase": phase})
            ticket_path.write_bytes(data)
            before = self.snapshot()
            denied = self.worker(1, "claim", "--expect-operation", op, expected=4)
            self.assertEqual(denied["reason"], "claim_delivery_not_confirmed_do_not_replay")
            self.assertEqual((before, data), (self.snapshot(), ticket_path.read_bytes()))
            self.assertEqual(self.receipts(op), [])
            alternate = self.root / "different-ticket.claim"
            self.call(fixture.EXTERNAL, "--state", self.state, "--token-file", self.grants[1],
                      "--claim-file", alternate, "claim", "--expect-operation", op, expected=4)
            self.assertFalse(alternate.exists())
            self.assertEqual(self.snapshot(), before)

    def test_lost_worker_start_does_not_authorize_replay_or_accept_across_pause_resume(self):
        op = self.assign(1)["operation_id"]
        self.assertEqual(self.audit()["workers"][0]["state"], "unclaimed")
        self.worker(1, "claim")
        self.assertEqual(self.audit()["workers"][0]["state"], "reconcile_only")
        self.worker(1, "started", "--operation", op)
        active = self.audit()["workers"][0]
        self.assertTrue(active["active_work_confirmed"])
        self.assertEqual(active["operation_id"], op)
        self.assertTrue(self.parent("status")["workers"][0]["active_work_confirmed"])
        self.assertTrue(self.worker(1, "status")["active_work_confirmed"])
        # Exercise the real read adapter with a later observation clock;
        # neither command writes a fresh timestamp or a new operation.
        probe = """
import json,sys,time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from ieh_parent6_reconcile import ReconciledParent6State
db = ReconciledParent6State(Path(sys.argv[2]), read_only=True, clock_ms=lambda:time.time_ns()//1000000 + 60000)
print(json.dumps(db.reconcile(sys.argv[3], project_id=sys.argv[4],
      parent_authority=Path(sys.argv[5]).read_text(), expected_epoch=1)))
"""
        before = self.snapshot()
        stale = self.call(sys.executable, "-I", "-B", "-c", probe, TESTS.parent / "server", self.db,
                          fixture.GOAL_ID, self.project, self.parent_key)
        self.assertEqual(before, self.snapshot())
        stale_seat = stale["workers"][0]
        self.assertFalse(stale_seat["active_work_confirmed"])
        self.assertEqual((stale_seat["state"], stale_seat["reason"]), ("reconcile_only", "expired"))
        self.parent("pause")
        self.parent("resume")
        status = self.audit(epoch=3)
        self.assertEqual(status["workers"][0]["state"], "reconcile_only")
        self.assertEqual(status["workers"][0]["operation_id"], op)
        self.assertFalse(status["parent_acceptance_ready"])
        self.assertIsNone(self.worker(1, "claim")["request"])
        self.parent("offer", "--seat", 1, "--after", op, expected=4)
        self.accept(op, expected=4)
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(len(self.receipts(op)), 1)
        self.assertFalse(self.parent("status")["workers"][0]["active_work_confirmed"])
        self.assertFalse(self.worker(1, "status")["active_work_confirmed"])

    def test_previous_met_is_history_not_current_acceptance(self):
        op, _, _ = self.complete(1)
        digest = self.audit()["reconciliation_sha256"]
        self.parent("pause")
        self.parent("resume")
        current, _, _ = self.complete(2)
        report = self.audit(epoch=3)
        self.assertEqual(report["workers"][0]["state"], "historical_met_only")
        self.assertEqual(report["pending_seats"], [1])
        self.assertIsNone(report["reconciliation_sha256"])
        self.accept(op, digest=digest, expected=4)
        self.accept(current, seat=2, expected=4)
        self.assertEqual(self.parent("status")["goal_status"], "ACTIVE")

    def test_successor_requires_published_predecessor_then_uses_its_own_rules(self):
        first, receipt, _ = self.complete(1)
        path = self.artifact_path(first, receipt)
        moved = path.rename(self.root / "not-published")
        packet = fixture.encode(fixture.NEXT)
        plan = self.private(self.root / "approved-next.json", packet)
        command = ("offer-successor", "--goal-id", fixture.GOAL_ID, "--project-id", self.project,
                   "--seat", 1, "--binding", "fixture-lane-1", "--expected-epoch", 1, "--after", first,
                   "--verdict-evidence-sha256", receipt["verdict_evidence_sha256"], "--work", plan,
                   "--work-sha256", hashlib.sha256(packet).hexdigest())
        self.assertEqual(self.parent(*command, expected=4)["reason"], "committed_artifacts_not_published")
        self.assertEqual(len(self.rows()), 1)
        moved.rename(path)
        successor = self.parent(*command)["operation"]["operation_id"]
        self.worker(1, "claim", "--expect-operation", successor)
        self.worker(1, "started", "--operation", successor)
        self.worker(1, "submit", "--operation", successor, "--result", "-",
                    body=fixture.artifact("successor", 31, "sum-proof.json"))
        report = self.audit()
        self.assertTrue(report["parent_acceptance_ready"])
        self.accept(first, expected=4)
        self.assertEqual(self.accept(successor, digest=report["reconciliation_sha256"])["status"], "goal_accepted")


if __name__ == "__main__":
    unittest.main()
