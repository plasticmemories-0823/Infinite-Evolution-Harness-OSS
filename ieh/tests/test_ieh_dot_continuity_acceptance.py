"""Black-box acceptance at the public IEH launchers, with disposable local ledgers.

CLI tests import no product code; the isolated host simulations use the public APIs.
No real host, credentials, network calls, chat, or model. Identities and
host attestations are fictional. A passing test proves local protocol behavior only.
Run: python3 -I -B ieh/tests/test_ieh_dot_continuity_acceptance.py -v
"""
from __future__ import annotations

import base64
import ctypes
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import stat
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import zlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager


BIN = Path(__file__).resolve().parents[1] / "bin"
PARENT = "root/qa_parent6"
TEAM = {n: f"{PARENT}/desk{n}" for n in range(1, 6)}
MODEL = "gpt-6.3-astra"
EFFORT = "persistent"


def digest(value):
    if isinstance(value, str):
        value = value.encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def private(path, value):
    """Write data only to a new private test input."""
    if isinstance(value, dict):
        value = json.dumps(value, ensure_ascii=False)
    if isinstance(value, str):
        value = value.encode("utf-8")
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as out:
        out.write(value)
    return path


def snapshot(base):
    # Compare bytes *and* inode/metadata: swapping a file for an identical copy
    # or creating then unlinking a WAL/temporary file must not go unnoticed.
    result = {}
    for p in (base, *base.rglob("*")):
        st = p.lstat()
        data = digest(p.read_bytes()) if stat.S_ISREG(st.st_mode) else None
        result[str(p.relative_to(base))] = (st.st_dev, st.st_ino, st.st_mode, st.st_nlink,
                                            st.st_mtime_ns, st.st_ctime_ns, data)
    return result


def unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate JSON field in response")
    return dict(pairs)


class Sandbox(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="ieh-continuity 临时 ", dir=os.getenv("IEH_TEST_TMP"))
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "blank-home"
        self.prefix = self.root / "anonymous"
        self.ws = self.prefix / "connection"
        self.files = self.root / "inputs"
        for p in (self.home, self.prefix, self.files):
            p.mkdir(mode=0o700)
        self.secret = "owner-" + secrets.token_hex(16)
        self.env = dict(HOME=str(self.home), LANG="C.UTF-8", PATH="/usr/bin:/bin",
                        IEH_OFFLINE="1", TMPDIR=str(self.root), CODEX_HOME=str(self.home / "not-configured"),
                        XDG_DATA_HOME=str(self.home / "empty"), QA_PRIVATE_CANARY=self.secret)
        self.banned = {self.secret, str(self.root)}

    def call(self, cmd, *args, data=None, ok=True, home=None, private_ok=False, fds=()):
        if data is not None and not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode("utf-8")
        p = subprocess.run([BIN / cmd, *map(str, args)], cwd=self.home, capture_output=True,
                           input=data or b"", timeout=40, env=dict(self.env, HOME=str(home or self.home)), pass_fds=fds)
        self.assertGreaterEqual(p.returncode, 0, cmd)
        self.assertLess(len(p.stdout), 524288, cmd)
        if cmd == "ieh-watch0" and not ok:
            self.assertEqual(p.returncode, 4)
            self.assertEqual(p.stdout, b"")
            self.assertFalse(any(w.encode() in p.stderr for w in self.banned))
            return {}
        self.assertFalse(p.stderr, cmd + ": unexpected stderr")
        if not private_ok:
            for word in self.banned:
                self.assertFalse(word.encode() in p.stdout, cmd + ": private bytes exposed")
        doc = json.loads(p.stdout, object_pairs_hook=unique)
        self.assertIsInstance(doc, dict)
        if not private_ok:
            clear = json.dumps(doc, ensure_ascii=False)
            for word in self.banned:
                self.assertNotIn(word, clear, cmd + ": escaped private content exposed")
        reason = str(doc.get("reason") or doc.get("status") or "unknown")
        if not reason.replace("_", "").isalnum():
            reason = "unreported"
        self.assertEqual(p.returncode == 0, ok, f"{cmd}: {p.returncode}, {reason[:80]}")
        return doc

    def connect(self):
        def cli(action, *args):
            result = self.call("ieh-connect", action, "--workspace", self.ws, *args, private_ok=True)
            self.assertIs(result["native_host_connected"], False)
            self.assertIs(result["automatic_dispatch"], False)
            return result
        prepared = cli("prepare", "--model", MODEL, "--effort", EFFORT)
        self.cid = prepared["connection_id"]
        roster = [i for n, who in TEAM.items() for i in ("--worker", f"{n}={who}")]
        cli("parent", "--agent", PARENT, *roster)
        for n, who in TEAM.items():
            cli("join", "--seat", n, "--parent", PARENT, "--agent", who)
        status = cli("verify")
        self.assertEqual(status["connection_id"], self.cid)
        self.assertEqual(status["status"], "external_verified")
        self.assertIs(status["accepted_evidence_verified"], True)
        self.assertEqual(status["external_verified_count"], 6)

    def register(self, raw=None):
        text = raw or f"Private test goal {self.secret}\n"
        gid = digest(text)
        rules = {"schema": "ieh.parent6-external-rules/v1", "artifacts": ["example.txt"],
                 "checks": [{"id": "note", "artifact": "example.txt", "kind": "min-bytes", "value": 12}]}
        self.goal = private(self.files / f"{gid}.txt", text)
        self.rules = private(self.files / f"{gid}.json", rules)
        self.t = self.prefix / "work" / gid
        self.ref = self.open_goal()
        self.assertEqual(self.ref["goal_id"], gid)
        self.assertEqual(self.ref["status"], "goal_registered")
        self.assertEqual(self.ref["goal_epoch"], 1)
        self.ops = {r["seat"]: r["operation_id"] for r in self.ref["workers"]}
        self.assertEqual(set(self.ops), set(TEAM))
        self.assertEqual(len(set(self.ops.values())), 5)
        self.answer = private(self.files / ("answer-" + gid + ".json"),
                              {"reply": "PRIVATE-REPLY-" + self.secret,
                               "artifacts": {"example.txt": "PRIVATE-TEXT-" + self.secret}})

    def open_goal(self, ok=True, workspace=None, parent=PARENT, cid=None):
        ws = workspace or self.ws
        with (ws / "probe/owner/key").open("rb") as f:
            return self.call("ieh-connected-goal", "open", "--workspace", ws, "--agent", parent,
                             "--connection-id", cid or self.cid, "--goal-file", self.goal, "--rules", self.rules,
                             "--connector-parent-key-fd", f.fileno(), fds=(f.fileno(),), ok=ok)

    def external(self, n, action, *args, ok=True, stale=False):
        suffix = "" if stale else getattr(self, "suffix", "")
        auth = (("--token-file", self.t / "workers" / str(n) / ("grant" + suffix))
                if n else ("--parent-key-file", self.t / ("parent/key" + suffix)))
        return self.call("ieh-parent6-external", "--state", self.t / "state", *auth, action, *args,
                         ok=ok, home=self.t / "home", private_ok=action in ("claim", "result"))

    def claim_one(self, n):
        d = self.external(n, "claim", "--expect-operation", self.ops[n])
        self.assertEqual(d["status"], "claimed")
        self.assertEqual(d["request"]["operation_id"], self.ops[n])

    def start_one(self, n):
        d = self.external(n, "started", "--operation", self.ops[n])
        self.assertEqual(d["operation"]["status"], "STARTED")

    def finish_one(self, n):
        d = self.external(n, "submit", "--operation", self.ops[n], "--result", self.answer)
        self.assertEqual(d["verdict"], "MET")

    def mixed_work(self):
        self.connect()
        self.register()
        for n in (1, 2, 3):
            self.claim_one(n)
        self.start_one(1)
        self.start_one(3)
        self.finish_one(3)
        self.check_mixed()

    def check_mixed(self):
        status = self.external(0, "status")
        self.assertEqual(status["goal_id"], self.ref["goal_id"])
        self.assertEqual(status["project_id"], self.ref["project_id"])
        self.assertEqual(status["goal_epoch"], 1)
        self.assertEqual(status["goal_status"], "ACTIVE")
        ops = {r["seat"]: r["operation"] for r in status["workers"]}
        self.assertEqual({n: op["operation_id"] for n, op in ops.items()}, self.ops)
        self.assertEqual([ops[n]["status"] for n in TEAM],
                         ["STARTED", "AUTHORIZED", "SUCCEEDED", "AUTHORIZED", "AUTHORIZED"])
        self.assertEqual([ops[n]["dispatch_state"] for n in TEAM],
                         ["ATTEMPTED", "ATTEMPTED", "ATTEMPTED", "UNCLAIMED", "UNCLAIMED"])

    def reconcile(self, epoch=1):
        return self.external(0, "reconcile", "--goal-id", self.ref["goal_id"], "--project-id",
                             self.ref["project_id"], "--expected-epoch", epoch)

    def finish_mixed(self):
        for n in (4, 5):
            self.claim_one(n)
        for n in (2, 4, 5):
            self.start_one(n)
        for n in (1, 2, 4, 5):
            self.finish_one(n)
        pending = self.reconcile()
        self.assertTrue(pending["parent_acceptance_ready"])
        return pending

    def accept(self, pending):
        d = self.external(0, "accept", "--seat", 3, "--operation", self.ops[3],
                          "--reconciliation-sha256", pending["reconciliation_sha256"])
        self.assertEqual(d["status"], "goal_accepted")
        complete = self.reconcile(epoch=2)
        self.assertTrue(complete["accepted_evidence_verified"])
        return complete


