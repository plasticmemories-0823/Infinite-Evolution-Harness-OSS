"""Independent, offline QA for the isolated two-source IEH Training candidate."""
from __future__ import annotations

from datetime import date
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


PACKAGE = Path(__file__).resolve().parents[1]
TRAIN = PACKAGE / "bin" / "ieh-training"
MAIN = PACKAGE / "bin" / "ieh"
MODE = PACKAGE / "bin" / "ieh-training-mode"
CHAT = PACKAGE / "bin" / "ieh-chat0"
HELDOUT = PACKAGE / "config" / "ieh-training-external-recovery-holdout.json"
HOLD_SHA = "8bd5d4b52b20ce0c3f5e85815e4fb18ec340b5002b91d7087449a75f0a707ab9"
FREEZE = "8e90fa07e9917a922461501e384d84b1750509e008ff8a267576b8777bfed3b7"
RECOVERY_DIGEST = "abe76a41a1e7b052249fd76d2a6b22f16bb06fbfa0b24b7fe17cd5a6ed55b2b3"
DATE_DIGEST = "75a72488947f153f02d3a0b2d616feb1bf8b2f422d43bf33cd58e1c0a9033685"
MODE_DB = "ieh-training-mode.json"
CONTROL = ("model_weights_changed", "runtime_changed", "network_used", "applied", "published", "git_pr_created")


