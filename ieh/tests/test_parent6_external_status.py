"""Chat0 external source acceptance: only this run's new, anonymous CLI state."""
from contextlib import redirect_stdout
from io import StringIO
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

IEH = Path(__file__).resolve().parents[1]
SERVER = IEH / "server"
sys.path.insert(0, str(SERVER))
from ieh_parent6_external_status import DB_NAME, EVIDENCE_TTL_MS, EXTERNAL_VIEW_SCHEMA, project_external_snapshot
import ieh_parent6_chat0 as chat0
from test_parent6_chat0 import real_now
from test_parent6_status import Ledger

GOAL = "d1" * 32
PROJECT = "ab" * 32
NOW = 1_800_000_000_000
OP = "29" * 16
PRIVATE_RECEIPT = "private-cross-session-id/key"
UNCONFIRMED = "当前目标的工位进度无法确认。"
EXTERNAL_NO_FRESH = "当前目标的外置状态已接入但没有新鲜回执，工位当前状态无法确认。"
EXTERNAL_UNAVAILABLE = "暂时读不到外置状态源，当前目标的工位进度无法确认。"
SOURCE = "external_pull"


def by_seat(frame, seat):
    return next(row for row in frame["seats"] if row["seat"] == seat)


def local_fixture():
    started = NOW - 50
    op = {
        "origin": SOURCE, "project_id": PROJECT, "goal_id": GOAL, "goal_text_sha256": GOAL,
        "seat": 4, "binding_id": "private-binding", "goal_epoch": 1, "round": 1, "operation_id": OP,
        "worker_generation": 1, "continuation_rule_sha256": "e6" * 32,
        "status": "STARTED", "authorization": "GRANTED", "dispatch_state": "ATTEMPTED",
        "authorized_at_ms": NOW - 200, "dispatch_attempted_at_ms": NOW - 100,
        "needs_reconciliation": False, "started_at_ms": started, "started_source": SOURCE,
        "started_receipt_id": PRIVATE_RECEIPT, "started_sequence": 1, "started_evidence_sha256": "f6" * 32,
        "last_observed_at_ms": started, "last_received_at_ms": NOW - 30, "last_source": SOURCE,
        "last_receipt_id": PRIVATE_RECEIPT, "last_sequence": 1, "last_evidence_sha256": "f6" * 32, "last_kind": "STARTED",
    }
    return {
        "schema": EXTERNAL_VIEW_SCHEMA, "goal_id": GOAL, "goal_text_sha256": GOAL, "project_id": PROJECT,
        "rules_sha256": "e6" * 32, "parent_seat": 6, "child_seats": [1, 2, 3, 4, 5], "goal_epoch": 1,
        "status": "ACTIVE", "origin": SOURCE, "workers": [{
            "seat": 4, "parent_seat": 6, "binding_id": op["binding_id"], "grant_status": "ACTIVE",
            "bound_at_ms": NOW - 300, "last_round": 1, "worker_generation": 1, "operation": op,
        }],
    }


class ProjectionTest(unittest.TestCase):
    def row(self, snapshot=None, **opts):
        return by_seat(project_external_snapshot(local_fixture() if snapshot is None else snapshot,
                                                 GOAL, project_id=PROJECT, now_ms=opts.pop("now_ms", NOW), **opts), 4)

    def test_only_current_external_start_visible(self):
        view = project_external_snapshot(local_fixture(), GOAL, project_id=PROJECT, now_ms=NOW)
        self.assertEqual([r["seat"] for r in view["seats"]], [6, 1, 2, 3, 4, 5])
        self.assertEqual(by_seat(view, 4)["status"], "working")
        self.assertEqual(by_seat(view, 6)["status"], "unknown")
        brief = chat0.route_chat0("0 进度", goal_id=GOAL, load_status=lambda _: view, now_ms=NOW)
        self.assertIn("4 号工作中（第 1 轮开工，外置回执）", brief["summary"])
        public = json.dumps(view, ensure_ascii=False)
        for private in (PROJECT, PRIVATE_RECEIPT, "private-binding", "receipt_id", "evidence_sha256"):
            self.assertNotIn(private, public)

    def test_claim_scope_grant_and_old_operations_never_masquerade_as_work(self):
        for changes in ({"status": "AUTHORIZED"}, {"needs_reconciliation": True}, {"origin": "host"},
                        {"last_source": "host"}, {"started_at_ms": None}, {"started_sequence": True},
                        {"goal_id": "11" * 32}, {"goal_epoch": 2}, {"round": 2}, {"binding_id": "wrong"},
                        {"project_id": "ca" * 32}, {"authorization": "REVOKED"}, {"worker_generation": 2},
                        {"continuation_rule_sha256": "c4" * 32},
                        {"dispatch_state": "UNCLAIMED"}, {"last_received_at_ms": NOW+1}):
            with self.subTest(changes=changes):
                raw = local_fixture()
                raw["workers"][0]["operation"].update(changes)
                self.assertEqual((self.row(raw)["status"], self.row(raw)["receipt"]), ("unknown", None))
        for grant in ("MISSING", "REVOKED"):
            raw = local_fixture()
            raw["workers"][0]["grant_status"] = grant
            self.assertEqual(self.row(raw)["status"], "unknown")

    def test_external_receipt_expires_and_disconnect_clears_visible_status(self):
        raw = local_fixture()
        observed = raw["workers"][0]["operation"]["last_observed_at_ms"]
        deadline = observed + EVIDENCE_TTL_MS
        self.assertEqual(self.row(raw, now_ms=deadline-1)["valid_until_ms"], deadline)
        self.assertEqual(self.row(raw, now_ms=deadline)["reason"], "expired")
        self.assertEqual(self.row(raw, source_online=False)["reason"], "offline")
        self.assertEqual(self.row(raw, offline_seats={4})["reason"], "offline")
        raw["goal_epoch"] = 2
        self.assertEqual(self.row(raw)["reason"], "scope_mismatch")


    def test_cli_nonprogress_has_no_external_io(self):
        with patch.object(chat0, "_read_external_current") as read:
            for message in ("0 你好", "0 先重新启动工位再汇报进度", "10 进度"):
                with redirect_stdout(StringIO()) as out:
                    chat0.main(["--text", message, "--goal-id", GOAL,
                                "--external-state", "/must-not-open", "--external-project-id", PROJECT])
                self.assertNotEqual(json.loads(out.getvalue())["kind"], "progress")
            read.assert_not_called()


