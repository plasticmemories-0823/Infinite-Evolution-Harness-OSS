"""Tests of an isolated local ledger, never a Dot or official host fixture."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest

from ieh_parent6_state import Parent6State, RECEIPT_SCHEMA, RECONCILIATION_SCHEMA, StateError


GOAL = "a1" * 32
OTHER = "b2" * 12  # legacy local Goal shape
OWNER = "dummy-parent-only-credential-standalone-state-test"
OTHER_OWNER = "dummy-other-parent-credential-standalone-state-test"
FIXTURE_KEY = b"local-test-only-not-enrolled-at-a-host"
TEXT = "  父级 6 启动 · 同一目标续杯  \n第二行\t∞  "
T0 = 1_800_000_000_000
SCOPE_FIELDS = ("goal_id", "seat", "binding_id", "round", "operation_id")


def sha(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def proof_for(frame):
    wire = json.dumps(frame, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return hmac.new(FIXTURE_KEY, wire, "sha256").hexdigest()


def verified_fixture(frame, proof):
    return (frame["schema"] in {RECEIPT_SCHEMA, RECONCILIATION_SCHEMA}
            and frame["source"] in {"fixture", "manual_relay"}
            and type(proof) is str and hmac.compare_digest(proof_for(frame), proof))


def scope(operation):
    return {k: operation[k] for k in SCOPE_FIELDS}


def sign(schema, values):
    return dict(values, proof=proof_for(dict(values, schema=schema)))


class Parent6StateTests(unittest.TestCase):
    def setUp(self):
        self.local = tempfile.TemporaryDirectory(prefix="ieh-parent6-state-test-")
        self.addCleanup(self.local.cleanup)
        self.root = Path(self.local.name).absolute()
        self.path = self.root / "state.sqlite"
        self.now = T0
        self.store = self.open()
        self.store.initialize(GOAL, TEXT, parent_authority=OWNER)

    def open(self, **kwargs):
        kwargs.setdefault("receipt_verifier", verified_fixture)
        return Parent6State(self.path, clock_ms=lambda: self.now, **kwargs)

    def refuse(self, code, fn, *args, **kwargs):
        with self.assertRaises(StateError) as failure:
            fn(*args, **kwargs)
        self.assertEqual(failure.exception.code, code)

    def worker(self, seat):
        return self.store.snapshot(GOAL)["workers"][seat - 1]

    def bind(self, seat=1):
        bid = f"binding-{seat}"
        self.store.bind_worker(GOAL, seat=seat, binding_id=bid, parent_authority=OWNER)
        return bid

    def authorize(self, seat=1, n=1, request_id=None, **kwargs):
        kwargs.setdefault("goal_id", GOAL)
        kwargs.setdefault("parent_authority", OWNER)
        kwargs.setdefault("binding_id", f"binding-{seat}")
        return self.store.authorize_round(seat=seat, expected_round=n,
                                          request_id=request_id or f"authorize-{seat}-{n}", **kwargs)

    def claim(self, operation, *, store=None, request_id=None, epoch=None, owner=OWNER):
        return (store or self.store).claim_dispatch(
            **scope(operation), parent_authority=owner, request_id=request_id or operation["request_id"],
            expected_epoch=operation["goal_epoch"] if epoch is None else epoch)

    def frame(self, operation, sequence, kind, **changes):
        fields = dict(scope(operation), sequence=sequence, kind=kind,
                      evidence_sha256=sha(f"test-artifact:{operation['round']}:{sequence}"),
                      observed_at_ms=self.now, source="fixture",
                      receipt_id=f"receipt-{operation['seat']}-{operation['round']}-{sequence}")
        fields.update(changes)
        return sign(RECEIPT_SCHEMA, fields)

    def receipt(self, operation, sequence, kind, **changes):
        return self.store.record_receipt(**self.frame(operation, sequence, kind, **changes))

    def fenced_frame(self, operation, *, result="EXACT_NOT_FOUND_AND_FENCED", **changes):
        fields = dict(scope(operation), result=result, source="fixture", observed_at_ms=self.now,
                      evidence_sha256=sha("fixture-exact-host-fencing-proof"),
                      receipt_id=f"fenced-{operation['seat']}-{operation['round']}")
        fields.update(changes)
        return sign(RECONCILIATION_SCHEMA, fields)

    def test_exact_user_text_topology_and_idempotent_enrollment(self):
        goal = self.store.snapshot(GOAL)
        self.assertEqual(goal["goal_text"], TEXT)
        self.assertEqual(goal["goal_text_sha256"], sha(TEXT))
        self.assertEqual((goal["goal_id"], goal["status"], goal["goal_epoch"]), (GOAL, "ACTIVE", 1))
        self.assertEqual((goal["parent_seat"], goal["child_seats"]), (6, [1, 2, 3, 4, 5]))
        self.assertEqual([x["seat"] for x in goal["workers"]], [1, 2, 3, 4, 5, 6])
        self.assertEqual([x["parent_seat"] for x in goal["workers"]], [6, 6, 6, 6, 6, None])
        self.assertNotIn("parent_authority_hash", goal)
        self.assertTrue(all(x["operation"] is None and x["last_round"] == 0 for x in goal["workers"]))
        self.assertEqual(self.store.initialize(GOAL, TEXT, parent_authority=OWNER), goal)
        self.refuse("goal_text_conflict", self.store.initialize, GOAL, TEXT.strip(), parent_authority=OWNER)
        self.refuse("parent_authority_denied", self.store.initialize, GOAL, TEXT, parent_authority=OTHER_OWNER)
        self.assertEqual(self.store.initialize(OTHER, "另一个目标", parent_authority=OTHER_OWNER)["goal_id"], OTHER)
        for seat in range(1, 7):
            self.bind(seat)
            self.assertEqual(self.authorize(seat)["seat"], seat)
        self.assertNotIn(OWNER.encode(), self.path.read_bytes())

    def test_read_only_and_private_file(self):
        roster = self.store.snapshot(GOAL)
        before = (self.path.stat().st_mtime_ns, self.path.read_bytes(), sorted(x.name for x in self.root.iterdir()))
        ro = self.open(read_only=True)
        self.assertEqual(ro.snapshot(GOAL), roster)
        self.refuse("state_read_only", ro.pause, GOAL, parent_authority=OWNER)
        self.refuse("state_path_unavailable", Parent6State, self.root / "missing.sqlite", read_only=True)
        after = (self.path.stat().st_mtime_ns, self.path.read_bytes(), sorted(x.name for x in self.root.iterdir()))
        self.assertEqual(before, after)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        alias = self.root / "linked.sqlite"
        alias.symlink_to(self.path)
        self.refuse("state_file_not_private", Parent6State, alias, read_only=True)
        foreign = self.root / "foreign.sqlite"
        foreign.touch(mode=0o600)
        with sqlite3.connect(foreign) as db:
            db.execute("CREATE TABLE unrelated(id INTEGER)")
        self.refuse("state_schema_mismatch", Parent6State, foreign)
        open_dir = self.root / "world-dir"
        open_dir.mkdir(mode=0o700)
        # The private test parent stays 0700; exercise the unsafe child even
        # when the caller uses an owner-only umask.
        open_dir.chmod(0o755)
        self.assertEqual(open_dir.stat().st_mode & 0o777, 0o755)
        self.refuse("state_directory_not_private", Parent6State, open_dir / "db")

    def test_exact_binding_request_idempotency_and_claim_identity(self):
        self.bind()
        self.bind(2)
        op = self.authorize(expected_epoch=1)
        self.assertEqual((op["disposition"], op["authorization"], op["dispatch_state"]),
                         ("created", "GRANTED", "UNCLAIMED"))
        self.assertEqual(self.authorize(expected_epoch=1)["disposition"], "replayed")
        self.refuse("request_id_conflict", self.authorize, seat=2, request_id=op["request_id"], expected_epoch=1)
        alias = self.authorize(request_id="alias", expected_epoch=1)
        self.assertEqual((alias["disposition"], alias["operation_id"], alias["request_id"]),
                         ("existing", op["operation_id"], op["request_id"]))
        self.refuse("dispatch_request_mismatch", self.claim, op, request_id="alias")
        self.refuse("parent_authority_denied", self.claim, op, owner=OTHER_OWNER)
        self.refuse("stale_goal_epoch", self.claim, op, epoch=2)
        self.refuse("round_in_flight", self.authorize, n=2)
        self.assertEqual(self.worker(1)["operation"]["dispatch_state"], "UNCLAIMED")
        self.assertEqual(self.claim(op)["disposition"], "claimed")
        self.assertEqual(self.claim(op)["disposition"], "already_attempted")
        now = self.worker(1)["operation"]
        self.assertEqual(now["status"], "AUTHORIZED")
        self.assertIsNone(now["started_receipt_id"])
        self.assertTrue(now["needs_reconciliation"])

    def test_no_start_from_claim_default_verifier_or_unsigned_assertions(self):
        self.bind()
        op = self.authorize()
        self.refuse("receipt_requires_dispatch_claim", self.receipt, op, 1, "STARTED")
        self.claim(op)
        valid = self.frame(op, 1, "STARTED")
        self.refuse("receipt_unverified", self.open(receipt_verifier=None).record_receipt, **valid)
        self.refuse("receipt_unverified", self.open(receipt_verifier=lambda f, p: 1).record_receipt, **valid)
        self.refuse("receipt_unverified", self.store.record_receipt, **dict(valid, proof=True))
        self.refuse("receipt_unverified", self.store.record_receipt, **dict(valid, source="host"))
        self.assertIsNone(self.worker(1)["operation"]["started_at_ms"])
        self.assertEqual(self.receipt(op, 1, "STARTED")["status"], "STARTED")
        self.assertFalse(self.worker(1)["operation"]["needs_reconciliation"])

    def test_scope_progress_duplicate_order_and_end(self):
        self.bind()
        self.bind(2)
        op = self.authorize()
        self.claim(op)
        self.store.initialize(OTHER, "不同", parent_authority=OTHER_OWNER)
        self.store.bind_worker(OTHER, seat=1, binding_id="binding-1", parent_authority=OTHER_OWNER)
        self.refuse("stale_or_wrong_operation", self.receipt, op, 1, "STARTED", goal_id=OTHER)
        self.refuse("worker_binding_mismatch", self.receipt, op, 1, "STARTED", seat=2)
        self.refuse("stale_or_wrong_operation", self.receipt, op, 1, "STARTED", operation_id="c3" * 16)
        self.refuse("receipt_requires_verified_start", self.receipt, op, 1, "PROGRESS")
        self.refuse("stale_or_out_of_order_receipt", self.receipt, op, 2, "STARTED")
        self.refuse("stale_or_future_observation", self.receipt, op, 1, "STARTED", observed_at_ms=self.now + 1)
        self.refuse("stale_or_future_observation", self.receipt, op, 1, "STARTED", observed_at_ms=self.now - 1)
        start = self.frame(op, 1, "STARTED")
        self.assertEqual(self.store.record_receipt(**start)["disposition"], "applied")
        self.now += 9
        progress = self.receipt(op, 2, "PROGRESS")
        self.assertEqual(progress["last_kind"], "PROGRESS")
        self.assertEqual(progress["started_sequence"], 1)
        self.assertEqual(progress["started_receipt_id"], start["receipt_id"])
        self.assertEqual(progress["last_observed_at_ms"], self.now)
        self.assertEqual(progress["last_evidence_sha256"], sha("test-artifact:1:2"))
        self.assertEqual(self.store.record_receipt(**start)["last_sequence"], 2)
        self.refuse("receipt_id_conflict", self.receipt, op, 1, "STARTED")
        self.refuse("stale_or_out_of_order_receipt", self.receipt, op, 1, "STARTED", receipt_id="different-start")
        self.refuse("stale_or_future_observation", self.receipt, op, 3, "SUCCEEDED", observed_at_ms=T0)
        self.refuse("receipt_source_changed", self.receipt, op, 3, "SUCCEEDED", source="manual_relay")
        done = self.frame(op, 3, "SUCCEEDED")
        closed = self.store.record_receipt(**done)
        self.assertEqual((closed["authorization"], closed["status"], closed["terminal_source"]),
                         ("CLOSED", "SUCCEEDED", "fixture"))
        self.assertEqual(self.store.record_receipt(**done)["disposition"], "replayed")
        self.refuse("receipt_operation_closed", self.receipt, op, 4, "PROGRESS")
        self.assertEqual(self.store.snapshot(GOAL)["status"], "ACTIVE")
        new = self.authorize(n=2, after_operation_id=op["operation_id"])
        self.assertEqual(new["after_operation_id"], op["operation_id"])
        self.refuse("stale_or_wrong_operation", self.store.record_receipt, **done)

    def test_two_failure_kinds_can_only_resume_by_explicit_parent_authorization(self):
        self.bind()
        a = self.authorize()
        self.claim(a)
        self.receipt(a, 1, "STARTED")
        self.receipt(a, 2, "RETRYABLE_FAILED")
        self.assertEqual(self.store.snapshot(GOAL)["status"], "ACTIVE")
        self.refuse("parent_authority_denied", self.authorize, n=2, parent_authority=OTHER_OWNER)
        self.refuse("stale_previous_operation", self.authorize, n=2, after_operation_id="d5" * 16)
        b = self.authorize(n=2, expected_epoch=1, after_operation_id=a["operation_id"])
        self.claim(b)
        self.receipt(b, 1, "STARTED")
        failed = self.receipt(b, 2, "FAILED")
        self.assertEqual((failed["terminal_kind"], failed["round"]), ("FAILED", 2))
        self.assertEqual(self.store.snapshot(GOAL)["status"], "ACTIVE")
        c = self.authorize(n=3, expected_epoch=1, after_operation_id=b["operation_id"])
        self.assertEqual((c["round"], c["status"]), (3, "AUTHORIZED"))

    def test_pause_resume_fences_unclaimed_and_requires_reconciliation_for_uncertain(self):
        self.bind()
        self.bind(2)
        pending = self.authorize()
        maybe_sent = self.authorize(seat=2)
        self.claim(maybe_sent)
        self.refuse("parent_authority_denied", self.store.pause, GOAL, parent_authority=OTHER_OWNER)
        paused = self.store.pause(GOAL, parent_authority=OWNER, expected_epoch=1)
        self.assertEqual((paused["status"], paused["goal_epoch"]), ("PAUSED", 2))
        self.assertEqual(self.store.pause(GOAL, parent_authority=OWNER, expected_epoch=1), paused)
        self.assertEqual(self.worker(1)["operation"]["status"], "INTERRUPTED")
        self.assertFalse(self.worker(1)["operation"]["needs_reconciliation"])
        self.assertTrue(self.worker(2)["operation"]["needs_reconciliation"])
        self.refuse("goal_not_active", self.authorize, n=2)
        self.refuse("goal_not_active", self.receipt, maybe_sent, 1, "STARTED")
        self.now += 1
        active = self.store.resume(GOAL, parent_authority=OWNER, expected_epoch=2)
        self.assertEqual((active["status"], active["goal_epoch"]), ("ACTIVE", 3))
        self.refuse("stale_goal_epoch", self.authorize, n=2, expected_epoch=1)
        new = self.authorize(n=2, expected_epoch=3, after_operation_id=pending["operation_id"])
        self.assertNotEqual(new["operation_id"], pending["operation_id"])
        self.refuse("stale_or_wrong_operation", self.receipt, maybe_sent, 1, "STARTED")
        self.refuse("operation_needs_reconciliation", self.authorize, seat=2, n=2, expected_epoch=3)
        self.refuse("operation_needs_reconciliation", self.store.bind_worker, GOAL, seat=2,
                    binding_id="rotated", previous_binding_id="binding-2", parent_authority=OWNER)
        self.refuse("exact_dispatch_fence_required", self.store.record_reconciliation,
                    **self.fenced_frame(maybe_sent, result="NOT_FOUND"))
        reconcile = self.fenced_frame(maybe_sent)
        self.refuse("receipt_unverified", self.open(receipt_verifier=None).record_reconciliation, **reconcile)
        closed = self.store.record_reconciliation(**reconcile)
        self.assertEqual((closed["authorization"], closed["reconciliation_result"]),
                         ("REVOKED", "EXACT_NOT_FOUND_AND_FENCED"))
        self.assertIsNone(closed["started_receipt_id"])
        self.assertFalse(closed["needs_reconciliation"])
        self.assertEqual(self.store.record_reconciliation(**reconcile)["disposition"], "replayed")
        rotated = self.store.bind_worker(GOAL, seat=2, binding_id="rotated",
                                         previous_binding_id="binding-2", parent_authority=OWNER)
        self.assertEqual(rotated["operation"]["binding_id"], "binding-2")
        self.assertEqual(rotated["last_round"], 1)
        after = self.authorize(seat=2, n=2, binding_id="rotated", expected_epoch=3,
                               after_operation_id=maybe_sent["operation_id"])
        self.assertEqual((after["binding_id"], after["round"]), ("rotated", 2))

    def test_known_start_requires_exact_terminal_fence_not_not_found(self):
        self.bind()
        op = self.authorize()
        self.claim(op)
        self.receipt(op, 1, "STARTED")
        self.store.pause(GOAL, parent_authority=OWNER)
        self.refuse("not_found_conflicts_with_start_evidence", self.store.record_reconciliation,
                    **self.fenced_frame(op))
        closed = self.store.record_reconciliation(**self.fenced_frame(op, result="EXACT_TERMINAL_AND_FENCED"))
        self.assertIsNotNone(closed["started_receipt_id"])
        self.assertIsNone(closed["terminal_receipt_id"])  # logical archive is not a lifecycle receipt
        self.assertFalse(closed["needs_reconciliation"])

    def test_current_unknown_attempt_can_close_but_never_rearm_old_operation(self):
        self.bind()
        op = self.authorize()
        self.claim(op)
        closed = self.store.record_reconciliation(**self.fenced_frame(op))
        self.assertEqual((closed["status"], closed["dispatch_state"]), ("INTERRUPTED", "ATTEMPTED"))
        self.assertEqual(self.claim(op)["disposition"], "already_attempted")
        self.refuse("receipt_operation_closed", self.receipt, op, 1, "STARTED")
        self.assertEqual(self.authorize(n=2)["round"], 2)

    def test_cancel_is_explicit_and_never_fakes_terminal_worker_receipt(self):
        self.bind()
        op = self.authorize()
        self.claim(op)
        final = self.store.cancel(GOAL, parent_authority=OWNER, expected_epoch=1)
        worker = final["workers"][0]["operation"]
        self.assertEqual((final["status"], worker["status"], worker["authorization"]),
                         ("CANCELLED", "CANCELLED", "REVOKED"))
        self.assertIsNone(worker["terminal_receipt_id"])
        self.assertTrue(worker["needs_reconciliation"])
        self.refuse("invalid_goal_control_transition", self.store.resume, GOAL, parent_authority=OWNER)
        self.refuse("invalid_goal_control_transition", self.store.accept, GOAL, parent_authority=OWNER)
        self.refuse("goal_not_active", self.receipt, op, 1, "STARTED")

    def test_concurrent_authorize_and_dispatch_claim(self):
        self.bind()
        concurrency = 12
        release = threading.Barrier(concurrency)

        def contender(idx):
            state = self.open()
            release.wait(timeout=20)
            return state.authorize_round(GOAL, seat=1, binding_id="binding-1", expected_round=1,
                                         request_id=f"concurrent-{idx}", parent_authority=OWNER, expected_epoch=1)

        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            items = list(pool.map(contender, range(concurrency)))
        self.assertEqual(len({row["operation_id"] for row in items}), 1)
        self.assertEqual([row["disposition"] for row in items].count("created"), 1)
        op = items[0]
        release = threading.Barrier(concurrency)

        def claimant(_):
            state = self.open()
            release.wait(timeout=20)
            return self.claim(op, store=state)["disposition"]

        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            claims = list(pool.map(claimant, range(concurrency)))
        self.assertEqual((claims.count("claimed"), claims.count("already_attempted")), (1, 11))

    def test_parent_accept_cas_and_atomic_stop_across_children(self):
        for seat in range(1, 6):
            self.bind(seat)
        op = self.authorize()
        self.claim(op)
        self.receipt(op, 1, "STARTED")
        self.refuse("stale_or_unverified_acceptance", self.store.accept, GOAL, parent_authority=OWNER,
                    expected_epoch=1, seat=1, after_operation_id=op["operation_id"])
        self.receipt(op, 2, "SUCCEEDED")
        acceptance = dict(parent_authority=OWNER, expected_epoch=1, seat=1,
                          after_operation_id=op["operation_id"], terminal_receipt_id="receipt-1-1-2")
        self.refuse("stale_or_unverified_acceptance", self.store.accept, GOAL,
                    **dict(acceptance, terminal_receipt_id="not-the-terminal"))
        in_flight = self.authorize(seat=2)
        self.claim(in_flight)
        self.authorize(seat=3)
        release = threading.Barrier(3)

        def close():
            state = self.open()
            release.wait(timeout=20)
            return state.accept(GOAL, **acceptance)

        def racing_authorize(seat):
            state = self.open()
            release.wait(timeout=20)
            try:
                return state.authorize_round(GOAL, seat=seat, binding_id=f"binding-{seat}", expected_round=1,
                                             request_id=f"ring-{seat}", parent_authority=OWNER, expected_epoch=1)
            except StateError as exc:
                self.assertEqual(exc.code, "goal_not_active")
                return None

        with ThreadPoolExecutor(max_workers=3) as pool:
            fs = [pool.submit(close), pool.submit(racing_authorize, 4), pool.submit(racing_authorize, 5)]
            for f in fs:
                f.result()
        final = self.store.snapshot(GOAL)
        self.assertEqual((final["status"], final["goal_epoch"], final["acceptance_receipt_id"]),
                         ("ACCEPTED", 2, "receipt-1-1-2"))
        for row in final["workers"][1:]:
            self.assertTrue(row["operation"] is None or row["operation"]["authorization"] == "REVOKED")
        self.assertEqual(self.store.accept(GOAL, **acceptance), final)
        self.refuse("acceptance_scope_conflict", self.store.accept, GOAL, **dict(acceptance, seat=2))
        self.refuse("goal_not_active", self.receipt, in_flight, 1, "STARTED")

    def child(self, verb, kwargs, *, expected_exit=0):
        # A real distinct Python process opens the existing file, with no state passed
        # except the directory/file path and the exact test request. Exit 23 simulates
        # loss between committing ATTEMPTED and handing the action to a transport.
        program = (
            "import json, os, sys\n"
            "from ieh_parent6_state import Parent6State\n"
            "path, verb, now, args = json.load(sys.stdin)\n"
            "state = Parent6State(path, clock_ms=lambda: now)\n"
            "v = getattr(state, 'claim_dispatch' if verb == 'claim_crash' else verb)(**args)\n"
            "print(json.dumps(v), flush=True)\n"
            "if verb == 'claim_crash': os._exit(23)\n"
        )
        r = subprocess.run([sys.executable, "-B", "-c", program],
                           cwd=Path(__file__).absolute().parent, check=False, capture_output=True,
                           input=json.dumps([os.fspath(self.path), verb, self.now, kwargs]), text=True, timeout=30)
        self.assertEqual(r.returncode, expected_exit, r.stderr)
        return json.loads(r.stdout)

    def test_real_process_exit_before_claim_and_after_claim_before_send(self):
        self.bind()
        op = self.child("authorize_round", dict(goal_id=GOAL, seat=1, binding_id="binding-1",
                                                expected_round=1, request_id="process-auth", parent_authority=OWNER))
        self.assertEqual(op["dispatch_state"], "UNCLAIMED")
        snapshot = self.child("snapshot", dict(goal_id=GOAL))
        self.assertEqual(snapshot["workers"][0]["operation"]["operation_id"], op["operation_id"])
        args = dict(scope(op), request_id=op["request_id"], parent_authority=OWNER)
        claimed = self.child("claim_crash", args, expected_exit=23)
        self.assertEqual(claimed["disposition"], "claimed")
        recovered = self.child("claim_dispatch", args)
        self.assertEqual(recovered["disposition"], "already_attempted")
        self.assertEqual(recovered["operation_id"], op["operation_id"])
        self.assertTrue(recovered["needs_reconciliation"])
        self.assertIsNone(recovered["started_receipt_id"])
        self.refuse("round_in_flight", self.authorize, n=2)

    def test_round_count_does_not_stop_at_old_1000_limit(self):
        self.bind()
        previous = None
        for n in range(1, 1003):
            op = self.authorize(n=n, expected_epoch=1, after_operation_id=previous)
            self.assertEqual(op["round"], n)
            self.claim(op)
            self.receipt(op, 1, "STARTED")
            self.receipt(op, 2, "SUCCEEDED")
            previous = op["operation_id"]
        self.assertEqual(self.worker(1)["next_round"], 1003)
        self.assertEqual(self.store.snapshot(GOAL)["status"], "ACTIVE")


if __name__ == "__main__":
    unittest.main()
