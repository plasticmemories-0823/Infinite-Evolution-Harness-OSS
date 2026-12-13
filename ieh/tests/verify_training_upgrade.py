"""Opt-in offline upgrade QA. No implicit checkout, state directory, or user data."""
from __future__ import annotations

import argparse
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import tempfile
import time


OLD = "872e3dfac28d6c57d84d2de2a1569d1c8e1601a4"
OLD_MANIFEST = "63aaafcf0250c83b096e2af166eca15bf5c215fb8ddd6860beff9e801e06cfba"
# Only the two entry points, their training dependencies and the exact
# first-party references. Never copy arbitrary modules, local state or keys.
FILES = (
    "bin/ieh", "bin/ieh-training", "bin/ieh-training-auto", "config/ieh-goal-lock.json",
    "config/ieh-training-external-recovery-holdout.json", "config/ieh-training-source-semver.json",
    "docs/ieh-parent6-external.zh-CN.md", "server/ieh_parent6_external.py",
    "server/ieh_parent6_external_state.py", "server/ieh_main.py", "server/ieh_modes.py",
    "server/ieh_support.py", "server/ieh_training.py", "server/ieh_training_auto.py",
    "server/ieh_training_auto_promote.py", "server/ieh_training_batch.py", "server/ieh_training_cli.py",
    "server/ieh_training_external_recovery.py", "server/ieh_training_frontier.py",
    "server/ieh_training_history.py", "server/ieh_training_local_intake.py", "server/ieh_training_mode.py",
    "server/ieh_training_provenance.py", "server/ieh_training_quality.py", "server/ieh_training_review.py",
    "server/ieh_training_semver.py", "server/ieh_training_semver_oracle.py",
)
SCORES = {"gregorian": (9924, 9999, "PSF-2.0"), "external-recovery": (46, 64, "first-party-owner-local-only"),
          "semver": (260, 372, "CC-BY-3.0")}


class CheckFailed(Exception):
    pass


def check(condition, code):
    if not condition:
        raise CheckFailed(code)


def sha(data):
    return sha256(data).hexdigest()