def canonical(value):
    """Wire format, deliberately independent of server code."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def item(name, kind="task"):
    return {"kind": kind, "id": digest(name), "project_id": digest("project/" + digest(name)),
            "epoch": 1}


class Queue(Sandbox):
    """The host supplies the semantic boundaries, not a phrase-matching CLI."""

    def queue_start(self, prior):
        self.q = self.root / "private-queue"
        self.q.mkdir(mode=0o700)
        self.key = private(self.files / "mac.key", secrets.token_bytes(32))
        self.target = digest("fixture-only user and conversation")
        self.parent = digest("fixture-only former parent")
        self.meta = dict(target_sha256=self.target)
        self.queued("init", dict(self.meta, parent_sha256=self.parent, predecessor=prior))
        self.assertEqual(self.qstatus()["state"], "waiting")

    def sign(self, action, request):
        msg = canonical(["ieh.queue0/v1", action, request])
        return dict(request, mac=hmac.new(self.key.read_bytes(), msg, "sha256").hexdigest())

    def queued(self, action, request, *more, ok=True, signed=True):
        data = self.sign(action, request) if signed else request
        return self.call("ieh-queue0", action, "--queue", self.q, "--key-file", self.key, *more,
                         data=data, ok=ok)

    def qstatus(self):
        before = snapshot(self.q)
        r = self.queued("status", self.meta, signed=False)
        self.assertEqual(before, snapshot(self.q))
        self.assertIs(r["granted"], False)
        return r

    def attestation(self, s, **kw):
        return dict(self.meta, parent_sha256=self.parent, queue_id=s["queue_id"],
                    revision=s["revision"], observed_at_ms=time.time_ns() // 1_000_000,
                    evidence_sha256=digest(secrets.token_bytes(32)), **kw)

    def enqueue(self):
        # Deliberately no 一/二 markers. Preserve spaces, CRLF, mixed normalization
        # and an embedded new line; names are chosen by the owner, not generated.
        a = "  海盐🪸｜RÉSUMÉ　小样 A\r\n" + self.secret + "  \r\n"
        b = "蓝桥（改名，先别发布）\ne\u0301 ©β  \t"
        self.banned.update(["海盐", "蓝桥", "RÉSUMÉ", "小样 A"])
        self.first, self.last = a.encode(), b.encode()
        raw = self.first + self.last
        self.raw = private(self.files / "two.bin", raw)
        parts = [dict(start=0, end=len(self.first), name_sha256=digest("海盐🪸")),
                 dict(start=len(self.first), end=len(raw), name_sha256=digest("蓝桥"))]
        self.envelope = dict(self.meta, message_sha256=digest("inbox event"),
                             raw_sha256=digest(raw), parts=parts)
        args = ("--message-file", self.raw)
        self.queued("enqueue", self.envelope, *args)
        old = self.qstatus()
        self.queued("enqueue", self.envelope, *args)
        self.assertEqual(self.qstatus()["revision"], old["revision"])
        self.assertEqual(self.qstatus()["pending"], 2)

    def terminal(self, s, work, receipt=None):
        receipt = receipt or dict(task_id=work["id"], project_id=work["project_id"],
                                  task_epoch=work["epoch"], status="COMPLETED", terminal_verified=True)
        return self.attestation(s, work=work, attempt_id=s["attempt_id"], receipt=receipt)

    def prep(self, s):
        return self.attestation(s, head_id=s["head_id"], host_idle=True)

    def refusal(self, action, params, *extras, signed=True):
        old = self.qstatus()
        result = self.queued(action, params, *extras, ok=False, signed=signed)
        self.assertIsNot(result.get("granted"), True)
        self.assertEqual(self.qstatus()["revision"], old["revision"])

    def test_slices_authority_and_single_grant(self):
        prior = item("previous")
        self.queue_start(prior)
        self.enqueue()
        args = ("--message-file", self.raw)
        raw = self.envelope
        left, right = raw["parts"]
        signed = self.sign("enqueue", raw)
        self.refusal("enqueue", dict(signed, message_sha256=digest("altered")), *args, signed=False)
        for change in (dict(target_sha256=digest("other owner")),
                       dict(raw_sha256=digest("other bytes")),
                       dict(parts=[dict(left, end=len(self.first) + 1), right]),
                       dict(parts=[dict(left, end=3), dict(right, start=3)]),
                       dict(parts=[dict(left, end=len(self.raw.read_bytes()) + 1)])):
            # Index 3 falls *inside* the UTF-8 encoding of the first Han character.
            self.refusal("enqueue", {**raw, "message_sha256": digest(repr(change)), **change}, *args)
        self.refusal("enqueue", dict(raw, parts=[right]), *args)
        old = self.qstatus()
        complete = self.terminal(old, prior)
        self.refusal("complete", dict(complete, receipt=dict(complete["receipt"], terminal_verified=False)))
        self.queued("complete", complete)
        s = self.qstatus()
        self.assertEqual(s["state"], "ready")
        out = self.files / "blocked"
        req = self.prep(s)
        for change in (dict(host_idle=False), dict(parent_sha256=digest("another actor")),
                       dict(head_id=digest("non-head")), dict(observed_at_ms=1)):
            self.refusal("prepare", dict(req, **change), "--out", out)
            self.assertFalse(out.exists())
        # Real concurrent CLI processes, not sequential calls into an imported function.
        request = canonical(self.sign("prepare", self.prep(s)))
        destinations = [self.files / f"worker-{j}" for j in (1, 2)]

        def competing(path):
            p = subprocess.run([BIN / "ieh-queue0", "prepare", "--queue", self.q, "--key-file",
                                self.key, "--out", path], capture_output=True, cwd=self.home,
                               timeout=40, input=request, env=self.env)
            self.assertIn(p.returncode, (0, 4))
            self.assertFalse(p.stderr)
            self.assertFalse(any(w.encode() in p.stdout for w in self.banned))
            return json.loads(p.stdout, object_pairs_hook=unique).get("granted") is True

        with ThreadPoolExecutor(max_workers=2) as pool:
            granted = list(pool.map(competing, destinations))
        self.assertEqual(granted.count(True), 1)
        self.assertEqual([x.exists() for x in destinations], granted)
        actual = destinations[granted.index(True)]
        self.assertEqual(stat.S_IMODE(actual.stat().st_mode), 0o600)
        self.assertEqual(actual.read_bytes(), self.first)
        self.assertEqual(self.qstatus()["state"], "sending")

    def test_real_goal_acceptance_then_recover_interrupted_send_and_drain(self):
        self.mixed_work()
        prior = dict(kind="goal", id=self.ref["goal_id"], project_id=self.ref["project_id"], epoch=1)
        before = snapshot(self.prefix)
        self.queue_start(prior)
        self.enqueue()
        out = self.files / "one"
        s = self.qstatus()
        self.refusal("prepare", self.prep(s), "--out", out)
        self.assertFalse(out.exists())
        self.assertEqual(snapshot(self.prefix), before)

        def from_goal(report):
            receipt = {k: report[k] for k in ("goal_id", "project_id", "goal_status", "goal_epoch",
                                              "pending_seats", "accepted_evidence_verified")}
            return dict(self.terminal(s, prior, receipt), observed_at_ms=report["checked_at_ms"],
                        evidence_sha256=digest(canonical(report)))

        pending = self.finish_mixed()
        # Even five MET workers are not proof of parent acceptance.
        self.refusal("complete", from_goal(pending))
        self.assertEqual(self.qstatus()["state"], "waiting")
        done = self.accept(pending)
        self.assertEqual(done["goal_status"], "ACCEPTED")
        before = snapshot(self.prefix)
        proof = from_goal(done)
        self.refusal("complete", dict(proof, receipt=dict(proof["receipt"], goal_epoch=1)))
        self.queued("complete", proof)
        s = self.qstatus()
        self.assertEqual(s["state"], "ready")
        self.assertIs(self.queued("prepare", self.prep(s), "--out", out)["granted"], True)
        self.assertEqual(out.read_bytes(), self.first)
        # The writer got no usable acknowledgement. Only the original attempt may be reconciled.
        lost = self.qstatus()
        self.assertEqual(lost["state"], "sending")
        self.assertEqual(lost["content_sha256"], digest(self.first))
        second = self.files / "two"
        self.refusal("prepare", self.prep(lost), "--out", second)
        self.assertFalse(second.exists())
        old_parent = self.parent
        new_parent = digest("independent replacement parent")
        change = self.attestation(lost, new_parent_sha256=new_parent,
                                  previous_fenced=True, context_inherited=False)
        self.refusal("rebind", dict(change, previous_fenced=False))
        self.refusal("rebind", dict(change, context_inherited=True))
        self.queued("rebind", change)
        self.parent = new_parent
        migrated = self.qstatus()
        self.assertEqual(migrated["state"], "sending")
        for k in ("attempt_id", "head_id", "content_sha256", "queue_id"):
            self.assertEqual(migrated[k], lost[k])
        self.refusal("prepare", self.prep(migrated), "--out", second)
        task = item("first anonymous job")
        received = self.attestation(migrated, head_id=lost["head_id"], attempt_id=lost["attempt_id"],
                                    content_sha256=lost["content_sha256"], status="RECEIVED",
                                    recipient_sha256=old_parent, work=task)
        for change in (dict(recipient_sha256=new_parent), dict(attempt_id=digest("wrong attempt")),
                       dict(content_sha256=digest(self.last)), dict(parent_sha256=old_parent),
                       dict(work=item("unrelated goal", kind="goal"))):
            self.refusal("observe", dict(received, **change))
        self.queued("observe", received)
        running = self.qstatus()
        self.assertEqual(running["state"], "running")
        self.refusal("prepare", self.prep(running), "--out", second)
        self.assertFalse(second.exists())
        self.refusal("complete", self.terminal(running, item("someone else's job")))
        self.queued("complete", self.terminal(running, task))
        final = self.qstatus()
        self.assertEqual(final["state"], "ready")
        self.assertNotEqual(final["head_id"], lost["head_id"])
        self.assertIs(self.queued("prepare", self.prep(final), "--out", second)["granted"], True)
        self.assertEqual(out.read_bytes(), self.first)
        self.assertEqual(second.read_bytes(), self.last)
        self.assertEqual(snapshot(self.prefix), before)
        # The exact second payload can be opened by the external user's goal launcher.
        self.register(second.read_bytes())
        s = self.qstatus()
        second_work = dict(kind="goal", id=self.ref["goal_id"], project_id=self.ref["project_id"], epoch=1)
        self.queued("observe", self.attestation(s, head_id=s["head_id"], attempt_id=s["attempt_id"],
                                              content_sha256=digest(second.read_bytes()), status="RECEIVED",
                                              recipient_sha256=self.parent, work=second_work))
        self.assertEqual(self.qstatus()["state"], "running")
        self.assertEqual(self.qstatus()["work"], second_work)

    def test_recovery_is_not_a_timeout_or_a_new_goal(self):
        prior = item("old goal", kind="goal")
        self.queue_start(prior)
        self.enqueue()
        s = self.qstatus()
        proof = self.attestation(s, work=prior, new_epoch=3, continuation_verified=True)
        self.refusal("refresh-epoch", dict(proof, continuation_verified=False))
        self.refusal("refresh-epoch", dict(proof, new_epoch=1))
        self.refusal("refresh-epoch", dict(proof, work=item("different", kind="goal")))
        self.queued("refresh-epoch", proof)
        s = self.qstatus()
        carried = dict(prior, epoch=3)
        self.assertEqual(s["work"], carried)
        self.assertEqual(s["state"], "waiting")
        accepted = dict(goal_id=prior["id"], project_id=prior["project_id"], goal_status="ACCEPTED",
                        goal_epoch=2, pending_seats=[], accepted_evidence_verified=True)
        self.refusal("complete", self.terminal(s, prior, accepted))
        self.queued("complete", self.terminal(s, carried, dict(accepted, goal_epoch=4)))
        ready = self.qstatus()
        one = self.files / "first"
        self.queued("prepare", self.prep(ready), "--out", one)
        lost = self.qstatus()
        absent = self.attestation(lost, head_id=lost["head_id"], attempt_id=lost["attempt_id"],
                                  content_sha256=lost["content_sha256"], recipient_sha256=self.parent,
                                  writer_stopped=True, authoritative_absence=True, retry_authorized=True)
        for key in ("writer_stopped", "authoritative_absence", "retry_authorized"):
            self.refusal("confirm-absent", dict(absent, **{key: False}))
        self.queued("confirm-absent", absent)
        retry = self.qstatus()
        self.assertEqual(retry["head_id"], ready["head_id"])
        self.assertEqual(retry["state"], "ready")
        two = self.files / "second"
        self.assertIs(self.queued("prepare", self.prep(retry), "--out", two)["granted"], True)
        self.assertEqual(one.read_bytes(), two.read_bytes())
        self.assertEqual(two.read_bytes(), self.first)
        self.assertNotEqual(self.qstatus()["attempt_id"], lost["attempt_id"])
        self.refusal("confirm-absent", absent)

    def test_public_pump_loses_process_after_side_effect_not_a_second_send(self):
        # Unlike raising a callback exception, os._exit skips all unwinding.
        # Only this private child process loads the published adapter.
        self.queue_start(item("host previous"))
        first = "🎐甲：e\u0301，原字节  \r\n"
        second = "灯：第 二\n行。"
        source = private(self.files / "source.txt", "说明→" + first + "（不转发）" + second)
        left, right = len("说明→"), len("说明→" + first + "（不转发）")
        request = dict(key=str(self.key), queue=str(self.q), source=str(source), target=self.target,
                       parent=self.parent, server=str(BIN.parent / "server"), message=digest("local message"),
                       spans=[["🎐甲", left, left + len(first)], ["灯", right, right + len(second)]])
        send_script = r"""
