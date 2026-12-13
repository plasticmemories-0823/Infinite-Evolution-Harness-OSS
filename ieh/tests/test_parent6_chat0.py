"""Read-only Chat0 acceptance. No real conversations, Home, Goal, or worker tools."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from test_parent6_status import BINDING, GOAL, OTHER_GOAL, RAW_RECEIPT, SENSITIVE_TEXT, Ledger, get_row
import ieh_parent6_chat0 as chat0
from ieh_parent6_status import EVIDENCE_TTL_MS, FRAME_TTL_MS

IEH = Path(__file__).resolve().parents[1]
GOAL_BIN = IEH / "bin" / "ieh-goal"
CHAT_BIN = IEH / "bin" / "ieh-chat0"
QUERY = "0 做的怎么样了"


def real_now():
    return time.time_ns() // 1_000_000


class Chat0Test(unittest.TestCase):
    def setUp(self):
        a = TemporaryDirectory(prefix="ieh-chat0-test-")
        self.addCleanup(a.cleanup)
        self.temp = Path(a.name)

    def test_exact_address_and_small_chinese_shorthands(self):
        for text in (QUERY, "  0:进度", "0，当前进度", "0,进度", "0　，进度", "0号，进度",
                     "0做的怎么样了", "0做到哪了？", "0进度", "0号进度", "0 3号的进度进展如何",
                     "0 123456做得怎么样", "0\n进度"):
            with self.subTest(text=text):
                out = chat0.route_chat0(text)
                self.assertEqual((out["addressed"], out["actor"], out["kind"]), (True, "dot_chat", "progress"))
        self.assertEqual(chat0.parse_chat0(" 0号： 你好 "), "你好")
        self.assertEqual(chat0.parse_chat0("0"), "")
        self.assertEqual(chat0.route_chat0("0")["kind"], "chat")

    def test_no_accidental_address_of_numbers_or_unaddressed_text(self):
        for text in (None, "", "你好 0 进度", "@0进度", "01", "01 进度", "2026", "2026/10/01", "10",
                     "0/2026/10", "0.5", "0.5 进度", "0元", "0号线进度", "0progress", "０，进度"):
            with self.subTest(text=text):
                self.assertIsNone(chat0.parse_chat0(text))
                result = chat0.route_chat0(text)
                self.assertEqual((result["addressed"], result["actor"], result["kind"]), (False, None, "not_addressed"))

    def test_chat_and_work_controls_never_call_status_loader(self):
        calls = []
        def forbidden(goal_id):
            calls.append(goal_id)
            raise AssertionError("nonprogress message must never read")
        for text in ("0 今天好", "0：暂停 3", "0，先停掉 6 号再告诉我进度", "0 把 4 号改成暂停",
                     "0 叫6号回报进度", "0 请联系工位汇报进度", "0 解释项目进度管理", "0 生成项目进度表",
                     "0 重新派工给 1 号，再汇报进度", "0 先重新派发给 4 号，发我工位状态",
                     "0 重新启动所有工位并汇报进度", "0 先查看进度，然后暂停 6 号",
                     "0，谈谈电影", "1 做的怎么样了"):
            with self.subTest(text=text):
                out = chat0.route_chat0(text, goal_id=GOAL, load_status=forbidden)
                self.assertNotEqual(out["kind"], "progress")
                self.assertEqual(out["actor"], None if text.startswith("1") else "dot_chat")
        self.assertEqual(calls, [])

    def test_progress_reads_same_goal_once_and_returns_minimal_human_summary(self):
        ledger = Ledger(self.temp / "new.sqlite")
        a = ledger.round(6)
        b = ledger.round(4)
        ledger.emit(a, "STARTED", 1)
        ledger.emit(b, "STARTED", 1, source="host")
        ledger.emit(b, "SUCCEEDED", 2, source="host")
        before = ledger.path.read_bytes()
        calls = []
        def read(goal_id):
            calls.append(goal_id)
            self.assertEqual(goal_id, GOAL)
            return ledger.status()
        result = chat0.route_chat0(QUERY, goal_id=GOAL, load_status=read, now_ms=ledger.clock())
        self.assertEqual(calls, [GOAL])
        self.assertEqual(before, ledger.path.read_bytes())
        self.assertEqual(set(result), {"schema", "addressed", "actor", "kind", "summary"})
        self.assertEqual(result["schema"], "ieh.parent6-chat0/v1")
        self.assertIn("6 号工作中（第 1 轮开工，6 号核对）", result["summary"])
        self.assertIn("4 号空闲（第 1 轮已完成）", result["summary"])
        self.assertIn("1、2、3、5 号无法确认", result["summary"])
        for secret in (GOAL, SENSITIVE_TEXT, BINDING, RAW_RECEIPT, ledger.authority, a["operation_id"], QUERY):
            self.assertNotIn(secret, json.dumps(result, ensure_ascii=False))

    def test_no_current_source_or_failed_load_never_falls_back(self):
        calls = []
        def offline(goal_id):
            calls.append(goal_id)
            raise TimeoutError("private path that must not appear")
        for goal_id, reader in ((None, offline), ("bad-id", offline), (GOAL, None), (GOAL, offline)):
            with self.subTest(goal_id=goal_id, reader=reader):
                r = chat0.route_chat0(QUERY, goal_id=goal_id, load_status=reader)
                self.assertEqual(r["summary"], "当前目标的工位进度无法确认。")
        self.assertEqual(calls, [GOAL])

    def test_auth_expiry_scope_and_fixture_cannot_make_busy_claim(self):
        ledger = Ledger(self.temp / "ledger.sqlite")
        a = ledger.round(6)
        fixture = ledger.round(1)
        ledger.emit(fixture, "STARTED", 1, source="fixture")
        ledger.emit(a, "STARTED", 1)
        live = ledger.status()
        self.assertIn("6 号工作中", chat0.route_chat0(QUERY, goal_id=GOAL, load_status=lambda _: live,
                                                    now_ms=ledger.clock())["summary"])
        missing_start = deepcopy(live)
        get_row(missing_start, 6)["started_at_ms"] = None
        wrong_scope = deepcopy(live)
        wrong_scope["goal_id"] = OTHER_GOAL
        for frame, now in ((wrong_scope, ledger.clock()), (missing_start, ledger.clock()),
                           (live, ledger.clock() + FRAME_TTL_MS), (live, ledger.clock() - 1)):
            with self.subTest(frame=frame, now=now):
                self.assertEqual(chat0.route_chat0(QUERY, goal_id=GOAL, load_status=lambda _: frame,
                                                  now_ms=now)["summary"], "当前目标的工位进度无法确认。")
        ledger.clock.add(EVIDENCE_TTL_MS)
        self.assertEqual(chat0.route_chat0(QUERY, goal_id=GOAL, load_status=lambda _: ledger.status(),
                                         now_ms=ledger.clock())["summary"], "当前目标的工位进度无法确认。")

    def test_scope_is_asserted_before_open_and_rechecked_before_return(self):
        with patch("ieh_goal_user_entry.show_goal", return_value={"goal_text_sha256": OTHER_GOAL}), \
                patch.object(chat0, "read_state_file") as read:
            self.assertIsNone(chat0._read_asserted_current("never opened", GOAL))
            read.assert_not_called()
        with patch("ieh_goal_user_entry.show_goal", side_effect=[{"goal_text_sha256": GOAL},
                                                               {"goal_text_sha256": OTHER_GOAL}]), \
                patch.object(chat0, "read_state_file", return_value={"not": "allowed"}) as read:
            self.assertIsNone(chat0._read_asserted_current("configured", GOAL))
            read.assert_called_once_with("configured", GOAL)

    def test_real_cli_rejects_fresh_old_goal_and_never_writes_state(self):
        home = self.temp / "home"
        home.mkdir(mode=0o700)
        env = {"HOME": str(home), "PATH": os.environ["PATH"], "LANG": "C.UTF-8"}
        goal_text = "standalone anonymous current goal"
        active_id = json.loads(subprocess.run([str(GOAL_BIN), goal_text], env=env, capture_output=True,
                                              text=True, check=True, timeout=5).stdout)["goal_text_sha256"]
        old_id = hashlib.sha256(b"standalone anonymous previous goal").hexdigest()
        path = self.temp / "new-chat0.sqlite"
        current = Ledger(path, clock=real_now, goal=active_id)
        prior = Ledger(path, clock=real_now, goal=old_id)
        current.emit(current.round(6), "STARTED", 1)
        prior.emit(prior.round(4), "STARTED", 1)
        self.assertEqual(get_row(prior.status(), 4)["status"], "working")
        before = (path.read_bytes(), path.stat().st_mtime_ns, sorted(self.temp.rglob("*")),
                  (home / ".ieh-goal" / "goal.txt").read_bytes())

        def run(*argv, text=None):
            return subprocess.run([str(CHAT_BIN), *argv], env=env, capture_output=True, text=True,
                                  input=text, check=True, timeout=5).stdout.strip()
        current_out = json.loads(run("--stdin", "--goal-id", active_id, "--database", str(path), text=QUERY))
        self.assertIn("6 号工作中", current_out["summary"])
        self.assertNotIn("4 号工作中", current_out["summary"])
        self.assertEqual(run("--text", QUERY, "--goal-id", old_id, "--database", str(path), "--plain"),
                         "当前目标的工位进度无法确认。")
        self.assertEqual(run("--text", QUERY, "--goal-id", active_id, "--database",
                             str(self.temp / "does-not-exist"), "--plain"), "当前目标的工位进度无法确认。")
        self.assertEqual(before, (path.read_bytes(), path.stat().st_mtime_ns, sorted(self.temp.rglob("*")),
                                  (home / ".ieh-goal" / "goal.txt").read_bytes()))

    def test_cli_missing_current_goal_does_not_create_config(self):
        home = self.temp / "empty-home"
        home.mkdir(mode=0o700)
        absent = self.temp / "absent.sqlite"
        proc = subprocess.run([str(CHAT_BIN), "--text", QUERY, "--goal-id", GOAL, "--database", str(absent)],
                              env={"HOME": str(home), "PATH": os.environ["PATH"], "LANG": "C.UTF-8"},
                              capture_output=True, text=True, check=True, timeout=5)
        self.assertIn("无法确认", json.loads(proc.stdout)["summary"])
        self.assertEqual(list(home.iterdir()), [])
        self.assertFalse(absent.exists())

    def test_skill_has_native_discovery_frontmatter_but_not_registration_claim(self):
        skill = (IEH / "skills" / "ieh-chat0" / "SKILL.md").read_text()
        self.assertTrue(skill.startswith("---\nname: ieh-chat0\ndescription: "))
        self.assertIn("\n---\n", skill[4:])
        self.assertIn("does not register native Dot Chat routing", skill)


if __name__ == "__main__":
    unittest.main(verbosity=2)