def wire(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def read(root, name):
    file = root / name
    check(root.is_absolute() and file.resolve(strict=True) == file, "real_absolute_package_required")
    with os.fdopen(os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        before = os.fstat(f.fileno())
        check(stat.S_ISREG(before.st_mode) and 0 < before.st_size <= 1_048_576, "invalid_package_file")
        data = f.read(1_048_577)
        check(len(data) == before.st_size and before.st_ctime_ns == os.fstat(f.fileno()).st_ctime_ns,
              "package_changed_during_snapshot")
    return data


def snapshot(root, target, *, baseline=False):
    if baseline:
        raw = read(root, "EXTERNAL-BUNDLE-MANIFEST.json")
        check(sha(raw) == OLD_MANIFEST, "not_the_trusted_872e3dfa_manifest")
        approved = {x["path"]: x["sha256"] for x in json.loads(raw)["files"]}
    hashes = {}
    for name in FILES:
        data = read(root, name)
        hashes[name] = sha(data)
        if baseline:
            check(hashes[name] == approved.get(name), "old_package_digest_mismatch")
        out = target / name
        out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        out.write_bytes(data)
        if name.startswith("bin/"):
            out.chmod(0o700)
    lock = json.loads((target / "config/ieh-goal-lock.json").read_bytes())
    check(lock["files"]["server/ieh_support.py"] == hashes["server/ieh_support.py"], "support_lock_mismatch")
    return hashes


class Upgrade:
    def __init__(self, root):
        self.home, self.state = root / "home", root / "state"
        self.home.mkdir(mode=0o700)
        self.state.mkdir(mode=0o700)
        self.env = {"HOME": str(self.home), "TMPDIR": str(self.home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
        self.db = self.state / "ieh-training-auto.sqlite3"
        self.catalog = self.state / "advisory/ieh-training-auto-advisory.sqlite"

    def cmd(self, *parts):
        return [self.pkg / "bin/ieh-training-auto", "--state", self.state, *parts]

    def call(self, *parts, deny=None):
        result = subprocess.run(self.cmd(*parts), cwd=self.home, env=self.env,
                                capture_output=True, timeout=15)
        check(result.returncode == (4 if deny else 0), "unexpected_cli_result:" + str(parts[0]))
        v = json.loads(result.stdout)
        check(v["network_used"] is False and v["remote_writes"] == 0 and not v["published"]
              and not v["runtime_changed"] and not v["model_weights_changed"], "nonlocal_effect")
        if deny:
            check(v["status"] == "denied" and v["reason"] == deny, "wrong_denial:" + str(parts[0]))
        return v

    def knowledge(self):
        # Public status only, no signing, authority creation or trust migration.
        result = subprocess.run([self.pkg / "bin/ieh-training", "knowledge-status", "--state",
                                 self.state / "calendar-receiver"], cwd=self.home, env=self.env,
                                capture_output=True, timeout=15, check=True)
        return json.loads(result.stdout)

    def run_to_idle(self):
        with tempfile.TemporaryFile(dir=self.home) as output:
            child = subprocess.Popen(self.cmd("run", "--scope-id", self.scope, "--idle-seconds", "1"),
                                     cwd=self.home, env=self.env, stdout=output, stderr=subprocess.DEVNULL)
            try:
                deadline = time.monotonic() + 30
                while True:
                    check(child.poll() is None and time.monotonic() < deadline, "runner_not_idle")
                    if self.call("status")["phase"] == "waiting_no_new_source":
                        # Read a separate descriptor: never move the child's output offset.
                        if b'"event":"waiting_no_new_source"' in os.pread(output.fileno(), 131072, 0):
                            break
                    time.sleep(.06)
            finally:
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(6)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait(6)
            check(child.returncode == 0, "runner_failed")
            output.seek(0)
            events = [json.loads(line) for line in output]
        check(all(x["remote_writes"] == 0 and not x["network_used"] and not x["published"] for x in events),
              "runner_not_offline")
        return events

    def admit(self, number, *, reverse=False, allow=True, deny=None):
        a, b = [number, 9, 0], [number, 10, 0]
        case = {"kind":"core_numbers", "left":b if reverse else a, "right":a if reverse else b,
                "expected":"GT" if reverse else "LT"}
        data = wire({"schema":"ieh.training.local-semver-witness/v1", "origin":"owner-authored-local-fixture",
                     "permission":"owner-authorized-local-only", "cases":[case]})
        material = self.home / (sha(data) + ".json")
        material.write_bytes(data)
        return self.call("admit-local", "--scope-id", self.scope, "--version", OLD, "--material", material,
                         "--material-sha256", sha(data), *(["--allow-local-use"] if allow else []), deny=deny)

    def lookup(self, key):
        return self.call("local-intake", "--scope-id", self.scope, "--version", OLD, "--pin-sha256", key)

    def evidence(self, source, *, scope=None, version=OLD, deny=None):
        return self.call("evidence", "--source", source, "--scope-id", scope or self.scope,
                         "--version", version, deny=deny)

    def frozen(self):
        return tuple(sha(p.read_bytes()) for p in (self.db, self.catalog, self.state / "mode/ieh-training-mode.json"))

    def seed(self, old):
        self.pkg = old
        enabled = self.call("enable", "--version", OLD)
        self.scope, self.epoch = enabled["scope_id"], enabled["epoch"]
        self.evaluated = self.admit(9711)
        events = self.run_to_idle()
        self.accepted = {v["source"]:v for v in events if v.get("review_status") == "promoted"}
        check(len([e for e in events if e.get("performed_effect")]) == 3 and
              set(self.accepted) == set(SCORES), "baseline_three_effects_required")
        self.completed = self.lookup(self.evaluated["pin_sha256"])
        check(self.completed["status"] == "duplicate_behavior", "baseline_supplement_not_verified")
        self.pending = self.admit(9712)
        check(self.pending["status"] == "queued", "baseline_pending_required")
        stopped = self.call("stop")
        check(not stopped["enabled"] and stopped["epoch"] == self.epoch+1, "baseline_stop_failed")
        self.trust = self.knowledge()
        check(self.trust["current_release_approved"] is True and self.trust["retained_receipts"] == 1
              and self.trust["previous_authorities"] == 0, "baseline_calendar_attestation_missing")
        self.original = {}
        with closing(sqlite3.connect(self.catalog.as_uri()+"?mode=ro", uri=True)) as db:
            for key, text in db.execute("SELECT receipt_sha256,effect_json FROM effects"):
                body = json.loads(text)
                check(key == sha(wire(body)) == self.accepted[body["source"]]["receipt_sha256"],
                      "baseline_receipt_digest_mismatch")
                self.original[body["source"]] = body
        check(set(self.original) == set(SCORES), "baseline_effect_body_missing")

    def verify(self, candidate):
        self.pkg = candidate
        before = self.frozen()
        stopped = self.call("status", "--scope-id", self.scope)
        check(not stopped["enabled"] and stopped["version"] == OLD and stopped["phase"] == "stopped"
              and stopped["epoch"] == self.epoch+1 and stopped["isolated_active_count"] == 3, "stop_not_preserved")
        expected = dict(self.trust, current_release_approved=False)
        check(self.knowledge() == expected, "old_trust_migrated_or_history_lost")
        proof = {s:self.evidence(s) for s in SCORES}
        for source, (base, total, license_) in SCORES.items():
            item = proof[source]
            check(item["status"] == "verified_active" and item["license"] == license_
                  and item["source_use"] == "local_only" and item["recomputed"] is False
                  and item["evaluation"] == dict(baseline_correct=base, candidate_correct=total, cases=total,
                                                 regressions=0, safety_misses=0), "upgraded_score_mismatch")
            check(all(item[k] == self.original[source][k] for k in
                      ("source_sha256", "candidate_sha256", "holdout_sha256", "evaluation_sha256", "evaluation",
                       "behavior_sha256", "proposal_sha256", "active_revision", "at_ms"))
                  and all(item[k] == self.accepted[source][k] for k in ("pin_sha256", "operation_id", "receipt_sha256")),
                  "changed_accepted_evidence")
        self.call("run", "--scope-id", self.scope, deny="automatic_training_off")
        self.call("enable", "--version", "unapproved-upgrade", deny="automatic_training_release_mismatch")
        self.evidence("semver", scope="0"*64, deny="automatic_evidence_scope_or_version_mismatch")
        self.evidence("semver", version="unapproved-upgrade", deny="automatic_evidence_scope_or_version_mismatch")
        self.admit(9713, deny="automatic_training_off")
        check(before == self.frozen(), "readback_or_denials_mutated_state")

        resumed = self.call("enable", "--version", OLD)
        check(resumed["scope_id"] == self.scope and resumed["epoch"] == self.epoch+2, "wrong_resume_epoch")
        self.admit(9713, allow=False, deny="explicit_local_witness_permission_required")
        for number, old in ((9711,self.evaluated), (9712,self.pending)):
            same = self.admit(number, reverse=True)
            check(not same["new_pin"] and not same["authorization_current"]
                  and all(same[k] == old[k] for k in ("pin_sha256", "raw_material_sha256", "admission_sha256",
                                                        "authorized_epoch")), "legacy_pin_reauthorized")
        new = self.admit(9713)
        check(new["new_pin"] and new["authorization_current"], "new_local_admission_missing")
        events = self.run_to_idle()
        check([e["pin_sha256"] for e in events if e["event"] == "local_witness_evaluated"] == [new["pin_sha256"]]
              and not any(e.get("performed_effect") for e in events), "old_work_replayed")
        stale = self.lookup(self.pending["pin_sha256"])
        check(stale["status"] == "rejected" and stale["reason"] == "local_witness_authorization_epoch_expired"
              and stale["evaluation"] is None, "old_epoch_consumed")
        prior = self.lookup(self.evaluated["pin_sha256"])
        check(prior["evaluation_sha256"] == self.completed["evaluation_sha256"] and prior["receipt_state"] == "active",
              "historical_supplement_lost")
        fresh = self.lookup(new["pin_sha256"])
        check(fresh["status"] == "duplicate_behavior" and fresh["evaluation"]["passed"]
              and fresh["isolated_advisory_receipt_sha256"] == proof["semver"]["receipt_sha256"], "new_effect_created")
        idle = self.frozen()
        again = self.run_to_idle()
        check(not any(e["event"] in {"evaluating_pinned_source","checkpoint_verified","checkpoint_reconciled"}
                      for e in again) and idle == self.frozen(), "idle_restart_replayed_work")
        check(not self.call("stop")["enabled"], "candidate_did_not_stop")
        check(self.knowledge() == expected and {s:self.evidence(s) for s in SCORES} == proof
              and self.frozen()[1] == before[1], "upgrade_changed_trust_or_catalog")

        # Last, damage only the disposable copy, without changing the stored digest.
        with closing(sqlite3.connect(self.catalog)) as db:
            db.execute("UPDATE effects SET effect_json='{}' WHERE source='semver'")
            db.commit()
        damaged = self.frozen()
        self.evidence("semver", deny="auto_advisory_checkpoint_receipt_unverified")
        check(not self.call("status")["isolated_catalog_confirmed"] and self.frozen() == damaged,
              "damaged_catalog_claimed_or_rewritten")
        return {"three_receipts_identical":True, "old_release_authority_migrated":False,
                "old_epoch_evaluations":0, "new_supplements_verified":1, "mirrored_batches_reused":2,
                "new_advisory_effects":0, "catalog_unchanged_before_damage":True, "corrupt_receipt_refused":True,
                "idle_restart_replayed":False, "network_interfaces":["lo"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--trusted-old-package", required=True, type=Path, help="absolute 872e3dfa ieh/ directory")
    parser.add_argument("--trusted-candidate-package", required=True, type=Path, help="absolute reviewed candidate ieh/")
    options = parser.parse_args()
    outside = os.environ.get("IEH_QA_OUTER_NETNS", "")
    interfaces = {line.split(":")[0].strip() for line in Path("/proc/self/net/dev").read_text().splitlines()[2:]}
    check(re.fullmatch(r"net:\[[0-9]+\]", outside) and os.readlink("/proc/self/ns/net") != outside
          and interfaces == {"lo"}, "fresh_loopback_only_network_namespace_required")
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="ieh-upgrade-qa-") as temp:
        root = Path(temp)
        old = snapshot(options.trusted_old_package, root / "old", baseline=True)
        new = snapshot(options.trusted_candidate_package, root / "new")
        check(old["server/ieh_support.py"] != new["server/ieh_support.py"], "different_training_build_required")
        test = Upgrade(root)
        test.seed(root / "old")
        result = test.verify(root / "new")
    print(json.dumps(dict(result, status="passed", baseline=OLD, snapshot_files=len(FILES),
                          baseline_snapshot_sha256=sha(wire(old)), candidate_snapshot_sha256=sha(wire(new))),
                     sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (CheckFailed, subprocess.SubprocessError, sqlite3.Error, KeyError, OSError, TypeError,
            RuntimeError, ValueError) as exc:
        print(json.dumps({"status":"failed", "reason":str(exc) if isinstance(exc, CheckFailed)
                         else "training_upgrade_environment_or_output_invalid"}))
        raise SystemExit(4) from None