import hashlib, json, os, secrets, sys, time
from pathlib import Path
meta = json.load(sys.stdin)
sys.path.insert(0, meta["server"])
from ieh_queue0 import Queue0
q = Queue0(meta["queue"], meta["key"], meta["target"], meta["parent"])
mode = meta["mode"]

def observation(target, **kw):
    return dict(target_sha256=target, evidence_sha256=secrets.token_hex(32),
                observed_at_ms=time.time_ns() // 1_000_000, **kw)

class Offline:
    def task(self, target, parent, work, attempt):
        if mode == "wait":
            return None
        result = dict(task_id=work["id"], project_id=work["project_id"], task_epoch=work["epoch"],
                      status="COMPLETED", terminal_verified=True)
        return observation(target, parent_sha256=parent, attempt_id=attempt, receipt=result)

    def idle(self, target, parent):
        return observation(target, parent_sha256=parent, host_idle=True)

    def send(self, target, parent, attempt, body):
        # Record the full sequence: an unexpected duplicate cannot hide by overwriting a file.
        base = Path("sent-" + str(len(list(Path(".").glob("sent-*")))))
        with base.open("xb") as f:
            f.write(attempt.encode("ascii") + b"\n" + body)
            f.flush()
            os.fsync(f.fileno())
        if mode == "sever":
            os._exit(73)

    def lookup(self, target, recipient, attempt):
        if mode == "wait":
            return None
        for blob in Path(".").glob("sent-*"):
            aid, body = blob.read_bytes().split(b"\n", 1)
            if aid == attempt.encode("ascii"):
                work = dict(kind="task", id=hashlib.sha256(aid).hexdigest(),
                            project_id=hashlib.sha256(b"test project").hexdigest(), epoch=1)
                return observation(target, recipient_sha256=recipient, attempt_id=attempt,
                                   body=body, status="RECEIVED", work=work)
        return None

if mode == "sever":
    q.enqueue(meta["source"], meta["message"], meta["spans"])
q.pump(Offline())
"""
        def step(mode, count, expected_state):
            p = subprocess.run(["/usr/bin/python3", "-I", "-B", "-S", "-c", send_script],
                               env=self.env, cwd=self.home, input=canonical(dict(request, mode=mode)),
                               timeout=30, capture_output=True)
            self.assertEqual(p.returncode, 73 if mode == "sever" else 0)
            self.assertFalse(p.stdout or p.stderr)
            self.assertEqual(len(list(self.home.glob("sent-*"))), count)
            current = self.qstatus()
            self.assertEqual(current["state"], expected_state)
            return current

        initial = step("sever", 1, "sending")
        self.assertEqual(step("wait", 1, "sending")["attempt_id"], initial["attempt_id"])
        self.assertEqual(step("read", 1, "running")["attempt_id"], initial["attempt_id"])
        step("wait", 1, "running")
        step("read", 2, "running")
        self.assertEqual(step("read", 2, "ready")["pending"], 0)
        expected = [first.encode(), second.encode()]
        for n, body in enumerate(expected):
            self.assertEqual((self.home / f"sent-{n}").read_bytes().split(b"\n", 1)[1], body)


def png(*, note=False, phase=0):
    """Tiny synthetic opaque progress indicator; never read assets from the user's machine."""
    def chunk(kind, payload):
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))
    color = bytes((62 + phase, 128, 180))
    rows = b"".join(b"\0" + (color * 64 if n < 36 else b"\xfc\xfc\xfc" * 64) for n in range(48))
    chunks = [chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 48, 8, 2, 0, 0, 0))]
    if note:
        chunks.append(chunk(b"tEXt", b"Comment\0not approved for publication"))
    return b"\x89PNG\r\n\x1a\n" + b"".join(chunks) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


