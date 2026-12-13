"""Exact-scope Training Chat0 read acceptance using new anonymous state only."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

IEH = Path(__file__).resolve().parents[1]
SERVER = IEH / "server"
sys.path.insert(0, str(SERVER))
import ieh_parent6_chat0 as chat0
from ieh_training_mode_status import (
    OBSERVATION_TTL_MS, SOURCE_SCHEMA, UNCONFIRMED, project_training_status,
)

SCOPE = "34" * 32
ALTERNATE = "56" * 32
NOW = 1_800_000_000_000
CANDIDATE = "a8" * 32
EVIDENCE = "ec" * 32


def source(**changes):
    return dict({"schema": SOURCE_SCHEMA, "scope_id": SCOPE, "revision": 3,
                 "enabled": True, "phase": "pending_review", "selected_source": "external-recovery",
                 "candidate_sha256": CANDIDATE, "independent_evidence_sha256": EVIDENCE,
                 "independently_verified": True, "review_required": True,
                 "observed_at_ms": NOW-10, "updated_at_ms": NOW-100, "local_only": True,
                 "model_weights_changed": False, "runtime_changed": False, "read_only_live_worker_status": False,
                 "network_used": False, "applied": False, "published": False, "git_pr_created": False}, **changes)


class ProjectionTest(unittest.TestCase):
    def test_independent_improvement_requires_both_receipts_and_review(self):
        ok = project_training_status(source(), SCOPE, now_ms=NOW)
        self.assertEqual(ok["phase"], "pending_review")
        self.assertIs(ok["applied_to_live"], None)
        self.assertIn("改进已独立验证，等待批准", ok["summary"])
        for fields in ({"candidate_sha256": None}, {"independent_evidence_sha256": None},
                       {"independently_verified": False}, {"review_required": False},
                       {"selected_source": None}, {"enabled": False}, {"independently_verified": 1},
                       {"independent_evidence_sha256": CANDIDATE}, {"applied": True}):
            with self.subTest(fields=fields):
                self.assertEqual(project_training_status(source(**fields), SCOPE, now_ms=NOW)["summary"], UNCONFIRMED)

    def test_candidate_rejection_and_reconciliation_never_claim_application(self):
        evaluating = dict(independently_verified=False, review_required=False, independent_evidence_sha256=None)
        for phase, wording in (("selected", "训练候选，尚未独立验证"), ("evaluating", "当前是否仍在执行无法确认"),
                               ("rejected", "候选已拒绝"), ("reconcile_required", "仍待对账")):
            with self.subTest(phase=phase):
                result = project_training_status(source(phase=phase, **evaluating), SCOPE, now_ms=NOW)
                self.assertIn(wording, result["summary"])
                self.assertIsNone(result["applied_to_live"])

    def test_wrong_scope_stale_future_or_malformed_never_claim_work(self):
        for item, time in ((source(scope_id=ALTERNATE), NOW), (source(), NOW+OBSERVATION_TTL_MS),
                           (source(observed_at_ms=NOW+1), NOW), (source(updated_at_ms=NOW+1), NOW),
                           (source(schema="goal-receipt"), NOW), (source(revision=True), NOW),
                           (source(phase={"bad":"phase"}), NOW)):
            with self.subTest(item=item):
                result = project_training_status(item, SCOPE, now_ms=time)
                self.assertEqual(result["status"], "unknown")
                self.assertEqual(result["summary"], UNCONFIRMED)

    def test_never_exports_raw_evidence_scope_seed_or_signing_material(self):
        safe = project_training_status(source(seed="fake-seed", private_key="not-an-actual-key",
                                             note="never relay raw training notes", arguments={"x":"y"}),
                                       SCOPE, now_ms=NOW)
        out = json.dumps(safe)
        for text in (SCOPE, CANDIDATE, EVIDENCE, "fake-seed", "private_key",
                     "not-an-actual-key", "raw training notes"):
            self.assertNotIn(text, out)

    def test_chat_routes_training_only_and_refuses_mixed_actions(self):
        old = Mock(side_effect=AssertionError("training must not open old Goals"))
        value = project_training_status(source(), SCOPE, now_ms=NOW)
        reader = Mock(return_value=value)
        result = chat0.route_chat0("0 训练模式进度", goal_id=ALTERNATE,
                                   load_status=old, load_training_status=reader)
        self.assertEqual(result["summary"], value["summary"])
        self.assertEqual(chat0.route_chat0("0 训练进度", goal_id=ALTERNATE,
                                          load_status=old)["summary"], UNCONFIRMED)
        self.assertEqual(chat0.route_chat0("0 训练进度", load_training_status=lambda: {**value, "summary":"secret"}
                                          )["summary"], UNCONFIRMED)
        for message in ("0 好久不见", "0 先批准训练候选，再汇报训练进度",
                        "0 看训练进度并应用", "0 重新训练然后说进度", "01 训练进度"):
            with self.subTest(message=message):
                self.assertNotEqual(chat0.route_chat0(message, goal_id=ALTERNATE, load_status=old,
                                                      load_training_status=reader)["kind"], "progress")
        reader.assert_called_once_with()
        old.assert_not_called()


class RealReadTest(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory(prefix="ieh-current-training-chat0-")
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name).resolve()
        self.state=self.path/"state"
        self.home=self.path/"home"
        for x in (self.state,self.home):
            x.mkdir(mode=0o700)
        self.env={"HOME":str(self.home),"PATH":os.environ["PATH"],"LANG":"C.UTF-8"}

    def cli(self, *argv):
        proc=subprocess.run(list(map(str,argv)),cwd=self.path,env=self.env,capture_output=True,text=True,timeout=35)
        if proc.returncode:
            self.fail((proc.args[0],proc.returncode,proc.stdout,proc.stderr))
        return json.loads(proc.stdout)

    def controls(self,*args):
        return self.cli(IEH/"bin/ieh-training-mode","--state",self.state,*args)

    def chat(self, scope, *, at=None):
        return self.cli(IEH/"bin/ieh-chat0","--text","0 训练进度","--training-state",at or self.state,
                        "--training-scope-id",scope)

    def mcp(self, scope, *, args=None):
        records=[{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25"}},
                 {"jsonrpc":"2.0","id":2,"method":"tools/list"},
                 {"jsonrpc":"2.0","id":3,"method":"tools/call","params":
                  {"name":"ieh_chat0_training_status","arguments":args if args is not None else {}}}]
        env={**self.env,"IEH_CHAT0_TRAINING_STATE":str(self.state),"IEH_CHAT0_TRAINING_SCOPE_ID":scope}
        proc=subprocess.run([sys.executable,"-I","-B",str(SERVER/"ieh_main.py"),"mcp-stdio"],
                            cwd=self.path,env=env,capture_output=True,text=True,check=True,timeout=8,
                            input="".join(json.dumps(r)+"\n" for r in records))
        _, tools, result=[json.loads(x) for x in proc.stdout.splitlines()]
        entry=next(tool for tool in tools["result"]["tools"] if tool["name"]=="ieh_chat0_training_status")
        self.assertTrue(entry["annotations"]["readOnlyHint"])
        self.assertFalse(entry["inputSchema"]["additionalProperties"])
        if args:
            self.assertEqual(result["error"]["code"], -32602)
            return None
        self.assertFalse(result["result"]["isError"])
        return json.loads(result["result"]["content"][0]["text"])

    def fingerprint(self):
        return [
            (str(x.relative_to(self.path)), x.stat().st_mtime_ns,
             hashlib.sha256(x.read_bytes()).hexdigest() if x.is_file() else None)
            for x in sorted(self.path.rglob("*"))
        ]

    def test_unavailable_binding_stays_unknown_without_creation(self):
        before=self.fingerprint()
        self.assertEqual(self.chat(SCOPE,at=self.path/"absent")["summary"], UNCONFIRMED)
        self.assertEqual(self.mcp(SCOPE)["summary"], UNCONFIRMED)
        self.assertEqual(before,self.fingerprint())

    def test_real_training_cli_and_mcp_show_validated_candidate_without_writes(self):
        self.controls("enable")
        scope=self.controls("status")["scope_id"]
        self.assertIn("已启用",self.chat(scope)["summary"])
        self.controls("select","external-recovery")
        self.assertIn("已选定",self.chat(scope)["summary"])
        self.controls("run")
        trained=self.controls("status")
        self.assertEqual(trained["phase"],"pending_review",trained)
        self.assertTrue(trained["independently_verified"],trained)
        self.assertTrue(trained["review_required"],trained)
        before=self.fingerprint()
        common=self.chat(scope)
        self.assertIn("独立验证，等待批准",common["summary"])
        self.assertEqual(self.mcp(scope),common)
        self.assertEqual(self.mcp(ALTERNATE)["summary"],UNCONFIRMED)
        self.assertEqual(self.chat(ALTERNATE)["summary"],UNCONFIRMED)
        self.mcp(scope,args={"state":str(self.path/"foreign"),"scope_id":ALTERNATE})
        self.assertEqual(before,self.fingerprint())
        for secret in (scope,trained["candidate_sha256"],trained["independent_evidence_sha256"]):
            self.assertNotIn(secret,json.dumps(common))


if __name__ == "__main__":
    unittest.main(verbosity=2)
