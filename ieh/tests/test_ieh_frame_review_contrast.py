"""Actual blinded CLI acceptance with synthetic pixels, no user clip or program side effect."""
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

IEH = Path(__file__).resolve().parents[1]
BIN = IEH / "bin" / "ieh-frame-review-contrast"
FRAME_MANIFEST = "ieh.frame-contrast-manifest/v1"
FRAME_TRUTH = "ieh.frame-contrast-labels/v1"
SEED = 613409


def stable(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")


def h(value):
    return hashlib.sha256(value).hexdigest()


def put(path, value):
    raw = value if type(value) is bytes else stable(value)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        f.write(raw)
    return path


def point_frame(target, actor):
    xy = lambda p: p[1] * 24 + p[0]
    if not all(0 <= n < 24 for xy_ in (target, actor) for n in xy_):
        raise AssertionError("fixture out of range")
    data = bytearray(24 * 24)
    data[xy(target)] |= 2
    data[xy(actor)] |= 1
    return b"P5\n24 24\n3\n" + data


def dataset(root, split, rows):
    # This encoder knows no candidate code. The reviewer does not receive
    # either paired roles or labels, even when the physical case order is
    # later rewritten by the fixture runner.
    root.mkdir(mode=0o700)
    frames = root / "frames"
    frames.mkdir(mode=0o700)
    supplied, labels = [], []
    for pair, family, anchor, direction, old, old_defect, new, fixed_defect in rows:
        pair_id = h(("pair/" + pair).encode())[:16]
        for variant, steps, label in (("old", old, old_defect), ("fixed", new, fixed_defect)):
            ident = h(("opaque clip/" + pair + variant).encode())[:16]
            encoded = {}
            for timepoint, d in zip(("before", "event", "after"), steps):
                actor = (anchor[0] + direction[0] * d, anchor[1] + direction[1] * d)
                pixels = point_frame(anchor, actor)
                key = h(pixels)
                encoded[timepoint] = key
                reference = frames / (key + ".pgm")
                if not reference.exists():
                    put(reference, pixels)
            supplied.append({"clip_id": ident, "family": family, "frames": encoded})
            labels.append({"clip_id": ident,"pair_id": pair_id,"variant": variant,"defect": label})
    # Store all old cases first: the real blind predictor must ignore this
    # insertion order and use its fixed pseudorandom order of anonymous IDs.
    variant = {r["clip_id"]: r["variant"] for r in labels}
    payload = {"schema": FRAME_MANIFEST, "split": split,
               "clips": sorted(supplied, key=lambda r: (variant[r["clip_id"]] != "old", r["clip_id"]))}
    manifest = put(root / "manifest.json", payload)
    truth = {"schema": FRAME_TRUTH, "manifest_sha256": h(manifest.read_bytes()), "labels": labels}
    return manifest, truth


DEVELOPMENT = (
    ("dev-positive-review-1", "calibration-align", (5, 7), (1, 0), (2, 0, 0), True, (2, 0, 3), False),
    ("dev-positive-review-2", "calibration-step", (6, 12), (0, -1), (0, 0, 0), True, (3, 1, 0), False),
    ("dev-positive-review-3", "calibration-align", (7, 13), (-1, 1), (4, 1, 3), True, (0, 2, 3), False),
    ("dev-positive-review-4", "calibration-step", (8, 18), (1, -1), (2, 0, 2), False, (0, 1, 3), False),
)


def withheld_set():
    # Unused cohorts and target anchors. Setup calls this only after the
    # real CLI has emitted and pinned its development freeze.
    return (
        ("sealed-reach-a", "reach-flip", (16, 10), (-1, 1), (0, 0, 2), True, (3, 1, 0), False),
        ("sealed-sweep-a", "gate-sweep", (18, 6), (-1, 1), (0, 1, 0), True, (0, 1, 3), False),
        ("sealed-lift-a", "lift-transfer", (17, 15), (1, 0), (3, 0, 0), True, (1, 0, 2), False),
        ("sealed-reach-b", "reach-flip", (16, 18), (0, -1), (3, 1, 3), True, (0, 2, 1), True),
        ("sealed-sweep-b", "gate-sweep", (19, 15), (-1, 1), (2, 0, 4), False, (5, 3, 0), False),
        ("sealed-lift-b", "lift-transfer", (18, 16), (-1, 0), (0, 0, 0), True, (6, 0, 2), False),
    )


class RealBlindFrames(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="ieh-synthetic-contrast-")
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.env = {"HOME": str(self.root), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
        self.dev = self.root / "development"
        self.development_manifest, truth = dataset(self.dev, "development", DEVELOPMENT)
        dev_truth = put(self.root / "calibration-values.json", truth)
        _, raw = self.cli("freeze", "--dataset", self.dev, "--manifest-sha256", h(self.development_manifest.read_bytes()),
                          "--labels", dev_truth, "--labels-sha256", h(dev_truth.read_bytes()))
        self.freeze = put(self.root / "locked-development.json", raw)
        self.locked = h(raw)
        self.blind = self.root / "never-trained"
        self.m, self.truth = dataset(self.blind, "holdout", withheld_set())
        self.truth_path = self.root / "withheld-values.json"

    def cli(self, *parts, expected=0):
        p = subprocess.run([str(BIN), *map(str, parts)], cwd=self.root, env=self.env,
                           capture_output=True, timeout=10)
        self.assertEqual(p.returncode, expected, (p.argv if hasattr(p, "argv") else p.args, p.stdout, p.stderr))
        if not p.stdout:
            return None, p.stdout
        return json.loads(p.stdout), p.stdout

    def base(self, action, *, root=None, raw=None, freeze=None, freeze_sha=None):
        selected = self.blind if root is None else root
        return [action, "--dataset", selected, "--manifest-sha256",
                h((selected / "manifest.json").read_bytes()) if raw is None else raw,
                "--development", self.dev, "--freeze", self.freeze if freeze is None else freeze,
                "--freeze-sha256", self.locked if freeze_sha is None else freeze_sha]

    def predict(self, **kw):
        return self.cli(*self.base("predict", **kw))

    def verify(self, path, labels, *, expected=0):
        return self.cli(*self.base("verify"), "--predictions", path, "--predictions-sha256", h(path.read_bytes()),
                        "--labels", labels, "--labels-sha256", h(labels.read_bytes()), expected=expected)

    def outcome_files(self):
        self.assertFalse(self.truth_path.exists())
        predicted, raw = self.predict()
        p = put(self.root / "before-unblinding.json", raw)
        self.assertFalse(self.truth_path.exists())
        self.assertFalse(predicted["labels_read"])
        truth = put(self.truth_path, self.truth)
        return p, truth, predicted

    def rewrite_manifest(self, change):
        obj = json.loads(self.m.read_bytes())
        change(obj)
        self.m.unlink()
        put(self.m, obj)

    def denied_predict(self, reason, **kw):
        observed, _ = self.cli(*self.base("predict", **kw), expected=4)
        self.assertEqual((observed["phase"], observed["reason"]), ("denied", reason))
        self.assertFalse(observed["promotion_allowed"])

    def test_heldout_blind_real_cli_finds_fewer_actual_misses_and_false_alarms(self):
        pred, truth, preview = self.outcome_files()
        self.assertEqual(preview["seed"], SEED)
        self.assertEqual((preview["event_frame_tool_reads"], preview["context_frame_tool_reads"]), (12, 36))
        self.assertTrue(all(set(row)=={"clip_id","event_defect","context_defect"} for row in preview["rows"]))
        result, _ = self.verify(pred, truth)
        self.assertEqual(result["phase"], "pending_review")
        self.assertFalse(result["promotion_allowed"])
        self.assertFalse(result["independent_label_authority_verified"])
        self.assertTrue(result["requires_independent_owner_review"])
        self.assertEqual(result["frame_tool_definition"], "actual_local_pgm_opens")
        self.assertEqual(result["independent_frame_tool_reads"], 36)
        self.assertEqual(result["report_sha256"], h(stable({k:v for k,v in result.items() if k != "report_sha256"})))
        cohort = result["holdout"]
        self.assertTrue(cohort["improved_without_regressions"])
        self.assertEqual((cohort["event"]["missed_defects"], cohort["event"]["false_alarms"]), (3, 3))
        self.assertEqual((cohort["context"]["missed_defects"], cohort["context"]["false_alarms"]), (0, 0))
        self.assertEqual(cohort["case_regressions"], 0)
        self.assertEqual(cohort["extra_frame_tool_reads"], 24)
        self.assertGreater(result["blind_variant_transitions"], 1)
        self.assertEqual(set(cohort["paired_variants"]), {"old", "fixed"})

    def test_order_is_fixed_under_input_rearrangement_and_pollution_after_prediction_fails(self):
        first, _ = self.predict()
        self.rewrite_manifest(lambda frame: frame["clips"].reverse())
        predicted, truth, second = self.outcome_files()
        self.assertEqual(first["rows"], second["rows"])
        self.assertNotEqual(first["manifest_sha256"], second["manifest_sha256"])
        # Update label binding for a legitimate reserialized dataset on disk.
        not_bound, _ = self.verify(predicted, truth, expected=4)
        self.assertEqual(not_bound["reason"], "labels_not_bound_to_blind_manifest")
        correct_v = {**self.truth, "manifest_sha256": h(self.m.read_bytes())}
        true_reordered = put(self.root / "now-bound-labels.json", correct_v)
        self.assertEqual(self.verify(predicted, true_reordered)[0]["phase"], "pending_review")
        variants = {row["clip_id"]: row["variant"] for row in correct_v["labels"]}
        polluted = dict(second, rows=sorted(second["rows"], key=lambda row: variants[row["clip_id"]]))
        self.assertNotEqual(second["rows"], polluted["rows"])
        swapped = put(self.root / "label-grouped-predictions.json", polluted)
        rejected, _ = self.verify(swapped, true_reordered, expected=4)
        self.assertEqual(rejected["reason"], "blind_order_pollution_detected")

    def test_blind_manifest_rejects_label_fields_and_reuse_by_family_clip_or_pixel(self):
        dev_first = json.loads(self.development_manifest.read_bytes())["clips"][0]
        original = json.loads(self.m.read_bytes())
        for value, reason in (
            ({"defect": False}, "invalid_blind_frame_fields"),
            ({"family": dev_first["family"]}, "frame_holdout_leakage_action_family"),
            ({"clip_id": dev_first["clip_id"]}, "frame_holdout_leakage_clip_id"),
            ({"frames": {**original["clips"][0]["frames"], "event": dev_first["frames"]["event"]}},
             "frame_holdout_leakage_frame_sha256"),
        ):
            with self.subTest(reason=reason):
                self.m.unlink()
                new = copy.deepcopy(original)
                new["clips"][0].update(value)
                put(self.m, new)
                self.denied_predict(reason)
        _, out = self.cli(*self.base("predict"), "--labels", self.truth_path, expected=2)
        self.assertEqual(out, b"")
        self.assertFalse(self.truth_path.exists())

    def test_prediction_count_or_case_change_detected_and_malformed_pgm_refused(self):
        _, truth, pred = self.outcome_files()
        for edit, name in (
            (lambda x: x.update(event_frame_tool_reads=2), "counts"),
            (lambda x: x["rows"][0].update(context_defect=not x["rows"][0]["context_defect"]), "decision"),
        ):
            bad = copy.deepcopy(pred)
            edit(bad)
            path = put(self.root / ("unsupported-" + name + ".json"), bad)
            failed, _ = self.verify(path, truth, expected=4)
            self.assertEqual(failed["reason"], "blind_predictions_or_tool_counts_not_reproducible")
        src = self.blind / "frames" / (json.loads(self.m.read_bytes())["clips"][0]["frames"]["event"] + ".pgm")
        before = src.read_bytes()
        src.write_bytes(before[:-1] + bytes((before[-1] ^ 1,)))
        self.denied_predict("pinned_frame_digest_mismatch")

    def test_no_promotion_when_a_separately_pinned_label_disagrees_on_one_regression(self):
        p, _, frame = self.outcome_files()
        revised = copy.deepcopy(self.truth)
        one = next(row for row in frame["rows"] if row["context_defect"] and not row["event_defect"])
        case = next(row for row in revised["labels"] if row["clip_id"]==one["clip_id"])
        self.assertTrue(case["defect"])
        case["defect"] = False  # independently judged negative control
        pinned = put(self.root / "negative-label-evidence.json", revised)
        result, _ = self.verify(p, pinned, expected=4)
        self.assertEqual(result["phase"], "rejected_no_safe_improvement")
        self.assertGreaterEqual(result["holdout"]["case_regressions"], 1)
        self.assertFalse(result["promotion_allowed"])

    def test_own_development_freeze_and_source_are_exact_and_readonly(self):
        key = h(self.m.read_bytes())
        self.denied_predict("frame_manifest_digest_mismatch", raw="11"*32)
        self.denied_predict("frame_freeze_digest_mismatch", freeze_sha="22"*32)
        self.assertEqual(h(self.m.read_bytes()), key)
        rewritten = json.loads(self.freeze.read_bytes())
        rewritten["implementation_sha256"] = "00"*32
        fake = put(self.root / "different-reference.json", rewritten)
        self.denied_predict("frame_policy_or_development_freeze_unverified", freeze=fake, freeze_sha=h(fake.read_bytes()))
        parsed, _ = self.predict()
        self.assertEqual(parsed["manifest_sha256"], key)


if __name__ == "__main__":
    namespace = os.environ.get("IEH_QA_OUTER_NETNS")
    if namespace is not None:
        assert os.readlink("/proc/self/ns/net") != namespace
        assert {r.split(":")[0].strip()
                for r in Path("/proc/self/net/dev").read_text().splitlines()[2:]} <= {"lo"}
    unittest.main()

