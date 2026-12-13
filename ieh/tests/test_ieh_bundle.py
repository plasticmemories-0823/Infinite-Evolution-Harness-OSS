"""Real process tests. Only synthetic payloads and a fresh private prefix."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest


BIN = Path(__file__).resolve().parents[1] / "bin/ieh-bundle"
MANIFEST = "EXTERNAL-BUNDLE-MANIFEST.json"
LEGACY = "a" * 40


def write(path, data, mode=0o600):
    path.write_bytes(data)
    path.chmod(mode)
    return sha256(data).hexdigest()


def canonical(obj):
    return json.dumps(obj, sort_keys=True).encode()


class BundleCLI(unittest.TestCase):
    def setUp(self):
        outer = os.environ.get("IEH_QA_OUTER_NETNS")
        if outer:
            self.assertNotEqual(outer, os.readlink("/proc/self/ns/net"))
        td = tempfile.TemporaryDirectory(prefix="ieh-bundle-test-")
        self.addCleanup(td.cleanup)
        self.home = Path(td.name).resolve()
        self.prefix, self.src = self.home / "private", self.home / "checkout"
        self.current = self.prefix / "current"
        self.releases = self.prefix / "releases"
        self.prefix.mkdir(mode=0o700)
        self.src.mkdir(mode=0o700)
        self.probe = self.home / "unexpected-execution"
        self.payload = {
            "bin/ieh": ("0o700", b'#!/bin/sh\n: > "$HOME/unexpected-execution"\n'),
            "server/ieh_main.py": ("0o600", b'from pathlib import Path\n(Path.home()/"unexpected-execution").touch()\n'),
            "docs/readme.md": ("0o644", b"v1\n"),
        }
        for name, (mode, data) in self.payload.items():
            (self.src / name).parent.mkdir(mode=0o700)
            # Git only preserves the executable bit.
            write(self.src / name, data, 0o755 if mode == "0o700" else 0o644)
        self.pin = self.seal()

    def seal(self):
        rows = []
        for name, (mode, _) in self.payload.items():
            raw = (self.src / name).read_bytes()
            rows.append(dict(path=name, size=len(raw), sha256=sha256(raw).hexdigest(), mode=mode))
        self.doc = {"schema": "ieh.external-linux-source-bundle/v1", "files": rows}
        return write(self.src / MANIFEST, canonical(self.doc), 0o644)

    def call(self, action, pin, *args, code=0, source=None, prefix=None):
        argv = [BIN, action, "--manifest-sha256", pin, *args]
        if action in ("stage", "verify"):
            argv += ["--source", source or self.src]
        if action != "verify":
            argv += ["--prefix", prefix or self.prefix]
        out = subprocess.run(argv, cwd=self.home, stdin=subprocess.DEVNULL, capture_output=True, timeout=12,
                             env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": str(self.home)})
        self.assertIn(out.returncode, code if isinstance(code, tuple) else (code,), (out.stdout, out.stderr))
        self.assertFalse(self.probe.exists(), "candidate code executed")
        self.assertNotIn(str(self.home).encode(), out.stdout + out.stderr)
        result = json.loads(out.stdout)
        self.assertIs(result["native_host_verified"], False)
        if out.returncode == 4:
            self.assertEqual(result["status"], "unconfirmed")
        return result["status"]

    def switch(self, pin, old, *args, action="activate", code=0):
        return self.call(action, pin, "--expect-current", old, *args, code=code)

    def next_release(self, data=b"v2\n"):
        write(self.src / "docs/readme.md", data)
        pin = self.seal()
        self.assertEqual(self.call("stage", pin), "staged")
        return pin

    def test_private_stage_repeat_upgrade_and_rollback_leave_state_and_versions_unchanged(self):
        state = self.prefix / "workspace-state"
        write(state, b"synthetic goal and receipts")
        before = state.stat().st_ctime_ns
        self.assertEqual(self.call("verify", self.pin), "verified")
        self.assertEqual(self.call("stage", self.pin), "staged")
        self.assertFalse(self.current.is_symlink())
        release = self.releases / self.pin
        for path in release.rglob("*"):
            expected = 0o700 if path.is_dir() or path.name == "ieh" else 0o600
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), expected)
        self.assertEqual(self.switch(self.pin, "none"), "activated")
        self.assertEqual(self.call("stage", self.pin), "already_staged")
        self.assertEqual(self.switch(self.pin, self.pin), "unchanged")
        second = self.next_release()
        self.assertEqual(self.current.readlink(), Path("releases") / self.pin)
        self.switch(second, "none", code=4)
        self.assertEqual(self.switch(second, self.pin), "activated")
        self.assertEqual(self.call("status", second), "current_verified")
        self.assertEqual(self.switch(self.pin, second, action="rollback"), "rolled_back")
        self.assertEqual(self.call("status", self.pin), "current_verified")
        self.assertEqual((self.current / "ieh/docs/readme.md").read_bytes(), b"v1\n")
        self.assertEqual((self.releases / second / "ieh/docs/readme.md").read_bytes(), b"v2\n")
        self.assertEqual((state.stat().st_ctime_ns, state.read_bytes()), (before, b"synthetic goal and receipts"))

    def test_legacy_commit_requires_independent_pin_and_full_old_receipt(self):
        self.releases.mkdir(mode=0o700)
        old = self.releases / LEGACY
        old.mkdir(mode=0o700)
        shutil.copytree(self.src, old / "ieh")
        (old / "ieh" / MANIFEST).chmod(0o600)
        for row in self.doc["files"]:
            (old / "ieh" / row["path"]).chmod(int(row["mode"], 8))
        receipt = dict(commit=LEGACY, tree="b"*40, files=len(self.payload), manifest_sha256=self.pin,
                       checks={str(n): "c"*64 for n in range(6)}, native_host_verified=False)
        record = old / "receipt.json"
        write(record, canonical(receipt))
        self.current.symlink_to("releases/" + LEGACY)
        alias = self.prefix / "ieh"
        alias.symlink_to("current/ieh")
        second = self.next_release()
        self.switch(second, LEGACY, code=4)
        self.switch(second, LEGACY, "--expect-current-manifest-sha256", second, code=4)
        guard = ["--expect-current-manifest-sha256", self.pin]
        for bad in (dict(checks={}), dict(native_host_verified=True), dict(files=0), dict(extra=1)):
            write(record, canonical({**receipt, **bad}))
            self.switch(second, LEGACY, *guard, code=4)
            self.assertEqual(self.current.readlink(), Path("releases") / LEGACY)
        write(record, canonical(receipt))
        self.assertEqual(self.switch(second, LEGACY, *guard), "activated")
        self.assertEqual(self.switch(self.pin, second, "--version", LEGACY, action="rollback"), "rolled_back")
        self.assertEqual(self.call("status", self.pin, "--version", LEGACY), "current_verified")
        self.assertEqual(alias.readlink(), Path("current/ieh"))
        self.assertEqual(record.read_bytes(), canonical(receipt))

    def test_concurrent_stage_creates_one_private_release_and_never_activates(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(self.call, "stage", self.pin) for _ in range(2)]
            outcomes = [job.result() for job in jobs]
        self.assertCountEqual(outcomes, ["staged", "already_staged"])
        self.assertFalse(self.current.is_symlink())
        self.assertEqual(list(self.releases.iterdir()), [self.releases / self.pin])
        self.switch(self.pin, "none", action="rollback", code=4)
        self.assertFalse(self.current.is_symlink())

    def test_concurrent_activation_requires_exact_prior_state(self):
        self.call("stage", self.pin)
        self.switch(self.pin, "none")
        choices = [self.next_release(), self.next_release(b"v3\n")]
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(self.switch, pin, self.pin, code=(0, 4)) for pin in choices]
            outcomes = [job.result() for job in jobs]
        self.assertCountEqual(outcomes, ["activated", "unconfirmed"])
        self.call("status", choices[outcomes.index("activated")])
        self.assertFalse(list(self.prefix.glob(".ieh-switch-*")))

    def test_unsafe_names_limits_duplicate_json_and_wrong_pins_never_stage(self):
        self.call("stage", "0"*64, code=4)
        self.call("stage", self.pin, "--version", "a"*64, code=4)
        self.call("stage", self.pin, "--version", "../outside", code=4)
        rows = self.doc["files"]
        invalid = [{"path": value} for value in ("../else", "/tmp/else", "a//b", "a/../b", "a\\b",
                                                 MANIFEST, "bin/ieh/sub", "bin/ieh", "bin")]
        invalid += [dict(size=True), dict(size=-1), dict(size=17 << 20), dict(mode="0o777"),
                    dict(size=1), dict(size=9), dict(sha256=""), dict(sha256="f" * 64)]
        for fields in invalid:
            bad = {**self.doc, "files": rows[:-1] + [{**rows[-1], **fields}]}
            self.call("stage", write(self.src / MANIFEST, canonical(bad)), code=4)
        duplicate = b'{"files":[],' + canonical(self.doc)[1:]
        self.call("stage", write(self.src / MANIFEST, duplicate), code=4)
        self.assertEqual(list(self.prefix.iterdir()), [])

    def test_rejects_wrong_bytes_missing_extra_mode_links_and_special_files(self):
        doc = self.src / "docs/readme.md"
        write(doc, b"XX\n")
        self.call("stage", self.pin, code=4)
        write(doc, b"v1\n", 0o755)
        self.call("stage", self.pin, code=4)
        doc.unlink()
        self.call("stage", self.pin, code=4)
        external = self.home / "outside"
        write(external, b"v1\n")
        doc.symlink_to(external)
        self.call("stage", self.pin, code=4)
        doc.unlink()
        os.link(external, doc)
        self.call("stage", self.pin, code=4)
        doc.unlink()
        os.mkfifo(doc)
        self.call("stage", self.pin, code=4)
        doc.unlink()
        write(doc, b"v1\n")
        (self.src / ".private").mkdir()
        self.call("stage", self.pin, code=4)
        self.assertFalse(self.releases.exists())

    def test_prefix_mode_aliases_and_foreign_entries_never_replaced(self):
        self.prefix.chmod(0o755)
        self.call("stage", self.pin, code=4)
        self.prefix.chmod(0o700)
        alias = self.home / "alias"
        alias.symlink_to(self.home)
        self.call("stage", self.pin, prefix=alias / self.prefix.name, code=4)
        self.call("stage", self.pin, source=alias / self.src.name, code=4)
        self.releases.symlink_to(self.src)
        self.call("stage", self.pin, code=4)
        self.releases.unlink()
        self.releases.mkdir(mode=0o700)
        version = self.releases / self.pin
        version.mkdir(mode=0o700)
        self.call("stage", self.pin, code=4)
        self.assertEqual(list(version.iterdir()), [])
        version.rmdir()
        self.current.symlink_to("releases/" + self.pin)
        self.call("stage", self.pin, code=4)
        self.assertFalse(version.exists())
        self.current.unlink()
        self.call("stage", self.pin)
        write(self.current, b"user owned")
        self.switch(self.pin, "none", code=4)
        self.assertEqual(self.current.read_bytes(), b"user owned")
        self.current.unlink()
        self.current.symlink_to("../outside")
        self.switch(self.pin, "none", code=4)
        self.assertEqual(self.current.readlink(), Path("../outside"))

    def test_new_commit_label_is_not_a_substitute_for_manifest_identity(self):
        self.call("stage", self.pin, "--version", LEGACY)
        self.switch(self.pin, "none", "--version", LEGACY)
        second = self.next_release()
        self.call("stage", second, "--version", LEGACY, code=4)
        self.switch(second, LEGACY, code=4)
        self.assertEqual(self.call("status", self.pin, "--version", LEGACY), "current_verified")
        self.switch(second, LEGACY, "--expect-current-manifest-sha256", self.pin)
        self.assertEqual(self.call("status", second), "current_verified")

    def test_manifest_or_nested_directory_link_is_never_followed(self):
        real = self.home / "real"
        book = self.src / MANIFEST
        book.rename(real)
        book.symlink_to(real)
        self.call("stage", self.pin, code=4)
        book.unlink()
        real.rename(book)
        docs = self.src / "docs"
        docs.rename(real)
        docs.symlink_to(real)
        self.call("stage", self.pin, code=4)
        self.assertEqual(list(self.prefix.iterdir()), [])

    def test_changed_target_or_active_files_and_incomplete_stage_block_switch(self):
        self.call("stage", self.pin)
        self.switch(self.pin, "none")
        new = self.next_release()
        target = self.releases / new / "ieh/docs/readme.md"
        write(target, b"XX\n")
        self.switch(new, self.pin, code=4)
        self.call("stage", new, code=4)
        self.assertEqual(target.read_bytes(), b"XX\n")
        write(target, b"v2\n")
        active = self.releases / self.pin / "ieh/bin/ieh"
        active.chmod(0o755)
        self.switch(new, self.pin, code=4)
        active.chmod(0o700)
        record = self.releases / new / "receipt.json"
        record.rename(self.home / "missing-marker")
        self.switch(new, self.pin, code=4)
        self.assertEqual(self.current.readlink(), Path("releases") / self.pin)


if __name__ == "__main__":
    unittest.main(verbosity=2)
