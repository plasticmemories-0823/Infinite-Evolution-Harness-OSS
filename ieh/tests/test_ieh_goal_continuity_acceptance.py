"""Independent black-box acceptance for Goal continuity, with no live host."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import select
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest

BIN = Path(__file__).resolve().parents[1] / "bin"
EXTERNAL = BIN / "ieh-parent6-external"
CONTINUITY = BIN / "ieh-parent6-continuity"
GOAL_TEXT = "匿名同目标验收：先校验文档，再核对合计。"
GOAL_ID = hashlib.sha256(GOAL_TEXT.encode()).hexdigest()
RULES = {
    "schema": "ieh.parent6-external-rules/v1",
    "artifacts": ["proof.json"],
    "checks": [{"id": "verified", "artifact": "proof.json", "kind": "json-equals",
                "pointer": "/verified", "value": True}],
}

NEXT_RULES = {
    "schema": "ieh.parent6-external-rules/v1",
    "artifacts": ["sum-proof.json"],
    "checks": [{"id": "result", "artifact": "sum-proof.json", "kind": "json-equals",
                "pointer": "/computed", "value": 31}],
}
NEXT = {
    "schema": "ieh.parent6-successor-work/v1",
    "work_id": "fixture-verify-arithmetic",
    "text": "独立核算 37、-12、6 的合计，并交 sum-proof.json。",
    "acceptance": NEXT_RULES,
}

THIRD = {
    "schema": "ieh.parent6-successor-work/v1",
    "work_id": "fixture-agree-on-the-format",
    "text": "独立核对数字结果是否以 UTF-8 文本记录，并交 format.json。",
    "acceptance": {
        "schema": "ieh.parent6-external-rules/v1",
        "artifacts": ["format.json"],
        "checks": [{"id": "encoding", "artifact": "format.json", "kind": "json-equals",
                    "pointer": "/encoding", "value": "UTF-8"}],
    },
}


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def fixture_run(arguments, *, body=None, cwd=None, env=None, fds=()):
    return subprocess.run(list(map(str, arguments)), input=b"" if body is None else encode(body),
                          capture_output=True, cwd=cwd, env=env, timeout=20, check=False, pass_fds=fds)


def artifact(stage, result, name="proof.json"):
    return {"reply": f"匿名真实计算：{stage}", "artifacts": {
        name: encode({"verified": True, "stage": stage, "computed": result}).decode(),
    }}


class ContinuityFixture(unittest.TestCase):
    def setUp(self):
        outer = os.environ.get("IEH_QA_OUTER_NETNS")
        if outer is not None:
            self.assertNotEqual(os.readlink("/proc/self/ns/net"), outer)
            devices = Path("/proc/self/net/dev").read_text().splitlines()[2:]
            self.assertLessEqual({line.split(":")[0].strip() for line in devices}, {"lo"})
        temp = TemporaryDirectory(prefix="ieh-anonymous-continuity-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home, self.state, self.keys = (self.root / name for name in ("home", "state", "keys"))
        for path in (self.home, self.state, self.keys):
            path.mkdir(mode=0o700)
        self.env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
        self.secret = secrets.token_hex(32)
        self.parent_key = self.private(self.keys / "owner", self.secret.encode())
        self.rules = self.private(self.root / "rules.json", encode(RULES))
        self.db = self.state / "ieh-parent6-external.sqlite3"
        saved = self.call(BIN / "ieh-goal", GOAL_TEXT)
        self.assertEqual(saved["goal_text_sha256"], GOAL_ID)
        self.scope = self.parent("setup", "--rules", self.rules)
        self.assertEqual((self.scope["goal_id"], self.scope["goal_status"]), (GOAL_ID, "ACTIVE"))
        self.project = self.scope["project_id"]
        self.grants = {}

    @staticmethod
    def private(path, body):
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as stream:
            stream.write(body)
        return path

    def call(self, *args, body=None, expected=0, env=None, fds=()):
        proc = fixture_run(args, body=body, cwd=self.root, env=env or self.env, fds=fds)
        self.assertNotIn(self.secret.encode(), proc.stdout + proc.stderr)
        if expected is not None:
            self.assertEqual(proc.returncode, expected, (Path(proc.args[0]).name, proc.stdout, proc.stderr))
        data = json.loads(proc.stdout)
        if expected is None:
            return proc.returncode, data
        return data

    def parent(self, action, *args, expected=0):
        return self.call(EXTERNAL, "--state", self.state, "--parent-key-file", self.parent_key,
                         action, *args, expected=expected)

    def worker(self, seat, *args, body=None, expected=0, state=None, env=None):
        return self.call(EXTERNAL, "--state", state or self.state, "--token-file", self.grants[seat], *args,
                         body=body, expected=expected, env=env)

    def assign(self, seat):
        grant = self.keys / f"seat-{seat}"
        issued = self.parent("assign", "--seat", seat, "--worker", f"fixture-worker-{seat}",
                             "--binding", f"fixture-lane-{seat}", "--token-out", grant)
        self.assertEqual((issued["seat"], issued["goal_id"], issued["project_id"]), (seat, GOAL_ID, self.project))
        self.grants[seat] = grant
        return issued["operation"]

    def first_met(self):
        self.assign(1)
        first = self.worker(1, "claim")["request"]
        operation = first["operation_id"]
        self.assertEqual((first["round"], first["goal_id"], first["project_id"]), (1, GOAL_ID, self.project))
        self.assertEqual(self.worker(1, "started", "--operation", operation)["status"], "started")
        submission = artifact("fingerprint", hashlib.sha256(b"independent anonymous Guide").hexdigest())
        out = self.worker(1, "submit", "--operation", operation, "--result", "-", body=submission)
        self.assertEqual((out["status"], out["verdict"], out["next_operation"]),
                         ("submission_recorded", "MET", None))
        self.assertEqual(self.worker(1, "status")["goal_status"], "ACTIVE")
        return first, out, submission

    def rows(self, seat=1):
        # Independent read-only observation. All SQL writes are by the actual CLI.
        with closing(sqlite3.connect(f"{self.db.as_uri()}?mode=ro", uri=True)) as db:
            return db.execute("SELECT operation_id, round, after_operation_id, status, dispatch_state, goal_epoch "
                              "FROM operations WHERE goal_id=? AND seat=? ORDER BY round",
                              (GOAL_ID, seat)).fetchall()

    def receipts(self, operation):
        with closing(sqlite3.connect(f"{self.db.as_uri()}?mode=ro", uri=True)) as db:
            return db.execute("SELECT sequence,kind,evidence_sha256 FROM receipts "
                              "WHERE goal_id=? AND operation_id=? ORDER BY sequence", (GOAL_ID, operation)).fetchall()

    def result(self, request):
        return self.worker(1, "result", "--operation", request["operation_id"], "--round", request["round"],
                           "--artifacts")

    @staticmethod
    def race(callback, n=3):
        barrier = threading.Barrier(n, timeout=10)
        def one():
            barrier.wait()
            return callback()
        with ThreadPoolExecutor(max_workers=n) as pool:
            return list(pool.map(lambda _: one(), range(n)))

    def snapshot(self, path=None):
        path = path or self.db
        return (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)

    @contextmanager
    def exact_worker_process(self, operation):
        """Real existing fixture worker, no parent token, held at inspectable boundaries."""
        command = [sys.executable, "-I", "-B", __file__, "--anonymous-fixture-worker",
                   self.state, self.grants[1], operation]
        with subprocess.Popen(list(map(str, command)), env=self.env, cwd=self.root, text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              bufsize=1) as proc:
            try:
                yield proc
            finally:
                if proc.poll() is None:
                    proc.kill()

    def await_worker(self, proc, stage):
        ready, _, _ = select.select([proc.stdout], [], [], 20)
        self.assertTrue(ready, f"worker not observed at {stage}")
        raw = proc.stdout.readline()
        if not raw:
            self.fail(f"worker exited before {stage}: {proc.stderr.read()}")
        record = json.loads(raw)
        self.assertEqual(record["stage"], stage)
        return record

    @staticmethod
    def release_worker(proc, stage):
        proc.stdin.write(stage + "\n")
        proc.stdin.flush()


class BaselineContinuityBoundary(ContinuityFixture):
    def test_met_without_a_distinct_authorized_next_task_is_not_running(self):
        first, result, _ = self.first_met()
        op = first["operation_id"]
        self.assertEqual(self.worker(1, "claim")["status"], "no_new_operation")
        self.assertEqual(self.rows(), [(op, 1, None, "SUCCEEDED", "ATTEMPTED", 1)])
        self.assertEqual([kind for _, kind, _ in self.receipts(op)], ["STARTED", "SUCCEEDED"])
        self.assertEqual(self.result(first)["submission_sha256"], result["submission_sha256"])


class AutomaticContinuityAcceptance(ContinuityFixture):
    def agenda(self, items=None, *, name="plan.json", epoch=1):
        items = [{"condition": "ready", "work": NEXT}] if items is None else items
        packet = {"schema": "ieh.parent6-continuity-plan/v1", "goal_id": GOAL_ID,
                  "project_id": self.project, "goal_epoch": epoch, "lanes": [{"seat": 1, "items": items}]}
        path = self.private(self.root / name, encode(packet))
        return path, hashlib.sha256(encode(packet)).hexdigest()

    def control(self, action, agenda=None, *, parent=None, state=None, goal_id=GOAL_ID, project_id=None,
                via_fd=False, env=None, expected=0):
        args = [CONTINUITY, "--state", state or self.state, "--goal-id", goal_id,
                "--project-id", self.project if project_id is None else project_id]
        if agenda is not None:
            args += ["--plan", agenda[0], "--plan-sha256", agenda[1]]
        if action == "tick" and parent is not False:
            key = self.parent_key if parent is None else parent
            if via_fd:
                with key.open("rb") as cap:
                    fd = cap.fileno()
                    return self.call(*args, "--parent-key-fd", fd, action, env=env, expected=expected, fds=(fd,))
            args += ["--parent-key-file", key]
        return self.call(*args, action, env=env, expected=expected)

    def offer(self, after, evidence, work, name, *, expected=4):
        payload = encode(work)
        source = self.private(self.root / name, payload)
        return self.parent("offer-successor", "--goal-id", GOAL_ID, "--project-id", self.project,
                           "--seat", 1, "--binding", "fixture-lane-1", "--expected-epoch", 1,
                           "--after", after, "--verdict-evidence-sha256", evidence,
                           "--work", source, "--work-sha256", hashlib.sha256(payload).hexdigest(),
                           expected=expected)

    def lane(self, value):
        self.assertEqual((value["goal_id"], value["project_id"]), (GOAL_ID, self.project))
        lane = next(row for row in value["lanes"] if row["seat"] == 1)
        self.assertRegex(lane["state"], r"^[a-z_]+$")
        return lane

    def check_not_working(self, value, *, state=None):
        lane = self.lane(value)
        self.assertIs(lane["active_work_confirmed"], False)
        if state:
            self.assertEqual(lane["state"], state)
        return lane

    def test_real_distinct_work_claims_and_starts_after_met_and_concurrent_ticks(self):
        first, original, old_body = self.first_met()
        first_op = first["operation_id"]
        old_receipts = self.receipts(first_op)
        # Enroll a second lane with unfinished work: the project is truly still open.
        self.assign(2)
        plan = self.agenda()
        snapshot = self.snapshot()
        self.check_not_working(self.control("status", plan))
        self.assertEqual(self.snapshot(), snapshot)  # observation never offers work

        # Each tick is a separate OS process. Racing and reopening do not mint
        # two successors for the same predecessor and approved work item.
        actions = self.race(lambda: self.control("tick", plan, via_fd=True))
        offers = [offer for report in actions for offer in report["offers"]]
        self.assertEqual(sum(offer["disposition"] == "created" for offer in offers), 1)
        self.assertTrue(all(offer["worker_started"] is False for offer in offers))
        rows = self.rows()
        self.assertEqual(len(rows), 2)
        next_op = rows[1][0]
        self.assertNotEqual(first_op, next_op)
        self.assertEqual(rows[1][1:], (2, first_op, "AUTHORIZED", "UNCLAIMED", 1))
        for _ in range(2):
            self.control("tick", plan)
        self.assertEqual(self.rows(), rows)
        queued = self.control("status", plan)
        self.check_not_working(queued, state="queued")
        self.assertEqual((queued["goal_phase"], queued["working_seats"], queued["native_host_connected"]),
                         ("ACTIVE", 0, False))
        self.assertTrue(queued["active_goal_without_confirmed_work"])
        self.assertEqual(self.receipts(next_op), [])
        self.worker(1, "claim", "--expect-operation", first_op, expected=4)
        replay = self.offer(first_op, original["verdict_evidence_sha256"], NEXT, "exact-successor-replay.json", expected=0)
        self.assertEqual((replay["disposition"], replay["operation"]["operation_id"]), ("replayed", next_op))
        self.worker(1, "submit", "--operation", first_op, "--result", "-", body=old_body, expected=4)
        self.assertEqual(self.receipts(first_op), old_receipts)

        with self.exact_worker_process(next_op) as proc:
            got = self.await_worker(proc, "claimed")
            self.assertEqual((got["operation"], got["project_id"], got["after_operation_id"]),
                             (next_op, self.project, first_op))
            self.assertRegex(got["task_digest"], r"^[0-9a-f]{64}$")
            self.assertEqual(self.rows()[1][3:5], ("AUTHORIZED", "ATTEMPTED"))
            self.check_not_working(self.control("status", plan))
            self.assertEqual(self.receipts(next_op), [])
            self.assertNotEqual(self.worker(1, "claim")["status"], "claimed")

            self.release_worker(proc, "start")
            self.await_worker(proc, "started")
            self.assertIsNone(proc.poll())  # real anonymous worker still alive
            report = self.control("status", plan)
            working = self.lane(report)
            self.assertFalse(report["native_host_connected"] or report["background_wake"])
            self.assertEqual(working["state"], "working")
            self.assertIs(working["active_work_confirmed"], True)
            self.assertGreater(working["valid_until_ms"], time.time_ns() // 1_000_000)
            self.assertEqual([kind for _, kind, _ in self.receipts(next_op)], ["STARTED"])
            self.release_worker(proc, "finish")
            done = self.await_worker(proc, "completed")
            self.assertEqual((done["operation"], done["value"], done["task_digest"]),
                             (next_op, 31, got["task_digest"]))
            self.assertEqual(proc.wait(timeout=20), 0)

        result = self.result({"operation_id": next_op, "round": 2})
        self.assertEqual(result["verdict"], "MET")
        self.assertEqual(json.loads(result["submission"]["artifacts"]["sum-proof.json"])["computed"], 31)
        self.assertEqual([kind for _, kind, _ in self.receipts(next_op)], ["STARTED", "SUCCEEDED"])
        self.assertEqual(self.receipts(first_op), old_receipts)
        self.assertEqual(self.result(first)["submission_sha256"], original["submission_sha256"])
        self.assertEqual(self.worker(1, "status")["goal_status"], "ACTIVE")
        self.race(lambda: self.control("tick", plan))
        self.assertEqual(len(self.rows()), 2)  # no manufactured third task
        self.check_not_working(self.control("status", plan), state="no_approved_successor")

        # A newly approved scope-pinned packet may add work after another MET.
        more = self.agenda([{"condition": "ready", "work": NEXT}, {"condition": "ready", "work": THIRD}],
                           name="approved-new-work.json")
        successor = self.control("tick", more, via_fd=True)
        third_op = self.rows()[2][0]
        self.assertEqual(self.rows()[2][1:], (3, next_op, "AUTHORIZED", "UNCLAIMED", 1))
        self.assertNotIn(third_op, (next_op, first_op))
        self.assertEqual([row["operation_id"] for row in successor["offers"]], [third_op])
        self.check_not_working(successor, state="queued")
        self.assertEqual(self.receipts(third_op), [])

    def test_no_unapproved_or_cosmetically_distinct_task_is_fabricated(self):
        first, passed, _ = self.first_met()
        operation = first["operation_id"]
        for condition in ("waiting_approval", "waiting_material", "waiting_host"):
            with self.subTest(condition=condition):
                blocker = self.agenda([{"condition": condition, "work": None},
                                       {"condition": "ready", "work": NEXT}], name=f"{condition}.json")
                report = self.control("tick", blocker)
                self.assertEqual(report["offers"], [])
                self.check_not_working(report, state=condition)
        wrong_verdict = "a" * 64
        self.offer(operation, wrong_verdict, NEXT, "wrong-verdict.json")
        old_evidence = passed["verdict_evidence_sha256"]
        self.offer(operation, old_evidence, {**NEXT, "text": GOAL_TEXT}, "same-task-text.json")
        # Renaming a check does not change what it checks.
        renamed = {**RULES, "checks": [{**RULES["checks"][0], "id": "looks-new"}]}
        self.offer(operation, old_evidence, {**NEXT, "acceptance": renamed}, "same-acceptance.json")
        self.assertEqual(self.rows(), [(operation, 1, None, "SUCCEEDED", "ATTEMPTED", 1)])

    def test_wrong_scope_authority_snapshot_and_epoch_cannot_enqueue(self):
        first, _, _ = self.first_met()
        plan = self.agenda()
        snapshot = self.snapshot()
        self.control("tick", plan, parent=False, expected=4)
        bad_key = self.private(self.keys / "wrong-owner", secrets.token_hex(32).encode())
        self.control("tick", plan, parent=bad_key, expected=4)
        self.control("tick", (plan[0], "e" * 64), expected=4)
        self.control("tick", plan, project_id="f" * 64, expected=4)
        copied = shutil.copytree(self.state, self.root / "copied-state")
        before_copy = self.snapshot(copied / self.db.name)
        self.control("tick", plan, state=copied, expected=4)
        self.assertEqual(self.snapshot(copied / self.db.name), before_copy)
        other = self.root / "other-home"
        other.mkdir(mode=0o700)
        env = {**self.env, "HOME": str(other)}
        self.call(BIN / "ieh-goal", "另一个匿名目标，不是原 Goal。", env=env)
        self.control("tick", plan, env=env, expected=4)
        self.assertEqual(self.snapshot(), snapshot)
        self.assertEqual(len(self.rows()), 1)

        self.control("tick", plan)
        queued = self.rows()[1][0]
        self.parent("pause")
        self.check_not_working(self.control("status"), state="paused")
        self.assertNotEqual(self.worker(1, "claim")["status"], "claimed")
        paused = self.snapshot()
        self.control("tick", plan, expected=4)
        self.assertEqual(self.snapshot(), paused)
        self.assertEqual(self.rows()[1][3], "INTERRUPTED")
        self.parent("resume")
        resumed = self.snapshot()
        self.control("tick", plan, expected=4)
        self.assertEqual(self.snapshot(), resumed)
        self.assertEqual(len(self.rows()), 2)
        self.assertEqual(self.rows()[0][0], first["operation_id"])
        self.assertEqual(self.receipts(queued), [])
        self.assertNotEqual(self.worker(1, "claim")["status"], "claimed")

    def test_stale_receipt_does_not_start_or_requeue_the_same_work(self):
        first, _, _ = self.first_met()
        plan = self.agenda()
        self.control("tick", plan)
        next_op = self.rows()[1][0]
        self.assertNotEqual(next_op, first["operation_id"])
        with self.exact_worker_process(next_op) as proc:
            self.await_worker(proc, "claimed")
            self.release_worker(proc, "start")
            self.await_worker(proc, "started")
            live = self.lane(self.control("status", plan))
            self.assertEqual(live["state"], "working")
            self.assertTrue(live["active_work_confirmed"])
            self.assertGreater(live["valid_until_ms"], time.time_ns() // 1_000_000)
            proc.kill()
            proc.wait(timeout=20)

        # The view has its own TTL, shorter than the receipt lifetime. Read
        # new views until the same real receipt ages out, with no clock mocks.
        deadline = time.monotonic() + 24
        while True:
            observed = self.control("status", plan)
            lane = self.lane(observed)
            self.assertEqual(lane["operation_id"], next_op)
            if not lane["active_work_confirmed"]:
                break
            self.assertLess(time.monotonic(), deadline, "an old start remained current")
            time.sleep(0.45)
        self.check_not_working(observed, state="stale_receipt")
        before = self.rows()
        self.race(lambda: self.control("tick", plan))
        self.assertEqual(self.rows(), before)
        self.assertEqual([kind for _, kind, _ in self.receipts(next_op)], ["STARTED"])
        self.assertNotEqual(self.worker(1, "claim")["status"], "claimed")


def run_worker_fixture(state, grant, operation):
    """A real CLI worker process. A fixed calculation, never user-supplied code."""
    def call(*args, body=None):
        proc = fixture_run((EXTERNAL, "--state", state, "--token-file", grant, *args), body=body)
        if proc.returncode:
            raise RuntimeError(proc.stdout.decode())
        return json.loads(proc.stdout)

    def emit(stage, **extra):
        print(json.dumps({"stage": stage, **extra}), flush=True)

    def wait(label):
        if sys.stdin.readline().strip() != label:
            raise RuntimeError(f"anonymous process did not receive {label}")

    claim = call("claim", "--expect-operation", operation)
    req = claim["request"]
    assert claim["status"] == "claimed" and req["operation_id"] == operation
    assert req["goal_id"] == GOAL_ID and req["goal"] == GOAL_TEXT and req["round"] == 2
    work = req["work"]
    assert set(work) == {"work_id", "text", "work_sha256", "acceptance_sha256"}
    assert work["text"] == NEXT["text"] and work["work_id"] == NEXT["work_id"]
    assert req["rules_sha256"] == work["acceptance_sha256"] == hashlib.sha256(encode(NEXT_RULES)).hexdigest()
    assert req["checks"] == NEXT_RULES["checks"] and req["artifacts"] == NEXT_RULES["artifacts"]
    emit("claimed", operation=operation, goal_id=req["goal_id"], project_id=req["project_id"],
         after_operation_id=req["after_operation_id"], task_digest=work["work_sha256"])
    wait("start")
    start = call("started", "--operation", operation)
    assert start["status"] == "started" and start["operation"]["operation_id"] == operation
    emit("started", operation=operation)
    # This work is distinct from the predecessor's file fingerprint and is
    # performed in this already active anonymous worker, not in the scheduler.
    computed = sum((37, -12, 6))
    wait("finish")
    submitted = call("submit", "--operation", operation, "--result", "-", body=artifact("sum", computed, "sum-proof.json"))
    assert submitted["status"] == "submission_recorded" and submitted["verdict"] == "MET"
    emit("completed", operation=operation, value=computed, task_digest=work["work_sha256"])


if __name__ == "__main__":
    if sys.argv[1:2] == ["--anonymous-fixture-worker"]:
        run_worker_fixture(*sys.argv[2:])
    else:
        unittest.main(verbosity=2)