class RealExternalTest(unittest.TestCase):
    def setUp(self):
        d = TemporaryDirectory(prefix="ieh-chat0-external-")
        self.addCleanup(d.cleanup)
        self.root = Path(d.name).resolve()
        self.home = self.root / "home"
        self.state = self.root / "state"
        for path in (self.home, self.state):
            path.mkdir(mode=0o700)
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.home), "LANG": "C.UTF-8"}
        self.parent_key = self.root / "anonymous-parent-key"
        self.worker_token = self.root / "anonymous-worker-grant"
        self.parent = secrets.token_hex(32)
        self.text = "匿名只读状态测试，完成两件工件且不打扰外置工位。"
        self.reply = "this synthetic result is not user-visible state"
        self.rules = self.root / "anonymous-rules.json"
        rules = {"schema": "ieh.parent6-external-rules/v1", "artifacts": ["intro.md"],
                 "checks": [{"id": "intro", "artifact": "intro.md", "kind": "text-contains", "value": "accepted"}]}
        self._write(self.parent_key, self.parent + "\n")
        self._write(self.rules, json.dumps(rules))
        self.goal_id = self._run(IEH / "bin" / "ieh-goal", self.text)["goal_text_sha256"]
        setup = self.external("--parent-key-file", self.parent_key, "setup", "--rules", self.rules)
        self.assertEqual(setup["status"], "setup_ready", setup)
        self.project = setup["project_id"]
        self.db = self.state / DB_NAME
        self.external("--parent-key-file", self.parent_key, "assign", "--seat", 4, "--worker", "private-test-worker",
                      "--binding", "private-test-binding", "--token-out", self.worker_token)

    @staticmethod
    def _write(path, text):
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)

    def _run(self, *args, input=None, env=None):
        result = subprocess.run([str(a) for a in args], capture_output=True, text=True,
                                input=input, cwd=self.home, env={**self.env, **(env or {})}, timeout=8)
        if result.returncode != 0:
            self.fail((result.args[0], result.returncode, result.stdout, result.stderr))
        return json.loads(result.stdout)

    def external(self, *args, **kwargs):
        return self._run(IEH / "bin" / "ieh-parent6-external", "--state", self.state, *args, **kwargs)

    def chat(self, message="0 进度", *, state=None, project=None, goal=None):
        return self._run(IEH / "bin" / "ieh-chat0", "--text", message, "--external-state", state or self.state,
                         "--external-project-id", project or self.project, "--goal-id", goal or self.goal_id)

    def mcp(self, **env):
        frames = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "ieh_chat0_status", "arguments": {}}},
        ]
        p = subprocess.run([sys.executable, "-I", "-B", str(SERVER / "ieh_main.py"), "mcp-stdio"],
                           capture_output=True, text=True, input="".join(json.dumps(x)+"\n" for x in frames),
                           cwd=self.home, env={**self.env, **env}, check=True, timeout=8)
        _, catalog, response = [json.loads(line) for line in p.stdout.splitlines()]
        names = [item["name"] for item in catalog["result"]["tools"]]
        self.assertIn("ieh_chat0_status", names)
        self.assertEqual(len(names), 5)
        self.assertFalse(response["result"]["isError"])
        return json.loads(response["result"]["content"][0]["text"])

    def started(self):
        claim = self.external("--token-file", self.worker_token, "claim")
        self.assertEqual(claim["status"], "claimed", claim)
        operation_id = claim["request"]["operation_id"]
        self.assertEqual(self.external("--token-file", self.worker_token, "started", "--operation",
                                       operation_id)["status"], "started")
        return operation_id

    def snapshot(self):
        return (hashlib.sha256(self.db.read_bytes()).digest(), self.db.stat().st_mtime_ns,
                sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*")))

    def test_real_cli_queue_claim_start_and_mcp_without_writes(self):
        queued = self.chat()["summary"]
        self.assertTrue(queued.startswith(EXTERNAL_NO_FRESH))
        self.assertIn("4 号第 1 轮已排队但未开工",queued)
        self.assertNotIn("4 号工作中",queued)
        claim = self.external("--token-file", self.worker_token, "claim")
        self.assertEqual(claim["status"], "claimed", claim)
        claimed = self.snapshot()
        waiting = self.chat()["summary"]
        self.assertTrue(waiting.startswith(EXTERNAL_NO_FRESH))
        self.assertIn("4 号第 1 轮等待原操作对账",waiting)
        self.assertNotIn("4 号工作中",waiting)
        self.assertEqual(claimed, self.snapshot())
        self.external("--token-file", self.worker_token, "started", "--operation", claim["request"]["operation_id"])
        before = self.snapshot()
        direct = self._run(sys.executable, "-I", "-B", SERVER / "ieh_parent6_external_status.py",
                           "--state", self.state, "--goal-id", self.goal_id, "--project-id", self.project)
        self.assertEqual(by_seat(direct, 4)["receipt"]["source"], SOURCE)
        result = self.chat()
        self.assertIn("4 号工作中", result["summary"])
        self.assertIn("外置回执", result["summary"])
        self.assertEqual(result, self.mcp(IEH_CHAT0_EXTERNAL_STATE=str(self.state),
                                         IEH_CHAT0_GOAL_ID=self.goal_id,
                                         IEH_CHAT0_EXTERNAL_PROJECT_ID=self.project))
        self.assertEqual(before, self.snapshot())
        self.assertNotIn("private-test", json.dumps(direct))
        self.assertNotIn(self.parent, json.dumps(direct))

    def test_verified_terminal_does_not_leak_payload_or_parent_key(self):
        operation_id = self.started()
        submitted = self.external("--token-file", self.worker_token, "submit", "--operation", operation_id,
                                  "--result", "-", input=json.dumps({"reply": self.reply,
                                                                     "artifacts": {"intro.md": "accepted"}}))
        self.assertEqual(submitted["verdict"], "MET", submitted)
        before = self.snapshot()
        result = self.chat()
        self.assertIn("4 号空闲", result["summary"])
        self.assertIn("外置回执", result["summary"])
        self.assertNotIn(self.reply, result["summary"])
        self.assertNotIn(self.text, result["summary"])
        self.assertNotIn(self.parent, result["summary"])
        self.assertEqual(before, self.snapshot())

    def test_explicit_missing_wrong_or_copied_external_scope_does_not_fall_back(self):
        self.started()
        old = "35" * 32
        before = self.snapshot()
        self.assertEqual(self.chat(project=old)["summary"], UNCONFIRMED)
        self.assertEqual(self.chat(goal=old)["summary"], UNCONFIRMED)
        self.assertEqual(self.chat(state=self.root / "missing")["summary"], EXTERNAL_UNAVAILABLE)
        self.assertEqual(self.mcp(IEH_CHAT0_EXTERNAL_STATE="", IEH_CHAT0_GOAL_ID=self.goal_id,
                                  IEH_CHAT0_EXTERNAL_PROJECT_ID=self.project)["summary"], EXTERNAL_UNAVAILABLE)
        self.assertEqual(before, self.snapshot())
        copied = self.root / "copied-state"
        copied.mkdir(mode=0o700)
        shutil.copy2(self.db, copied / DB_NAME)
        self.assertEqual(self.chat(state=copied)["summary"], UNCONFIRMED)

    def test_bad_external_never_uses_fresh_legacy_ledger(self):
        db = self.root / "older-source.sqlite"
        legacy = Ledger(db, clock=real_now, goal=self.goal_id)
        legacy.emit(legacy.round(2), "STARTED", 1)
        regular = {"IEH_CHAT0_STATUS_DB": str(db), "IEH_CHAT0_GOAL_ID": self.goal_id}
        self.assertIn("2 号工作中", self.mcp(**regular)["summary"])
        both = {**regular, "IEH_CHAT0_EXTERNAL_STATE": str(self.root / "missing"),
                "IEH_CHAT0_EXTERNAL_PROJECT_ID": self.project}
        before = (self.snapshot(), db.read_bytes(), db.stat().st_mtime_ns)
        self.assertEqual(self.mcp(**both)["summary"], EXTERNAL_UNAVAILABLE)
        self.assertEqual(before, (self.snapshot(), db.read_bytes(), db.stat().st_mtime_ns))

    def test_nonprogress_0_remains_local_even_with_external_bound(self):
        self.started()
        before = self.snapshot()
        for message in ("0 好久不见", "0 重新派工给4号，然后汇报进度", "2026 工位进度"):
            with self.subTest(message=message):
                self.assertNotEqual(self.chat(message)["kind"], "progress")
        self.assertEqual(before, self.snapshot())


if __name__ == "__main__":
    unittest.main(verbosity=2)