@contextmanager
def unopened(paths):
    """Linux positive-control check: no OPEN or ACCESS of fixture-only private files.

    Hash comparison alone cannot prove that a worker artifact was never even read.
    The saved goal, not watched here, is legitimately hashed to confirm the binding.
    """
    if not sys.platform.startswith("linux"):
        yield
        return
    libc = ctypes.CDLL(None, use_errno=True)
    fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
    if fd < 0:
        raise OSError(ctypes.get_errno(), "inotify unavailable")
    try:
        for f in paths:
            if libc.inotify_add_watch(fd, os.fsencode(f), 0x20 | 0x01) < 0:
                raise OSError(ctypes.get_errno(), "inotify watch unavailable")
        paths[0].read_bytes()  # known positive, drain before invoking the observer
        if not os.read(fd, 65536):
            raise AssertionError("no control event")
        yield
        try:
            event = os.read(fd, 65536)
        except BlockingIOError:
            event = b""
        if event:
            raise AssertionError("observer accessed a credential, claim, private input or submission")
    finally:
        os.close(fd)


class Watch(Sandbox):
    def base(self):
        return ["--state", self.t / "state", "--goal-id", self.ref["goal_id"],
                "--project-id", self.ref["project_id"]]

    def dot(self, previous=None):
        args = ["--previous", previous] if previous is not None else []
        report = self.call("ieh-dot0", "watch", *self.base(), *args, home=self.t / "home")
        self.assertRegex(report["update_sha256"], r"^[a-f0-9]{64}$")
        self.assertIs(report["changed"], previous != report["update_sha256"])
        self.assertEqual(report["status"], "observed")
        self.assertEqual([r["seat"] for r in report["seats"]], [6, 1, 2, 3, 4, 5])
        return report

    def collect(self, *seen, previous=None):
        # Exercise the public host adapter without a host, timer or chat.
        script = """\
import hashlib, json, sys
sys.path.insert(0, sys.argv[1])
from ieh_dot0 import collect
state, goal, project, prior, *sent = json.load(sys.stdin)
data, pictures = collect(state, goal, project, previous=prior, delivered_images=sent)
for name, content in pictures.items():
    if hashlib.sha256(content).hexdigest() != name:
        raise ValueError("unbound blob")
print(json.dumps(sorted(pictures)))
"""
        request = [str(self.t / "state"), self.ref["goal_id"], self.ref["project_id"], previous, *seen]
        p = subprocess.run(["/usr/bin/python3", "-I", "-B", "-S", "-c", script, BIN.parent / "server"],
                           capture_output=True, timeout=40, cwd=self.home, input=canonical(request),
                           env=dict(self.env, HOME=str(self.t / "home")))
        self.assertEqual(p.returncode, 0)
        self.assertFalse(p.stderr)
        return json.loads(p.stdout)

    def test_policy_does_not_spawn_or_install(self):
        before = snapshot(self.root)
        policy = self.call("ieh-dot0", "policy")
        self.assertEqual(policy["schema"], "ieh.dot0/v1")
        self.assertEqual(policy["status"], "policy")
        self.assertIs(policy["automatic_dispatch"], False)
        self.assertEqual(policy["worker_contacts"], 0)
        self.assertIs(policy["timer_installed"], False)
        for section, fields in (
            ("watch", dict(interval_seconds=300, read_only=True, enabled_by_default=True,
                           require_host_permission=True, on_change_only=True)),
            ("queue", dict(owner="root", verbatim=True, max_inflight=1)),
            ("restart", dict(explicit_only=True, fork_turns="none", preserve_goal=True)),
        ):
            for key, value in fields.items():
                self.assertEqual(policy[section][key], value)
        self.assertEqual(snapshot(self.root), before)

    def watch(self):
        r = self.call("ieh-watch0", "status", *self.base(), home=self.t / "home")
        self.assertEqual(r["schema"], "ieh.watch0/v1")
        self.assertEqual(r["status"], "observed")
        self.assertEqual(r["goal_status"], "ACTIVE")
        self.assertEqual(r["goal_epoch"], 1)
        self.assertEqual([i["seat"] for i in r["seats"]], [6, 1, 2, 3, 4, 5])
        rows = {i["seat"]: i for i in r["seats"]}
        for n in TEAM:
            self.assertEqual(rows[n]["operation_id"], self.ops[n])
            self.assertEqual(rows[n]["round"], 1)
            if n in (1, 3):
                self.assertRegex(rows[n]["version"], r"^[a-f0-9]{64}$")
        return rows

    def position(self, n, version):
        return ["--seat", n, "--operation", self.ops.get(n, "parent"), "--version", version]

    def publish(self, n, row, text, pic=None, *, author=None, safe=True, ok=True):
        author = author or n
        auth = (["--token-file", self.t / "workers" / str(author) / "grant"] if author != 6
                else ["--parent-key-file", self.t / "parent/key"])
        meta = {"summary": text}
        if pic is not None:
            meta["png_base64"] = base64.b64encode(pic).decode("ascii")
        where = [*self.base(), *self.position(n, row["version"] or digest("unstarted"))]
        stage = self.call("ieh-watch0", "register", *where, *auth, *(["--safe-for-owner"] if safe else []),
                          home=self.t / "home", data=meta, ok=ok)
        if not ok or n == 6:
            return stage
        self.assertEqual(stage["status"], "staged_for_parent6_review")
        return self.call("ieh-watch0", "release", *where, "--parent-key-file", self.t / "parent/key",
                         "--review-sha256", stage["draft_sha256"], "--safe-for-owner", home=self.t / "home")

    def picture(self, n, row, expected=None, *, changed=None):
        cmd = [BIN / "ieh-watch0", "image", *self.base(), *self.position(n, row["version"]),
               "--sha256", row["image"]["sha256"]]
        for arg, value in (changed or {}).items():
            cmd[cmd.index(arg) + 1] = value
        p = subprocess.run(list(map(str, cmd)), capture_output=True, input=b"", timeout=40,
                           cwd=self.home, env=dict(self.env, HOME=str(self.t / "home")))
        self.assertFalse(any(w.encode() in p.stderr for w in self.banned))
        if expected is None:
            self.assertGreater(p.returncode, 0)
            self.assertEqual(p.stdout, b"")
        else:
            self.assertFalse(p.stderr)
            self.assertEqual(p.returncode, 0)
            self.assertEqual(p.stdout, expected)

    def test_owner_summary_and_stage_bytes_are_bound_and_read_only(self):
        self.mixed_work()
        rows = self.watch()
        title = "海边步道的第一版，正在检查水面。"
        admin = "五项任务已经分工，已核完一项。"
        self.assertNotEqual(rows[1]["status"], rows[2]["status"])
        self.assertNotEqual(rows[3]["status"], rows[4]["status"])
        self.assertFalse(rows[1]["image"])
        self.publish(1, rows[1], title, png(), author=2, ok=False)
        self.publish(1, rows[1], title, png(), safe=False, ok=False)
        self.publish(1, rows[1], title, png(note=True), ok=False)
        self.publish(1, rows[1], title, png()[:-4], ok=False)
        self.publish(2, rows[2], title, png(), ok=False)  # claimed but not started
        self.publish(4, rows[4], title, png(), ok=False)
        rows = self.watch()
        self.assertFalse(rows[1]["image"])
        self.publish(1, rows[1], title, png())
        self.publish(6, self.watch()[6], admin, png(phase=2))

        bodies = list((self.t / "state").glob("*-artifacts/*.json"))
        self.assertEqual(len(bodies), 1)
        sensitive = [self.answer, self.goal, self.rules, self.t / "parent/key", *bodies,
                     *(self.t / "workers").glob("*/grant"), *(self.t / "workers").glob("*/grant.claim")]
        before = snapshot(self.prefix)
        with unopened(sensitive):
            current = self.watch()
            dot = self.dot()
            self.assertEqual(dot["seats"][1]["summary"], title)
            self.assertEqual(dot["seats"][1]["image"]["sha256"], digest(png()))
            self.assertFalse(self.dot(dot["update_sha256"])["changed"])
            self.assertEqual(self.collect(), sorted([digest(png()), digest(png(phase=2))]))
            self.assertEqual(self.collect(digest(png())), [digest(png(phase=2))])
            self.assertEqual(self.collect(previous=dot["update_sha256"]), [])
            for n, text, pic in ((1, title, png()), (6, admin, png(phase=2))):
                self.assertEqual(current[n]["summary"], text)
                self.assertEqual(current[n]["image"]["sha256"], digest(pic))
                self.picture(n, current[n], pic)
            for changed in ({"--sha256": digest(png(phase=3))}, {"--operation": self.ops[2]},
                            {"--version": current[3]["version"]}, {"--seat": 2},
                            {"--goal-id": digest("bad goal")}, {"--project-id": digest("bad project")}):
                self.picture(1, current[1], changed=changed)
            self.watch()
        self.assertEqual(snapshot(self.prefix), before)
        self.check_mixed()
        # Replace picture, drop picture, check stale handles after each revision.
        self.publish(1, current[1], title, png(phase=4))
        self.picture(1, current[1])
        self.assertTrue(self.dot(dot["update_sha256"])["changed"])
        changed = self.watch()
        self.picture(1, changed[1], png(phase=4))
        self.publish(1, changed[1], title)
        self.picture(1, changed[1])
        self.assertFalse(self.watch()[1]["image"])
        current = self.watch()
        self.publish(6, current[6], admin)
        fresh = self.watch()
        self.assertNotEqual(current[6]["version"], fresh[6]["version"])
        self.picture(6, current[6])
        self.publish(6, current[6], admin, png(), ok=False)
        # A paused Goal is not evidence to reprioritize, restart or deliver a stage.
        self.external(0, "pause")
        inactive = self.call("ieh-watch0", "status", *self.base(), home=self.t / "home")
        self.assertEqual(inactive["goal_status"], "PAUSED")
        self.assertTrue(all(r["status"] != "working" and not r["image"] for r in inactive["seats"]))
        self.assertEqual(self.collect(), [])
        self.call("ieh-restart", "prepare", "--workspace", self.ws, "--connection-id", self.cid,
                  "--request-id", digest("paused goal"), "--owner-confirmed", ok=False)
        self.assertEqual(self.external(0, "status")["goal_status"], "PAUSED")


