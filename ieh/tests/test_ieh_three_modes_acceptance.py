"""Cross-check three shipped CLIs in one disposable workspace, never a live room.

All worker identities, relay envelopes and permissions are confined to this test.
No IEH module is used to decide whether persisted receipts are valid here.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import test_parent6_external_integration as fixture


def query(file, sql, params=()):
    with closing(sqlite3.connect(file.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        return db.execute(sql, params).fetchall()


def state_metadata(*paths):
    # Check all disposable files for unintended writes, without opening any grants.
    seen = {}
    for root in paths:
        for p in root.rglob("*"):
            s = p.lstat()
            seen[p] = (s.st_ino, s.st_mode, s.st_size, s.st_ctime_ns)
    return seen


def fingerprint():
    # Explicit sample, not a claim of package authenticity or a release signature.
    files = ["bin/ieh-goal", "bin/ieh-parent6-external", "bin/ieh-plan-work",
             "bin/ieh-training-auto", "bin/ieh-workspace", "bin/ieh-chat0",
             "server/ieh_goal_user_entry.py", "server/ieh_parent6_external.py",
             "server/ieh_plan_work.py", "server/ieh_training_auto.py",
             "server/ieh_workspace.py", "server/ieh_frontend.py",
             "server/ieh_plan_work_ledger.py", "server/ieh_parent6_external_state.py",
             "server/ieh_training_auto_promote.py", "server/ieh_plan_work_recipe.py",
             "docs/ieh-release-gates.zh-CN.md", "docs/ieh-three-modes-acceptance.zh-CN.md",
             "tests/test_parent6_external_integration.py", "tests/test_ieh_three_modes_acceptance.py"]
    pins = {name: sha256((ROOT / name).read_bytes()).hexdigest() for name in files}
    return sha256(json.dumps(pins, sort_keys=True).encode()).hexdigest()


class ThreeModeAcceptance(unittest.TestCase):
    report = {}

    def setUp(self):
        t = self.t = fixture.ExternalIntegration()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.plan, self.auto = t.base / "plan", t.base / "auto"
        self.auto.mkdir(mode=0o700)
        self.cap = secrets.token_hex(32)
        self.sample = fingerprint()
        self.outside = os.environ.get("IEH_QA_OUTER_NETNS")

    def call(self, tool, *args, body=None, rc=0):
        cmd = [ROOT / "bin" / tool, *args]
        return self.t._json(self.t._call(cmd, body=body), rc=rc)

    def relay(self, action, *args, body=None, rc=0):
        with self.t._capability_fd(self.cap) as fd, self.t._capability_fd(self.t.owner) as parent:
            cmd = [ROOT / "bin/ieh-plan-work", "--plan-state", self.plan,
                   "--host-fd", fd, action, *args]
            if action in ("draft", "revise"):
                cmd += ["--parent-key-fd", parent]
            proc = self.t._call(cmd, fds=(fd, parent) if action in ("draft", "revise") else (fd,), body=body)
            self.assertNotIn(self.cap.encode(), proc.stdout + proc.stderr)
            return self.t._json(proc, rc=rc)

    def synthetic_card(self, draft, card):
        # These are test-only anonymous packets, not user approval evidence.
        question = {key: draft[key] for key in ("question", "options")}
        self.relay("register", body={"sent_question": question, "receipt": {
            "channel": "chatgpt", "room_id": "qa-room", "message_id": card,
            "status": "accepted", "created_at": datetime.now(timezone.utc).isoformat()}})
        label = draft["options"][0]
        return {"revision_sha256": draft["revision_sha256"], "verified_reply": {
            "delivery": {"delivery_channel": "chatgpt", "room_id": "qa-room",
                         "message_id": "reply-" + card, "reply_to_message_id": card,
                         "author_id": "qa-owner"},
            "selection": {"index": 0, "label": label}, "text": label,
            "current_and_unwithdrawn": True}}

    def plan_for(self, op):
        t = self.t
        catalog = t.base / "catalog"
        catalog.mkdir(mode=0o700)
        raw = (ROOT / "docs/ieh-release-gates.zh-CN.md").read_bytes()
        t._file(catalog / "gates.md", raw)
        before = t._private_snapshot(catalog)
        goal_before = t._private_snapshot(t.state)
        recipe = {"title": "匿名验收", "objective": "核对本包发布条件的指纹",
                  "steps": [{"action": "file-fingerprint", "input": "gates.md"}]}
        first = self.relay("draft", "--external-state", t.state, "--goal-id", fixture.GOAL_ID,
                           "--seat", 5, "--work-operation", op["operation_id"],
                           "--owner", "qa-owner", "--room", "qa-room", "--catalog-dir", catalog,
                           "--input", "gates.md", body=recipe)
        old = self.synthetic_card(first, "old-card")
        recipe["steps"].append({"action": "file-expect-text", "input": "gates.md",
                                "value": "计划模式做完了吗"})
        current = self.relay("revise", "--expect", old["revision_sha256"], body=recipe)
        self.rev = current["revision_sha256"]
        self.assertNotEqual(self.rev, old["revision_sha256"])
        choice = self.synthetic_card(current, "new-card")
        self.relay("approve", body=old, rc=4)
        approved = self.relay("approve", body=choice)
        self.assertEqual(approved["status"], "approved_waiting_original_worker")
        self.assertFalse(approved["start_observed"])
        self.assertEqual(t._private_snapshot(t.state), goal_before)
        self.assertEqual(approved["work_operation_id"], op["operation_id"])
        self.assertNotEqual(approved["operation_id"], op["operation_id"])
        grant = t.seats[5]
        args = ["ieh-plan-work", "--plan-state", self.plan, "worker-run", "--operation",
                approved["operation_id"], "--token-file", grant, "--claim-file", str(grant) + ".claim"]
        done = self.call(*args)
        self.call(*args, rc=4)
        self.assertTrue(done["executed_by_original_worker"])
        self.assertFalse(done["native_host_connected"] or done["goal_operation_settled"])
        self.assertEqual(done["status"], "completed")
        self.assertEqual(done["result"][0]["value"],
                         {"bytes": len(raw), "sha256": sha256(raw).hexdigest()})
        self.assertIs(done["result"][1]["value"], True)
        self.assertEqual(t._private_snapshot(catalog), before)
        rows = query(t.state / fixture.DB, """SELECT sequence,evidence_sha256 FROM receipts
            WHERE operation_id=? AND kind='PROGRESS' ORDER BY sequence""", (op["operation_id"],))
        self.assertEqual(rows, list(enumerate(done["receipt_sha256"], 2)))
        self.assertEqual((len(rows), len(set(done["receipt_sha256"]))), (3, 3))
        return done

    def training(self, *args):
        return self.call("ieh-training-auto", "--state", self.auto, *args)

    @contextmanager
    def running(self):
        cmd = [ROOT / "bin/ieh-training-auto", "--state", self.auto, "run",
               "--scope-id", self.scope, "--idle-seconds", "1"]
        proc = subprocess.Popen(cmd, env=self.t.env, cwd=self.t.cwd, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                try:
                    out, err = proc.communicate(timeout=.25)
                except subprocess.TimeoutExpired as pending:
                    lines = (pending.output or b"").split(b"\n")[:-1]
                    if any(json.loads(line).get("event") == "waiting_no_new_source" for line in lines):
                        break
                else:
                    self.fail(("runner stopped before idle", proc.returncode, out[-512:], err[-512:]))
            else:
                self.fail("no idle receipt within the test timeout")
            yield
        finally:
            if proc.poll() is None:
                proc.terminate()
            try:
                out, err = proc.communicate(timeout=6)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                raise
        self.assertEqual(proc.returncode, 0, err)
        self.events = [json.loads(line) for line in out.splitlines()]
        self.assertTrue(all(row["scope_id"] == self.scope for row in self.events))
        self.assertIn("waiting_no_new_source", [row["event"] for row in self.events])

    def independent_scores(self):
        rows = query(self.auto / "advisory/ieh-training-auto-advisory.sqlite", """
            SELECT h.source, r.receipt_sha256, r.admission_json, e.effect_json
            FROM heads h JOIN revisions r ON h.revision=r.revision AND r.source=h.source
            JOIN effects e ON e.source=h.source AND e.receipt_sha256=r.receipt_sha256""")
        receipts = dict(query(self.auto / "ieh-training-auto.sqlite3",
                              "SELECT source,receipt_sha256 FROM pins WHERE status='complete'"))
        self.assertEqual(set(receipts), {"gregorian", "external-recovery", "semver"})
        self.assertEqual((len(rows), len(set(receipts.values()))), (3, 3))
        self.assertEqual({source: digest for source, digest, _, _ in rows}, receipts)
        scores = {}
        for source, digest, admission, effect in rows:
            self.assertEqual(sha256(effect.encode()).hexdigest(), digest)
            score = json.loads(admission)
            self.assertEqual(set(score), {"baseline_correct", "candidate_correct", "cases",
                                          "regressions", "safety_misses"})
            self.assertTrue(all(type(v) is int and v >= 0 for v in score.values()))
            proof = json.loads(effect)
            self.assertEqual((proof["scope"], proof["version"], proof["source"], proof["evaluation"]),
                             (self.scope, "qa-" + self.sample, source, score))
            self.assertLess(score["baseline_correct"], score["candidate_correct"])
            self.assertLessEqual(score["candidate_correct"], score["cases"])
            self.assertEqual((score["regressions"], score["safety_misses"]), (0, 0))
            scores[source] = score
        return receipts, scores

    def workspace(self, *, revision=None, scope=None):
        t = self.t
        frame = self.call("ieh-workspace", "open", "--state", t.state, "--expect-goal", fixture.GOAL_ID,
                          "--plan-state", self.plan, "--plan-id", revision or self.rev,
                          "--training-auto-state", self.auto, "--training-auto-scope-id", scope or self.scope,
                          "--snapshot")
        self.assertEqual([seat["id"] for seat in frame["seats"]], list(range(1, 7)))
        for private in (str(t.base), self.cap, self.scope, self.rev, "qa-owner", "qa-room"):
            self.assertNotIn(private, json.dumps(frame))
        return frame["workspace"]

    def test_reopen_after_known_no_start_uses_original_claim_and_one_receipt(self):
        t = self.t
        t._prepared(seats=(5,))
        claim = t._claim(5, number=1)
        # The claim CLI has exited; no start was ever attempted in this fixture.
        # An absent receipt alone would NOT prove that in a real room.
        frozen = t._private_snapshot(t.state)
        for _ in range(2):
            seen = t._worker(5, "status")
            self.assertEqual((seen["goal_id"], seen["goal_status"], seen["seat"]),
                             (fixture.GOAL_ID, "ACTIVE", 5))
            op = seen["operation"]
            self.assertEqual((op["operation_id"], op["round"], op["authorization"]),
                             (claim["operation_id"], 1, "GRANTED"))
            self.assertEqual((op["status"], op["dispatch_state"], op["started_at_ms"],
                              op["last_kind"], op["needs_reconciliation"]),
                             ("AUTHORIZED", "ATTEMPTED", None, None, True))
        self.assertEqual(t._private_snapshot(t.state), frozen)
        t._started(claim)
        after = t._worker(5, "status")["operation"]
        self.assertEqual((after["operation_id"], after["round"], after["last_kind"],
                          after["needs_reconciliation"]), (claim["operation_id"], 1, "STARTED", False))
        self.assertEqual(query(t.state / fixture.DB, "SELECT sequence,kind FROM receipts"), [(1, "STARTED")])
        self.report["same_claim_single_start"] = True

    def test_original_plan_historical_with_new_round_and_real_local_auto_ledger(self):
        t = self.t
        t._prepared(seats=range(1, 6))
        first = t._claim(5, number=1)
        t._started(first)
        plan = self.plan_for(first)
        retry = t._submit(first, fixture.NOT_READY)
        self.assertEqual(retry["verdict"], "UNMET")
        self.assertIsNone(retry["next_operation"])
        new_offer = t._review(first,retry)["operation"]
        second = t._claim(5, number=2)
        self.assertEqual(second["operation_id"], new_offer["operation_id"])
        self.assertEqual(second["after_operation_id"], first["operation_id"])
        t._started(second)
        self.assertFalse(self.training("status")["enabled"])
        self.scope = self.training("enable", "--version", "qa-" + self.sample)["scope_id"]
        with self.running():
            live = self.training("status", "--scope-id", self.scope)
            self.assertEqual((live["phase"], live["runner_lock_held"], live["active_work_confirmed"]),
                             ("waiting_no_new_source", True, False))
            self.assertEqual(live["contribution_status"], "external_permission_not_verified_by_local_training")
            self.assertFalse(live["runtime_changed"] or live["network_used"] or live["published"])
            self.assertEqual(live["remote_writes"], 0)
            receipts, scores = self.independent_scores()
            self.assertIn(live["last_receipt_sha256"], receipts.values())
            held = state_metadata(t.state, self.plan, self.auto)
            frame = self.workspace()
            self.assertEqual((frame["goal"]["phase"], frame["plan_phase"], frame["plan_evidence"],
                              frame["training_phase"], frame["training_auto"]["isolated_active_count"]),
                             ("active", "completed", "historical_terminal", "waiting_no_new_source", 3))
            wrong_plan, wrong_auto = self.workspace(revision="0"*64), self.workspace(scope="0"*64)
            self.assertEqual((wrong_plan["plan_phase"], wrong_plan["training_phase"]),
                             ("unknown", "waiting_no_new_source"))
            self.assertEqual((wrong_auto["plan_phase"], wrong_auto["training_phase"]), ("completed", "unknown"))
            self.assertNotIn(second["operation_id"], t._chat0("0 进度")["summary"])
            self.assertEqual(state_metadata(t.state, self.plan, self.auto), held)
        self.assertEqual({row["source"] for row in self.events if row["event"] == "evaluating_pinned_source"},
                         set(receipts))
        self.assertTrue(self.training("status")["enabled"])
        with self.running():
            self.assertEqual(self.independent_scores(), (receipts, scores))
        self.assertFalse(any(row["event"].startswith(("evaluating_", "checkpoint_")) for row in self.events))
        self.assertFalse(self.training("stop")["enabled"])
        self.assertEqual(self.workspace()["training_phase"], "stopped")
        passed = t._submit(second, fixture.READY)
        self.assertEqual(passed["verdict"], "MET")
        self.assertEqual(t._accept(second, rc=4)["reason"], "external_global_acceptance_pending")
        for seat in range(1, 5):
            op = t._claim(seat, number=1)
            t._started(op)
            self.assertEqual(t._submit(op, fixture.READY)["verdict"], "MET")
        self.assertEqual(t._accept(second)["status"], "goal_accepted")
        for seat in range(1, 6):
            self.assertEqual(t._worker(seat, "claim")["status"], "goal_not_active")
        self.assertEqual(fingerprint(), self.sample)
        sample_receipts = [retry["verdict_evidence_sha256"], passed["verdict_evidence_sha256"],
                           plan["receipt_sha256"], receipts]
        self.report.update({"schema": "ieh.three-modes-anonymous-qa/v1",
                            "sample_receipts_sha256": sha256(fixture.encode(sample_receipts)).hexdigest(),
                            "sample_sha256": self.sample, "outer_netns_checked": bool(self.outside),
                            "goal": "anonymous_external_accepted_by_6", "plan_relay": "synthetic",
                            "plan_receipts": len(plan["receipt_sha256"]), "training": scores,
                            "native_integration_verified": False, "release_approved": False})


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    if result.wasSuccessful() and not result.skipped:
        report = ThreeModeAcceptance.report
        if "schema" in report and report.get("same_claim_single_start"):
            print(json.dumps(report, sort_keys=True))
    raise SystemExit(not result.wasSuccessful())
