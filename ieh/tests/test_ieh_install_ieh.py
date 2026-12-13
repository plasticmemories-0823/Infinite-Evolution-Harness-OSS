"""System installer tests; Git fixtures are private and contain no user state.

Run in a checkout that includes install-ieh.py, not under a staged ieh/ alone.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "install-ieh.py"
ENV = {"LANG": "C.UTF-8", "PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1",
       "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0"}


def fingerprint(path):
    return [(str(p.relative_to(path)), p.lstat().st_ino, p.lstat().st_ctime_ns,
             hashlib.sha256(p.read_bytes()).digest() if not p.is_symlink() and p.is_file() else None)
            for p in sorted(path.rglob("*"))]


@unittest.skipUnless(SCRIPT.is_file(), "source-only installer; use the verified checkout")
class Install(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="ieh-install-check-")
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name).resolve()
        self.root = self.dir / "trusted mirror"
        self.root.mkdir(0o700)
        self.src = self.root / "ieh"
        shutil.copytree(ROOT / "ieh", self.src)
        self.installer = self.root / SCRIPT.name
        shutil.copyfile(SCRIPT, self.installer)
        self.pin = hashlib.sha256((self.src / "EXTERNAL-BUNDLE-MANIFEST.json").read_bytes()).hexdigest()
        self.prefix = self.dir / "独立 prefix"

    def call(self, *args, fail=None, prefix=None):
        task = subprocess.run(["/usr/bin/python3", "-I", "-B", "-S", self.installer, "--prefix",
                               prefix or self.prefix, *args], env=ENV, cwd=self.dir, capture_output=True, timeout=100)
        self.assertFalse(task.stderr)
        d = json.loads(task.stdout)
        self.assertNotIn(str(self.dir).encode(), task.stdout)
        self.assertIs(d["native_host_connected"], False)
        self.assertIs(d["automatic_dispatch"], False)
        if fail is None:
            self.assertEqual(task.returncode, 0, d.get("reason"))
            self.assertEqual(d["installation"], "current_verified")
            self.assertEqual(d["manifest_sha256"], self.pin)
        else:
            self.assertNotEqual(task.returncode, 0)
            self.assertEqual(d["status"], "blocked")
            if fail:
                self.assertEqual(d["reason"], fail)
        return d

    def pin_call(self, *args, **kwargs):
        return self.call("--manifest-sha256", self.pin, *args, **kwargs)

    def git(self, *args):
        return subprocess.check_output(["/usr/bin/git", "-C", self.root,
                                        "-c", "core.hooksPath=/dev/null", *args],
                                       stderr=subprocess.DEVNULL, env=ENV).decode().strip()

    def test_git_commit_and_second_install(self):
        self.git("init", "-q")
        self.git("add", "--", self.installer.name, self.src.name)
        self.git("-c", "user.name=Test", "-c", "user.email=test@localhost", "commit", "-qm", "Fixture")
        head = self.git("rev-parse", "HEAD")
        self.call("--commit", "a" * 40, fail="commit_mismatch")
        self.assertFalse(self.prefix.exists())
        first = self.call("--commit", head)
        before = fingerprint(self.prefix)
        again = self.call("--commit", head)
        self.assertFalse(first["reused_release"])
        self.assertTrue(again["reused_release"])
        self.assertEqual(first["connection_id"], again["connection_id"])
        self.assertEqual(fingerprint(self.prefix), before)
        self.assertEqual(first["status"], "prepared")
        self.assertEqual(first["external_verified_count"], 0)
        self.assertEqual(first["next_actions"][0]["caller"], "root")
        self.assertEqual(first["next_actions"][1]["seat"], 6)
        self.installer.write_text(self.installer.read_text() + "\n# modified after checkout\n")
        self.call("--commit", head, fail="installer_mismatch")
        self.assertEqual(fingerprint(self.prefix), before)

    def test_pinned_mirror_and_override(self):
        first = self.pin_call("--model", "gpt-6.3-astra", "--effort", "ultra")
        self.assertEqual(first["effort"], "ultra")
        self.assertEqual(first["status"], "prepared")
        again = self.pin_call()
        self.assertEqual(first["connection_id"], again["connection_id"])
        self.assertEqual(again["effort"], "ultra")
        before = fingerprint(self.prefix)
        self.pin_call("--effort", "persistent", fail="connect_profile_conflict")
        self.assertEqual(fingerprint(self.prefix), before)

    def test_reject_before_use(self):
        self.call("--manifest-sha256", "0" * 64, fail="manifest_sha256_mismatch")
        self.call("--manifest-sha256", self.pin, "--commit", "0" * 40, fail="invalid_arguments")
        self.call("--manifest-sha256", self.pin, "--manifest-sha256", self.pin, fail="invalid_arguments")
        self.pin_call(prefix=self.src / "private", fail="separate_prefix_required")
        extra = self.src / "unlisted"
        extra.write_text("x")
        self.pin_call(fail="incomplete_or_extra_entries")
        extra.unlink()
        changed = self.src / "bin/ieh-connect"
        changed.write_text("this is not a launcher")
        self.pin_call(fail="file_size_or_sha256_mismatch")
        checker = self.src / "server/ieh_bundle.py"
        checker.write_text("raise SystemExit(99)\n")
        self.pin_call(fail="bundle_verifier_mismatch")
        self.assertFalse(self.prefix.exists())

    def test_dont_redirect_or_take_over(self):
        old = self.dir / "old"
        old.mkdir(0o700)
        (old / "owner").write_bytes(b"kept")
        before = fingerprint(old)
        self.prefix.symlink_to(old)
        self.pin_call(fail="")
        self.prefix.unlink()
        self.pin_call(prefix=old, fail="existing_installation_conflict")
        self.assertEqual(before, fingerprint(old))
        self.prefix.mkdir(0o700)
        (self.prefix / "current").symlink_to("releases/" + "d" * 64)
        before = fingerprint(self.prefix)
        self.pin_call(fail="existing_installation_conflict")
        self.assertEqual(before, fingerprint(self.prefix))

    def test_parallel_installers_one_scope_only(self):
        with ThreadPoolExecutor(3) as pool:
            rows = list(pool.map(lambda _: self.pin_call(), range(3)))
        self.assertEqual(len({r["connection_id"] for r in rows}), 1)
        self.assertEqual(sum(not r["reused_release"] for r in rows), 1)
        self.assertEqual([p.name for p in (self.prefix / "releases").iterdir()], [self.pin])


if __name__ == "__main__":
    unittest.main()
