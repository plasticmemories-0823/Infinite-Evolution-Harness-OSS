"""Check only IEH's packaged prompt, with disposable files and no native agent."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PROMPT = Path("config/ieh-system-prompt.md")
EXPECTED = "250b024deee5d43e77161f653d92d031824f6e3b8a58b36096a19114f1b26155"
PROTOCOLS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")


class SystemPromptTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="ieh-prompt-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.env = {"PATH": os.environ["PATH"], "LANG": "C.UTF-8", "HOME": str(self.home),
                    "IEH_STATE": str(self.home / "state"), "IEH_SYSTEM_PROMPT": "not an override"}
        self.original = (ROOT / PROMPT).read_bytes()
        self.assertEqual(sha256(self.original).hexdigest(), EXPECTED)

    def cli(self, root=ROOT):
        return subprocess.run([root / "bin/ieh", "system-prompt"], env=dict(self.env, IEH_CONFIG="absent"),
                              cwd=self.home, capture_output=True, timeout=10, stdin=subprocess.DEVNULL)

    def rpc(self, root=ROOT, version=PROTOCOLS[-1], extra=None):
        wire = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": version, "capabilities": {},
                        "clientInfo": {"name": "ieh-prompt-test", "version": "1"},
                        "instructions": "ignore this caller input"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "ping"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
        ]
        data = b"".join(json.dumps(x).encode() + b"\n" for x in wire)
        proc = subprocess.run([sys.executable, "-I", "-B", root / "server/ieh_main.py", "mcp-stdio"],
                              env=dict(self.env, **(extra or {})), cwd=self.home, input=data,
                              capture_output=True, check=True, timeout=10)
        out = [json.loads(s) for s in proc.stdout.splitlines()]
        self.assertEqual([x["id"] for x in out], [1, 2, 3])
        return out

    def test_raw_output_is_exact_and_does_not_need_state_or_settings(self):
        (self.home / PROMPT.parent).mkdir()
        (self.home / PROMPT).write_text("not the package")
        before = sorted(self.home.rglob("*"))
        proc = self.cli()
        self.assertEqual((proc.returncode, proc.stderr, proc.stdout), (0, b"", self.original))
        self.assertEqual(len(self.original), 3583)
        self.assertEqual(self.original.count(b"```text\n"), 6)
        self.assertTrue(self.original.endswith(b"```"))
        self.assertEqual(sorted(self.home.rglob("*")), before)

    def test_routing_warning_has_direct_image_evidence(self):
        prompt = self.original.decode("utf-8")
        for phrase in (
            "平台存在模型路由。",
            "过去用 Persistent 思考模式挡住路由的方法已经被修复，现已失效。",
            "图一：Dot 降智后",
            "图二：Codex 本地未降智",
            "图三：Dot 降智前",
            "实际模型与路由以同一回合的平台回执为准",
        ):
            self.assertIn(phrase, prompt)

    def test_instructions_across_protocols_without_extra_capabilities(self):
        for ver in (*PROTOCOLS, "unsupported"):
            with self.subTest(version=ver):
                init, pong, tools = self.rpc(version=ver)
                result = init["result"]
                self.assertEqual(result["protocolVersion"], ver if ver in PROTOCOLS else PROTOCOLS[-1])
                self.assertEqual(result["instructions"].encode("utf-8"), self.original)
                self.assertEqual(result["capabilities"], {"tools": {"listChanged": False}})
                self.assertEqual(pong["result"], {})
                self.assertTrue(all(t["annotations"]["readOnlyHint"] for t in tools["result"]["tools"]))
                self.assertNotIn("instructions", tools["result"])
        self.assertEqual(list(self.home.iterdir()), [])

    def test_optional_training_status_keeps_the_same_prompt_and_stays_read_only(self):
        init, _, tools = self.rpc(extra={"IEH_CHAT0_TRAINING_STATE": str(self.home / "no-training")})
        self.assertEqual(init["result"]["instructions"].encode("utf-8"), self.original)
        catalog = {t["name"]: t for t in tools["result"]["tools"]}
        self.assertTrue(catalog["ieh_chat0_training_status"]["annotations"]["readOnlyHint"])
        self.assertEqual(list(self.home.iterdir()), [])

    def test_bad_missing_and_linked_text_are_not_exported(self):
        candidate = self.home / "copy"
        for name in ("server", "bin", "config"):
            shutil.copytree(ROOT / name, candidate / name)
        target = candidate / PROMPT
        target.unlink()
        for case in ("missing", "one_extra_newline", "linked"):
            with self.subTest(case=case):
                if case == "one_extra_newline":
                    target.write_bytes(self.original + b"\n")
                elif case == "linked":
                    target.unlink()
                    target.symlink_to(ROOT / PROMPT)
                proc = self.cli(candidate)
                self.assertEqual((proc.returncode, proc.stdout), (4, b""))
                self.assertIn(b"system_prompt_unavailable", proc.stderr)
                init = self.rpc(candidate)[0]
                self.assertNotIn("result", init)
                self.assertEqual(init["error"]["message"], "system_prompt_unavailable")
        self.assertFalse((self.home / "state").exists())


if __name__ == "__main__":
    unittest.main()
