"""Status acceptance against real, newly-created SQLite ledgers; no existing state."""
from copy import deepcopy
import hashlib
import hmac
import json
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

SERVER = Path(__file__).resolve().parents[1] / "server"
sys.path.insert(0, str(SERVER))
from ieh_parent6_state import Parent6State, RECEIPT_SCHEMA, RECONCILIATION_SCHEMA, StateError
from ieh_parent6_status import EVIDENCE_TTL_MS, FRAME_TTL_MS, SEATS, project_snapshot, read_state_file, read_status

GOAL = "14" * 32
OTHER_GOAL = "55" * 12
SENSITIVE_TEXT = "private-goal-probe-do-not-render"
RAW_RECEIPT = "private-chat/session@probe"
BINDING = "private-worker/binding"


class Clock:
    value = 1_800_000_000_000

    def __call__(self):
        return self.value

    def add(self, ms=1):
        self.value += ms


class Ledger:
    """The test authenticator signs the full frame. Neither real account nor host."""
    def __init__(self, path, *, clock=None, goal=GOAL):
        self.path = path
        self.clock = clock or Clock()
        self.goal = goal
        self.secret = secrets.token_bytes(32)
        self.authority = secrets.token_hex(32)
        self.state = Parent6State(path, receipt_verifier=self.verify, clock_ms=self.clock)
        self.state.initialize(self.goal, SENSITIVE_TEXT, parent_authority=self.authority)

    def sign(self, data):
        return hmac.digest(self.secret, json.dumps(data, sort_keys=True).encode(), "sha256")

    def verify(self, frame, proof):
        return isinstance(proof, bytes) and hmac.compare_digest(self.sign(frame), proof)

    def round(self, seat=4, *, number=1, bind=True, claim=True):
        binding = f"{BINDING}:{seat}"
        if bind:
            self.state.bind_worker(self.goal, seat=seat, binding_id=binding, parent_authority=self.authority)
        op = self.state.authorize_round(self.goal, seat=seat, binding_id=binding, expected_round=number,
                                        parent_authority=self.authority, request_id=f"req-{seat}-{number}")
        return self.claim(op) if claim else op

    def claim(self, op):
        return self.state.claim_dispatch(self.goal, **self.scope(op), request_id=op["request_id"],
                                         parent_authority=self.authority)

    @staticmethod
    def scope(op):
        return {key: op[key] for key in ("seat", "binding_id", "round", "operation_id")}

    def emit(self, op, kind, sequence, *, source="manual_relay", observed=None, valid=True):
        frame = dict(self.scope(op), receipt_id=f"{RAW_RECEIPT}:{op['seat']}:{op['round']}:{sequence}",
                     sequence=sequence, kind=kind, source=source,
                     evidence_sha256=hashlib.sha256(f"evidence-{sequence}".encode()).hexdigest(),
                     observed_at_ms=self.clock() if observed is None else observed)
        proof = self.sign(dict(frame, goal_id=self.goal, schema=RECEIPT_SCHEMA)) if valid else b"not-valid"
        return self.state.record_receipt(self.goal, **frame, proof=proof)

    def fence(self, op):
        frame = dict(self.scope(op), receipt_id=f"private-fence:{op['seat']}:{op['round']}",
                     result="EXACT_TERMINAL_AND_FENCED", source="host",
                     evidence_sha256=hashlib.sha256(b"test-fenced-operation").hexdigest(),
                     observed_at_ms=self.clock())
        proof = self.sign(dict(frame, goal_id=self.goal, schema=RECONCILIATION_SCHEMA))
        return self.state.record_reconciliation(self.goal, **frame, proof=proof)

    def status(self, **opts):
        return read_state_file(self.path, self.goal, now_ms=self.clock(), **opts)


def get_row(view, seat):
    return next(row for row in view["seats"] if row["seat"] == seat)


