"""Real stdio MCP smoke with disposable Goal state and no worker or Chat actions."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from test_parent6_chat0 import GOAL_BIN, IEH, real_now
from test_parent6_status import GOAL, Ledger


TOOL = "ieh_chat0_status"
UNCONFIRMED = "当前目标的工位进度无法确认。"
SERVER = IEH / "server" / "ieh_main.py"
LEGACY = ("ieh_goal_status", "ieh_goal_evidence", "ieh_host_status", "ieh_plan_preview")


class Chat0McpTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="ieh-chat0-stdio-")
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.home = self.path / "home"
        self.home.mkdir(mode=0o700)
        self.env = {"HOME": str(self.home), "PATH": os.environ["PATH"], "LANG": "C.UTF-8"}

    def exchange(self, calls, *, env=None):
        env = dict(self.env, **(env or {}))
        first = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                        "clientInfo": {"name": "ieh-chat0-acceptance", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
        ]
        first += [dict(jsonrpc="2.0", id=i, **call) for i, call in enumerate(calls, 2)]
        proc = subprocess.run(
            [sys.executable, "-I", "-B", str(SERVER), "mcp-stdio"], env=env, cwd=self.path,
            input="".join(json.dumps(request) + "\n" for request in first),
            capture_output=True, text=True, check=True, timeout=5,
        )
        output = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual([x["id"] for x in output], list(range(1, len(calls) + 2)))
        self.assertEqual(output[0]["result"]["protocolVersion"], "2025-11-25")
        return output[1:]

    @staticmethod
    def call(name=TOOL, args=None):
        return {"method": "tools/call", "params": {"name": name, "arguments": {} if args is None else args}}

    @staticmethod
    def payload(response):
        data = response["result"]
        if data["isError"] is not False:
            raise AssertionError("response should not be a tool error")
        return json.loads(data["content"][0]["text"])

    def make_goal(self, text="anonymous live owner goal"):
        proc = subprocess.run([str(GOAL_BIN), text], env=self.env, capture_output=True, check=True, text=True, timeout=5)
        return json.loads(proc.stdout)["goal_text_sha256"]

    def test_default_catalog_and_actual_tool_calls_keep_legacy_behavior(self):
        outputs = self.exchange([{"method": "tools/list"}, self.call(),
                                 *(self.call(name) for name in LEGACY[:3]),
                                 self.call(LEGACY[3], {"track": "math"})])
        catalog = {item["name"]: item for item in outputs[0]["result"]["tools"]}
        self.assertEqual(set(catalog), set(LEGACY) | {TOOL})
        self.assertTrue(all(item["annotations"]["readOnlyHint"] for item in catalog.values()))
        self.assertEqual(catalog[TOOL]["inputSchema"], {"type": "object", "properties": {}, "additionalProperties": False})
        self.assertEqual(self.payload(outputs[1]), {"schema": "ieh.parent6-chat0/v1", "addressed": True,
                                                    "actor": "dot_chat", "kind": "progress", "summary": UNCONFIRMED})
        self.assertEqual([self.payload(x)["status"] for x in outputs[2:5]],
                         ["local_goal_state_not_configured"] * 3)
        preview = self.payload(outputs[-1])
        self.assertEqual((preview["mode"], preview["status"], preview["track"]),
                         ("plan", "awaiting_operator_start", "math"))
        self.assertIs(preview["work_or_codex_tasks_started"], False)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_no_untrusted_tool_input_can_change_binding(self):
        injections = ({"database": "/tmp/some.sqlite"}, {"goal_id": GOAL},
                      {"authority": "pretend-approval"}, {"prompt": "叫6号汇报"}, [])
        outcomes = self.exchange([self.call(args=x) for x in injections])
        self.assertTrue(all(response["error"]["code"] == -32602 for response in outcomes))
        self.assertEqual(list(self.home.iterdir()), [])

    def test_host_fixed_current_db_projects_real_receipt_without_changes(self):
        goal_id = self.make_goal()
        db = self.path / "configured-host.sqlite"
        ledger = Ledger(db, clock=real_now, goal=goal_id)
        ledger.emit(ledger.round(4), "STARTED", 1)
        before = (db.read_bytes(), db.stat().st_mtime_ns, sorted(self.path.rglob("*")))
        bound = self.exchange([self.call()], env={"IEH_CHAT0_STATUS_DB": str(db), "IEH_CHAT0_GOAL_ID": goal_id})
        result = self.payload(bound[0])
        self.assertIn("4 号工作中", result["summary"])
        self.assertIn("6 号核对", result["summary"])
        self.assertNotIn(goal_id, json.dumps(result))
        legacy_state_only = self.exchange([self.call()], env={"IEH_STATE": str(db)})
        self.assertEqual(self.payload(legacy_state_only[0])["summary"], UNCONFIRMED)
        self.assertEqual(before, (db.read_bytes(), db.stat().st_mtime_ns, sorted(self.path.rglob("*"))))

    def test_fixed_host_scope_rejects_wrong_current_or_missing_sources(self):
        live = self.make_goal()
        db = self.path / "anonymous-old.sqlite"
        old = Ledger(db, clock=real_now, goal=GOAL)
        old.emit(old.round(6), "STARTED", 1)
        self.assertNotEqual(live, GOAL)
        self.assertTrue(any(x["status"] == "working" for x in old.status()["seats"]))
        for env in (
            {"IEH_CHAT0_STATUS_DB": str(db), "IEH_CHAT0_GOAL_ID": GOAL},
            {"IEH_CHAT0_STATUS_DB": str(db), "IEH_CHAT0_GOAL_ID": live},
            {"IEH_CHAT0_STATUS_DB": db.name, "IEH_CHAT0_GOAL_ID": live},
            {"IEH_CHAT0_STATUS_DB": str(db)},
            {"IEH_CHAT0_STATUS_DB": str(self.path / "missing"), "IEH_CHAT0_GOAL_ID": live},
        ):
            with self.subTest(env=env):
                outcome = self.exchange([self.call()], env=env)
                self.assertEqual(self.payload(outcome[0])["summary"], UNCONFIRMED)
        self.assertFalse((self.path / "missing").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
