"""Real CLI tests for local only SemVer supplement admission, isolated from live Training."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "bin" / "ieh-training-auto"
VERSION = "local-semver-witness-qa-v1"
MATERIAL = "ieh.training.local-semver-witness/v1"
SOURCE = "owner-authored-local-fixture"
PERMISSION = "owner-authorized-local-only"


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode("ascii")


def row(a=33, expected="LT"):
    return {"kind": "core_numbers", "left": [a, 9, 0], "right": [a, 10, 0], "expected": expected}


class LocalIntakeTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="ieh-local-material-qa-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        for partition in ("home", "private", "state"):
            (self.root / partition).mkdir(mode=0o700)
        self.path = self.root / "state"
        self.env = {"HOME": str(self.root / "home"), "PATH": os.environ["PATH"], "LC_ALL": "C"}
        self.scope = self.call("enable", "--version", VERSION)["scope_id"]

    def argv(self, *args):
        return [str(CLI), "--state", str(self.path), *map(str, args)]

    def call(self, *args, code=0):
        task = subprocess.run(self.argv(*args), env=self.env, text=True, capture_output=True, timeout=18)
        self.assertEqual(task.returncode, code, (task.stdout, task.stderr, args))
        return json.loads(task.stdout)

    def material(self, name, cases, *, readable=False, permission=PERMISSION):
        file = self.root / "private" / name
        value = {"schema": MATERIAL, "origin": SOURCE, "permission": permission, "cases": cases}
        raw = (json.dumps(value, indent=2).encode("ascii") + b"\n") if readable else canonical(value)
        with os.fdopen(os.open(file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as writer:
            writer.write(raw)
        return file, digest(raw)

    def admit_args(self, file, sha, *, allow=True, scope=None, version=VERSION):
        return ["admit-local", "--scope-id", scope or self.scope, "--version", version, "--material", file,
                "--material-sha256", sha, *(["--allow-local-use"] if allow else [])]

    def data(self, pin):
        return self.call("local-intake", "--scope-id", self.scope, "--version", VERSION, "--pin-sha256", pin)

    def run_to_idle(self, name):
        log = self.root / (name + ".jsonl")
        with log.open("wb") as target:
            child = subprocess.Popen(self.argv("run", "--scope-id", self.scope, "--idle-seconds", 1),
                                     env=self.env, stdout=target, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 35
            while time.monotonic() < deadline:
                raw = log.read_bytes()
                if b'"event":"waiting_no_new_source"' in raw:
                    break
                self.assertIsNone(child.poll(), raw)
                time.sleep(0.05)
            else:
                self.fail(raw)
        finally:
            if child.poll() is None:
                child.send_signal(signal.SIGTERM)
            try:
                child.wait(10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(8)
                raise
        self.assertEqual(child.returncode, 0, log.read_bytes())
        return [json.loads(line) for line in log.read_text().splitlines()]

    def test_real_additional_oracle_reject_and_original_catalog_remains_byte_identical(self):
        base = self.run_to_idle("fixed-original")
        previous = self.call("status")
        self.assertEqual(previous["isolated_active_count"], 3)
        old = next(x["receipt_sha256"] for x in base if x.get("event") == "checkpoint_verified"
                   and x.get("source") == "semver")
        catalog = self.path / "advisory" / "ieh-training-auto-advisory.sqlite"
        catalog_before = digest(catalog.read_bytes())
        samples = [row(), {"kind": "numeric_prerelease", "base": [33, 2, 0], "left": 2, "right": 12, "expected": "LT"},
                   {"kind": "build_equivalence", "base": [33, 3, 0], "left": 1, "right": 11, "expected": "EQ"},
                   {"kind": "release_boundary", "base": [33, 4, 0], "prerelease": 2, "release_side": "left", "expected": "GT"},
                   {"kind": "invalid_leading_zero", "base": [33, 5, 0], "side": "right", "expected": "REJECT"}]
        f, raw = self.material("approved.json", samples)
        admitted = self.call(*self.admit_args(f, raw))
        self.assertEqual((admitted["new_pin"], admitted["status"], admitted["evaluation"]), (True, "queued", None))
        self.assertEqual((admitted["scope_id"], admitted["version"], admitted["raw_material_sha256"]),
                         (self.scope, VERSION, raw))
        g, diff_wire = self.material("same-cases.json", list(reversed(samples)), readable=True)
        same = self.call(*self.admit_args(g, diff_wire))
        self.assertNotEqual(diff_wire, raw)
        self.assertEqual((same["new_pin"], same["pin_sha256"], same["admission_sha256"], same["raw_material_sha256"]),
                         (False, admitted["pin_sha256"], admitted["admission_sha256"], raw))
        self.assertEqual(same["submitted_raw_material_sha256"], diff_wire)
        bad, h = self.material("bad-assumption.json", [row(34, expected="GT")])
        bad_pin = self.call(*self.admit_args(bad, h))["pin_sha256"]
        f.unlink()  # Admission persists normalized bounded data, not a later-followed path.
        g.unlink()
        self.run_to_idle("verified")
        passed = self.data(admitted["pin_sha256"])
        self.assertEqual(passed["status"], "duplicate_behavior")
        self.assertEqual(passed["isolated_advisory_receipt_sha256"], old)
        self.assertIsNotNone(passed["reference_evaluation_sha256"])
        self.assertEqual(passed["evaluation"]["metrics"]["candidate_correct"], 5)
        self.assertEqual(passed["evaluation"]["metrics"]["oracle_label_matches"], 5)
        self.assertEqual(passed["evaluation_sha256"], digest(canonical(passed["evaluation"])))
        self.assertNotIn(str(f), json.dumps(passed))
        denied = self.data(bad_pin)
        self.assertEqual(denied["reason"], "local_witness_independent_evaluation_rejected")
        self.assertEqual(denied["status"], "rejected")
        self.assertEqual(denied["evaluation"]["metrics"]["oracle_label_matches"], 0)
        self.assertFalse(denied["evaluation"]["passed"])
        self.assertIsNone(denied["isolated_advisory_receipt_sha256"])
        self.assertIsNone(denied["reference_evaluation_sha256"])
        self.assertEqual(digest(catalog.read_bytes()), catalog_before)
        self.assertEqual(self.call("status")["isolated_active_count"], 3)
        self.assertIsNotNone(old)
        second = self.run_to_idle("restored")
        self.assertFalse(any(x.get("event") in ("local_witness_evaluated", "checkpoint_verified") for x in second))
        self.assertEqual(self.data(admitted["pin_sha256"])["evaluation_sha256"], passed["evaluation_sha256"])

    def test_refusals_before_intake_are_non_writing_and_exact(self):
        f, raw = self.material("approved.json", [row()])
        before = digest((self.path / "ieh-training-auto.sqlite3").read_bytes())
        for options in ({"allow": False}, {"scope": "8"*64}, {"version": "wrong"}):
            denied = self.call(*self.admit_args(f, raw, **options), code=4)
            self.assertEqual(denied["status"], "denied")
        self.assertEqual(self.call(*self.admit_args(f, "8"*64), code=4)["reason"], "local_witness_input_sha256_mismatch")
        bad, h = self.material("unknown-permission.json", [row(35)], permission="not-authorized")
        self.assertEqual(self.call(*self.admit_args(bad, h), code=4)["reason"], "unapproved_local_witness_provenance")
        duplicate, h = self.material("repeat-side.json", [row(35), row(35)])
        self.assertEqual(self.call(*self.admit_args(duplicate, h), code=4)["reason"],
                         "duplicate_or_reference_local_witness_case")
        ref = {"kind":"core_numbers","left":[6,1,3],"right":[6,1,18],"expected":"LT"}
        duplicate, h = self.material("packaged.json", [ref])
        self.assertEqual(self.call(*self.admit_args(duplicate, h), code=4)["reason"],
                         "duplicate_or_reference_local_witness_case")
        sym = self.root / "private" / "symlink.json"
        sym.symlink_to(f)
        self.assertEqual(self.call(*self.admit_args(sym, raw), code=4)["status"], "denied")
        self.assertEqual(digest((self.path / "ieh-training-auto.sqlite3").read_bytes()), before)

    def test_stop_fences_pending_admission_across_explicit_reenable(self):
        f, raw = self.material("soon.json", [row(36)])
        first = self.call(*self.admit_args(f, raw))
        self.call("stop")
        self.assertFalse(self.data(first["pin_sha256"])["authorization_current"])
        self.call(*self.admit_args(f, raw), code=4)
        self.assertEqual(self.call("run", "--scope-id", self.scope, code=4)["reason"], "automatic_training_off")
        self.call("enable", "--version", VERSION)
        self.assertFalse(self.call(*self.admit_args(f, raw))["new_pin"])
        self.run_to_idle("after-stop")
        after = self.data(first["pin_sha256"])
        self.assertEqual((after["status"], after["reason"]), ("rejected", "local_witness_authorization_epoch_expired"))
        self.assertIsNone(after["evaluation"])
        self.assertIsNone(after["isolated_advisory_receipt_sha256"])
        self.assertEqual(self.call("status")["isolated_active_count"], 3)
        self.assertGreater(after["current_epoch"], after["authorized_epoch"])
