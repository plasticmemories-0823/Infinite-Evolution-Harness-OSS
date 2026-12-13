"""Release help contract through the shipped launcher, with no live state."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
HELP = ROOT / "bin/ieh-help"
REPO = "https://github.com/plasticmemories-0823/Infinite-Evolution-Harness-OSS"


class ReleaseHelpTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="ieh-help-release-")
        self.addCleanup(t.cleanup)
        self.scratch = Path(t.name)
        self.state = self.scratch / "onboarding"
        self.env = {"PATH": str(Path(sys.executable).parent) + ":" + os.defpath,
                    "HOME": str(self.scratch), "LANG":"C.UTF-8"}

    def invoke(self, *args, program=HELP, rc=0):
        p = subprocess.run([str(program), *map(str,args)], cwd=self.scratch, env=self.env,
                           capture_output=True, check=False, timeout=12)
        self.assertEqual(p.returncode,rc,(args,p.stdout,p.stderr))
        return p.stdout

    def help_json(self,*args,rc=0):
        return json.loads(self.invoke("--json",*args,rc=rc))

    def assert_read_only(self, value):
        for k in ("work_started","model_called","network_used"):
            self.assertIs(value[k],False,k)

    def test_default_help_discovers_current_topics_and_documentation(self):
        raw=self.invoke()
        self.assertEqual(raw,(ROOT / "docs/ieh-help.zh-CN.md").read_bytes())
        body=raw.decode()
        overview=self.help_json("help")
        self.assert_read_only(overview)
        entries=overview["intro"]["entrypoints"]
        self.assertEqual([r["id"] for r in entries],["goal","goal_recovery","plan","training","frontend","chat0"])
        for r in entries:
            self.assertIn(r["command"],body)
            p=(ROOT/r["guide_path"]).resolve()
            self.assertTrue(p.is_relative_to(ROOT) and p.is_file(),r)
        self.assertIn("无法确认",body)
        self.assertEqual(list(self.scratch.iterdir()),[])

    def test_manual_exact_bytes_no_scope_or_config_needed(self):
        manual=ROOT/"docs/ieh-manual.zh-CN.md"
        self.assertEqual(self.invoke("manual"),manual.read_bytes())
        data=self.help_json("--config",self.scratch/"not-a-config","manual")
        self.assert_read_only(data)
        self.assertEqual(data["manual_markdown"].encode(),manual.read_bytes())
        self.assertEqual(list(self.scratch.iterdir()),[])

    def test_first_offline_only_records_onboarding_and_is_idempotent(self):
        before=self.help_json("--state",self.state,"status")
        self.assertEqual(before["status"],"not_started")
        self.assertFalse(self.state.exists())
        started=self.help_json("--state",self.state,"--offline","start")
        again=self.help_json("--state",self.state,"--offline","start")
        self.assertEqual((started["status"],again["status"]),("first_use","already_started"))
        self.assertEqual((started["show_guide"],again["show_guide"]),(True,False))
        for val in (before,started,again):
            self.assert_read_only(val)
        self.assertEqual(started["anime_denoise"]["status"],"skipped_offline")
        self.assertEqual(started["anime_denoise"]["asset_fetch_attempts"],0)
        self.assertEqual([p.name for p in self.state.iterdir()],["ieh-onboarding.seen-v1"])
        self.assertEqual(self.help_json("--state",self.state,"status")["status"],"already_started")
        self.assertFalse(again.get("intro"))

    def test_plan_and_zero_entry_are_honest_in_empty_home(self):
        plan=json.loads(self.invoke("plan","math",program=ROOT/"bin/ieh"))
        self.assertFalse(plan["work_or_codex_tasks_started"])
        zero=self.invoke("--text","0 进度","--plain",program=ROOT/"bin/ieh-chat0").decode()
        self.assertIn("无法确认",zero)
        self.assertEqual(list(self.scratch.iterdir()),[])

    def test_readme_first_page_links_refer_to_packaged_current_docs(self):
        guides = [(ROOT/"README.md","## 从一个可核验的目标开始")]
        # A standalone release contains ieh/ only. Never require an unrelated
        # parent README there. The source checkout still checks both pages.
        if (ROOT.parent / ".git").exists() or (ROOT.parent / "docs/DOT_WORKFLOW.md").is_file():
            guides.append((ROOT.parent/"README.md","## 原 Dot Workbench 文档"))
        for p,anchor in guides:
            text=p.read_text().split(anchor,1)[0]
            self.assertIn(REPO,text)
            self.assertIn("ieh-help manual",text)
            for link in re.findall(r"\]\(([^)\n]+)\)",text):
                if link.startswith(("https://","#")):
                    continue
                destination=(p.parent/link.split("#",1)[0]).resolve()
                self.assertTrue(destination.is_relative_to(ROOT.parent) and destination.exists(),link)

    def test_listed_read_only_entries_are_executable_from_the_package(self):
        entries = self.help_json("help")["intro"]["entrypoints"]
        self.assertEqual({r["id"]: r["command"] for r in entries}, {
            "goal": "./bin/ieh-goal --status",
            "goal_recovery": "./bin/ieh-goal-recover --help",
            "plan": "./bin/ieh-plan-work --help",
            "training": "./bin/ieh-training-mode preview",
            "frontend": "./bin/ieh-workspace --help",
            "chat0": "./bin/ieh-chat0 --text '0 进度' --plain",
        })
        outputs = {}
        for row in entries:
            executable, *args = shlex.split(row["command"])
            outputs[row["id"]] = self.invoke(*args, program=ROOT / executable)
        recovery = outputs["goal_recovery"]
        for arg in (b"--goal-state", b"--goal-id", b"--project-id", b"--training-state",
                    b"--training-scope-id", b"--previous-boot-sha256", b"--training-version",
                    b"--expected-goal-epoch", b"--expected-training-epoch", b"status", b"resume",
                    b"supervise", b"--poll-seconds"):
            self.assertIn(arg, recovery)
        self.assertIn(b"--plan-state", outputs["plan"])
        self.assertIn(b"worker-run", outputs["plan"])
        self.assertIn(b"start", outputs["frontend"])
        self.assertIn(b"open", outputs["frontend"])
        frontend = self.invoke("open", "--help", program=ROOT / "bin/ieh-workspace")
        self.assertIn(b"--snapshot", frontend)
        self.assertIn(b"--watch", frontend)
        self.assertIn(b"--expect-goal", frontend)
        self.assertIn(b"--training-auto-state", frontend)
        self.assertIn(b"--training-auto-scope-id", frontend)
        preview = json.loads(outputs["training"])
        self.assertEqual(preview["status"], "read_only_preview")
        self.assertEqual([s["name"] for s in preview["sources"]], ["gregorian", "external-recovery", "semver"])
        self.assertFalse(preview["network_used"])
        self.assertFalse(preview["runtime_changed"])
        auto = ROOT / "bin/ieh-training-auto"
        for action in ("enable", "pin", "admit-local", "local-intake", "run", "status", "stop"):
            with self.subTest(training_action=action):
                help_page = self.invoke(action, "--help", program=auto)
                self.assertRegex(help_page.decode(), rf"(?m)^usage:.*ieh-training-auto.*\b{action}\b")
        self.assertIn("无法确认", outputs["chat0"].decode())
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_unbound_plan_review_and_frontend_do_not_start_or_create(self):
        frame = json.loads(self.invoke("--snapshot", program=ROOT / "bin/ieh-frontend"))
        self.assertEqual([s["id"] for s in frame["seats"]], list(range(1, 7)))
        self.assertTrue(all(s["state"] == "unknown" and s["conversation"] == []
                            and s["latest_reply"] is None for s in frame["seats"]))
        self.assertEqual(frame["workspace"]["goal"]["phase"], "unknown")
        self.assertEqual(frame["workspace"]["plan_phase"], "unknown")
        self.assertEqual(frame["workspace"]["training_phase"], "unknown")

        plan = json.loads(self.invoke("--plan-state", self.state, "status", "--expect", "1" * 64, rc=4,
                                      program=ROOT / "bin/ieh-plan-work"))
        self.assertEqual(plan["reason"], "plan_not_found")
        self.assertEqual(plan["schema"], "ieh.plan-external-work/v1")
        self.assertIs(plan["native_host_connected"], False)
        self.assertIs(plan["new_task_created"], False)
        self.assertIs(plan["woke_workstation"], False)
        self.assertIs(plan["goal_operation_settled"], False)

        program = ROOT / "bin/ieh-training-review"
        self.assertIn(b"proposal-payload", self.invoke("--help", program=program))
        denied = json.loads(self.invoke("--state", self.state, "--scope", "docs-example",
                                        "--version", "v0-docs", "status", program=program, rc=2))
        self.assertEqual(denied["status"], "refused")
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_public_semver_example_and_independent_review_payload_are_local(self):
        training = ROOT / "bin/ieh-training-mode"
        source = json.loads(self.invoke("preview", "semver", program=training))["sources"][0]
        self.assertEqual(source["source_id"], "semver.spec.v2.0.0.precedence")
        self.assertEqual(source["license"], "CC-BY-3.0")
        self.state.mkdir(mode=0o700)
        self.invoke("--state", self.state, "enable", program=training)
        self.invoke("--state", self.state, "select", "semver", program=training)
        receipt = json.loads(self.invoke("--state", self.state, "run", program=training))
        self.assertEqual(receipt["phase"], "pending_review")
        for field in ("applied", "git_pr_created", "model_weights_changed", "runtime_changed", "network_used"):
            self.assertIs(receipt[field], False)

        before = {p.name: p.read_bytes() for p in self.state.iterdir() if p.is_file()}
        observed = json.loads(self.invoke("--state", self.state, "review", "semver", program=training))
        self.assertTrue(observed["review_required"])
        scope = receipt["scope_id"]
        version = "docs-integration"
        data = self.invoke("--state", self.state, "review-package", "semver",
                           "--scope-id", scope, "--version", version, program=training)
        self.assertEqual({p.name: p.read_bytes() for p in self.state.iterdir() if p.is_file()}, before)
        proposal = json.loads(data)
        self.assertEqual(proposal["scope"], scope)
        self.assertEqual(proposal["version"], version)
        self.assertEqual(proposal["source_use"], "local_only")
        self.assertEqual(proposal["evaluation"], {"baseline_correct": 260, "candidate_correct": 372,
                         "cases": 372, "regressions": 0, "safety_misses": 0})

        proposal_file = self.scratch / "proposal.json"
        with proposal_file.open("xb") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(data)
        approval_state = self.scratch / "uninitialized-approval"
        canonical = self.invoke("--state", approval_state, "--scope", scope, "--version", version,
                                "proposal-payload", "--proposal", proposal_file,
                                program=ROOT / "bin/ieh-training-review")
        self.assertEqual(canonical, data)
        self.assertFalse(approval_state.exists(), "an exported candidate is not an approval")
        self.invoke("--state", self.state, "disable", program=training)
        observed_again = json.loads(self.invoke("--state", self.state, "review", "semver", program=training))
        self.assertEqual(observed_again, observed, "disabling must preserve the recorded candidate")

    def test_integrated_guides_link_to_files_in_the_export(self):
        for name in ("ieh-help.zh-CN.md", "ieh-manual.zh-CN.md", "ieh-manual.en.md",
                     "ieh-bundle.zh-CN.md", "ieh-frontend-start.zh-CN.md",
                     "ieh-goal-recover.zh-CN.md", "ieh-training-mode.zh-CN.md", "ieh-training-auto.zh-CN.md",
                     "ieh-training-review.zh-CN.md",
                     "ieh-plan-external.zh-CN.md", "ieh-plan-work.zh-CN.md"):
            guide = ROOT / "docs" / name
            for link in re.findall(r"\]\(([^)\n]+)\)", guide.read_text()):
                if link.startswith(("https://", "#")):
                    continue
                destination = (guide.parent / link.split("#", 1)[0]).resolve()
                self.assertTrue(destination.is_relative_to(ROOT) and destination.exists(), (name, link))

    def test_unsafe_first_use_scope_does_not_write(self):
        real=self.scratch/"real"
        real.mkdir(mode=0o700)
        link=self.scratch/"link"
        link.symlink_to(real,target_is_directory=True)
        out=self.help_json("--state",link,"--offline","start",rc=4)
        self.assertEqual(out["reason"],"private_state_unavailable")
        self.assert_read_only(out)
        self.assertEqual(list(real.iterdir()),[])


if __name__=="__main__":
    unittest.main(verbosity=2)
