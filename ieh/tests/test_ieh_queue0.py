"""Fresh private fixtures only. No live role, real conversation or user task."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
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
from unittest import mock

TESTS = Path(__file__).resolve().parent
BIN = TESTS.parent / "bin" / "ieh-queue0"
sys.path[:0] = [str(TESTS.parent / "server"), str(TESTS)]
import ieh_queue0 as q
import test_ieh_goal_continuity_acceptance as fixture


def wire(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


def now():
    return time.time_ns() // 1_000_000


TARGET, PARENT = sha("private room + owner"), sha("6:initial")
GOAL = dict(kind="goal", id=sha("the existing task"), project_id=sha("project A"), epoch=1)
TASK = dict(kind="task", id=sha("host task #12"), project_id=sha("host project B"), epoch=1)
# Both labels, tabs, combining and non-BMP characters are part of the originals.
FIRST = "  青柠 🪭：\t画 e\u0301 的两种笔迹\r\n  \n"
SECOND = "【灯 12/β】 后续 🧑‍🎨 别把这句话交给前一位。 \t"
INTRO = "0：请分别排队。\n"
MESSAGE = INTRO + FIRST + SECOND
PARTS = [("青柠 🪭", len(INTRO), len(INTRO+FIRST)),
         ("灯 12/β", len(INTRO+FIRST), len(MESSAGE))]


class QueueTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="ieh-test-queue0-")
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.scope = self.root / "private"
        self.scope.mkdir(mode=0o700)
        self.key = secrets.token_bytes(32)
        self.keypath = self.private("witness-key", self.key)
        self.msg = self.private("inbox", MESSAGE.encode())
        self.boot = dict(target_sha256=TARGET, parent_sha256=PARENT, predecessor=GOAL)
        self.entry = q.semantic_message(self.msg, TARGET, sha("original post"), PARTS)
        self.env = {"HOME": str(self.root), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}

    def private(self, name, data):
        path = self.root / name
        with os.fdopen(os.open(path, os.O_CREAT|os.O_EXCL|os.O_WRONLY, 0o600), "wb") as f:
            f.write(data)
        return path

    def signed(self, action, obj):
        return dict(obj, mac=hmac.new(self.key, wire(["ieh.queue0/v1", action, obj]), "sha256").hexdigest())

    def cli(self, action, req, *, output=None, source=None, expected=0, sign=True, extra=()):
        args = [BIN, action, "--queue", self.scope, "--key-file", self.keypath, *extra]
        if output is not None:
            args.extend(["--out", self.root / output])
        if action == "enqueue":
            args.extend(["--message-file", source or self.msg])
        if sign and action != "status":
            req = self.signed(action, req)
        raw = req if isinstance(req, bytes) else wire(req)
        r = subprocess.run(args, input=raw, capture_output=True, cwd=self.root,
                           env=self.env, check=False, timeout=15)
        self.assertEqual(r.stderr, b"")
        if expected is not None:
            self.assertEqual(r.returncode, expected, (action, r.stdout))
        res = json.loads(r.stdout)
        text = json.dumps(res, ensure_ascii=False)
        for private in (self.key.hex(), str(self.root), "青柠", "灯 12", "别把这句话",
                        sha(SECOND) if res.get("content_sha256") != sha(SECOND) else "unused-secret"):
            self.assertNotIn(private, text)
        self.assertIs(res["native_host_connected"], False)
        self.assertIs(res["automatic_dispatch"], False)
        self.assertIs(res["background_wake"], False)
        if r.returncode:
            self.assertEqual(r.returncode, 4)
            self.assertFalse(res["granted"])
            self.assertEqual(res["status"], "denied")
        return res

    def status(self, expected=0):
        return self.cli("status", {"target_sha256": TARGET}, expected=expected)

    @staticmethod
    def cas(view, **extra):
        data = {k: view[k] for k in ("queue_id", "revision", "parent_sha256")}
        data.update(target_sha256=TARGET, evidence_sha256=secrets.token_hex(32), observed_at_ms=now())
        return {**data, **extra}

    def complete(self, view, **options):
        w = view["work"]
        if w["kind"] == "goal":
            proof = dict(goal_id=w["id"], project_id=w["project_id"], goal_status="ACCEPTED",
                         goal_epoch=w["epoch"] + 1, pending_seats=[], accepted_evidence_verified=True)
        else:
            proof = dict(task_id=w["id"], project_id=w["project_id"], task_epoch=w["epoch"],
                         status="COMPLETED", terminal_verified=True)
        return self.cas(view, work=w, attempt_id=view["attempt_id"], receipt={**proof, **options})

    def prepare(self, view):
        return self.cas(view, head_id=view["head_id"], host_idle=True)

    def delivery(self, view, work=TASK):
        return self.cas(view, **{k:view[k] for k in q.HANDOFF}, status="RECEIVED", work=work)

    def ready(self):
        self.cli("init", self.boot)
        queued = self.cli("enqueue", self.entry)
        return self.cli("complete", self.complete(queued))

    def test_verbatim_multilingual_fifo_rebind_lost_acks(self):
        first = self.cli("init", self.boot)
        self.assertEqual(first["state"], "waiting")
        self.assertEqual(self.cli("init", self.boot)["revision"], first["revision"])
        view = self.cli("enqueue", self.entry)
        self.assertIsNone(view["content_sha256"])
        self.assertEqual(view["pending"], 2)
        self.assertEqual(self.cli("enqueue", self.entry)["status"], "already_enqueued")
        self.cli("prepare", self.prepare(view), output="x", expected=4)
        self.assertFalse((self.root / "x").exists())
        ready = self.cli("complete", self.complete(view))
        prepare = self.prepare(ready)
        # Disregard the first stdout and consult a new process.
        self.cli("prepare", prepare, output="one")
        first_view = self.status()
        self.assertFalse(first_view["granted"])
        self.assertEqual(first_view["state"], "sending")
        self.assertEqual((self.root / "one").read_bytes(), FIRST.encode())
        self.assertEqual((self.root / "one").stat().st_mode & 0o777, 0o600)
        self.cli("prepare", prepare, output="again", expected=4)
        self.cli("prepare", self.prepare(first_view), output="again", expected=4)
        self.assertFalse((self.root / "again").exists())
        self.cli("complete", self.complete(view), expected=4)
        report = self.delivery(first_view)
        newp = sha("P6-new")
        new = self.cli("rebind", self.cas(first_view, new_parent_sha256=newp, previous_fenced=True,
                                          context_inherited=False))
        self.assertEqual((new["head_id"], new["attempt_id"], new["recipient_sha256"]),
                         (first_view["head_id"], first_view["attempt_id"], PARENT))
        self.cli("observe", report, expected=4)
        self.cli("observe", dict(self.delivery(new), recipient_sha256=newp), expected=4)
        live = self.cli("observe", self.delivery(new))
        self.assertEqual(live["state"], "running")
        self.assertEqual(live["parent_sha256"], newp)
        self.cli("prepare", self.prepare(live), output="again", expected=4)
        self.cli("complete", self.complete(live, status="SUCCEEDED"), expected=4)
        self.cli("complete", self.complete(live, terminal_verified=1), expected=4)
        proof = self.complete(live)
        got = self.cli("complete", proof)
        self.cli("complete", proof, expected=4)
        self.assertEqual(got["pending"], 1)
        self.assertNotEqual(got["head_id"], first_view["head_id"])
        one = self.cli("prepare", self.prepare(got), output="two")
        self.assertTrue(one["granted"])
        self.assertEqual((self.root / "two").read_bytes(), SECOND.encode())
        self.cli("observe", self.delivery(one), expected=4)  # reused closed host identity
        self.cli("observe", self.delivery(one, GOAL), expected=4)  # unrelated goal/body
        running = self.cli("observe", self.delivery(one, dict(GOAL, id=sha(SECOND))))
        ended = self.cli("complete", self.complete(running))
        self.assertEqual((ended["state"], ended["pending"], ended["head_id"]), ("ready", 0, None))
        self.assertEqual(self.cli("enqueue", self.entry)["pending"], 0)
        self.cli("prepare", self.prepare(ended), output="three", expected=4)
        for f in self.scope.iterdir():
            self.assertNotIn(q.base64.b64encode(SECOND.encode()), f.read_bytes())

    def test_identity_utf8_and_idempotency(self):
        self.cli("init", self.boot)
        self.cli("status", {"target_sha256": sha("other account")}, expected=4)
        self.cli("init", dict(self.boot, parent_sha256=sha("P6-other")), expected=4)
        self.cli("enqueue", dict(self.entry, target_sha256=sha("other room")), expected=4)
        self.cli("enqueue", dict(self.entry, raw_sha256=sha("not this source")), expected=4)
        self.cli("enqueue", self.entry, sign=False, expected=4)
        self.cli("enqueue", dict(self.signed("enqueue", self.entry), message_sha256=sha("different")),
                 sign=False, expected=4)
        self.cli("enqueue", self.signed("complete", self.entry), sign=False, expected=4)
        a, b = self.entry["parts"]
        for bad in ([b, a], [a, a], [], [dict(a, start=True)], [dict(a, end=2**35)],
                    [dict(a, end=a["start"]+3)], [dict(a, start=a["end"])], [dict(a, start=-1)]):
            self.cli("enqueue", dict(self.entry, parts=bad), expected=4)
        self.assertEqual(self.status()["pending"], 0)
        self.cli("enqueue", self.entry)
        self.cli("enqueue", dict(self.entry, parts=[a]), expected=4)
        self.cli("enqueue", dict(self.entry, parts=[dict(a, name_sha256=sha("changed")), b]), expected=4)
        another = dict(self.entry, message_sha256=sha("different user message"))
        self.assertEqual(self.cli("enqueue", another)["pending"], 4)
        # Invalid or ambiguous inputs fail atomically, before any task is exposed.
        with self.assertRaises(q.IEHError):
            q.semantic_message(self.msg, TARGET, sha("M"), [("A", 3, 18), ("B", 6, 9)])
        invalid = self.private("invalid", b"\xff")
        self.cli("enqueue", dict(another, raw_sha256=sha(b"\xff")), source=invalid, expected=4)
        self.cli("status", b'{"target_sha256":"a","target_sha256":"b"}', expected=4)
        self.cli("status", b"{}", extra=("--private", "青柠"), expected=4)
        self.assertEqual(self.status()["pending"], 4)

    def test_no_false_terminal_and_epoch_is_scoped(self):
        before = self.cli("init", self.boot)
        view = self.cli("enqueue", self.entry)
        self.cli("complete", self.complete(before), expected=4)
        for status in ("PAUSED", "CANCELLED", "UNCLAIMED", "OFFLINE", "BLOCKED",
                       "ACTIVE", "MET", "SUCCEEDED", "FAILED", "EXPIRED", "UNKNOWN"):
            self.cli("complete", self.complete(view, goal_status=status), expected=4)
        for bad in ({"pending_seats":[1]}, {"goal_id":sha("a")}, {"goal_epoch":3},
                    {"goal_epoch":True}, {"project_id":sha("old")}, {"extra":1},
                    {"accepted_evidence_verified":False}, {"accepted_evidence_verified":1}):
            self.cli("complete", self.complete(view, **bad), expected=4)
        for bad in ({"parent_sha256":sha("old")}, {"queue_id":sha("old")}, {"revision":True},
                    {"work":TASK}, {"target_sha256":sha("other")}, {"evidence_sha256":"0"*64},
                    {"observed_at_ms":now()-130000}, {"observed_at_ms":now()+100000},
                    {"observed_at_ms":True}):
            self.cli("complete", dict(self.complete(view), **bad), expected=4)
        self.assertEqual(view["revision"], self.status()["revision"])
        self.cli("refresh-epoch", self.cas(view, work=GOAL, new_epoch=3,
                                            continuation_verified=False), expected=4)
        resumed = self.cli("refresh-epoch", self.cas(view, work=GOAL, new_epoch=3,
                                                      continuation_verified=True))
        self.cli("complete", self.complete(resumed, goal_epoch=2), expected=4)
        self.assertEqual(self.cli("complete", self.complete(resumed))["state"], "ready")

    def test_fail_closed_private_files_and_queue_location(self):
        view = self.ready()
        self.keypath.chmod(0o640)
        self.status(expected=4)
        self.keypath.chmod(0o600)
        self.msg.chmod(0o644)
        self.cli("enqueue", self.entry, expected=4)
        self.msg.chmod(0o600)
        wrong = self.private("unrelated", secrets.token_bytes(32))
        self.keypath, original = wrong, self.keypath
        self.status(expected=4)
        self.keypath = original
        link = self.root / "link"
        link.symlink_to(self.msg)
        self.cli("enqueue", self.entry, source=link, expected=4)
        self.cli("prepare", self.prepare(view), output=link, expected=4)
        self.cli("prepare", self.prepare(view), output=self.msg, expected=4)
        self.cli("prepare", self.prepare(view), output=self.scope/"x", expected=4)
        self.assertEqual(self.msg.read_bytes(), MESSAGE.encode())
        link.unlink()
        os.link(self.msg, link)
        self.cli("enqueue", self.entry, expected=4)
        prior, self.scope = self.scope, self.root / "copy"
        shutil.copytree(prior, self.scope)
        self.status(expected=4)
        self.scope = prior
        self.scope.chmod(0o755)
        self.status(expected=4)
        self.scope.chmod(0o700)
        self.assertEqual(view["revision"], self.status()["revision"])
        d = self.scope / q.STATE[view["revision"] % 2]
        d.write_bytes(d.read_bytes().replace(b'"ready"', b'"badxx"'))
        self.status(expected=4)
        self.cli("prepare", self.prepare(view), output="x", expected=4)

    def test_concurrent_claim_no_duplicate_and_late_enqueue(self):
        self.cli("init", self.boot)
        with ThreadPoolExecutor(5) as pool:
            results = list(pool.map(lambda _: self.cli("enqueue", self.entry), range(5)))
        self.assertEqual(sum(o["status"] == "enqueued" for o in results), 1)
        ready = self.cli("complete", self.complete(self.status()))
        contenders = [self.prepare(ready) for _ in range(6)]
        with ThreadPoolExecutor(6) as pool:
            grants = list(pool.map(lambda i:self.cli("prepare", contenders[i],
                                                    output="grant%d" % i, expected=None), range(6)))
        self.assertEqual(sum(v["granted"] for v in grants), 1)
        exported = list(self.root.glob("grant*"))
        self.assertEqual(len(exported), 1)
        self.assertEqual(exported[0].read_bytes(), FIRST.encode())
        now_sending = self.status()
        stale = self.delivery(now_sending)
        appended = self.cli("enqueue", dict(self.entry, message_sha256=sha("new post")))
        self.assertEqual(now_sending["head_id"], appended["head_id"])
        self.assertEqual(now_sending["attempt_id"], appended["attempt_id"])
        self.cli("observe", stale, expected=4)
        wrong = self.delivery(appended)
        for k in q.HANDOFF:
            self.cli("observe", dict(wrong, **{k:sha("bad")}), expected=4)
        self.cli("observe", dict(wrong, status="SENT"), expected=4)
        running = self.cli("observe", self.delivery(appended))
        self.assertEqual(running["pending"], 4)

    def test_interruption_before_and_after_commit_no_replay(self):
        ready = self.ready()
        base = q._replace

        def interrupted(fd, name, raw):
            if name == q.CURRENT:
                raise OSError("precommit")
            base(fd, name, raw)

        def prepare():
            signed = q.sign(self.key, "prepare", self.prepare(ready))
            with self.assertRaises(OSError):
                q.run("prepare", self.scope, self.keypath, signed, out=self.root/"unsent")

        with mock.patch.object(q, "_replace", interrupted):
            prepare()
        self.assertEqual(self.status()["state"], "ready")
        with mock.patch.object(q, "_export", side_effect=OSError("after commit")):
            prepare()
        held = self.status()
        self.assertEqual(held["state"], "sending")
        self.assertFalse((self.root/"unsent").exists())
        self.cli("prepare", self.prepare(held), output="again", expected=4)
        void = self.cas(held, **{k:held[k] for k in q.HANDOFF}, writer_stopped=True,
                        authoritative_absence=True, retry_authorized=True)
        for k in ("writer_stopped", "authoritative_absence", "retry_authorized"):
            self.cli("confirm-absent", dict(void, **{k:False}), expected=4)
        self.cli("confirm-absent", dict(void, attempt_id=sha("bad")), expected=4)
        fresh = self.cli("confirm-absent", void)
        self.assertEqual(fresh["head_id"], held["head_id"])
        second = self.cli("prepare", self.prepare(fresh), output="retry")
        self.assertNotEqual(held["attempt_id"], second["attempt_id"])
        self.assertEqual((self.root/"retry").read_bytes(), FIRST.encode())


    class Host:
        """Isolated host records. Only this in-memory parent can see send()."""
        def __init__(self):
            self.calls = []
            self.bodies = {}
            self.busy = False
            self.idle_agent = True
            self.after_send = None
            self.can_read = True

        @staticmethod
        def proof(**extra):
            return dict(target_sha256=TARGET, observed_at_ms=now(), evidence_sha256=secrets.token_hex(32),
                        **extra)

        def task(self, target, parent, w, attempt):
            self.calls.append("task")
            if self.busy:
                return None
            return self.proof(parent_sha256=parent, attempt_id=attempt, receipt={
                "task_id": w["id"], "project_id": w["project_id"], "task_epoch": w["epoch"],
                "status": "COMPLETED", "terminal_verified": True})

        def idle(self, target, parent):
            self.calls.append("idle")
            return self.proof(parent_sha256=parent, host_idle=True) if self.idle_agent else None

        def send(self, target, parent, attempt, body):
            self.calls.append("send")
            if attempt in self.bodies:
                raise AssertionError("duplicate")
            self.bodies[attempt] = dict(target_sha256=target, recipient_sha256=parent, body=body,
                                        attempt_id=attempt, status="RECEIVED", work=dict(TASK, id=sha(attempt)))
            if self.after_send:
                self.after_send()
            return "not evidence"

        def lookup(self, target, recipient, attempt):
            self.calls.append("lookup")
            result = self.bodies.get(attempt) if self.can_read else None
            return None if not result else self.proof(**{k:v for k,v in result.items() if k != "target_sha256"})

    def adapter(self, parent=PARENT):
        return q.Queue0(self.scope, self.keypath, TARGET, parent)

    def test_host_handoff_never_drains_two_or_treats_send_as_ack(self):
        host, adapter = self.Host(), self.adapter()
        adapter.initialize(TASK)
        self.assertEqual(adapter.pump(host)["pending"], 0)
        self.assertEqual(adapter.enqueue(self.msg, sha("original post"), PARTS)["pending"], 2)
        self.assertEqual(host.calls, [])  # intake did not consult the parent
        host.busy = True
        self.assertEqual(adapter.pump(host)["state"], "waiting")
        host.busy = False
        host.idle_agent = False
        self.assertEqual(adapter.pump(host)["state"], "ready")
        self.assertEqual(host.bodies, {})
        host.idle_agent = True
        host.can_read = False
        self.assertEqual(adapter.pump(host)["state"], "sending")
        self.assertEqual(host.calls.count("send"), 1)
        for _ in range(2):
            status = self.adapter().pump(host)
            self.assertEqual(status["state"], "sending")
            self.assertFalse(status["granted"])
        host.can_read = True
        attempt = status["attempt_id"]
        self.assertEqual(host.bodies[attempt]["body"], FIRST.encode())
        host.bodies[attempt]["body"] = b"wrong"
        with self.assertRaises(q.IEHError):
            adapter.pump(host)
        self.assertEqual(host.calls.count("send"), 1)
        host.bodies[attempt]["body"] = FIRST.encode()
        self.assertEqual(adapter.pump(host)["state"], "running")
        self.assertEqual(host.calls.count("send"), 1)
        self.assertEqual(adapter.pump(host)["state"], "running")
        self.assertEqual(host.calls.count("send"), 2)
        self.assertEqual([r["body"] for r in host.bodies.values()], [FIRST.encode(), SECOND.encode()])
        self.assertEqual(adapter.pump(host)["pending"], 0)
        self.assertFalse(list(self.root.glob(".handoff-*")))

    def test_send_fence_and_timeout_before_restart(self):
        host, adapter = self.Host(), self.adapter()
        adapter.initialize(TASK)
        adapter.enqueue(self.msg, sha("initial"), PARTS)
        seen = []

        def rotate_at_send():
            s = adapter.status()
            r = self.cas(s, new_parent_sha256=sha("replacement"), previous_fenced=True,
                         context_inherited=False)
            # Another root can still append; it cannot rotate under the sender.
            seen.append(self.cli("rebind", r, expected=4)["reason"])
            seen.append(adapter.enqueue(self.msg, sha("late"), PARTS)["pending"])
            raise TimeoutError("sensitive host failure: " + MESSAGE)

        host.after_send = rotate_at_send
        with self.assertRaisesRegex(q.IEHError, "host_action_unconfirmed"):
            adapter.pump(host)
        self.assertEqual(seen, ["send_or_rotation_in_progress", 4])
        self.assertEqual(host.calls.count("send"), 1)
        view = self.status()
        self.assertEqual(view["state"], "sending")
        new = sha("replacement")
        self.cli("rebind", self.cas(view, new_parent_sha256=new, previous_fenced=True,
                                     context_inherited=False))
        with self.assertRaises(q.IEHError):
            adapter.pump(host)
        self.assertEqual(self.adapter(new).pump(host)["state"], "running")
        self.assertEqual(host.calls.count("send"), 1)
        self.assertEqual(host.calls[-1], "lookup")

    def test_reuse_only_after_fully_reconciled_and_drained(self):
        adapter, host = self.adapter(), self.Host()
        adapter.initialize(TASK)

        def bind(work):
            return adapter.bind_current(work, observed_at_ms=now(), evidence_sha256=secrets.token_hex(32))

        with self.assertRaises(q.IEHError):
            bind(GOAL)  # waiting for first predecessor, even though pending=0
        queued = adapter.enqueue(self.msg, sha("M1"), PARTS)
        self.cli("complete", self.complete(queued))
        with self.assertRaises(q.IEHError):
            bind(GOAL)  # ready but two tasks pending
        host.can_read = False
        self.assertEqual(adapter.pump(host)["state"], "sending")
        with self.assertRaises(q.IEHError):
            bind(GOAL)
        host.can_read = True
        self.assertEqual(adapter.pump(host)["state"], "running")
        with self.assertRaises(q.IEHError):
            bind(GOAL)
        self.assertEqual(adapter.pump(host)["pending"], 1)
        drained = adapter.pump(host)
        self.assertEqual((drained["state"], drained["pending"]), ("ready", 0))
        with self.assertRaises(q.IEHError):
            bind(TASK)  # an old, completed identity must not become a new anchor
        self.cli("bind-current", self.cas(drained, active_confirmed=False, work=GOAL), expected=4)
        waiting = bind(GOAL)
        self.assertEqual(waiting["queue_id"], drained["queue_id"])
        self.assertEqual((waiting["state"], waiting["work"]), ("waiting", GOAL))
        self.assertEqual(adapter.enqueue(self.msg, sha("M1"), PARTS)["pending"], 0)
        batch = adapter.enqueue(self.msg, sha("M2"), PARTS)
        self.cli("prepare", self.prepare(batch), output="blocked", expected=4)
        self.cli("complete", dict(self.complete(batch), work=TASK), expected=4)
        self.assertEqual(self.cli("complete", self.complete(batch))["state"], "ready")
        self.assertFalse((self.root/"blocked").exists())

    def test_real_external_ledger_not_worker_result_or_accept_intent(self):
        f = fixture.ContinuityFixture()
        f.setUp()
        self.addCleanup(f.doCleanups)
        work = dict(GOAL, id=fixture.GOAL_ID, project_id=f.project)
        self.cli("init", dict(self.boot, predecessor=work))
        queued = self.cli("enqueue", self.entry)

        def reconcile(epoch):
            before = f.snapshot()
            report = f.parent("reconcile", "--goal-id", work["id"], "--project-id", work["project_id"],
                              "--expected-epoch", epoch)
            self.assertEqual(f.snapshot(), before)
            return report

        active = reconcile(1)
        with self.assertRaises(q.IEHError):
            q.goal_completion(work, active)
        row, result, _ = f.first_met()
        ready = reconcile(1)
        self.assertTrue(ready["parent_acceptance_ready"])
        for wrong in (result, ready):
            with self.assertRaises(q.IEHError):
                q.goal_completion(work, wrong)
        self.cli("prepare", self.prepare(queued), output="never", expected=4)
        accepted = f.parent("accept", "--seat", 1, "--operation", row["operation_id"],
                            "--reconciliation-sha256", ready["reconciliation_sha256"])
        with self.assertRaises(q.IEHError):
            q.goal_completion(work, accepted)
        report = reconcile(2)
        packet = q.goal_completion(work, report)
        self.assertTrue(report["accepted_evidence_verified"])
        with self.assertRaises(q.IEHError):
            q.goal_completion(dict(work, project_id=sha("other")), report)
        self.assertEqual(packet["evidence_sha256"], sha(wire(report)))
        host = self.Host()
        host.goal = lambda w: reconcile(2)
        self.assertEqual(self.adapter().pump(host)["state"], "running")
        self.assertEqual([row["body"] for row in host.bodies.values()], [FIRST.encode()])


if __name__ == "__main__":
    unittest.main()
