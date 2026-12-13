"""Real entry integration for Parent 6 continuity. Only anonymous local work."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import unittest


IEH = Path(__file__).resolve().parents[1]
SERVER = IEH / "server"
sys.path.insert(0, str(SERVER))
from ieh_parent6_status import EVIDENCE_TTL_MS

PLAN = "ieh.parent6-continuity-plan/v1"
WORK = "ieh.parent6-successor-work/v1"
SCHEMA = "ieh.parent6-continuity/v1"
SOURCE = "external_pull"
DB = "ieh-parent6-external.sqlite3"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def wire(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def file(path, obj):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(obj if type(obj) is bytes else wire(obj))
    return path


def rules(subject):
    return {"schema": "ieh.parent6-external-rules/v1", "artifacts": ["verification.json"],
            "checks": [{"id": "verify-current-work", "artifact": "verification.json",
                        "kind": "json-equals", "pointer": "/subject", "value": subject}]}


def item(work_id, text, answer):
    return {"condition": "ready", "work": {"schema": WORK, "work_id": work_id,
            "text": text, "acceptance": rules(answer)}}


def lane(output, n):
    return next(r for r in output["lanes"] if r["seat"] == n)


class RealContinuity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="ieh-anonymous-continuity-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.home = self.tmp / "home"
        self.state = self.tmp / "ledger"
        self.controls = self.tmp / "controls"
        for p in (self.home, self.state, self.controls):
            p.mkdir(mode=0o700)
        self.env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
        self.secret = secrets.token_hex(32)
        self.key = file(self.controls / "synthetic-parent.key", (self.secret + "\n").encode("ascii"))
        self.goal_text = "Complete the anonymous preparation verification"
        self.goal = self.call("ieh-goal", self.goal_text)["goal_text_sha256"]
        pin = file(self.controls / "initial-rules.json", rules("initial"))
        setup = self.owner("setup", "--rules", pin)
        self.assertEqual(setup["status"], "setup_ready")
        self.project = setup["project_id"]
        self.db = self.state / DB
        self.grants = {}
        self.epoch = 1

    def argv(self, name, *args):
        return [str(IEH / "bin" / name), *map(str, args)]

    def run_cli(self, argv, *, expected=0, input=None, env=None):
        p = subprocess.run(argv, cwd=self.home, env={**self.env, **(env or {})},
                           input=input, capture_output=True, text=True, timeout=15)
        self.assertEqual(p.returncode, expected, (Path(argv[0]).name, p.stdout, p.stderr))
        self.assertNotIn(self.secret, p.stdout + p.stderr)
        return json.loads(p.stdout)

    def call(self, name, *args, **kw):
        return self.run_cli(self.argv(name, *args), **kw)

    def ext(self, *args, **kw):
        return self.call("ieh-parent6-external", "--state", self.state, *args, **kw)

    def owner(self, *args, **kw):
        return self.ext("--parent-key-file", self.key, *args, **kw)

    def actor(self, seat, *args, **kw):
        return self.ext("--token-file", self.grants[seat], *args, **kw)

    def bind(self, seat):
        grant = self.controls / ("anonymous-worker-%d.grant" % seat)
        self.grants[seat] = grant
        data = self.owner("assign", "--seat", seat, "--worker", "synthetic-worker-%d" % seat,
                          "--binding", "synthetic-binding-%d" % seat, "--token-out", grant)
        self.assertEqual(data["status"], "worker_granted")
        return data["operation"]["operation_id"]

    def claim(self, seat, expect):
        data = self.actor(seat, "claim", "--expect-operation", expect)
        self.assertEqual((data["status"], data["request"]["operation_id"]), ("claimed", expect))
        return data["request"]

    def start(self, seat, op):
        receipt = self.actor(seat, "started", "--operation", op)
        self.assertEqual((receipt["operation"]["status"], receipt["operation"]["started_source"]), ("STARTED", SOURCE))
        return receipt["operation"]["started_at_ms"]

    def settle(self, seat, op, label="initial"):
        evidence = {"reply": "anonymous only", "artifacts": {"verification.json": json.dumps({"subject": label})}}
        result = self.actor(seat, "submit", "--operation", op, "--result", "-", input=json.dumps(evidence))
        self.assertEqual((result["operation"]["operation_id"], result["operation"]["status"], result["verdict"]),
                         (op, "SUCCEEDED", "MET"))
        self.assertIsNone(result["next_operation"])
        return result

    def complete_initial(self, seat):
        op = self.bind(seat)
        self.claim(seat, op)
        self.start(seat, op)
        self.settle(seat, op)
        return op

    def plan(self, filename, *entries, epoch=None, goal=None):
        return file(self.controls / filename, {"schema": PLAN,
                    "goal_id": self.goal if goal is None else goal, "project_id": self.project,
                    "goal_epoch": self.epoch if epoch is None else epoch,
                    "lanes": [{"seat": s, "items": tasks} for s, tasks in entries]})

    def command(self, action, plan=None, *, key=None, state=None, project=None, raw_sha=None):
        cmd = self.argv("ieh-parent6-continuity", "--state", self.state if state is None else state,
                        "--goal-id", self.goal, "--project-id", project or self.project)
        if plan is not None:
            cmd += ["--plan", str(plan), "--plan-sha256", raw_sha or sha(plan.read_bytes())]
        if key is not None:
            cmd += ["--parent-key-file", str(key)]
        return [*cmd, action]

    def status(self, plan=None, **kw):
        report = self.run_cli(self.command("status", plan, **kw))
        self.assertEqual(report["schema"], SCHEMA)
        self.assertFalse(report["native_host_connected"])
        self.assertEqual(report["messages_sent"], 0)
        self.assertFalse(report["dispatch_performed"])
        return report

    def tick(self, plan, *, expected=0, **kw):
        args = {"key": self.key, **kw}
        return self.run_cli(self.command("tick", plan, **args), expected=expected)

    def ledger(self):
        return (self.db.read_bytes(), self.db.stat().st_mtime_ns,
                tuple(sorted(str(p.relative_to(self.state)) for p in self.state.rglob("*"))))

    def assert_queued(self, report, seat, op, round_number):
        row = lane(report, seat)
        self.assertEqual((row["state"], row["operation_id"], row["round"]), ("queued", op, round_number))
        self.assertFalse(row["active_work_confirmed"])
        self.assertFalse(row["can_offer"])
        self.assertIsNone(row["valid_until_ms"])

    def test_independent_ready_lane_takes_two_new_tasks_and_others_wait_without_fake_start(self):
        previous = {n: self.complete_initial(n) for n in range(1, 5)}
        unknown = self.bind(5)
        self.claim(5, unknown)
        wait = lambda code: [{"condition": code, "work": None}]
        a = item("demo-review-report", "Check and report on the new anonymous draft", "review")
        b = item("demo-proof-readback", "Read back the separate receipt and certify the new annex", "annex")
        approved = self.plan("ordered.json", (1, wait("waiting_approval")), (2, wait("waiting_material")),
                            (3, [a, b]), (4, wait("waiting_host")))
        original = self.ledger()
        prior = self.status(approved)
        self.assertEqual(prior["working_seats"], 0)
        self.assertTrue(prior["active_goal_without_confirmed_work"])
        self.assertEqual([r["state"] for r in prior["lanes"]],
                         ["waiting_approval", "waiting_material", "ready", "waiting_host", "awaiting_reconciliation"])
        self.assertFalse(lane(prior, 3)["can_offer"])  # read-only; never checks parent capability
        self.assertFalse(prior["plan_parent_verified"])
        self.assertEqual(original, self.ledger())

        first = self.tick(approved)
        self.assertTrue(first["plan_parent_verified"])
        self.assertEqual(len(first["offers"]), 1)
        new = first["offers"][0]["operation_id"]
        self.assertNotIn(new, previous.values())
        self.assertFalse(first["offers"][0]["worker_started"])
        self.assert_queued(first, 3, new, 2)
        self.assertEqual((first["working_seats"], first["queued_seats"]), (0, 1))
        after_offer = self.ledger()
        self.assertEqual(self.tick(approved)["offers"], [])
        self.assertEqual(after_offer, self.ledger())

        job = self.claim(3, new)
        self.assertEqual(job["goal_id"], self.goal)
        self.assertEqual(job["goal"], self.goal_text)
        self.assertEqual(job["work"]["work_id"], a["work"]["work_id"])
        self.assertEqual(job["work"]["text"], a["work"]["text"])
        self.assertEqual(lane(self.status(approved), 3)["state"], "awaiting_reconciliation")
        self.start(3, new)
        receipt = lane(self.status(approved), 3)
        self.assertEqual((receipt["state"], receipt["round"], receipt["operation_id"], receipt["active_work_confirmed"]),
                         ("working", 2, new, True))
        self.assertIsInstance(receipt["valid_until_ms"], int)
        self.settle(3, new, label="review")

        second = self.tick(approved)
        self.assertEqual(len(second["offers"]), 1)
        op3 = second["offers"][0]["operation_id"]
        self.assert_queued(second, 3, op3, 3)
        job3 = self.claim(3, op3)
        self.assertEqual(job3["work"]["work_id"], b["work"]["work_id"])
        self.start(3, op3)
        self.settle(3, op3, label="annex")
        drained = self.tick(approved)
        self.assertEqual(drained["offers"], [])
        self.assertEqual(lane(drained, 3)["state"], "no_approved_successor")
        self.assertEqual(lane(drained, 5)["operation_id"], unknown)
        self.assertEqual(drained["goal_phase"], "ACTIVE")
        self.assertTrue(drained["active_goal_without_confirmed_work"])

    def test_actual_start_ages_without_resend_or_running_label(self):
        op = self.bind(1)
        initial = self.status()
        self.assert_queued(initial, 1, op, 1)
        self.claim(1, op)
        self.assertEqual(self.status()["working_seats"], 0)
        t = self.start(1, op)
        self.assertEqual(lane(self.status(), 1)["state"], "working")
        p = self.plan("waiting-for-proof.json", (1, [item("cannot-interrupt", "Perform separate checked review", "review")]))
        frozen = self.ledger()
        until = t + EVIDENCE_TTL_MS + 45
        deadline = time.monotonic() + EVIDENCE_TTL_MS/1000 + 3
        while time.time_ns()//1_000_000 < until:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.06)
        expired = self.status(p)
        self.assertEqual(lane(expired, 1)["state"], "stale_receipt")
        self.assertFalse(lane(expired, 1)["active_work_confirmed"])
        self.assertEqual(self.tick(p)["offers"], [])
        self.assertEqual(frozen, self.ledger())

    def test_two_owner_ticks_create_only_one_and_legacy_scope_never_changes(self):
        self.complete_initial(1)
        p = self.plan("one-item.json", (1, [item("exact-single", "Verify new anonymous fixture audit", "one")]))
        cmd = self.command("tick", p, key=self.key)
        with contextlib.ExitStack() as stack:
            workers = [stack.enter_context(subprocess.Popen(cmd, cwd=self.home, env=self.env,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)) for _ in range(2)]
            answers = []
            for proc in workers:
                out, err = proc.communicate(timeout=15)
                self.assertEqual(proc.returncode, 0, (out, err))
                answers.append(json.loads(out))
        receipts = [offer for reply in answers for offer in reply["offers"]]
        self.assertEqual(sum(o["disposition"] == "created" for o in receipts), 1, receipts)
        self.assertEqual(len({o["operation_id"] for o in receipts}), 1)
        self.assert_queued(self.status(p), 1, receipts[0]["operation_id"], 2)

    def test_parent_approval_wrong_epoch_and_copied_state_fail_without_writes(self):
        self.complete_initial(1)
        task = item("just-an-example", "Review the explicitly scoped new material", "candidate")
        good = self.plan("approved.json", (1, [task]))
        wrong = self.plan("wrong-plan.json", (1, [task]), epoch=3)
        twin = self.plan("duplicate.json", (1, [task, task]))
        bad_key = file(self.controls / "bad-key", (secrets.token_hex(32) + "\n").encode("ascii"))
        cloned = self.tmp / "copied"
        shutil.copytree(self.state, cloned)
        before = self.ledger()
        for plan, args in (
            (good, {"key": None}), (good, {"key": bad_key}), (good, {"raw_sha": "11" * 32}),
            (good, {"project": "99" * 32}), (good, {"state": cloned}), (wrong, {}), (twin, {}),
        ):
            with self.subTest(plan=plan.name, args=list(args)):
                self.assertEqual(self.tick(plan, expected=4, **args)["offers"], [])
                self.assertEqual(before, self.ledger())
        self.assertEqual(self.status(twin)["plan_state"], "unverified")
        self.assertEqual(self.status()["goal_phase"], "ACTIVE")
        self.assertEqual(self.run_cli(self.command("status", good, key=self.key), expected=4)["offers"], [])
        self.assertEqual(self.owner("pause")["goal_status"], "PAUSED")
        paused = self.status(good)
        self.assertTrue(all(r["state"] == "paused" for r in paused["lanes"]))
        halted = self.ledger()
        self.assertEqual(self.tick(good, expected=4)["offers"], [])
        self.assertEqual(self.ledger(), halted)
        self.assertEqual(self.owner("resume")["goal_status"], "ACTIVE")
        after = self.ledger()
        self.assertEqual(self.tick(good, expected=4)["offers"], [])
        self.assertEqual(self.ledger(), after)


if __name__ == "__main__":
    baseline = os.environ.get("IEH_QA_OUTER_NETNS")
    if baseline is not None:
        assert os.readlink("/proc/self/ns/net") != baseline
        assert {r.split(":")[0].strip()
                for r in Path("/proc/self/net/dev").read_text().splitlines()[2:]} <= {"lo"}
    unittest.main()

