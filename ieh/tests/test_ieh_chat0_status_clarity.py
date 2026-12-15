"""Independent tests of the actual local external status CLI and stdio MCP.

Everything here is anonymous, isolated state. An established receipt ages by
the real wall clock; neither a mocked display clock nor edited history is used.
"""
import contextlib
import ctypes
import json
import os
from pathlib import Path
import secrets
import select
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ieh_goal_recover import readonly_fingerprint
from test_parent6_chat0 import real_now
from test_parent6_status import Ledger


ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server"
sys.path.insert(0, str(SERVER))
from ieh_parent6_status import EVIDENCE_TTL_MS

DB_NAME = "ieh-parent6-external.sqlite3"
TOOL = "ieh_chat0_status"
CATALOG = {"ieh_goal_status", "ieh_goal_evidence", "ieh_host_status", "ieh_plan_preview", TOOL}
DEFAULT = "当前目标的工位进度无法确认。"
OTHER = "ce" * 32
ACTIVE = "ACTIVE"
MOCK_TEXT = "anonymous-only same-scope local status readability"
MOCK_REPLY = "private-anonymous-reply-should-not-surface"
MOCK_ARTIFACT = "verified-private-anonymous-artifact"
MCP = [sys.executable, "-I", "-B", str(SERVER / "ieh_main.py"), "mcp-stdio"]
CHAT0_SCHEMA = "ieh.parent6-chat0/v1"


def private(path, content):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as sink:
        sink.write(content if type(content) is str else json.dumps(content))
    return path


def seat(frame, n):
    return next(row for row in frame["seats"] if row["seat"] == n)


