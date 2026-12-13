"""Repository Plans: real isolated Git worktrees + external Goal ledger.

Room facts/approvals below are anonymous test vectors on temporary fixtures,
never an assertion of a live ChatGPT decision. No native host is registered.
"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_ieh_plan_work as fixture
import test_ieh_plan_room_relay as transport


class RepositoryPlanTest(unittest.TestCase):
    # Reuse the existing anonymous CLI transport rather than inventing any
    # separate approval route for repositories.
    relay = transport.ExistingRoomRelayTest.relay
    stamp = transport.ExistingRoomRelayTest.stamp
    prepare = transport.ExistingRoomRelayTest.prepare
    accepted_display = transport.ExistingRoomRelayTest.accepted_display
    current_delivery = transport.ExistingRoomRelayTest.current_delivery
    current_reply = transport.ExistingRoomRelayTest.current_reply
    allow = transport.ExistingRoomRelayTest.allow

    def git(self, *args, cwd=None):
        return subprocess.run(["/usr/bin/git", "-c", "core.hooksPath=/dev/null", "-C", cwd or self.source, *args],
                              env={"PATH": "/usr/bin:/bin", "LANG": "C", "GIT_CONFIG_NOSYSTEM": "1",
                                   "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_ALLOW_PROTOCOL": ""},
                              check=True, capture_output=True, timeout=10).stdout

    def commit(self):
        self.git("add", "--", ".")
        self.git("-c", "user.name=Example", "-c", "user.email=example@invalid",
                 "commit", "--quiet", "--no-gpg-sign", "-m", "anonymous source")
        return self.git("rev-parse", "HEAD").decode().strip()

    def setUp(self):
        self.base = fixture.ExternalPlanWorkTest()
        self.addCleanup(self.base.doCleanups)
        with patch.object(fixture, "GOAL_TEXT", "匿名 QA：批准后只在独立工作树修订说明与数值"):
            self.base.setUp()
        self.source = self.base.root / "IEH-sample"
        self.output = self.base.root / "private-worktrees"
        for folder in (self.source, self.output):
            folder.mkdir(mode=0o700)
        self.git("init", "--quiet", "--template=", "--initial-branch=main")
        self.readme = self.source / "README.md"
        self.readme.write_text("# IEH\n先审核这版。\n", encoding="utf-8")
        self.commit()
        (self.source / "src").mkdir()
        self.py = self.source / "src" / "main.py"
        self.py.write_text("raise RuntimeError('must never execute')\nN = 1\n", encoding="utf-8")
        self.head = self.commit()
        self.original = self.base.file_state(self.readme, self.py)
        self.body = {"title": "仓库版计划", "objective": "隔离分支中修订说明与数值",
                     "steps": [{"action": "repo-replace-literal", "input": "README.md",
                                "before": "先审核这版。", "after": "先审核，再明确批准。"},
                               {"action": "repo-replace-literal", "input": "src/main.py",
                                "before": "N = 1", "after": "N = 2"}]}
        self.host = {"channel": "chatgpt", "room_id": fixture.ROOM, "owner_id": fixture.OWNER,
                     "direct_owner_room": True}

    def draft(self, *, head=None, body=None, rc=0, parent=None, inputs=("README.md", "src/main.py")):
        self.current = self.base.plan_proc("draft", "--external-state", self.base.goal_dir,
            "--goal-id", self.base.goal, "--room", fixture.ROOM, "--owner", fixture.OWNER, "--seat", 4,
            "--work-operation", self.base.op, "--repository", self.source, "--expect-head", head or self.head,
            "--worktree-parent", parent or self.output, *(part for name in inputs for part in ("--input", name)),
            packet=body or self.body, root=True, rc=rc)
        self.rev = self.current.get("revision_sha256")
        return self.current

    def verify(self, op, rc=0):
        return self.base.plan_proc("verify-worktree", "--expect", self.rev, "--operation", op, root=True, rc=rc)

    def test_real_branch_after_same_card_and_one_worker_then_independent_readback(self):
        shown = self.draft()
        self.assertIn(self.head, shown["question"])
        self.assertIn("README.md：「先审核这版。」→「先审核，再明确批准。」", shown["question"])
        self.assertIn(self.body["steps"][1]["input"], shown["question"])
        self.assertNotIn(str(self.source), str(shown))
        self.assertEqual(list(self.output.iterdir()), [])
        # Neither legacy manual registration nor a naked approval can opt in.
        self.base.plan_proc("register", packet=self.base.offer(shown, "manual"), root=True, rc=4)
        packet = self.allow()
        self.base.plan_proc("approve", packet=self.base.owner_choice("anon-card", self.rev), root=True, rc=4)
        state = self.relay("status")
        self.assertFalse(state["approval_recorded"] or state["start_observed"])
        self.assertEqual(state["phase"], "displayed_waiting_owner")
        self.base.worker("1" * 64, rc=4)
        self.assertEqual(len(self.base.goal_rows()), 1)
        self.assertEqual(list(self.output.iterdir()), [])
        approved = self.relay("receive", packet)
        self.assertEqual(approved["phase"], "approved_waiting_original_worker")
        self.assertFalse(approved["claim_observed"] or approved["start_observed"])
        self.assertEqual(list(self.output.iterdir()), [])
        op = approved["operation_id"]
        self.verify(op, rc=4)
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = [pool.submit(self.base.worker, op, rc=None) for _ in range(3)]
            results = [j.result() for j in jobs]
        self.assertEqual(sorted(r["status"] for r in results),
                         ["completed", "denied_or_unconfirmed", "denied_or_unconfirmed"], str(results))
        result = next(r for r in results if r["status"] == "completed")
        self.assertTrue(result["start_observed"] and result["terminal_observed"] and result["isolated_worktree_edited"])
        self.assertFalse(result["source_checkout_modified"] or result["native_host_connected"])
        self.assertEqual(result["edited_files"], 2)
        self.assertFalse(self.relay("status")["requires_reconciliation"])
        self.assertEqual(self.base.goal_rows()[1:],
                         [(self.base.op, i, "PROGRESS", h) for i, h in enumerate(result["receipt_sha256"], 2)])
        self.assertEqual(len(list(self.output.iterdir())), 1)
        wt = next(self.output.iterdir()) / "worktree"
        self.assertTrue((wt / ".git").is_file())
        self.assertEqual(self.git("symbolic-ref", "--short", "HEAD", cwd=wt).decode().strip(), result["branch"])
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=wt).decode().strip(), self.head)
        self.assertEqual(self.git("rev-list", "--count", "HEAD", cwd=wt), b"1\n")
        self.assertEqual(self.git("remote", cwd=wt), b"")
        self.assertEqual(self.git("fsck", "--no-reflogs", cwd=wt), b"")
        self.assertEqual(self.git("diff", "--name-only", cwd=wt), b"README.md\nsrc/main.py\n")
        diff = self.git("diff", "--no-ext-diff", "--no-textconv", "--no-color", "--binary", "--full-index",
                        "HEAD", "--", cwd=wt)
        self.assertEqual(hashlib.sha256(diff).hexdigest(), result["diff_sha256"])
        self.assertIn("先审核，再明确批准。", (wt / "README.md").read_text(encoding="utf-8"))
        self.assertIn("N = 2", (wt / "src/main.py").read_text(encoding="utf-8"))
        self.assertEqual(self.git("branch", "--list"), b"* main\n")
        self.assertEqual(self.git("status", "--porcelain"), b"")
        self.assertEqual(self.original, self.base.file_state(self.readme, self.py))
        before_replay = self.relay("status")
        self.relay("receive", packet, rc=4)
        self.assertEqual(before_replay, self.relay("status"))
        frozen = self.base.file_state(self.base.db, *self.base.plan.iterdir(), wt / "README.md", wt / "src/main.py")
        self.assertTrue(self.verify(op)["worktree_verified_now"])
        self.assertEqual(frozen, self.base.file_state(self.base.db, *self.base.plan.iterdir(), wt / "README.md", wt / "src/main.py"))
        self.verify("f" * 64, rc=4)
        config = wt.parent / "base.git/config"
        clean = config.read_bytes()
        config.write_bytes(clean + b"\n# not the original config\n")
        self.assertEqual(self.verify(op, rc=4)["reason"], "plan_repo_output_configuration_changed")
        config.write_bytes(clean)
        (wt / "README.md").write_text("manual edit\n", encoding="utf-8")
        self.verify(op, rc=4)
        self.assertTrue(self.relay("status")["terminal_observed"])  # Historical receipt, not live output.
        self.base.worker(op, rc=4)
        self.assertEqual((wt / "README.md").read_text(), "manual edit\n")
        self.assertEqual(len(self.base.goal_rows()), 4)

    def test_wrong_room_owner_stale_revision_withdrawal_and_no_manual_fallback(self):
        self.draft()
        stale = self.allow()
        old = self.rev
        new = self.base.plan_proc("revise", "--expect", old, packet=self.body, root=True)
        self.rev = new["revision_sha256"]
        self.assertNotEqual(self.rev, old)
        self.relay("receive", stale, rev=old, rc=4)
        self.relay("register", self.accepted_display(self.prepare(), "current-card"))
        incoming = self.current_delivery("new")
        lookup = self.relay("lookup-decision", incoming)
        packet = self.current_reply(lookup, incoming, card="current-card")
        self.relay("receive", stale, rc=4)
        for key, value in (("room_id", "other-room"), ("author_id", "other-owner"),
                           ("reply_to_message_id", "anon-card"), ("text", "继续")):
            wrong = deepcopy(packet)
            wrong["observed"]["message"][key] = value
            self.relay("receive", wrong, rc=4)
        approved = self.relay("receive", packet)
        incoming = self.current_delivery("withdraw")
        choice = self.current_reply(self.relay("lookup-decision", incoming), incoming, card="current-card", agree=False)
        self.assertEqual(self.relay("receive", choice)["phase"], "withdrawn")
        self.base.worker(approved["operation_id"], rc=4)
        self.assertEqual(len(self.base.goal_rows()), 1)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_review_head_drift_cannot_authorize_even_if_selected_text_is_unchanged(self):
        self.draft(head=self.head[:10], rc=4)
        self.draft(head="a" * 40, rc=4)
        self.draft(parent=self.source, rc=4)
        self.draft()
        packet = self.allow()
        (self.source / "extra.md").write_text("A change to HEAD\n")
        self.assertNotEqual(self.commit(), self.head)
        self.relay("receive", packet, rc=4)
        self.assertFalse(self.relay("status")["approval_recorded"])
        self.assertEqual(len(self.base.goal_rows()), 1)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_head_after_choice_dirty_input_wrong_worker_or_occupied_destination_reject_before_claim(self):
        self.draft()
        a = self.relay("receive", self.allow())
        op = a["operation_id"]
        grant, ticket, work = self.base.assign(3)
        self.base.goal_proc("claim", grant=grant)
        self.base.goal_proc("started", "--operation", work, grant=grant)
        self.base.worker(op, grant=grant, ticket=ticket, rc=4)
        self.readme.write_text("uncommitted user changes\n")
        self.base.worker(op, rc=4)
        self.readme.write_bytes(self.original[0][0])
        occupied = self.output / a["branch"].split("/")[1]
        occupied.symlink_to(self.source, target_is_directory=True)
        self.base.worker(op, rc=4)
        self.assertTrue(occupied.is_symlink())
        occupied.unlink()
        (self.source / "new.txt").write_text("different commit\n")
        self.commit()
        self.assertEqual(self.base.worker(op, rc=4)["reason"], "plan_repo_head_changed_revise_required")
        self.assertFalse(self.relay("status")["claim_observed"])
        self.assertEqual(list(self.output.iterdir()), [])

    def test_rules_are_data_and_no_code_runs(self):
        for change in ({"action": "shell"}, {"input": "../README.md"}, {"input": ".git/config"},
                       {"input": "not-selected.py"}, {"before": "missing"}, {"after": "x\ny"},
                       {"before": "先审核这版。", "after": "先审核这版。"}):
            body = deepcopy(self.body)
            body["steps"][0].update(change)
            self.draft(body=body, rc=4)
        invalid = deepcopy(self.body)
        invalid["steps"][1]["after"] = "N = ["
        self.draft(body=invalid, rc=4)
        self.draft(body={**self.body, "steps": self.body["steps"] + self.body["steps"][:1]}, rc=4)
        self.draft(body=self.base.base_recipe, rc=4)
        (self.source / "link").symlink_to("README.md")
        self.head = self.commit()
        self.draft(rc=4)
        self.assertFalse(self.base.plan.exists())
        self.assertEqual(list(self.output.iterdir()), [])

    def test_json_after_image_refuses_duplicate_keys_and_nonfinite_constants(self):
        (self.source / "values.json").write_text('{"a":1, "nested":{"b":2, "c":3}}\n')
        self.head = self.commit()
        for old, new in (('"c"', '"b"'), ("2", "NaN"), ("2", "Infinity"), ("2", "-Infinity"), ("2", "9e9999")):
            step = {"action": "repo-replace-literal", "input": "values.json", "before": old, "after": new}
            rejected = self.draft(body={**self.body, "steps": [step]}, inputs=["values.json"], rc=4)
            self.assertEqual(rejected["reason"], "plan_repo_invalid_result_text_or_syntax")
        self.assertFalse(self.base.plan.exists())
        step = {"action": "repo-replace-literal", "input": "values.json", "before": "2", "after": "2.75"}
        self.assertIn("2.75", self.draft(body={**self.body, "steps": [step]}, inputs=["values.json"])["question"])

    def test_attributes_and_gitlinks_in_other_tree_entries_are_rejected(self):
        attributes = self.source / "src/.gitattributes"
        attributes.write_text("*.py filter=blocked\n")
        self.head = self.commit()
        self.assertEqual(self.draft(rc=4)["reason"], "plan_repo_unsupported_tree_entry")
        attributes.unlink()
        self.git("add", "-u")
        self.git("update-index", "--add", "--cacheinfo", "160000," + self.head + ",nested")
        self.git("-c", "user.name=Test", "-c", "user.email=test@invalid", "commit", "--no-gpg-sign", "-m", "gitlink")
        self.head = self.git("rev-parse", "HEAD").decode().strip()
        self.assertEqual(self.draft(rc=4)["reason"], "plan_repo_unsupported_tree_entry")
        self.assertFalse(self.base.plan.exists())
        self.assertEqual(list(self.output.iterdir()), [])

    def test_expiry_after_staging_never_replaces_target_or_starts_over(self):
        self.draft()
        approved = self.relay("receive", self.allow())
        sys.path.insert(0, str(fixture.PACKAGE / "server"))
        self.addCleanup(sys.path.remove, str(fixture.PACKAGE / "server"))
        import ieh_plan_work as impl
        real_clock = impl.repo.clock_ms

        def clock():
            # The first post-fsync authorisation gate sees an expired card.
            staged = any(self.output.glob("*/worktree/.ieh-stage-*"))
            return real_clock() + (600_000 if staged else 0)

        with patch.dict(os.environ, {"HOME": str(self.base.home)}), patch.object(impl.repo, "clock_ms", clock):
            with self.assertRaisesRegex(impl.IEHError, "expired_or_changed"):
                impl.work(self.base.plan, approved["operation_id"], self.base.grant, self.base.ticket)
        wt = next(self.output.iterdir()) / "worktree"
        self.assertEqual((wt / "README.md").read_bytes(), self.original[0][0])
        self.assertEqual((wt / "src/main.py").read_bytes(), self.original[1][0])
        self.assertEqual(self.relay("status")["phase"], "started_terminal_unconfirmed")
        self.assertTrue(self.relay("status")["requires_reconciliation"])
        self.base.worker(approved["operation_id"], rc=4)
        self.assertEqual(len(self.base.goal_rows()), 3)

    def test_exact_chatgpt_readback_needs_original_card_reference_and_seal_at_claim(self):
        self.draft()
        display = self.accepted_display(self.prepare())
        self.relay("register", display)
        delivery = self.current_delivery()
        ask = self.relay("lookup-decision", delivery)
        reply = {"delivery": delivery, "lookup_sha256": ask["lookup_sha256"],
                 "verified_context": {"unchanged_and_visible": True, "current_and_unwithdrawn": True},
                 "read_result": {"room_id": fixture.ROOM, "before": [], "after": [], "partial": False,
                     "message": {"channel": "chatgpt", "author": "user", "author_id": fixture.OWNER,
                                 "message_id": delivery["message_id"], "reply_to_id": "anon-ref:anon-card",
                                 "sent_at": self.stamp(), "selection": 0, "content": fixture.LABEL, "deleted_at": None}}}
        self.relay("receive-chatgpt", reply, rc=4)
        display["verified_card_context"] = {"accepted_card_message_id": "anon-card",
                                            "canonical_reply_reference": "anon-ref:anon-card"}
        self.relay("register", display)
        invalid = deepcopy(reply)
        invalid["read_result"]["message"]["reply_to_id"] = "anon-card"
        self.relay("receive-chatgpt", invalid, rc=4)
        state = self.relay("receive-chatgpt", reply)
        self.assertEqual(state["phase"], "approved_waiting_original_worker")
        self.assertFalse(state["native_host_connected"])
        (self.base.plan / "ieh-plan-room-relay.json").rename(self.base.root / "lost-relay-seal")
        self.assertEqual(self.base.worker(state["operation_id"], rc=4)["reason"], "plan_repo_sealed_room_offer_required")
        self.assertEqual(len(self.base.goal_rows()), 1)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_goal_paused_between_start_and_import_prevents_any_workspace_write(self):
        self.draft()
        approved = self.relay("receive", self.allow())
        sys.path.insert(0, str(fixture.PACKAGE / "server"))
        self.addCleanup(sys.path.remove, str(fixture.PACKAGE / "server"))
        import ieh_plan_work as impl
        real = impl.repo._import

        def pause_after_compute(*args):
            self.base.goal_proc("pause")
            real(*args)

        with patch.dict(os.environ, {"HOME": str(self.base.home)}), patch.object(
                impl.repo, "_import", side_effect=pause_after_compute):
            with self.assertRaises((impl.external.ExternalError, impl.ledger.StateError)):
                impl.work(self.base.plan, approved["operation_id"], self.base.grant, self.base.ticket)
        self.assertEqual(self.relay("status")["phase"], "started_terminal_unconfirmed")
        self.assertEqual(list(self.output.iterdir()), [])
        self.base.worker(approved["operation_id"], rc=4)
        self.assertEqual(len(self.base.goal_rows()), 3)

    def test_after_verified_start_failure_remains_reconcile_only_even_across_cli_restarts(self):
        self.draft()
        a = self.relay("receive", self.allow())
        sys.path.insert(0, str(fixture.PACKAGE / "server"))
        self.addCleanup(sys.path.remove, str(fixture.PACKAGE / "server"))
        import ieh_plan_work as impl
        real = impl.repo.materialize

        def fail_after_edit(*args):
            real(*args)
            raise TimeoutError("lost terminal")

        with patch.dict(os.environ, {"HOME": str(self.base.home)}), patch.object(
                impl.repo, "materialize", side_effect=fail_after_edit):
            with self.assertRaises(TimeoutError):
                impl.work(self.base.plan, a["operation_id"], self.base.grant, self.base.ticket)
        s = self.relay("status")
        self.assertEqual(s["phase"], "started_terminal_unconfirmed")
        self.assertTrue(s["claim_observed"] and s["start_observed"])
        self.assertIsNone(s["isolated_worktree_edited"])
        self.assertTrue(s["requires_reconciliation"])
        self.assertFalse(s["terminal_observed"])
        self.assertEqual(len(self.base.goal_rows()), 3)
        self.assertEqual(len(list(self.output.iterdir())), 1)
        self.base.worker(a["operation_id"], rc=4)
        self.verify(a["operation_id"], rc=4)
        self.assertEqual(s, self.relay("status"))
        self.assertEqual(self.original, self.base.file_state(self.readme, self.py))


if __name__ == "__main__":
    unittest.main(verbosity=2)