class Restart(Sandbox):
    """Run new parent and worker *commands*, never native host launches."""

    def restart(self, action, *args, ok=True, workspace=None):
        reply = self.call("ieh-restart", action, "--workspace", workspace or self.ws,
                          *args, ok=ok, private_ok=True)
        self.assertNotIn(self.secret, json.dumps(reply))
        if ok:
            for key in ("native_host_connected", "automatic_dispatch", "model_verified",
                        "inherited_conversation", "cancellation_requested", "task_authorized"):
                self.assertIs(reply[key], False, key)
            self.assertEqual(reply["new_agents_spawned_by_command"], 0)
        return reply

    def prepare(self, ok=True, confirm=True, cid=None):
        return self.restart("prepare", "--connection-id", cid or self.cid, "--request-id", self.rid,
                            *(["--owner-confirmed"] if confirm else []), ok=ok)

    def verify_sessions(self, plan):
        self.next_ws = Path(plan["next_workspace"])
        self.next_id = plan["next_connection_id"]
        self.assertEqual(self.next_ws.parent, self.ws.parent)
        self.assertNotEqual(self.next_ws, self.ws)
        self.assertNotEqual(self.next_id, self.cid)
        self.assertEqual([r["seat"] for r in plan["seats"]], [6, 1, 2, 3, 4, 5])
        self.new_agents = {r["seat"]: r["session"] for r in plan["seats"]}
        self.assertEqual(len(set(self.new_agents.values())), 6)
        old_agents = set(TEAM.values()) | {PARENT}
        for row in plan["seats"]:
            parent = "root" if row["seat"] == 6 else self.new_agents[6]
            self.assertEqual(row["parent"], parent)
            self.assertEqual(row["session"], parent + "/" + row["task_name"])
            self.assertNotIn(row["session"], old_agents)
            self.assertEqual(row["model"], MODEL)
            self.assertEqual(row["reasoning_effort"], EFFORT)
            self.assertEqual(row["fork_turns"], "none")

    def launch(self, seat, caller, *, ok=True):
        return self.restart("launch", "--request-id", self.rid, "--seat", seat,
                            "--caller", caller, ok=ok)

    def link_replacements(self):
        def link(action, *args):
            d = self.call("ieh-connect", action, "--workspace", self.next_ws, *args, private_ok=True)
            self.assertEqual(d["connection_id"], self.next_id)
            return d

        self.launch(6, PARENT, ok=False)
        self.launch(1, self.new_agents[6], ok=False)
        self.assertIs(self.launch(6, "root")["granted"], True)
        self.assertIs(self.launch(6, "root")["granted"], False)
        link("parent", "--agent", self.new_agents[6])
        for n in TEAM:
            self.launch(n, "root", ok=False)
            self.assertIs(self.launch(n, self.new_agents[6])["granted"], True)
            self.assertIs(self.launch(n, self.new_agents[6])["granted"], False)
            link("parent", "--agent", self.new_agents[6], "--worker", f"{n}={self.new_agents[n]}")
            link("join", "--seat", n, "--parent", self.new_agents[6], "--agent", self.new_agents[n])
            self.assertIs(self.launch(n, self.new_agents[6])["granted"], False)
        checked = link("verify")
        self.assertEqual(checked["status"], "external_verified")
        self.assertEqual(checked["external_verified_count"], 6)
        self.assertIs(checked["accepted_evidence_verified"], True)

    def witness(self, plan):
        return {"schema": "ieh.restart-host/v1", "request_id": self.rid, "connection_id": self.next_id,
                "seats": [dict(r, started=True, host_receipt_sha256=digest("local/" + r["session"]))
                          for r in plan["seats"]]}

    def commit(self, file, ok=True):
        return self.restart("commit", "--request-id", self.rid, "--receipts", file, ok=ok)

    def continuity(self, previous, new=False):
        d = self.external(0, "status")
        self.assertEqual(d["goal_id"], self.ref["goal_id"])
        self.assertEqual(d["project_id"], self.ref["project_id"])
        self.assertEqual(d["goal_status"], "ACTIVE")
        self.assertEqual(d["goal_epoch"], 1)
        found = {r["seat"]: r["operation"] for r in d["workers"]}
        self.assertEqual(set(found), set(TEAM))
        for n, old in previous.items():
            for field in ("operation_id", "round", "dispatch_state", "goal_epoch", "status"):
                self.assertEqual(found[n][field], old[field], field)
        if new:
            self.assertEqual(found[3]["status"], "SUCCEEDED")
            expected = [n for n, op in previous.items() if op["dispatch_state"] == "UNCLAIMED"]
            self.assertEqual(self.reconcile()["pending_seats"], sorted(expected))
            # No need to resubmit the completed seat, or reissue any operation.
            checked = self.external(3, "result", "--operation", self.ops[3], "--round", 1, "--artifacts")
            self.assertEqual(checked["submission"], json.loads(self.answer.read_bytes()))

    def test_restart_rejects_inflight_and_switches_only_same_verified_goal(self):
        self.connect()
        self.register()
        self.rid = digest("synthetic owner restart")
        self.prepare(ok=False, confirm=False)
        self.prepare(ok=False, cid=digest("different connection"))
        self.claim_one(3)
        self.prepare(ok=False)
        self.start_one(3)
        self.prepare(ok=False)
        self.finish_one(3)
        before = self.external(0, "status")
        previous = {r["seat"]: r["operation"] for r in before["workers"]}
        plan = self.prepare()
        self.verify_sessions(plan)
        repeated = self.prepare()
        for key in ("next_workspace", "next_connection_id", "seats"):
            self.assertEqual(repeated[key], plan[key])
        self.continuity(previous)
        before_check = snapshot(self.prefix)
        self.restart("status")
        self.assertEqual(snapshot(self.prefix), before_check)

        receipt = self.witness(plan)
        valid = private(self.files / "local-host.json", receipt)
        # A well-shaped host statement cannot replace six authorized connection results.
        self.commit(valid, ok=False)
        self.continuity(previous)
        self.link_replacements()
        self.assertEqual(self.next_ws.parent, self.prefix)
        rows = receipt["seats"]
        for i, change in enumerate((
            dict(parent=PARENT), dict(model="wrong-model"), dict(reasoning_effort="low"),
            dict(session=TEAM[1]), dict(fork_turns="all"), dict(started=False),
            dict(host_receipt_sha256=rows[0]["host_receipt_sha256"]),
        )):
            changed = [rows[0], dict(rows[1], **change), *rows[2:]]
            self.commit(private(self.files / f"altered-{i}", dict(receipt, seats=changed)), ok=False)
        self.commit(private(self.files / "missing-seat", dict(receipt, seats=rows[:-1])), ok=False)
        self.commit(private(self.files / "wrong-restart", dict(receipt, request_id=digest("old"))), ok=False)
        self.commit(private(self.files / "stale", dict(receipt, connection_id=self.cid)), ok=False)
        visible = private(self.files / "readable-by-others", receipt)
        visible.chmod(0o644)
        self.commit(visible, ok=False)
        self.continuity(previous)

        # An old-epoch participant can settle while the replacement is being checked.
        # A live claim, and then a changed checkpoint, must both block the stale handoff.
        self.claim_one(2)
        self.commit(valid, ok=False)
        self.start_one(2)
        self.restart("refresh", "--request-id", self.rid, "--owner-confirmed", ok=False)
        self.finish_one(2)
        self.commit(valid, ok=False)
        self.restart("refresh", "--request-id", self.rid, ok=False)
        checkpoint = self.restart("refresh", "--request-id", self.rid, "--owner-confirmed")
        self.assertEqual(checkpoint["goal"]["resume_seats"], [1, 4, 5])
        self.assertEqual(checkpoint["goal"]["preserve_seats"], [2, 3])
        self.assertEqual(checkpoint["seats"], plan["seats"])
        now = self.external(0, "status")
        previous = {r["seat"]: r["operation"] for r in now["workers"]}
        self.assertEqual({n: op["operation_id"] for n, op in previous.items()}, self.ops)
        self.assertEqual(self.commit(valid)["status"], "committed")
        self.suffix = "." + self.next_id
        self.continuity(previous, new=True)
        self.commit(valid)
        self.continuity(previous, new=True)
        self.external(0, "status", stale=True, ok=False)
        self.external(1, "claim", "--expect-operation", self.ops[1], stale=True, ok=False)
        self.open_goal(ok=False)
        self.continuity(previous, new=True)
        reopened = self.open_goal(workspace=self.next_ws, parent=self.new_agents[6], cid=self.next_id)
        self.assertEqual(reopened["status"], "goal_reconciled")
        self.assertEqual(reopened["transfer_generation"], 1)
        self.assertEqual({r["seat"]: r["operation_id"] for r in reopened["workers"]}, self.ops)
        self.assertIs(reopened["prior_operations_preserved"], True)
        self.assertIs(reopened["redispatch_authorized"], False)
        for n in (1, 4, 5):
            self.claim_one(n)
            self.start_one(n)
            self.finish_one(n)
        pending = self.reconcile()
        self.assertTrue(pending["parent_acceptance_ready"])
        accepted = self.accept(pending)
        self.assertEqual(accepted["goal_id"], self.ref["goal_id"])
        self.assertEqual(accepted["project_id"], self.ref["project_id"])
        self.assertEqual(accepted["goal_status"], "ACCEPTED")
        self.assertEqual(accepted["goal_epoch"], 2)

        # Re-reading this request after actual acceptance must not offer stale pending work.
        closed = self.restart("status", workspace=self.next_ws)
        self.assertEqual(closed["status"], "committed")
        self.assertFalse(closed["granted"])
        self.assertFalse(closed["resume_after_host_reconciliation"])
        if closed.get("goal") is not None:
            self.assertEqual(closed["goal"]["goal_status"], "ACCEPTED")
            self.assertEqual(closed["goal"]["goal_epoch"], 2)
            self.assertFalse(closed["goal"]["pending"])
        self.assertFalse(self.commit(valid)["resume_after_host_reconciliation"])


if __name__ == "__main__":
    unittest.main()
