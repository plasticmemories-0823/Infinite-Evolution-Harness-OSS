"""Public command/guide checks; only anonymous, temporary local scope."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
ENTRY = ROOT / "bin/ieh-training-mode"
GUIDE = ROOT / "docs/ieh-training-mode.zh-CN.md"


class TrainingManualTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="ieh-train-manual-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home, self.elsewhere, self.state = (self.root / n for n in ("home","elsewhere","mode"))
        for directory in (self.home, self.elsewhere, self.state):
            directory.mkdir(mode=0o700)
        self.env = {"HOME": str(self.home), "PATH": str(Path(sys.executable).parent) + ":" + os.defpath,
                    "LANG": "C.UTF-8", "IEH_OFFLINE": "1", "TMPDIR": str(self.root)}

    def run_cli(self, *args):
        self.assertTrue(os.access(ENTRY, os.X_OK), "candidate training launcher must be packaged")
        return subprocess.run([str(ENTRY), *map(str,args)], cwd=self.elsewhere, env=self.env, capture_output=True,
                              timeout=10, check=False)

    def assert_fresh(self):
        self.assertEqual(sorted(f.name for f in self.root.iterdir()), ["elsewhere","home","mode"])
        self.assertFalse(any(any(d.iterdir()) for d in (self.home,self.elsewhere,self.state)),
                         "manual, preview, and read-only status must not create a workspace file")

    def test_builtin_manual_is_exact_packaged_markdown_without_state(self):
        result = self.run_cli("manual")
        self.assertEqual(result.returncode,0,result.stderr.decode(errors="replace"))
        self.assertEqual(result.stdout,GUIDE.read_bytes(), "the manual must use the one packaged guide")
        for wording in ("IEH 可复用的规则", "不是 GPT", "外置续轮恢复","公历日期","待审核","reconcile_required"):
            self.assertIn(wording.encode(), result.stdout)
        self.assert_fresh()

    def test_help_names_supported_workflow(self):
        out = self.run_cli("--help")
        self.assertEqual(out.returncode, 0)
        for name in (b"manual",b"preview",b"status",b"enable",b"select",b"run",b"review",b"disable"):
            self.assertIn(name,out.stdout)
        self.assert_fresh()

    def test_preview_both_domains_and_fresh_status_do_not_prepare_state(self):
        for domain in ("gregorian","external-recovery"):
            out = self.run_cli("preview",domain)
            self.assertEqual(out.returncode,0,(domain,out.stdout,out.stderr))
            self.assertIn(domain.encode(),out.stdout)
        out = self.run_cli("--state",self.state,"status")
        self.assertEqual(out.returncode,0,(out.stdout,out.stderr))
        data = json.loads(out.stdout)
        self.assertIn("off", (data.get("status"),data.get("phase"),data.get("state")))
        self.assert_fresh()

    def test_preview_of_unregistered_remote_input_is_rejected(self):
        out = self.run_cli("--state",self.state,"preview","https://example.invalid/not-a-source")
        self.assertNotEqual(out.returncode,0)
        self.assert_fresh()


if __name__ == "__main__":
    unittest.main(verbosity=2)