class Parent6StatusTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(prefix="ieh-p6-view-")
        self.addCleanup(self.tmp.cleanup)
        self.ledger = Ledger(Path(self.tmp.name) / "new-parent6.sqlite")
        self.clock = self.ledger.clock

    def row(self, seat=4, **opts):
        return get_row(self.ledger.status(**opts), seat)

    def test_roster_binding_and_claim_are_not_work(self):
        self.assertEqual(tuple(r["seat"] for r in self.ledger.status()["seats"]), SEATS)
        self.assertTrue(all(r["status"] == "unknown" for r in self.ledger.status()["seats"]))
        self.ledger.state.bind_worker(GOAL, seat=1, binding_id="waiting-worker", parent_authority=self.ledger.authority)
        self.assertEqual(self.row(1)["status"], "unknown")
        op = self.ledger.round(claim=False)
        self.assertEqual(self.row()["reason"], "awaiting_start")
        self.ledger.claim(op)
        self.assertEqual((self.row()["status"], self.row()["receipt"]), ("unknown", None))

    def test_verified_parent_and_child_start_progress_and_terminal(self):
        p = self.ledger.round(6)
        op = self.ledger.round()
        self.clock.add()
        self.ledger.emit(p, "STARTED", 1)
        self.ledger.emit(op, "STARTED", 1, source="host")
        self.assertEqual(self.row(6)["receipt"]["source"], "manual_relay")
        self.assertEqual(self.row()["receipt"]["source"], "host")
        first = self.row()["receipt"]["receipt_ref"]
        self.assertEqual(self.row()["status"], "working")
        self.clock.add()
        self.ledger.emit(op, "PROGRESS", 2, source="host")
        receipt = self.row()["receipt"]
        self.assertEqual((receipt["kind"], receipt["sequence"], receipt["round"]), ("PROGRESS", "2", "1"))
        self.assertEqual(receipt["operation_id"], op["operation_id"])
        self.assertNotEqual(first, receipt["receipt_ref"])
        self.clock.add()
        self.ledger.emit(op, "SUCCEEDED", 3, source="host")
        self.assertEqual((self.row()["status"], self.row()["receipt"]["kind"]), ("idle", "SUCCEEDED"))
        upcoming = self.ledger.round(number=2, bind=False)
        self.assertNotEqual(upcoming["operation_id"], op["operation_id"])
        self.assertEqual((self.row()["status"], self.row()["receipt"]), ("unknown", None))

    def test_retryable_and_failed_verified_terminals_are_between_rounds(self):
        for seat, kind in ((2, "RETRYABLE_FAILED"), (3, "FAILED")):
            op = self.ledger.round(seat)
            self.ledger.emit(op, "STARTED", 1)
            self.ledger.emit(op, kind, 2)
            self.assertEqual((self.row(seat)["status"], self.row(seat)["receipt"]["kind"]), ("idle", kind))

    def test_unverified_or_fixture_cannot_mark_working_or_idle(self):
        op = self.ledger.round()
        with self.assertRaises(StateError):
            self.ledger.emit(op, "STARTED", 1, valid=False)
        self.assertEqual(self.row()["status"], "unknown")
        self.ledger.emit(op, "STARTED", 1, source="fixture")
        self.assertEqual((self.row()["status"], self.row()["receipt"]), ("unknown", None))
        self.ledger.emit(op, "SUCCEEDED", 2, source="fixture")
        self.assertEqual((self.row()["status"], self.row()["receipt"]), ("unknown", None))

    def test_old_start_can_continue_with_new_progress_but_poll_cannot_extend_it(self):
        op = self.ledger.round()
        self.ledger.emit(op, "STARTED", 1)
        self.clock.add(EVIDENCE_TTL_MS - 500)
        self.assertEqual(self.row()["valid_until_ms"], self.clock() + 500)
        self.clock.add(499)
        self.assertEqual(self.row()["valid_until_ms"], self.clock() + 1)
        self.clock.add()
        self.assertEqual((self.row()["status"], self.row()["reason"]), ("unknown", "expired"))
        self.ledger.emit(op, "PROGRESS", 2)
        self.assertEqual((self.row()["status"], self.row()["valid_until_ms"]),
                         ("working", self.clock() + FRAME_TTL_MS))

    def test_fresh_ingestion_does_not_misrepresent_old_observation(self):
        op = self.ledger.round()
        observed = self.clock()
        self.clock.add(EVIDENCE_TTL_MS)
        self.ledger.emit(op, "STARTED", 1, observed=observed)
        self.assertEqual((self.row()["status"], self.row()["reason"]), ("unknown", "expired"))

    def test_offline_and_missing_goal_are_fail_closed(self):
        op = self.ledger.round()
        self.ledger.emit(op, "STARTED", 1)
        self.assertEqual(self.row(source_online=False)["reason"], "offline")
        self.assertEqual(self.row(offline_seats={4})["reason"], "offline")
        self.assertEqual(self.row(offline_seats={5})["status"], "working")
        missing = read_state_file(self.ledger.path, OTHER_GOAL, now_ms=self.clock())
        self.assertTrue(all(r["reason"] == "unauthorized" for r in missing["seats"]))
        absent = Path(self.tmp.name) / "absent.sqlite"
        unknown = read_state_file(absent, GOAL, now_ms=self.clock())
        self.assertTrue(all(r["reason"] == "offline" for r in unknown["seats"]))
        self.assertFalse(absent.exists())

    def test_pause_and_resumed_old_epoch_never_replay_busy(self):
        op = self.ledger.round()
        self.ledger.emit(op, "STARTED", 1)
        self.ledger.state.pause(GOAL, parent_authority=self.ledger.authority)
        self.assertEqual(self.row()["reason"], "unauthorized")
        self.ledger.state.resume(GOAL, parent_authority=self.ledger.authority)
        self.assertEqual((self.row()["status"], self.row()["receipt"]), ("unknown", None))
        with self.assertRaises(StateError):
            self.ledger.round(number=2, bind=False)
        self.ledger.fence(op)
        self.assertEqual((self.row()["status"], self.row()["receipt"]), ("unknown", None))
        newer = self.ledger.round(number=2, bind=False)
        with self.assertRaises(StateError):
            self.ledger.emit(op, "PROGRESS", 2)
        self.ledger.emit(newer, "STARTED", 1)
        self.assertEqual((self.row()["status"], self.row()["receipt"]["round"]), ("working", "2"))

    def test_rebound_worker_does_not_keep_previous_round(self):
        op = self.ledger.round()
        self.ledger.emit(op, "STARTED", 1)
        self.ledger.emit(op, "SUCCEEDED", 2)
        self.assertEqual(self.row()["status"], "idle")
        self.ledger.state.bind_worker(GOAL, seat=4, binding_id="new-private-binding",
                                      parent_authority=self.ledger.authority, previous_binding_id=op["binding_id"])
        self.assertEqual((self.row()["status"], self.row()["receipt"]), ("unknown", None))

    def test_wrong_scope_and_missing_start_rejected_by_projection(self):
        op = self.ledger.round()
        self.ledger.emit(op, "STARTED", 1)
        self.ledger.emit(op, "PROGRESS", 2)
        state = self.ledger.state.snapshot(GOAL)
        for key, value in (("seat", 5), ("goal_id", OTHER_GOAL), ("goal_epoch", 2), ("round", 2),
                           ("binding_id", "other"), ("operation_id", "not-generated"), ("started_sequence", None),
                           ("authorization", "REVOKED"), ("last_observed_at_ms", self.clock() + 1),
                           ("last_source", "fixture")):
            with self.subTest(key=key):
                copy = deepcopy(state)
                next(w for w in copy["workers"] if w["seat"] == 4)["operation"][key] = value
                row = get_row(project_snapshot(copy, GOAL, now_ms=self.clock()), 4)
                self.assertEqual((row["status"], row["receipt"]), ("unknown", None))
        state["workers"].append(state["workers"][0])
        self.assertTrue(all(r["reason"] == "scope_mismatch"
                            for r in project_snapshot(state, GOAL, now_ms=self.clock())["seats"]))

    def test_counters_are_lossless_across_sqlite_integer_range(self):
        op = self.ledger.round()
        self.ledger.emit(op, "STARTED", 1)
        self.ledger.emit(op, "PROGRESS", 2)
        state = self.ledger.state.snapshot(GOAL)
        row = next(w for w in state["workers"] if w["seat"] == 4)
        row["last_round"] = row["operation"]["round"] = row["operation"]["last_sequence"] = (1 << 63) - 1
        receipt = get_row(project_snapshot(state, GOAL, now_ms=self.clock()), 4)["receipt"]
        self.assertEqual(receipt["round"], "9223372036854775807")
        self.assertEqual(receipt["sequence"], "9223372036854775807")

    def test_wire_does_not_disclose_goal_binding_authority_proof_or_raw_receipt(self):
        op = self.ledger.round()
        self.ledger.emit(op, "STARTED", 1)
        wire = self.ledger.status()
        text = json.dumps(wire)
        for private in (SENSITIVE_TEXT, RAW_RECEIPT, BINDING, self.ledger.authority,
                        "evidence_sha256", "started_source", "binding_id", "proof", "request_id"):
            self.assertNotIn(private, text)
        receipt = get_row(wire, 4)["receipt"]
        self.assertEqual(set(receipt), {"receipt_ref", "operation_id", "round", "sequence", "kind", "at_ms", "source"})
        self.assertRegex(receipt["receipt_ref"], r"^r-[a-f0-9]{32}$")
        self.assertEqual(receipt["receipt_ref"], self.row()["receipt"]["receipt_ref"])

    def test_reader_and_cli_do_not_modify_database_or_add_files(self):
        self.ledger.round(claim=False)
        path = self.ledger.path
        before = (path.read_bytes(), path.stat().st_mtime_ns, sorted(path.parent.iterdir()))
        existing_reader = Parent6State(path, read_only=True)
        self.assertEqual(get_row(read_status(existing_reader, GOAL, now_ms=self.clock()), 4)["reason"], "awaiting_start")
        report = subprocess.run([sys.executable, "-B", str(SERVER / "ieh_parent6_status.py"), "--database",
                                 str(path), "--goal-id", GOAL], capture_output=True, check=True, timeout=5)
        self.assertEqual(get_row(json.loads(report.stdout), 4)["status"], "unknown")
        self.assertEqual(before, (path.read_bytes(), path.stat().st_mtime_ns, sorted(path.parent.iterdir())))


if __name__ == "__main__":
    unittest.main(verbosity=2)