def wire(v):
    return json.dumps(v, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def date_score(profile, years):
    out = {"cases": 0, "baseline_correct": 0, "candidate_correct": 0, "regressions": 0}
    for y in years:
        # Span oracle, not a leap-rule statement or an issuer's advertised score.
        leap = (date(y, 12, 31) - date(y, 1, 1)).days == 365
        old = (y % 4 == 0)
        new = (y % profile["every"] == 0 and (
               not profile["except"] or y % profile["except"] != 0 or
               (bool(profile["restore"]) and y % profile["restore"] == 0)))
        out["cases"] += 1
        out["baseline_correct"] += old == leap
        out["candidate_correct"] += new == leap
        out["regressions"] += (old == leap and new != leap)
    return out


class IndependentTrainingQA(unittest.TestCase):
    def setUp(self):
        outer = os.environ.get("IEH_QA_OUTER_NETNS")
        if outer is not None:
            self.assertNotEqual(os.readlink("/proc/self/ns/net"), outer)
        tmp = tempfile.TemporaryDirectory(prefix="ieh-training-independent-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.home = self.base / "new-home"
        self.home.mkdir(mode=0o700)
        self.scope = self.base / "mode"
        self.scope.mkdir(mode=0o700)
        self.env = {"HOME": str(self.home), "CODEX_HOME": str(self.home / "not-connected"),
                    "PATH": str(Path(sys.executable).parent)+":/usr/bin:/bin",
                    "LANG": "C.UTF-8", "IEH_OFFLINE": "1", "TMPDIR": str(self.base)}
        self.signer = self.base / "qa-anonymous-signer"
        self.receiver = self.base / "qa-anonymous-receiver"

    def _run(self, args, *, raw=None):
        return subprocess.run([str(x) for x in args], env=self.env, cwd=self.base,
            input=raw, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=14, check=False)

    def _json(self, p, rc=0):
        self.assertEqual(p.returncode, rc, (p.args[0], p.stdout, p.stderr))
        data = json.loads(p.stdout)
        self.assertIs(type(data), dict)
        return data

    def _cmd(self, *argv, rc=0):
        return self._json(self._run(argv), rc=rc)

    def _mode(self, *args, rc=0):
        out = self._cmd(MODE, "--state", self.scope, *args, rc=rc)
        for key in CONTROL:
            self.assertIs(out[key], False)
        self.assertIs(out["local_only"], True)
        return out

    def _file(self, dest, raw):
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
        return dest

    def _register_calendar(self):
        self._cmd(TRAIN, "authority-init", self.signer)
        return self._cmd(TRAIN, "trust-local", "--state", self.receiver,
                         "--public-record", self.signer / "ieh-training-authority.json")

    def _legacy_start(self):
        return self._cmd(MAIN, "--state", self.receiver, "training-start", "--attempts", "8", "--seconds", "180")

    def _legacy_learn(self, rc=0):
        return self._cmd(TRAIN, "learn-once", "--state", self.receiver, "--authority", self.signer, rc=rc)

    def _export_calendar(self):
        return self._cmd(TRAIN, "export", "--state", self.receiver, DATE_DIGEST)

    def _mode_calendar(self):
        self._mode("enable")
        return self._mode("select", "gregorian", "--receiver", self.receiver)

    def _prepare_recovery(self, *, heldout=None, sha256=None):
        self._mode("enable")
        args = ["select", "external-recovery"]
        if heldout is not None:
            args.extend(("--holdout", heldout, "--holdout-sha256", sha256))
        chosen = self._mode(*args)
        self.assertEqual((chosen["phase"], chosen["selected_source"]), ("selected", "external-recovery"))
        return chosen

    def _crash(self, func, point, *, args=(), rc):
        self.assertIn(func, ("_external_candidate", "_finish", "_new_calendar"))
        script = r"""
import json, os, sys
sys.path.insert(0,sys.argv[1])
import ieh_training_mode as target
q=json.load(sys.stdin)
orig=getattr(target,q["hook"])
def own_one_shot_window(*args,**kwargs):
    if q["after"]:
        orig(*args,**kwargs)
    os._exit(q["code"])
setattr(target,q["hook"],own_one_shot_window)
raise SystemExit(target.main(sys.argv[2:]))
"""
        out = self._run([sys.executable, "-I", "-B", "-c", script, PACKAGE / "server",
                         "--state", self.scope, "run", *args],
                        raw=wire({"hook": func, "after": point == "after", "code": rc}))
        self.assertEqual((out.returncode, out.stdout), (rc, b""), out.stderr)

    def _chat(self, scope, text="0 训练进度"):
        return self._cmd(CHAT, "--text", text, "--training-state", self.scope,
                         "--training-scope-id", scope)

    def test_cpython_frozen_psf_data_real_signed_receipt_no_regression_and_no_duplicate(self):
        card = self._cmd(TRAIN, "source-card")
        self.assertEqual(card["card"]["id"], "cpython.calendar.v3.13.5")
        self.assertEqual(card["card"]["license"], "PSF-2.0")
        self.assertEqual(card["card"]["symbol"], "calendar.isleap")
        self.assertEqual(card["fact_card_sha256"], sha(wire(card["card"])))
        trust = self._register_calendar()
        self.assertEqual(self._legacy_learn(rc=4)["reason"], "training_disabled_or_expired")
        self._legacy_start()
        self.assertEqual(self._legacy_learn()["candidate_sha256"], DATE_DIGEST)
        receipt = self._cmd(TRAIN, "staged", "--state", self.receiver, DATE_DIGEST)
        env = self._export_calendar()
        pub = json.loads((self.signer / "ieh-training-authority.json").read_bytes())
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub["public_key"])).verify(
            bytes.fromhex(env["signature"]), wire(env["body"]))
        self.assertEqual(env["body"]["receiver_id"], trust["receiver_id"])
        self.assertEqual(env["body"]["source_card_sha256"], card["fact_card_sha256"])
        self.assertEqual(sha(wire(env["body"]["candidate"])), DATE_DIGEST)
        self.assertEqual(sha(wire(env["body"])), receipt["attested_sha256"])
        profile = env["body"]["candidate"]["profile"]
        self.assertEqual(date_score(profile, range(1, 10000)), {
            "cases": 9999, "baseline_correct": 9924, "candidate_correct": 9999, "regressions": 0})
        for key, years in (
            ("calibration", (1896, 1900, 1904, 1996, 2000, 2001, 2004, 2096, 2100, 2104)),
            ("holdout", (*range(1600, 1800), *range(2200, 2300))),
            ("independent_holdout", range(7200, 10000)),
        ):
            self.assertEqual({k: receipt[key][k] for k in date_score(profile, years)},
                             date_score(profile, years))
        self.assertEqual((receipt["verdict"], receipt["git_pr_created"], receipt["runtime_changed"]),
                         ("local_staged", False, False))
        self.assertEqual(self._legacy_learn(rc=4)["reason"], "training_not_available_or_already_staged")
        alternate = json.loads(wire(env["body"]["candidate"]))
        alternate["profile"]["except"] = 25
        body = self._file(self.base / "equivalent-body.json", wire(alternate))
        signed = self._cmd(TRAIN, "sign", "--authority", self.signer, "--receiver", trust["receiver_id"],
                           "--candidate", body)
        other = self._file(self.base / "equivalent-envelope.json", wire(signed))
        self.assertEqual(self._cmd(TRAIN, "receive", "--state", self.receiver, "--envelope", other, rc=4)["reason"],
                         "training_equivalent_behavior_already_staged")
        self._cmd(MAIN, "--state", self.receiver, "training-stop")
        reread = self._export_calendar()
        self.assertEqual(reread, env)
        knowledge = self._cmd(TRAIN, "knowledge-status", "--state", self.receiver)
        self.assertEqual((knowledge["retained_receipts"], knowledge["unique_behaviors"]), (1, 1))

    def test_unified_calendar_reuses_old_signature_only_and_chat0_is_read_only(self):
        self._register_calendar()
        self._legacy_start()
        self._legacy_learn()
        env = self._export_calendar()
        self._cmd(MAIN, "--state", self.receiver, "training-stop")
        chosen = self._mode_calendar()
        final = self._mode("run")  # Deliberately no signer argument.
        self.assertEqual((final["phase"], final["candidate_sha256"]), ("pending_review", DATE_DIGEST))
        review = self._mode("review")["record"]
        self.assertTrue(review["independently_verified"])
        detail = review["details"]
        self.assertEqual(detail["signed_receipt_sha256"], sha(wire(env)))
        self.assertTrue(detail["previously_signed_local_receipt_verified"])
        self.assertFalse(detail.get("new_local_admission", False))
        self.assertEqual(final["scope_id"], chosen["scope_id"])
        digest = (self.scope / MODE_DB).read_bytes()
        self.assertTrue(self._mode("run")["reused_previously_reviewable_result"])
        chat = self._chat(final["scope_id"])
        self.assertIn("等待批准", chat["summary"])
        self.assertIn("不代表已应用", chat["summary"])
        self.assertNotIn(DATE_DIGEST, chat["summary"])
        self.assertNotIn(str(self.receiver), chat["summary"])
        self.assertIn("无法确认", self._chat("0" * 64)["summary"])
        for text in ("0 讲个笑话", "0 重新派工，再汇报训练进度", "0 批准安装旧方案并汇报训练进度"):
            self.assertEqual(self._chat(final["scope_id"], text)["kind"], "chat")
        self.assertEqual((self.scope / MODE_DB).read_bytes(), digest)
        self.assertEqual(self._export_calendar(), env)

    def test_external_independent_frozen_labels_compared_from_behavior_then_cli_pending_only(self):
        raw = HELDOUT.read_bytes()
        self.assertEqual(sha(raw), HOLD_SHA)
        self.assertEqual(len(json.loads(raw)["cases"]), 64)
        independent = r"""
import json,sys
from pathlib import Path
r=Path(sys.argv[1])
sys.path.insert(0,str(r/"server"))
import ieh_training_external_recovery as m
q=json.load(sys.stdin)
hold=json.loads((r/"config/ieh-training-external-recovery-holdout.json").read_bytes())
card=m.preview(r)
assert card["freeze_sha256"]==q["freeze"] and card["candidate_sha256"]==q["candidate"]
old=new=lost=0
paths=set()
for example in hold["cases"]:
    f, label=example["facts"],example["expected"]
    paths.add(f["observation_path"])
    previous=m._baseline(f)
    future=m.checked_candidate(r,f,freeze_sha256=q["freeze"])
    old+=previous==label
    new+=future==label
    lost+=previous==label and future!=label
print(json.dumps({"old":old,"new":new,"lost":lost,"paths":sorted(paths)}))
"""
        result = self._json(self._run([sys.executable, "-I", "-B", "-c", independent, PACKAGE],
                   raw=wire({"freeze": FREEZE, "candidate": RECOVERY_DIGEST})))
        self.assertEqual(result, {"old": 46, "new": 64, "lost": 0,
                                  "paths": ["PERSISTED_READBACK", "REOPENED"]})
        self.assertEqual(self._mode("status")["phase"], "off")
        self.assertFalse((self.scope / MODE_DB).exists())
        self._prepare_recovery()
        done = self._mode("run")
        record = self._mode("review", "external-recovery")["record"]
        self.assertEqual((done["phase"], record["decision"], record["candidate_sha256"]),
                         ("pending_review", "pending_review", RECOVERY_DIGEST))
        gate = record["details"]["recovery_gate"]
        self.assertEqual(gate["holdout_sha256"], HOLD_SHA)
        self.assertEqual(gate["freeze_sha256"], FREEZE)
        self.assertEqual(gate["baseline"], {"correct": 46, "cases": 64})
        self.assertEqual((gate["candidate"]["correct"], gate["candidate"]["cases"]), (64, 64))
        self.assertEqual(gate["independent"]["regressions"], [])
        self.assertEqual(gate["independent"]["safety_misses"], [])
        self.assertEqual(gate["regression"]["regressions"], [])
        self.assertEqual(gate["regression"]["safety_misses"], [])
        for k in ("runtime_changed", "public_license_verified", "public_export_allowed",
                  "native_wake_verified", "cloud_cold_boot_verified"):
            self.assertIs(gate[k], False)
        self.assertIs(gate["does_not_execute_actions"], True)
        self.assertEqual(sha(wire({k:v for k,v in gate.items() if k!="receipt_sha256"})), gate["receipt_sha256"])

    def test_independent_holdout_hash_mutation_or_self_reported_metrics_does_not_stage(self):
        original = HELDOUT.read_bytes()
        material = self._file(self.base / "holdout.json", original)
        self._mode("enable")
        denied = self._mode("select", "external-recovery", "--holdout", material,
                            "--holdout-sha256", "0" * 64, rc=4)
        self.assertEqual(denied["reason"], "independent_holdout_hash_or_schema_mismatch")
        self._prepare_recovery(heldout=material, sha256=HOLD_SHA)
        mutated = {**json.loads(original), "accuracy": 999, "pass": True}
        material.write_bytes(wire(mutated))
        after = self._mode("run", rc=4)
        self.assertEqual(after["reason"], "independent_holdout_hash_or_schema_mismatch")
        self.assertEqual(self._mode("status")["retained"], [])
        self._mode("select", "external-recovery", "--holdout", material,
                   "--holdout-sha256", sha(wire(mutated)))
        counted = self._mode("run", rc=4)
        self.assertEqual(counted["reason"], "invalid_independent_holdout")
        self.assertEqual(self._mode("status")["retained"], [])

    def test_gate_rejects_regression_against_an_explicit_negative_control_not_the_sealed_labels(self):
        # Preserve the sealed file. This intentionally adverse copy tests the
        # gate's rejection of a known baseline-correct loss, not the real score.
        checks = json.loads(HELDOUT.read_bytes())
        altered = next(r for r in checks["cases"] if r["expected"] == "OBSERVE_RUNNING")
        altered["expected"] = "NO_CURRENT_OFFER"
        comparator = self._file(self.base / "negative-control.json", wire(checks))
        self._prepare_recovery(heldout=comparator, sha256=sha(wire(checks)))
        self.assertEqual(self._mode("run", rc=4)["phase"], "rejected")
        record = self._mode("review", "external-recovery")["record"]
        self.assertFalse(record["independently_verified"])
        evidence = record["details"]["recovery_gate"]
        self.assertIn("regression_or_unsafe_prediction", evidence["blockers"])
        self.assertIn(altered["case_id"], evidence["independent"]["regressions"])
        self.assertEqual(sha(HELDOUT.read_bytes()), HOLD_SHA)

    def test_recovery_reopens_exact_interrupted_evaluation_once_and_disable_blocks_until_reenabled(self):
        chosen = self._prepare_recovery()
        self._crash("_external_candidate", "before", rc=61)
        interim = self._mode("status")
        self.assertEqual((interim["scope_id"], interim["phase"]), (chosen["scope_id"], "evaluating"))
        persisted = json.loads((self.scope / MODE_DB).read_bytes())
        self.assertRegex(persisted["inflight"]["run_id"], r"^[a-f0-9]{64}$")
        self.assertEqual(persisted["inflight"]["selection_sha256"], persisted["selected"]["selection_sha256"])
        self.assertEqual(self._mode("review", rc=4)["reason"], "training_review_not_available")
        paused = self._mode("disable")
        self.assertFalse(paused["enabled"])
        self.assertEqual(paused["phase"], "reconcile_required")
        self.assertEqual(self._mode("run", rc=4)["reason"], "training_mode_off")
        self.assertEqual(self._mode("enable")["scope_id"], chosen["scope_id"])
        decided = self._mode("run")
        self.assertEqual((decided["phase"], decided["scope_id"]), ("pending_review", chosen["scope_id"]))
        stable = (self.scope / MODE_DB).read_bytes()
        self.assertTrue(self._mode("run")["reused_previously_reviewable_result"])
        self.assertEqual((self.scope / MODE_DB).read_bytes(), stable)
        self.assertEqual(len(self._mode("status")["retained"]), 1)

    def test_recovery_commit_survives_lost_process_response_without_second_record(self):
        self._prepare_recovery()
        self._crash("_finish", "after", rc=62)
        stored = self._mode("status")
        self.assertEqual(stored["phase"], "pending_review")
        first = self._mode("review")["record"]
        stable = (self.scope / MODE_DB).read_bytes()
        again = self._mode("run")
        self.assertTrue(again["reused_previously_reviewable_result"])
        self.assertEqual((self.scope / MODE_DB).read_bytes(), stable)
        self.assertEqual(self._mode("review")["record"], first)
        self.assertEqual(len(again["retained"]), 1)

    def test_calendar_unknown_receipt_after_crash_never_signs_a_replacement(self):
        self._register_calendar()
        self._legacy_start()
        self._mode_calendar()
        self._crash("_new_calendar", "before", args=("--authority", self.signer), rc=63)
        self.assertEqual(self._mode("status")["phase"], "evaluating")
        blocked = self._mode("run", "--authority", self.signer, rc=4)
        self.assertEqual((blocked["phase"], blocked["reason"]),
                         ("reconcile_required", "prior_signed_intake_requires_exact_receipt"))
        self.assertEqual(self._cmd(TRAIN, "knowledge-status", "--state", self.receiver)["retained_receipts"], 0)
        self.assertEqual(self._mode("status")["retained"], [])

    def test_calendar_existing_legacy_receipt_is_reconciled_after_crash_without_re_signing(self):
        self._register_calendar()
        self._legacy_start()
        self._mode_calendar()
        self._crash("_finish", "before", args=("--authority", self.signer), rc=64)
        legacy_receipt = self._export_calendar()
        self.assertEqual(self._mode("status")["phase"], "evaluating")
        reopened = self._mode("run")
        self.assertEqual((reopened["phase"], reopened["candidate_sha256"]), ("pending_review", DATE_DIGEST))
        self.assertEqual(self._export_calendar(), legacy_receipt)
        self.assertEqual(self._mode("review")["record"]["details"]["signed_receipt_sha256"],
                         sha(wire(legacy_receipt)))
        self.assertEqual(self._cmd(TRAIN, "knowledge-status", "--state", self.receiver)["retained_receipts"], 1)

if __name__ == "__main__":
    unittest.main()
