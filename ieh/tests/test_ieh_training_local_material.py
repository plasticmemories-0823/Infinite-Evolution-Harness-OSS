"""Independent CLI tests of owner-approved SemVer material in isolated Training.

All cases below are locally authored synthetic comparisons. The candidate and
its packaged independent witness already existed before this extra fixture.
Neither a real user record nor external code, signer, or destination is used.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server" / "tests"))
sys.path.insert(0, str(ROOT / "tests"))
import test_ieh_training_auto as baseline_qa
from test_ieh_goal_recover import readonly_fingerprint

VERSION = "3698ff701bbfae4d83e2c1811bc9d40ea5a516c7"
SEMVER_SOURCE = "fc0b80d94dc7719194b3f5748b979740ef25c4d85f51869dc300fd2b5a6f3cf9"
FIXED_HOLDOUT = "6afaa00ca5646e6579dcbfe8f2a391f8a8e83f9d73c2d19b813f39a22aab5cda"
MATERIAL_SCHEMA = "ieh.training.local-semver-witness/v1"
ORIGIN = "owner-authored-local-fixture"
PERMISSION = "owner-authorized-local-only"
MATERIAL_SHA = "1070f0aecc78e2151782ff9bcc16af8a48cead16ba519f894fcc160b64c3711d"
DB = "ieh-training-auto.sqlite3"
CATALOG = "advisory/ieh-training-auto-advisory.sqlite"


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("ascii")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def core(left, right, expected):
    return {"kind": "core_numbers", "left": left, "right": right, "expected": expected}


def material():
    return {"schema": MATERIAL_SCHEMA, "origin": ORIGIN, "permission": PERMISSION, "cases": [
        core([117010, 9, 0], [117010, 10, 0], "LT"),
        core([217021, 29, 1], [217021, 3, 999999], "GT"),
        core([341211, 0, 700], [341211, 0, 69], "GT"),
        core([88310, 19, 5], [88310, 19, 5], "EQ"),
        core([31551, 1, 999991], [31551, 2, 0], "LT"),
        core([88, 99, 888], [89, 0, 0], "LT"),
        {"kind": "numeric_prerelease", "base": [44421, 6, 8], "left": 2, "right": 13, "expected": "LT"},
        {"kind": "numeric_prerelease", "base": [44422, 7, 19], "left": 120, "right": 9, "expected": "GT"},
        {"kind": "numeric_prerelease", "base": [44423, 8, 2], "left": 11, "right": 11, "expected": "EQ"},
        {"kind": "build_equivalence", "base": [54321, 100, 17], "left": 7, "right": 99, "expected": "EQ"},
        {"kind": "build_equivalence", "base": [54322, 2, 3], "left": 630, "right": 0, "expected": "EQ"},
        {"kind": "release_boundary", "base": [65100, 7, 4], "prerelease": 3, "release_side": "left", "expected": "GT"},
        {"kind": "release_boundary", "base": [65101, 4, 7], "prerelease": 0, "release_side": "right", "expected": "LT"},
        {"kind": "invalid_leading_zero", "base": [77311, 5, 11], "side": "left", "expected": "REJECT"},
        {"kind": "invalid_leading_zero", "base": [77312, 11, 5], "side": "right", "expected": "REJECT"},
    ]}


def private(path, payload):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(payload)
    return path


class IndependentLocalMaterials(unittest.TestCase):
    def setUp(self):
        self.f = f = baseline_qa.ContinuousTraining()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.inputs = f.d / "witness-inputs"
        self.inputs.mkdir(mode=0o700)
        self.attested = self.make("independent-local.json", material(), pretty=True)
        self.assertEqual(sha(canonical(material())), MATERIAL_SHA)
        self.scope = None

    def make(self, name, value, *, pretty=False):
        data = json.dumps(value, indent=2, ensure_ascii=True).encode("ascii") + b"\n" if pretty else canonical(value)
        return private(self.inputs / name, data)

    def enable(self):
        s = self.f.call("enable", "--version", VERSION)
        self.assertTrue(s["enabled"])
        self.scope = s["scope_id"]
        return s

    def run_json(self, argv, *, expected=0):
        p = subprocess.run([str(v) for v in argv], cwd=self.f.d, env=self.f.env,
                           timeout=10, text=True, capture_output=True)
        self.assertEqual(p.returncode, expected, (Path(p.args[0]).name, p.stdout, p.stderr))
        return json.loads(p.stdout)

    def admit(self, path=None, *, digest=None, scope=None, version=VERSION,
              approved=True, state=None, expected=0):
        input_path = self.attested if path is None else path
        raw_sha = sha(input_path.read_bytes()) if digest is None else digest
        args = [self.f.pkg / "bin" / "ieh-training-auto", "--state", self.f.state if state is None else state,
                "admit-local", "--scope-id", self.scope if scope is None else scope, "--version", version,
                "--material", input_path, "--material-sha256", raw_sha]
        if approved:
            args.append("--allow-local-use")
        result = self.run_json(args, expected=expected)
        self.assertNotIn(str(self.f.d), json.dumps(result))
        return result

    def view(self, key, *, expected=0, version=VERSION, scope=None):
        result = self.f.call("local-intake", "--scope-id", self.scope if scope is None else scope,
                             "--version", version, "--pin-sha256", key, expected=expected)
        self.assertNotIn(str(self.f.d), json.dumps(result))
        return result

    def wait_result(self, proc, log, key, status):
        deadline = time.monotonic() + 12
        frame = None
        while time.monotonic() < deadline:
            frame = self.view(key)
            if frame["status"] == status:
                return frame
            if proc.poll() is not None:
                self.fail(("anonymous runner exited before material settled", proc.returncode, frame, log.read_text()))
            if frame["status"] in {"rejected", "duplicate_behavior", "complete"}:
                self.fail(("wrong actual disposition", frame, log.read_text()))
            time.sleep(.06)
        self.fail(("timed out reading actual material record", status, frame, log.read_text()))

    def catalog(self, *, expected_sources=("semver", "external-recovery", "gregorian")):
        code = (
            "from pathlib import Path\nimport json,sys\nsys.path.insert(0,sys.argv[1])\n"
            "from ieh_training_auto_promote import read_status\n"
            "print(json.dumps(read_status(Path(sys.argv[2]),scope=sys.argv[3],version=sys.argv[4])))\n"
        )
        view = self.run_json([sys.executable, "-I", "-B", "-c", code, self.f.pkg / "server",
                              self.f.state / "advisory", self.scope, VERSION])
        self.assertEqual((view["scope"], view["version"], view["active_count"]),
                         (self.scope, VERSION, len(expected_sources)))
        self.assertEqual(set(view["active"]), set(expected_sources))
        return view

    def reference(self):
        view = self.run_json([self.f.pkg / "bin" / "ieh-training-mode", "--state", self.f.state / "mode",
                              "review", "semver"])
        record = view["record"]
        self.assertTrue(record["independently_verified"])
        self.assertEqual(record["source_sha256"], SEMVER_SOURCE)
        self.assertEqual(record["details"]["license"], "CC-BY-3.0")
        evaluation = record["details"]["evaluation"]
        self.assertEqual(evaluation["holdout_sha256"], FIXED_HOLDOUT)
        self.assertEqual(evaluation["independent"]["cases"], 372)
        return record["independent_evidence_sha256"]

    def baseline(self):
        p, log = self.f.start(self.scope)
        v = self.f.wait_phase(p, "waiting_no_new_source", completed=3)
        self.assertEqual((v["distinct_behaviors"], v["isolated_active_count"]), (3, 3))
        self.assertTrue(v["enabled"])
        cat = self.catalog()
        return p, log, cat, self.reference()

    def outcome(self, frame, good, count):
        report = frame["evaluation"]
        metrics = report["metrics"]
        self.assertEqual(metrics["cases"], count)
        self.assertTrue(0 <= metrics["candidate_correct"] <= count)
        self.assertEqual(report["passed"], good)
        self.assertEqual(frame["evaluation_sha256"], sha(canonical(report)))
        self.assertEqual(report["admission_sha256"], frame["admission_sha256"])
        self.assertRegex(report["decision_trace_sha256"], r"^[a-f0-9]{64}$")
        if good:
            self.assertEqual((metrics["oracle_label_matches"], metrics["candidate_correct"],
                              metrics["regressions"], metrics["safety_misses"]), (count, count, 0, 0))
        return metrics

    def assert_existing_catalog_unchanged(self, previous, digest):
        now = self.catalog()
        self.assertEqual(now["active"], previous["active"])
        self.assertEqual(now["last_receipt_sha256"], previous["last_receipt_sha256"])
        self.assertEqual(sha((self.f.state / CATALOG).read_bytes()), digest)

    def test_positive_witness_real_independent_evaluation_and_no_duplicate_effect(self):
        baseline = self.enable()
        p, log, prior, reference = self.baseline()
        frozen_catalog_sha = sha((self.f.state / CATALOG).read_bytes())
        first = self.admit()
        key = first["pin_sha256"]
        self.assertRegex(key, r"^[0-9a-f]{64}$")
        self.assertTrue(first["new_pin"])
        self.assertEqual((first["scope_id"], first["version"], first["authorized_epoch"], first["source_sha256"]),
                         (self.scope, VERSION, baseline["epoch"], SEMVER_SOURCE))
        self.assertTrue(first["authorization_current"])
        self.assertTrue(first["owner_attested_not_public_license"])
        self.assertEqual(first["raw_material_sha256"], sha(self.attested.read_bytes()))
        normalized = material()
        normalized["cases"] = sorted(normalized["cases"], key=canonical)
        self.assertEqual(first["material_sha256"], sha(canonical(normalized)))
        settled = self.wait_result(p, log, key, "duplicate_behavior")
        self.f.wait_phase(p, "waiting_no_new_source", completed=4)
        self.outcome(settled, True, len(material()["cases"]))
        self.assertEqual(settled["reference_evaluation_sha256"], reference)
        self.assertEqual(settled["evaluation"]["candidate_sha256"], prior["active"]["semver"]["candidate_sha256"])
        self.assertNotEqual(settled["evaluation_sha256"], reference)
        self.assertEqual(settled["isolated_advisory_receipt_sha256"], prior["active"]["semver"]["receipt_sha256"])
        self.assert_existing_catalog_unchanged(prior, frozen_catalog_sha)
        events_after = len(self.f.rows(log))

        # Whitespace, object key order, and case order are not new learning.
        changed_order = material()
        changed_order["cases"].reverse()
        again = self.make("reordered-local.json", changed_order)
        self.assertNotEqual(sha(self.attested.read_bytes()), sha(again.read_bytes()))
        previous_record = self.view(key)
        snapshots = readonly_fingerprint(self.f.state)
        repeated = self.admit(again)
        self.assertEqual((repeated["pin_sha256"], repeated["new_pin"]), (key, False))
        self.assertEqual(repeated["raw_material_sha256"], first["raw_material_sha256"])
        self.assertEqual(repeated["submitted_raw_material_sha256"], sha(again.read_bytes()))
        self.assertEqual(previous_record, self.view(key))
        self.assertEqual(self.view(key, expected=4, scope="ef" * 32)["status"], "denied")
        self.assertEqual(snapshots, readonly_fingerprint(self.f.state))
        time.sleep(1.1)
        self.assertEqual(len(self.f.rows(log)), events_after)
        self.assert_existing_catalog_unchanged(prior, frozen_catalog_sha)
        self.assertEqual(self.f.call("status")["epoch"], baseline["epoch"])
        p.terminate()
        self.assertEqual(p.wait(7), 0)
        reopened, after_log = self.f.start(self.scope)
        self.f.wait_phase(reopened, "waiting_no_new_source", completed=4)
        self.assertFalse(any(e["event"] in {"local_witness_evaluated", "checkpoint_verified"}
                             for e in self.f.rows(after_log)))
        self.assertEqual(previous_record, self.view(key))
        self.assert_existing_catalog_unchanged(prior, frozen_catalog_sha)
        self.f.call("stop")
        self.assertEqual(reopened.wait(7), 0)

    def test_scope_version_permission_pin_and_input_surface_deny_before_queue(self):
        initial = self.enable()
        bad_license = material()
        bad_license["permission"] = "CC-BY-3.0"  # can't upgrade local authorization
        license_path = self.make("not-authorized-license.json", bad_license)
        another_orig = material()
        another_orig["origin"] = "downloaded-third-party"
        unsupported = self.make("not-anonymous-owner.json", another_orig)
        script_shape = material()
        script_shape["cases"][0]["command"] = "not-run"  # strictly data, even harmless extra code is invalid
        script = self.make("invalid-code-shaped-key.json", script_shape)
        bad_integer = material()
        bad_integer["cases"][0]["left"][1] = True
        boolean = self.make("bool-is-not-an-int.json", bad_integer)
        more = material()
        more["cases"] = [core([500000, n, 0], [500000, n, 1], "LT") for n in range(65)]
        too_many = self.make("oversize-case-count.json", more)
        symlink = self.inputs / "unsafe-link.json"
        symlink.symlink_to(self.attested)
        open_mode = self.make("unsafe-shared.json", material())
        open_mode.chmod(0o644)
        with open(self.attested, "rb") as input_file:
            book = sha(input_file.read())
        self.assertNotEqual(book, MATERIAL_SHA)  # Approval is of the raw file bytes, not normalization.
        second = self.f.d / "another-local-scope"
        second.mkdir(mode=0o700)
        other = self.run_json([self.f.pkg / "bin" / "ieh-training-auto", "--state", second,
                               "enable", "--version", VERSION])
        self.assertNotEqual(other["scope_id"], self.scope)
        before = readonly_fingerprint(self.f.state, second, self.inputs)
        cases = [
            {"approved": False}, {"digest": MATERIAL_SHA}, {"digest": "7c" * 32},
            {"scope": "12" * 32}, {"version": "different-release"}, {"state": second},
            {"path": license_path}, {"path": unsupported}, {"path": script}, {"path": boolean},
            {"path": too_many}, {"path": symlink}, {"path": open_mode},
            {"path": Path("relative-witness.json"), "digest": book},
        ]
        for flags in cases:
            with self.subTest(flags=flags):
                response = self.admit(expected=4, **flags)
                self.assertEqual(response["status"], "denied")
                self.assertEqual(before, readonly_fingerprint(self.f.state, second, self.inputs))
        after = self.f.call("status")
        self.assertEqual((after["queued_pins"], after["revision"], after["epoch"]),
                         (initial["queued_pins"], initial["revision"], initial["epoch"]))
        self.assertEqual(after["distinct_behaviors"], 0)
        self.assertFalse((self.f.state / CATALOG).exists())

    def test_old_calibration_reference_and_batch_duplicates_do_not_enter_independent_intake(self):
        self.enable()
        historical_training = self.make("seen-calibration.json",
                                        {**material(), "cases": [core([2, 7, 0], [10, 0, 0], "LT")]})
        old_reference = self.make("seen-fixed-reference-reversed.json",
                                  {**material(), "cases": [core([6, 1, 18], [6, 1, 3], "GT")]})
        a = core([555311, 0, 2], [555311, 0, 40], "LT")
        b = core([555311, 0, 40], [555311, 0, 2], "GT")
        repeated_input = self.make("duplicated-pair.json", {**material(), "cases": [a, b]})
        frozen = readonly_fingerprint(self.f.state, self.inputs)
        for name in (historical_training, old_reference, repeated_input):
            with self.subTest(name=name.name):
                out = self.admit(name, expected=4)
                self.assertEqual((out["status"], out["reason"]), ("denied", "duplicate_or_reference_local_witness_case"))
                self.assertEqual(frozen, readonly_fingerprint(self.f.state, self.inputs))

    def test_valid_shape_with_false_label_is_measured_rejected_and_never_applied(self):
        self.enable()
        p, log, prior, _ = self.baseline()
        before_advice = sha((self.f.state / CATALOG).read_bytes())
        poisoned = material()
        poisoned["cases"][0]["expected"] = "GT"  # actual independent oracle is LT
        bad = self.make("false-expected-label.json", poisoned)
        recorded = self.admit(bad)
        self.assertTrue(recorded["new_pin"])
        key = recorded["pin_sha256"]
        rejected = self.wait_result(p, log, key, "rejected")
        counts = self.outcome(rejected, False, len(poisoned["cases"]))
        self.assertEqual(counts["oracle_label_matches"], counts["cases"] - 1)
        self.assertEqual(rejected["reason"], "local_witness_independent_evaluation_rejected")
        self.assertIsNone(rejected["reference_evaluation_sha256"])
        self.assertIsNone(rejected["isolated_advisory_receipt_sha256"])
        self.assert_existing_catalog_unchanged(prior, before_advice)
        existing = self.view(key)
        repeat = self.admit(bad)
        self.assertFalse(repeat["new_pin"])
        self.assertEqual(existing, self.view(key))
        self.assertTrue(self.f.call("status")["enabled"])
        self.f.call("stop")
        self.assertEqual(p.wait(7), 0)

    def test_source_license_changes_after_admission_are_refused_even_for_known_behavior(self):
        f = self.f
        f.clone()
        self.enable()
        p, _, prior, _ = self.baseline()
        before_advice = sha((f.state / CATALOG).read_bytes())
        p.terminate()
        self.assertEqual(p.wait(7), 0)
        admission = self.admit()
        key = admission["pin_sha256"]
        self.assertEqual(self.view(key)["status"], "queued")
        card = f.pkg / "config" / "ieh-training-source-semver.json"
        source = json.loads(card.read_bytes())
        self.assertEqual(source["license"], "CC-BY-3.0")
        source["license"] = "UNVERIFIED-LOCAL"
        card.write_bytes(canonical(source))
        rerun, log = f.start(self.scope)
        refused = self.wait_result(rerun, log, key, "rejected")
        self.assertEqual(refused["reason"], "semver_source_or_license_pin_mismatch")
        self.assertIsNone(refused["evaluation"])
        self.assertIsNone(refused["isolated_advisory_receipt_sha256"])
        self.assert_existing_catalog_unchanged(prior, before_advice)
        f.call("stop")
        self.assertEqual(rerun.wait(7), 0)

    def test_valid_supplement_does_not_replace_the_locked_packaged_holdout(self):
        f = self.f
        f.clone()
        self.enable()
        original, _, prior, _ = self.baseline()
        before_advice = sha((f.state / CATALOG).read_bytes())
        original.terminate()
        self.assertEqual(original.wait(7), 0)
        admitted = self.admit()
        # Modify one rank string only in the anonymous copy's known packaged
        # witness. The source card, candidate and newly approved material
        # remain intact; a valid extra oracle result must not bypass it.
        packaged = f.pkg / "server" / "ieh_training_semver_oracle.py"
        src = packaged.read_bytes()
        self.assertEqual(src.count(b'"6.1.3"'), 1)
        packaged.write_bytes(src.replace(b'"6.1.3"', b'"6.1.4"', 1))
        p, log = f.start(self.scope)
        failed = self.wait_result(p, log, admitted["pin_sha256"], "rejected")
        self.outcome(failed, True, len(material()["cases"]))
        self.assertEqual(failed["reason"], "semver_independent_holdout_pin_mismatch")
        self.assertIsNone(failed["reference_evaluation_sha256"])
        self.assertIsNone(failed["isolated_advisory_receipt_sha256"])
        self.assert_existing_catalog_unchanged(prior, before_advice)
        f.call("stop")
        self.assertEqual(p.wait(7), 0)

    def test_stop_and_reenable_do_not_consume_an_old_admission(self):
        f = self.f
        epoch = self.enable()["epoch"]
        p, _, prior, _ = self.baseline()
        before_advice = sha((f.state / CATALOG).read_bytes())
        # Release only our anonymous fixture's lock without revoking it yet.
        p.terminate()
        self.assertEqual(p.wait(7), 0)
        admitted = self.admit()
        key = admitted["pin_sha256"]
        self.assertEqual(self.view(key)["status"], "queued")
        stop = f.call("stop")
        self.assertEqual((stop["enabled"], stop["epoch"]), (False, epoch + 1))
        before = readonly_fingerprint(f.state, self.inputs)
        self.assertEqual(f.call("run", "--scope-id", self.scope, expected=4)["reason"], "automatic_training_off")
        self.assertEqual(self.admit(expected=4)["status"], "denied")
        off_admission = self.view(key)
        self.assertEqual(off_admission["status"], "queued")
        self.assertFalse(off_admission["authorization_current"])
        self.assertIsNone(off_admission["evaluation"])
        self.assertEqual(before, readonly_fingerprint(f.state, self.inputs))
        self.assert_existing_catalog_unchanged(prior, before_advice)

        reopened = self.enable()
        self.assertEqual((reopened["scope_id"], reopened["epoch"]), (self.scope, epoch + 2))
        again, log = f.start(self.scope)
        stale = self.wait_result(again, log, key, "rejected")
        self.assertEqual(stale["reason"], "local_witness_authorization_epoch_expired")
        self.assertEqual((stale["authorized_epoch"], stale["current_epoch"]), (epoch, epoch + 2))
        self.assertFalse(stale["authorization_current"])
        for field in ("evaluation", "evaluation_sha256", "reference_evaluation_sha256",
                      "isolated_advisory_receipt_sha256"):
            self.assertIsNone(stale[field])
        replay = self.admit()
        self.assertEqual((replay["pin_sha256"], replay["new_pin"], replay["authorized_epoch"]), (key, False, epoch))
        self.assertEqual(stale, self.view(key))
        self.assert_existing_catalog_unchanged(prior, before_advice)
        f.call("stop")
        self.assertEqual(again.wait(7), 0)

    def test_valid_supplemental_proof_cannot_apply_without_original_packaged_semver_pin(self):
        # Only an anonymous copy's fact card is briefly malformed. That
        # makes the *original* default SemVer pin reject at enable; restore
        # exact source before admitting the additional witness.
        f = self.f
        f.clone()
        card = f.pkg / "config" / "ieh-training-source-semver.json"
        saved = card.read_bytes()
        development_fault = json.loads(saved)
        development_fault["license"] = "UNKNOWN-TEST-ONLY"
        card.write_bytes(canonical(development_fault))
        s = self.enable()
        self.assertEqual(s["rejected_pins"], 1)
        card.write_bytes(saved)
        record = self.admit()
        proc, log = f.start(self.scope)
        proof = self.wait_result(proc, log, record["pin_sha256"], "verified_reference_only")
        self.outcome(proof, True, len(material()["cases"]))
        self.assertEqual(proof["reference_evaluation_sha256"], self.reference())
        self.assertIsNone(proof["isolated_advisory_receipt_sha256"])
        self.catalog(expected_sources=("external-recovery", "gregorian"))
        self.assertEqual(f.call("status")["distinct_behaviors"], 2)
        f.call("stop")
        self.assertEqual(proc.wait(7), 0)


if __name__ == "__main__":
    parent_namespace = os.environ.get("IEH_QA_OUTER_NETNS")
    if parent_namespace:
        assert os.readlink("/proc/self/ns/net") != parent_namespace
        assert {line.split(":")[0].strip()
                for line in Path("/proc/self/net/dev").read_text().splitlines()[2:]} <= {"lo"}
    unittest.main()