class RealExternalStatusClarity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="ieh-anon-chat0-clarity-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "home"
        self.state = self.root / "external"
        self.capabilities = self.root / "capabilities"
        for path in (self.home, self.state, self.capabilities):
            path.mkdir(mode=0o700)
        self.env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
        self.secret = secrets.token_hex(32)
        self.key = private(self.capabilities / "fixture-local-parent.key", self.secret + "\n")
        rules = private(self.root / "anonymous-rules.json", {
            "schema": "ieh.parent6-external-rules/v1",
            "artifacts": ["proof.txt"],
            "checks": [{"id": "fixed-proof", "artifact": "proof.txt", "kind": "text-contains", "value": MOCK_ARTIFACT}],
        })
        self.goal = self.bin("ieh-goal", MOCK_TEXT)["goal_text_sha256"]
        setup = self.owner("setup", "--rules", rules)
        self.assertEqual(setup["status"], "setup_ready", setup)
        self.assertEqual(setup["goal_id"], self.goal)
        self.project_id = setup["project_id"]

    def run_cli(self, argv, *, expected=0, env=None, input=None):
        p = subprocess.run([str(v) for v in argv], cwd=self.home, env=dict(self.env, **(env or {})),
                           input=input, capture_output=True, text=True, timeout=8)
        self.assertEqual(p.returncode, expected, (Path(p.args[0]).name, p.stdout, p.stderr))
        return p

    def bin(self, name, *parts, env=None, input=None):
        return json.loads(self.run_cli([ROOT / "bin" / name, *parts], env=env, input=input).stdout)

    def external(self, *parts, input=None):
        return self.bin("ieh-parent6-external", "--state", self.state, *parts, input=input)

    def owner(self, *parts):
        return self.external("--parent-key-file", self.key, *parts)

    def assign(self, n):
        grant = self.capabilities / ("fixture-worker-%d.grant" % n)
        issued = self.owner("assign", "--seat", n, "--worker", "anonymous-worker-%d" % n,
                            "--binding", "anonymous-binding-%d" % n, "--token-out", grant)
        self.assertEqual(issued["status"], "worker_granted", issued)
        return grant

    def claim(self, grant):
        data = self.external("--token-file", grant, "claim")
        self.assertEqual(data["status"], "claimed", data)
        return data["request"]["operation_id"]

    def start(self, grant, op=None):
        op = self.claim(grant) if op is None else op
        data = self.external("--token-file", grant, "started", "--operation", op)
        self.assertEqual((data["status"], data["operation"]["operation_id"]), ("started", op))
        return op

    def settle(self, grant, op, *, met=True):
        data = self.external("--token-file", grant, "submit", "--operation", op, "--result", "-",
                             input=json.dumps({"reply": MOCK_REPLY,
                                               "artifacts": {"proof.txt": MOCK_ARTIFACT if met else "no proof yet"}}))
        self.assertEqual((data["operation"]["operation_id"], data["verdict"]),
                         (op, "MET" if met else "UNMET"))
        self.assertIsNone(data["next_operation"])
        if met:
            return None
        self.assertTrue(data["needs_parent_review"])
        n = json.loads(grant.read_bytes())["seat"]
        return self.owner("offer","--seat",n,"--after",op,"--review-verdict-sha256",
                          data["verdict_evidence_sha256"])["operation"]

    def raw(self, *, path=None, project=None, goal=None, env=None):
        p = self.run_cli([sys.executable, "-I", "-B", SERVER / "ieh_parent6_external_status.py",
                          "--state", self.state if path is None else path,
                          "--project-id", self.project_id if project is None else project,
                          "--goal-id", self.goal if goal is None else goal], env=env)
        return json.loads(p.stdout)

    def chat(self, *, path=None, project=None, goal=None, include_external=True, env=None):
        cmd = ["--text", "0 进度", "--goal-id", self.goal if goal is None else goal]
        if include_external:
            cmd.extend(("--external-state", self.state if path is None else path,
                        "--external-project-id", self.project_id if project is None else project))
        return self.assert_reply(self.bin("ieh-chat0", *cmd, env=env))

    def mcp_env(self, *, path=None, project=None, goal=None, env=None):
        return {
            **(env or {}),
            "IEH_CHAT0_EXTERNAL_STATE": str(self.state if path is None else path),
            "IEH_CHAT0_EXTERNAL_PROJECT_ID": self.project_id if project is None else project,
            "IEH_CHAT0_GOAL_ID": self.goal if goal is None else goal,
        }

    @contextlib.contextmanager
    def mcp(self, selected):
        """Use one real MCP process for as many requests as the case requires."""
        proc = subprocess.Popen(MCP, cwd=self.home, env=dict(self.env, **selected),
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        request_id = 0

        def rpc(method, params=None, *, notification=False):
            nonlocal request_id
            frame = {"jsonrpc": "2.0", "method": method}
            if not notification:
                request_id += 1
                frame["id"] = request_id
            if params is not None:
                frame["params"] = params
            proc.stdin.write(json.dumps(frame).encode("ascii") + b"\n")
            proc.stdin.flush()
            if notification:
                return None
            self.assertTrue(select.select([proc.stdout], [], [], 6)[0], "MCP reply did not arrive")
            raw = proc.stdout.readline(200_000)
            self.assertTrue(raw, "MCP stopped before replying")
            result = json.loads(raw)
            self.assertEqual((result["jsonrpc"], result["id"]), ("2.0", request_id))
            return result

        try:
            hello = rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                      "clientInfo": {"name": "independent-anonymous-status-qa", "version": "1"}})
            self.assertEqual(hello["result"]["protocolVersion"], "2025-11-25")
            rpc("notifications/initialized", notification=True)
            yield rpc
        finally:
            # A stdio close affects only the reader we own, never a worker.
            proc.stdin.close()
            try:
                proc.wait(timeout=6)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=4)
            finally:
                proc.stdout.close()
                proc.stderr.close()

    def assert_reply(self, data):
        self.assertEqual(set(data), {"schema", "addressed", "actor", "kind", "summary"})
        self.assertEqual((data["schema"], data["addressed"], data["actor"], data["kind"]),
                         (CHAT0_SCHEMA, True, "dot_chat", "progress"))
        self.assert_no_private(data)
        self.assertNotIn(self.goal, json.dumps(data))
        return data

    def mcp_status(self, rpc):
        reply = rpc("tools/call", {"name": TOOL, "arguments": {}})
        self.assertIs(reply["result"]["isError"], False)
        content = reply["result"]["content"]
        self.assertEqual(len(content), 1)
        self.assertEqual(content[0]["type"], "text")
        return self.assert_reply(json.loads(content[0]["text"]))

    def assert_catalog(self, rpc):
        output = rpc("tools/list")["result"]["tools"]
        self.assertEqual({tool["name"] for tool in output}, CATALOG)
        self.assertTrue(all(tool["annotations"]["readOnlyHint"] is True for tool in output))
        reader = next(tool for tool in output if tool["name"] == TOOL)
        self.assertEqual(reader["inputSchema"],
                         {"type": "object", "properties": {}, "additionalProperties": False})

    def assert_no_private(self, payload, *, operations=()):
        exposed = json.dumps(payload, ensure_ascii=False)
        for value in (self.secret, self.project_id, str(self.root), MOCK_TEXT, MOCK_REPLY, MOCK_ARTIFACT,
                      "anonymous-binding", "fixture-worker", "worker_grant", "claim_ticket", *operations):
            self.assertNotIn(value, exposed)

    def assert_context(self, frame, availability, phase=None):
        self.assertEqual(frame["external_context"], {"availability": availability, "goal_phase": phase})

    def assert_no_live_or_history(self, frame):
        for row in frame["seats"]:
            self.assertEqual((row["status"], row["receipt"], row["valid_until_ms"], row["started_at_ms"]),
                             ("unknown", None, None, None))
            self.assertIsNone(row.get("historical"))

    @contextlib.contextmanager
    def no_capability_opens(self, paths):
        """Linux file-open canaries; tests only paths in their anonymous roots."""
        libc = ctypes.CDLL(None, use_errno=True)
        if not hasattr(libc, "inotify_init1"):
            yield
            return
        canary = private(self.root / ("open-probe-" + secrets.token_hex(4)), "local anonymous event")
        fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        self.assertGreaterEqual(fd, 0, ctypes.get_errno())
        try:
            for path in (*paths, canary):
                self.assertGreaterEqual(libc.inotify_add_watch(fd, os.fsencode(path), 0x20),
                                        0, ctypes.get_errno())  # IN_OPEN
            canary.read_bytes()
            self.assertTrue(os.read(fd, 65536), "positive file-open control didn't fire")
            yield
            with self.assertRaises(BlockingIOError):
                os.read(fd, 65536)
        finally:
            os.close(fd)

    def wait_real_expiry(self, *stamps):
        deadline = time.monotonic() + EVIDENCE_TTL_MS / 1000.0 + 4.0
        target = max(stamps) + EVIDENCE_TTL_MS + 35
        while time.time_ns() // 1_000_000 < target:
            self.assertLess(time.monotonic(), deadline, "fixture clock failed to reach a real TTL")
            time.sleep(0.04)

    def test_real_same_mcp_connection_now_old_then_mixed_and_never_refresh_ttl(self):
        grants = {n: self.assign(n) for n in range(1, 6)}
        operations = {n: self.start(g) for n, g in grants.items()}
        second = self.settle(grants[2], operations[2], met=False)
        self.assertEqual(second["round"], 2)
        operations[2] = self.start(grants[2])
        self.assertEqual(operations[2], second["operation_id"])
        self.assertIsNone(self.settle(grants[2], operations[2]))
        expected = {}
        with self.mcp(self.mcp_env()) as rpc:
            self.assert_catalog(rpc)
            before = readonly_fingerprint(self.home, self.state, self.capabilities)
            with self.no_capability_opens(sorted(self.capabilities.iterdir())):
                fresh = self.raw()
                self.assert_context(fresh, "available", ACTIVE)
                for n in range(1, 6):
                    row = seat(fresh, n)
                    kind = "SUCCEEDED" if n == 2 else "STARTED"
                    expected[n] = {"kind": kind, "round": "2" if n == 2 else "1",
                                   "at_ms": row["receipt"]["at_ms"]}
                    self.assertEqual((row["status"], row["receipt"]["kind"], row["receipt"]["round"]),
                                     ("idle" if n == 2 else "working", kind, expected[n]["round"]))
                    self.assertIsNone(row.get("historical"))
                self.assertIn("1 号工作中", self.mcp_status(rpc)["summary"])
                self.wait_real_expiry(*(proof["at_ms"] for proof in expected.values()))
                first, second = self.raw(), self.raw()
                for raw in (first, second):
                    self.assert_context(raw, "available", ACTIVE)
                    self.assert_no_private(raw, operations=tuple(operations.values()))
                    self.assertIsNone(seat(raw, 6).get("historical"))
                    for n in range(1, 6):
                        row = seat(raw, n)
                        self.assertEqual((row["status"], row["reason"], row["receipt"],
                                          row["valid_until_ms"], row["started_at_ms"]),
                                         ("unknown", "expired", None, None, None))
                        self.assertEqual(row["historical"], expected[n])
                expired = self.chat()
                self.assertEqual(expired, self.mcp_status(rpc))
                self.assertEqual(expired, self.mcp_status(rpc))
                self.assertRegex(expired["summary"], r"已接入.*没有新鲜回执")
                self.assertIn("历史回执", expired["summary"])
                self.assertRegex(expired["summary"], r"1\s*号.*?第\s*1\s*轮.*?曾开工")
                self.assertRegex(expired["summary"], r"2\s*号.*?第\s*2\s*轮.*?已完成")
                self.assertNotIn("工作中", expired["summary"])
            self.assertEqual(before, readonly_fingerprint(self.home, self.state, self.capabilities))

            successor = self.settle(grants[3], operations[3], met=False)
            live = self.start(grants[3])
            self.assertEqual(live, successor["operation_id"])
            before_mixed = readonly_fingerprint(self.home, self.state, self.capabilities)
            frame = self.raw()
            self.assert_context(frame, "available", ACTIVE)
            self.assertEqual(seat(frame, 1)["historical"], expected[1])
            self.assertEqual(seat(frame, 2)["historical"], expected[2])
            row = seat(frame, 3)
            self.assertEqual((row["status"], row["receipt"]["kind"], row["receipt"]["round"]),
                             ("working", "STARTED", "2"))
            self.assertIsNone(row.get("historical"))
            self.assertLessEqual(row["valid_until_ms"], row["receipt"]["at_ms"] + EVIDENCE_TTL_MS)
            mixed = self.chat()
            self.assertEqual(mixed, self.mcp_status(rpc))
            self.assertIn("3 号工作中", mixed["summary"])
            self.assertIn("历史回执", mixed["summary"])
            self.assertNotIn("1 号工作中", mixed["summary"])
            self.assertNotIn("2 号空闲", mixed["summary"])
            self.assertEqual(before_mixed, readonly_fingerprint(self.home, self.state, self.capabilities))

            self.owner("revoke", "--seat", 4)
            revoked = self.raw()
            self.assert_context(revoked, "available", ACTIVE)
            self.assertIsNone(seat(revoked, 4).get("historical"))
            self.assertIsNone(seat(revoked, 4)["receipt"])
            self.assertEqual(seat(revoked, 1)["historical"], expected[1])
            self.assertEqual(self.owner("pause")["goal_status"], "PAUSED")
            paused = self.raw()
            self.assert_context(paused, "available", "PAUSED")
            self.assert_no_live_or_history(paused)
            self.assertEqual(self.owner("resume")["goal_status"], ACTIVE)
            next_epoch = self.raw()
            self.assert_context(next_epoch, "available", ACTIVE)
            self.assert_no_live_or_history(next_epoch)

    def test_healthy_connected_without_started_does_not_look_unmounted(self):
        grant = self.assign(3)
        before_claim = self.raw()
        self.assert_context(before_claim, "available", ACTIVE)
        self.assert_no_live_or_history(before_claim)
        self.claim(grant)  # claimed, not started
        frozen = readonly_fingerprint(self.home, self.state, self.capabilities)
        idle = self.raw()
        self.assert_context(idle, "available", ACTIVE)
        self.assert_no_live_or_history(idle)
        connected = self.chat()
        self.assertRegex(connected["summary"], r"已接入.*没有新鲜回执")
        self.assertNotIn("工作中", connected["summary"])
        self.assertNotIn("历史回执", connected["summary"])
        with self.mcp(self.mcp_env()) as rpc:
            self.assertEqual(connected, self.mcp_status(rpc))
        self.assertEqual(frozen, readonly_fingerprint(self.home, self.state, self.capabilities))

    def test_unavailable_and_unverified_never_fall_back_to_another_real_scope(self):
        grant = self.assign(3)
        self.start(grant)
        legacy_path = self.root / "separate-legacy-fixture.sqlite"
        legacy = Ledger(legacy_path, clock=real_now, goal=self.goal)
        legacy.emit(legacy.round(6), "STARTED", 1)
        legacy_env = {"IEH_CHAT0_STATUS_DB": str(legacy_path), "IEH_CHAT0_GOAL_ID": self.goal}
        with self.mcp(legacy_env) as rpc:
            self.assertIn("6 号工作中", self.mcp_status(rpc)["summary"])

        other_home = self.root / "another-anonymous-home"
        other_home.mkdir(mode=0o700)
        other_env = {"HOME": str(other_home)}
        another = self.bin("ieh-goal", "a different anonymous account Goal", env=other_env)
        self.assertNotEqual(another["goal_text_sha256"], self.goal)
        copied = self.root / "copied"
        shutil.copytree(self.state, copied)
        link = self.root / "linked"
        link.symlink_to(self.state, target_is_directory=True)
        missing = self.root / "not-mounted"
        frozen = readonly_fingerprint(self.home, other_home, self.state, copied, self.capabilities, legacy_path)
        for selector, avail in (
            ({"path": missing}, "unavailable"),
            ({"path": ""}, "unavailable"),
            ({"path": "", "project": "illegally-formed"}, "unverified"),
            ({"path": missing, "goal": OTHER}, "unverified"),
            ({"path": copied}, "unverified"),
            ({"path": link}, "unverified"),
            ({"path": "non-absolute-state"}, "unverified"),
            ({"project": OTHER}, "unverified"),
            ({"project": "illegally-formed"}, "unverified"),
            ({"goal": OTHER}, "unverified"),
            ({"env": other_env}, "unverified"),
        ):
            with self.subTest(selector=selector), self.no_capability_opens([
                legacy_path, self.state / DB_NAME, copied / DB_NAME,
            ]):
                self.assert_context(self.raw(**selector), avail)
                self.assert_no_live_or_history(self.raw(**selector))
                answer = self.chat(**selector)
                config = {**selector, "env": {**legacy_env, **selector.get("env", {})}}
                with self.mcp(self.mcp_env(**config)) as rpc:
                    self.assertEqual(answer, self.mcp_status(rpc))
                    rejected = rpc("tools/call", {
                        "name": TOOL, "arguments": {"goal_id": self.goal, "authority": self.secret},
                    })
                    self.assertEqual(rejected["error"]["code"], -32602)
                self.assertNotIn("6 号工作中", answer["summary"])
                self.assertNotIn("外置状态已接入", answer["summary"])
                self.assertNotIn("历史回执", answer["summary"])
                if avail == "unavailable":
                    self.assertRegex(answer["summary"], r"(读不到|未挂载|未接入).*(外置状态源|工位状态)")
                else:
                    self.assertEqual(answer["summary"], DEFAULT)
        self.assertEqual(frozen, readonly_fingerprint(self.home, other_home, self.state, copied,
                                                      self.capabilities, legacy_path))
        self.assertFalse(missing.exists())

        # Valid enrolled directory with the actual external ledger not mounted.
        db = self.state / DB_NAME
        offline = self.root / "withheld-fixture-db.sqlite"
        db.rename(offline)
        absent_before = readonly_fingerprint(self.state, offline)
        self.assert_context(self.raw(), "unavailable")
        with self.mcp(self.mcp_env()) as rpc:
            self.assertEqual(self.chat(), self.mcp_status(rpc))
            self.assertRegex(self.mcp_status(rpc)["summary"], r"(读不到|未挂载|未接入).*(外置状态源|工位状态)")
        self.assertFalse(db.exists())
        self.assertEqual(absent_before, readonly_fingerprint(self.state, offline))

        private(db, "not an anonymous IEH database")
        corrupt_before = readonly_fingerprint(self.state, offline)
        broken = self.raw()
        self.assert_context(broken, "unverified")
        self.assert_no_live_or_history(broken)
        with self.mcp(self.mcp_env()) as rpc:
            self.assertEqual(self.mcp_status(rpc), self.chat())
            self.assertEqual(self.mcp_status(rpc)["summary"], DEFAULT)
        self.assertEqual(corrupt_before, readonly_fingerprint(self.state, offline))

    def test_actual_goal_control_phases_visible_not_worker_liveness(self):
        grant = self.assign(1)
        self.start(grant)
        for action, phase, words in (("pause", "PAUSED", "暂停"), ("cancel", "CANCELLED", "取消")):
            self.assertEqual(self.owner(action)["goal_status"], phase)
            frame = self.raw()
            self.assert_context(frame, "available", phase)
            self.assert_no_live_or_history(frame)
            textual = self.chat()
            self.assertIn(words, textual["summary"])
            self.assertNotIn("工作中", textual["summary"])
            with self.mcp(self.mcp_env()) as rpc:
                self.assertEqual(textual, self.mcp_status(rpc))

    def test_verified_goal_acceptance_has_phase_not_a_live_claim(self):
        grant = self.assign(2)
        op = self.start(grant)
        self.settle(grant, op)
        accepted = self.owner("accept", "--seat", 2, "--operation", op)
        self.assertEqual(accepted["goal_status"], "ACCEPTED")
        frame = self.raw()
        self.assert_context(frame, "available", "ACCEPTED")
        self.assert_no_live_or_history(frame)
        answer = self.chat()
        self.assertIn("验收", answer["summary"])
        self.assertNotIn("工作中", answer["summary"])
        with self.mcp(self.mcp_env()) as rpc:
            self.assertEqual(answer, self.mcp_status(rpc))

    def test_default_legacy_mcp_and_nonprogress_stay_compatible(self):
        with self.mcp({}) as rpc:
            self.assert_catalog(rpc)
            self.assertEqual(self.mcp_status(rpc)["summary"], DEFAULT)
        self.assertEqual(self.chat(include_external=False)["summary"], DEFAULT)
        with self.no_capability_opens([self.state / DB_NAME, self.key]):
            ignored = self.bin("ieh-chat0", "--text", "0 请重新派工给3号然后查进度",
                               "--external-state", self.state, "--goal-id", self.goal,
                               "--external-project-id", self.project_id)
        self.assertEqual((ignored["kind"], ignored["actor"]), ("chat", "dot_chat"))


if __name__ == "__main__":
    previous = os.environ.get("IEH_QA_OUTER_NETNS")
    if previous:
        assert os.readlink("/proc/self/ns/net") != previous
        assert {line.split(":")[0].strip()
                for line in Path("/proc/self/net/dev").read_text().splitlines()[2:]} <= {"lo"}
    unittest.main()

