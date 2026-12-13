"""Exercise installed Help and realistic read-only examples in a clean anonymous HOME."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
TOPICS = {
    "goal": ("目标模式", "Goal mode"),
    "plan": ("计划模式", "Plan mode"),
    "training": ("训练模式", "Training mode"),
    "chat0": ("0 号只读查询", "Read-only Chat 0"),
    "frontend": ("本机工作台", "Local dashboard"),
    "goal-recovery": ("断线恢复", "Goal recovery"),
}


class HelpNavigationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="ieh-help-nav-")
        self.addCleanup(tmp.cleanup)
        self.scratch = Path(tmp.name)
        self.env = {"PATH": str(Path(sys.executable).parent) + ":" + os.defpath,
                    "HOME": str(self.scratch), "LANG": "C.UTF-8"}

    def cli(self, command, *args, rc=0, extra_env=None):
        p = subprocess.run([str(ROOT / "bin" / command), *map(str, args)],
                           cwd=self.scratch, env={**self.env, **(extra_env or {})},
                           capture_output=True, check=False, timeout=12)
        self.assertEqual(p.returncode, rc, (command, args, p.stdout, p.stderr))
        return p

    def args(self, *args, **kwargs):
        return self.cli("ieh-help", *args, **kwargs).stdout

    def snapshot(self):
        out = {}
        for p in self.scratch.rglob("*"):
            st = p.lstat()
            out[p.relative_to(self.scratch).as_posix()] = (
                stat.S_IMODE(st.st_mode), "symlink", os.readlink(p)
            ) if p.is_symlink() else (
                stat.S_IMODE(st.st_mode), "file", hashlib.sha256(p.read_bytes()).hexdigest()
            ) if p.is_file() else (stat.S_IMODE(st.st_mode), "dir")
        return out

    def passive(self, o):
        self.assertEqual(o["schema"], "ieh.help/v1")
        for k in ("work_started", "model_called", "network_used"):
            self.assertIs(o[k], False, k)

    def test_localized_guide_and_manual_are_exact_packaged_bytes(self):
        for lang in ("zh-CN", "en"):
            for action, base in (("help", "help"), ("manual", "manual")):
                with self.subTest(lang=lang, action=action):
                    path = ROOT / "docs" / f"ieh-{base}.{lang}.md"
                    self.assertEqual(self.args(action, "--lang", lang), path.read_bytes())
                    obj = json.loads(self.args("--json", action, "--lang", lang))
                    self.passive(obj)
                    self.assertEqual(obj["manual_markdown"].encode(), path.read_bytes())
                    self.assertEqual(obj["guide_path"], path.relative_to(ROOT).as_posix())
                    self.assertIn("/help", obj["manual_markdown"])
                    for link in re.findall(r"\]\(([^)\n]+)\)", obj["manual_markdown"]):
                        if link.startswith(("https://", "#")):
                            continue
                        target = (path.parent / link.split("#", 1)[0]).resolve()
                        self.assertTrue(target.is_relative_to(ROOT) and target.is_file(), link)
        self.assertEqual(self.args(), self.args("help", "--lang", "zh-CN"))
        self.assertEqual(self.snapshot(), {})

    def test_quick_help_and_topic_paths_are_safe_even_with_bad_local_configuration(self):
        bad = self.scratch / "invalid-config.json"
        bad.write_text('{"irrelevant":"do-not-report-private-configuration"}\n')
        bad.chmod(0o600)
        missing = self.scratch / "missing-onboarding"
        before = self.snapshot()
        env = {"IEH_CONFIG": str(bad), "IEH_STATE": str(missing)}
        for lang in ("zh-CN", "en"):
            out = json.loads(self.args("--lang", lang, "quick", "--json", extra_env=env))
            self.passive(out)
            self.assertEqual((out["language"], out["status"]), (lang, "quick"))
            self.assertNotIn("requested", out)
            self.assertIn("/help", out["manual_markdown"])
            self.assertNotIn("do-not-report", out["manual_markdown"])
            for topic, titles in TOPICS.items():
                with self.subTest(lang=lang, topic=topic):
                    self.assertIn(f"help {topic}", out["manual_markdown"])
                    args = ("help", "--lang", lang, topic, "--json")
                    entry = json.loads(self.args(*args, extra_env=env))
                    self.passive(entry)
                    self.assertEqual(entry["topic"], topic)
                    self.assertIn(titles[lang == "en"], entry["manual_markdown"])
                    self.assertTrue((ROOT / entry["guide_path"]).is_file())
                    via_main = self.cli("ieh", "--state", missing, *args, extra_env=env).stdout
                    self.assertEqual(json.loads(via_main), entry)
        self.assertEqual(self.snapshot(), before)

    def test_invalid_or_mistyped_subcommand_has_a_fixed_safe_exit_and_no_state_changes(self):
        value = "private-input-should-not-echo-0293"
        attempts = (("ieh-help", value), ("ieh-help", "help", value),
                    ("ieh", value), ("ieh", "help", value),
                    ("ieh-help", "--lang", value, "manual"),
                    ("ieh-help", "--state", self.scratch / "never-create", "start", "plan"))
        for cmd, *args in attempts:
            with self.subTest(cmd=cmd, arg_count=len(args)):
                p = self.cli(cmd, *args, rc=2)
                self.assertEqual(p.stdout, b"")
                self.assertIn(b"ieh-help quick", p.stderr)
                self.assertNotIn(value.encode(), p.stderr)
                self.assertNotIn(str(self.scratch).encode(), p.stderr)
        self.assertEqual(self.snapshot(), {})

    def test_chat0_and_recovery_aliases_do_not_route_native_requests(self):
        for alias, canonical in (("0", "chat0"), ("recovery", "goal-recovery")):
            o = json.loads(self.args("help", alias, "--lang", "en", "--json"))
            self.assertEqual(o["topic"], canonical)
            self.passive(o)
            self.assertEqual(self.cli("ieh", "help", "--lang", "en", alias).stdout,
                             self.args("help", canonical, "--lang", "en"))
        self.assertEqual(self.snapshot(), {})

    def test_plan_help_separates_owner_click_handoff_and_worker_start(self):
        for lang, deadline, window, refusal in (("zh-CN", "10 分钟", "5 分钟", "不能补点"),
                                                ("en", "10 minutes", "5 minutes", "not for new clicks")):
            with self.subTest(lang=lang):
                args = ("help", "plan", "--lang", lang)
                entry = json.loads(self.args(*args, "--json"))
                self.passive(entry)
                text = entry["manual_markdown"]
                self.assertEqual(self.cli("ieh", *args).stdout.decode(), text + "\n")
                for term in (deadline, refusal, "verifying_owner_event", "worker-wait", "READY", "STARTED",
                             "verify-worktree"):
                    self.assertIn(term, text)
                self.assertEqual(text.count(window), 2)
                self.assertEqual(entry["commands"], ["./bin/ieh plan math", "./bin/ieh-plan-work --help",
                                                     "./bin/ieh-plan-room-relay --help"])
        self.assertEqual(self.snapshot(), {})

    def test_repository_guides_bind_wait_to_revision_and_separate_picker_formats(self):
        docs = ROOT / "docs"
        work = (docs / "ieh-plan-work.zh-CN.md").read_text(encoding="utf-8").split("## 5. 仓库版", 1)[1]
        relay = (docs / "ieh-plan-room-relay.zh-CN.md").read_text(encoding="utf-8")
        for guide in (work, relay):
            for term in ("600000 ms", "verifying_owner_event", "status=worker_ready", "run_invoked=false",
                         "start_observed=false", "invalidate"):
                self.assertIn(term, guide)
            self.assertEqual(guide.count("300000 ms"), 2)
        waits = [shlex.split(block.replace("\\\n", " ")) for block in re.findall(r"```sh\n(.*?)```", work, re.S)
                 if "worker-wait" in block]
        self.assertEqual(waits, [["./bin/ieh-plan-work", "--plan-state", "$PLAN_STATE", "worker-wait",
                                  "--expect", "$REV", "--token-file", "$EXISTING_WORKER_GRANT", "--claim-file",
                                  "$EXISTING_GOAL_CLAIM_TICKET", "--seconds", "1500"]])
        for term in ("observed.message.selection", "read_result.message.selection", "deleted_at",
                     "deleted", "withdrawn", "edited", "superseded"):
            self.assertIn("`" + term + "`", relay)

    def test_short_topics_only_list_real_read_only_examples_in_empty_home(self):
        records = {}
        for topic in TOPICS:
            data = json.loads(self.args("help", topic, "--json"))
            self.passive(data)
            for literal in data["commands"]:
                path, *options = shlex.split(literal)
                self.assertRegex(path, r"^\./bin/ieh(?:[-a-z0-9]+)?$")
                if literal not in records:
                    records[literal] = self.cli(Path(path).name, *options).stdout
        preview = json.loads(records["./bin/ieh plan math"])
        self.assertIs(preview["work_or_codex_tasks_started"], False)
        training = json.loads(records["./bin/ieh-training-mode preview"])
        self.assertEqual(training["status"], "read_only_preview")
        self.assertIs(training["network_used"], False)
        snapshot = json.loads(records["./bin/ieh-frontend --snapshot"])
        self.assertEqual([s["id"] for s in snapshot["seats"]], [1, 2, 3, 4, 5, 6])
        self.assertTrue(all(s["state"] == "unknown" for s in snapshot["seats"]))
        self.assertIn("无法确认", records["./bin/ieh-chat0 --text '0 进度' --plain"].decode())
        self.assertEqual(self.snapshot(), {})

    def test_english_onboarding_uses_same_marker_once_not_a_new_mode(self):
        d = self.scratch / "onboarding"
        begin = json.loads(self.args("--lang", "en", "--state", d, "status", "--json"))
        self.passive(begin)
        self.assertEqual(begin["status"], "not_started")
        self.assertFalse(d.exists())
        en = json.loads(self.args("--lang", "en", "--state", d, "start", "--offline", "--json"))
        self.passive(en)
        self.assertEqual(en["status"], "first_use")
        self.assertEqual(en["anime_denoise"]["status"], "skipped_offline")
        self.assertTrue(en["intro"]["title"].startswith("Welcome"))
        after = self.snapshot()
        self.assertIn("已记录开始使用", self.args("--state", d, "start", "--offline").decode())
        self.assertIn("already recorded", self.args("--lang", "en", "--state", d, "status").decode())
        self.assertEqual(self.snapshot(), after)
        self.assertEqual(list(d.iterdir()), [d / "ieh-onboarding.seen-v1"])

    def test_goal_saved_in_anonymous_home_is_not_a_worker_start(self):
        status = json.loads(self.cli("ieh-goal", "--status").stdout)
        self.assertEqual(status["status"], "no_saved_goal")
        goal = "Prepare an anonymous status checklist"
        saved = json.loads(self.cli("ieh-goal", goal).stdout)
        self.assertEqual(saved["status"], "saved_pending_backend")
        self.assertEqual(saved["goal_text_sha256"], hashlib.sha256(goal.encode()).hexdigest())
        before = self.snapshot()
        after = json.loads(self.cli("ieh-goal", "--status").stdout)
        self.assertEqual(after["goal_text_sha256"], saved["goal_text_sha256"])
        self.assertTrue(after["saved"])
        self.assertIs(after["started"], False)
        self.assertIs(after["runtime_authority"], False)
        self.assertIn("无法确认", self.cli("ieh-chat0", "--text", "0 进度", "--plain").stdout.decode())
        self.assertEqual(self.snapshot(), before)

    def test_main_legacy_plan_and_init_entry_remain_the_same_operations(self):
        out = json.loads(self.cli("ieh", "plan", "math").stdout)
        self.assertIs(out["work_or_codex_tasks_started"], False)
        self.assertIn(b"--model", self.cli("ieh", "init", "--help").stdout)
        self.assertIn(b"--effort", self.cli("ieh", "init", "--help").stdout)
        root = self.cli("ieh", "--help").stdout
        self.assertIn(b"Read-only local help", root)
        self.assertEqual(self.args("help"), self.cli("ieh", "help").stdout)
        self.assertEqual(self.snapshot(), {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
