"""Real CLI subprocesses and real SQLite; isolated anonymous state only."""
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[2]
BIN = HERE / "bin" / "ieh-parent6-external"
GOAL = HERE / "bin" / "ieh-goal"
PARENT_FIXTURE_CAPABILITY = hashlib.sha256(b"anonymous no-model fixture only").hexdigest()
RULES = {
    "schema": "ieh.parent6-external-rules/v1",
    "artifacts": ["guide.md", "status.json"],
    "checks": [
        {"id": "clear-label", "artifact": "guide.md", "kind": "text-contains", "value": "外置目标"},
        {"id": "ready-is-a-boolean", "artifact": "status.json", "kind": "json-equals",
         "pointer": "/ready", "value": True},
    ],
}


def private_write(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data if type(data) is bytes else json.dumps(data, ensure_ascii=False).encode())


class ExternalCli(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(prefix="ieh-external-cli-test-")
        self.addCleanup(self.t.cleanup)
        self.root = Path(self.t.name)
        self.parent = self.root / "private-parent"
        self.worker_homes = {n: self.root / ("private-worker-" + str(n)) for n in (1, 2, 3)}
        self.tokens = {n: self.worker_homes[n] / "grant.json" for n in self.worker_homes}
        self.states = self.root / "state"
        for p in (self.parent, *self.worker_homes.values(), self.states):
            p.mkdir(mode=0o700)
        self.env = {"PATH": "/usr/bin:/bin", "HOME": str(self.parent), "LANG": "C.UTF-8"}
        saved = subprocess.run([str(GOAL), "匿名外置目标：验收原样工件。"],
                               cwd=self.root, env=self.env, capture_output=True, timeout=10, check=True)
        self.goal_id = json.loads(saved.stdout)["goal_text_sha256"]
        self.rules = self.parent / "rules.json"
        private_write(self.rules, RULES)
        self.capfile = self.parent / "capability.txt"
        private_write(self.capfile, PARENT_FIXTURE_CAPABILITY.encode() + b"\n")
        self.last = None

    def invoke(self, *args, env=None, data=None, rc=0, pass_fds=(), state=None):
        proc = subprocess.run([str(BIN), "--state", str(state or self.states), *map(str,args)],
                              cwd=self.root, env=env or self.env, input=data, capture_output=True,
                              timeout=10, pass_fds=pass_fds)
        self.last = proc
        self.assertEqual(proc.returncode, rc, (args, proc.stdout, proc.stderr))
        self.assertNotIn(PARENT_FIXTURE_CAPABILITY.encode(), proc.stdout + proc.stderr)
        self.assertEqual(proc.stderr, b"")
        d = json.loads(proc.stdout)
        self.assertEqual(d["source"], "external_pull")
        self.assertFalse(d["native_host_connected"])
        self.assertFalse(d["background_wake"])
        return d

    def owner(self, *a, **kw):
        return self.invoke("--parent-key-file", self.capfile, *a, **kw)

    def worker(self, n, *a, **kw):
        return self.invoke("--token-file", self.tokens[n], *a, env={**self.env, "HOME": str(self.worker_homes[n])}, **kw)

    def setup(self, rules=True):
        return self.owner("setup", "--rules", self.rules) if rules else self.owner("setup")

    def assign(self, n):
        return self.owner("assign", "--seat", n, "--worker", f"authorized-seat-{n}",
                          "--binding", f"fixture-instance-{n}", "--token-out", self.tokens[n])

    def claim(self, n):
        v = self.worker(n, "claim")
        self.assertEqual(v["status"], "claimed", v)
        self.assertEqual(stat.S_IMODE(self.tokens[n].stat().st_mode), 0o600)
        t = Path(str(self.tokens[n]) + ".claim")
        self.assertEqual(stat.S_IMODE(t.stat().st_mode), 0o600)
        raw_token = json.loads(self.tokens[n].read_bytes())["worker_grant"].encode()
        raw_ticket = json.loads(t.read_bytes())["claim_ticket"].encode()
        self.assertNotIn(raw_token, self.last.stdout + self.last.stderr)
        self.assertNotIn(raw_ticket, self.last.stdout + self.last.stderr)
        self.assertEqual(v["request"]["goal_id"], self.goal_id)
        return v["request"]

    def start(self, n, req):
        return self.worker(n, "started", "--operation", req["operation_id"])

    def send(self, n, req, artifacts, *, rc=0, reply="Local CLI test delivered data."):
        return self.worker(n, "submit", "--operation", req["operation_id"], "--result", "-",
                           data=json.dumps({"reply": reply, "artifacts": artifacts}, ensure_ascii=False).encode(),
                           rc=rc)

    def test_single_parent_assignment_two_worker_rounds_and_verified_artifacts(self):
        self.assertEqual(self.setup()["status"], "setup_ready")
        self.assertEqual(self.assign(1)["status"], "worker_granted")
        one = self.claim(1)
        original = self.worker(1, "claim")
        self.assertEqual((original["status"], original["request"]), ("already_attempted", None))
        refused = self.send(1, one, {"guide.md": "外置目标"}, rc=4)
        self.assertEqual(refused["reason"], "trusted_worker_started_required")
        self.assertEqual(self.start(1, one)["status"], "started")
        self.assertEqual(self.start(1, one)["status"], "already_started")
        a = self.send(1, one, {"guide.md": "外置目标"})
        self.assertEqual((a["verdict"], a["next_operation"]), ("UNMET", None))
        self.assertEqual(self.worker(1, "claim")["status"], "needs_parent_review")
        self.owner("offer","--seat",1,"--after",one["operation_id"],
                   "--review-verdict-sha256",a["verdict_evidence_sha256"])
        two = self.claim(1)
        self.assertEqual((two["round"], two["after_operation_id"]), (2, one["operation_id"]))
        self.assertNotEqual(two["operation_id"], one["operation_id"])
        self.start(1, two)
        a = self.send(1, two, {"guide.md": "外置目标", "status.json": '{"ready":true}'})
        self.assertEqual((a["verdict"], a["next_operation"]), ("MET", None))
        r = self.worker(1, "result", "--operation", two["operation_id"], "--round", 2, "--artifacts")
        self.assertEqual(r["submission"]["artifacts"]["status.json"], '{"ready":true}')
        self.assertEqual(r["verdict"], "MET")
        self.assertIsNone(self.worker(1, "claim")["request"])
        self.assertEqual(self.owner("accept", "--seat", 1, "--operation", two["operation_id"])["status"],
                         "goal_accepted")
        self.assertEqual(self.owner("status")["goal_status"], "ACCEPTED")

    def test_all_active_seats_must_meet_rules_before_the_parent_accepts(self):
        self.setup()
        self.assign(1)
        self.assign(2)
        one = self.claim(1)
        self.start(1, one)
        good = {"guide.md":"外置目标","status.json":'{"ready":true}'}
        self.assertEqual(self.send(1, one, good)["verdict"], "MET")
        fail = self.owner("accept", "--seat", 1, "--operation", one["operation_id"], rc=4)
        self.assertEqual(fail["reason"], "external_global_acceptance_pending")
        self.assertEqual(self.owner("status")["goal_status"], "ACTIVE")
        two = self.claim(2)
        self.start(2, two)
        self.assertEqual(self.send(2, two, good)["verdict"], "MET")
        self.assertEqual(self.owner("accept", "--seat", 1, "--operation", one["operation_id"])["status"],
                         "goal_accepted")

    def test_identical_failed_evidence_pauses_auto_offer_but_parent_can_review(self):
        self.setup()
        self.assign(1)
        one = self.claim(1)
        self.start(1, one)
        bad = {"guide.md": "外置目标"}
        first=self.send(1, one, bad)
        self.assertEqual((first["verdict"],first["next_operation"]),("UNMET",None))
        self.owner("offer","--seat",1,"--after",one["operation_id"],"--review-verdict-sha256",
                   first["verdict_evidence_sha256"])
        two = self.claim(1)
        self.start(1, two)
        out = self.send(1, two, bad)
        self.assertEqual((out["verdict"], out["next_operation"]), ("UNMET", None))
        self.assertEqual(self.worker(1,"claim")["status"],"needs_parent_review")
        self.assertEqual(self.owner("offer", "--seat", 1, "--after", one["operation_id"], rc=4)["status"], "denied")
        promoted = self.owner("offer", "--seat", 1, "--after", two["operation_id"],
                              "--review-verdict-sha256",out["verdict_evidence_sha256"])
        self.assertEqual((promoted["status"], promoted["operation"]["round"]), ("work_offered", 3))
        three = self.claim(1)
        self.assertEqual((three["after_operation_id"], three["round"]), (two["operation_id"], 3))

    def test_pause_resume_can_replace_only_an_unattempted_old_operation(self):
        self.setup()
        prev = self.assign(1)["operation"]["operation_id"]
        self.owner("pause")
        self.owner("resume")
        out = self.owner("offer", "--seat", 1, "--after", prev)
        self.assertEqual(out["status"], "work_offered")
        active = self.claim(1)
        self.start(1, active)
        self.owner("pause")
        self.owner("resume")
        rejected = self.owner("offer", "--seat", 1, "--after", active["operation_id"], rc=4)
        self.assertEqual(rejected["reason"], "previous_attempt_not_safe_to_replace")

    def test_no_owner_rules_blocks_work_and_rule_freeze_is_immutable(self):
        one = self.setup(False)
        self.assertEqual((one["status"], one["rules_sha256"]), ("pending_owner_rules", None))
        denied = self.owner("assign", "--seat", 1, "--worker", "w", "--binding", "b",
                            "--token-out", self.tokens[1], rc=4)
        self.assertEqual(denied["reason"], "pending_owner_rules")
        self.assertFalse(self.tokens[1].exists())
        self.assertEqual(self.setup()["status"], "setup_ready")
        new = self.parent / "rules-altered.json"
        private_write(new, {**RULES, "checks": RULES["checks"][:1]})
        self.assertEqual(self.owner("setup", "--rules", new, rc=4)["status"], "denied")
        self.assertEqual(self.setup()["status"], "setup_ready")

    def test_rules_and_worker_json_are_data_not_an_execution_or_verdict_channel(self):
        bad = self.parent / "rules-bad.json"
        private_write(bad, {**RULES, "checks": [
            {"id":"forged", "artifact":"guide.md", "kind":"shell", "value":"never execute"}
        ]})
        self.assertEqual(self.owner("setup", "--rules", bad, rc=4)["status"], "denied")
        self.setup()
        self.assign(1)
        r = self.claim(1)
        self.start(1, r)
        response = self.worker(1, "submit", "--operation", r["operation_id"], "--result", "-", rc=4,
              data=b'{"reply":"x","artifacts":{},"verdict":"MET","passed":true}')
        self.assertEqual(response["reason"], "invalid_bounded_artifact_submission")
        result = self.send(1, r, {"guide.md": "外置目标", "status.json": '{"ready":"true"}'})
        self.assertEqual(result["verdict"], "UNMET")

    def test_scope_and_roles_denied_nominal_seat_match_is_not_authority(self):
        self.setup()
        self.assign(1)
        self.assign(2)
        one = self.claim(1)
        self.assertEqual(self.worker(2, "started", "--operation", one["operation_id"], rc=4)["status"], "denied")
        self.assertEqual(self.worker(2, "result", "--operation", one["operation_id"], "--round", 1, rc=4)["status"],
                         "denied")
        self.assertEqual(self.worker(1, "accept", "--seat", 1, "--operation", one["operation_id"], rc=4)["reason"],
                         "action_not_permitted_for_role")
        another = self.root / "different-project-volume"
        another.mkdir(mode=0o700)
        self.assertEqual(self.worker(1, "claim", state=another, rc=4)["reason"],
                         "worker_grant_not_for_this_private_volume")
        self.assertFalse(any(another.iterdir()))
        self.assertEqual(self.owner("accept", "--seat", 1, "--operation", one["operation_id"], rc=4)["status"],
                         "denied")

    def test_parent_fd_does_not_require_persisting_parent_key_in_shared_scope(self):
        self.capfile.unlink()
        r, w = os.pipe()
        try:
            os.write(w, PARENT_FIXTURE_CAPABILITY.encode()+b"\n")
        finally:
            os.close(w)
        try:
            got = self.invoke("--parent-key-fd", r, "setup", "--rules", self.rules, pass_fds=(r,))
        finally:
            os.close(r)
        self.assertEqual(got["status"], "setup_ready")
        self.assertFalse(self.capfile.exists())
        self.assertNotIn(PARENT_FIXTURE_CAPABILITY.encode(), (self.states/"ieh-parent6-external.sqlite3").read_bytes())

    def test_revoke_stale_token_after_started_never_commits(self):
        self.setup()
        self.assign(1)
        r = self.claim(1)
        self.start(1, r)
        self.assertEqual(self.owner("revoke", "--seat", 1)["status"], "worker_revoked")
        self.assertEqual(self.send(1, r, {"guide.md": "外置目标"}, rc=4)["status"], "denied")
        self.assertEqual(self.worker(1, "claim", rc=4)["status"], "denied")

    def test_forged_claim_ticket_cannot_touch_shared_spool(self):
        self.setup()
        self.assign(1)
        r = self.claim(1)
        self.start(1, r)
        t = Path(str(self.tokens[1]) + ".claim")
        raw = t.read_bytes()
        forged = {**json.loads(raw), "claim_ticket": "f"*64}
        t.write_text(json.dumps(forged), encoding="utf-8")
        self.assertEqual(self.send(1, r, {"guide.md":"外置目标","status.json":'{"ready":true}'}, rc=4)["status"],
                         "denied")
        self.assertFalse((self.states/"ieh-parent6-external-artifacts").exists())
        t.write_bytes(raw)
        self.assertEqual(self.send(1, r, {"guide.md":"外置目标","status.json":'{"ready":true}'})["verdict"], "MET")

    def test_artifact_spool_must_match_the_atomically_recorded_hash(self):
        self.setup()
        self.assign(2)
        r = self.claim(2)
        self.start(2, r)
        v = self.send(2, r, {"guide.md":"外置目标","status.json":'{"ready":true}'})
        sha = v["submission_sha256"]
        path = self.states/"ieh-parent6-external-artifacts"/(r["operation_id"]+"."+sha+".json")
        path.write_bytes(path.read_bytes().replace(b"true", b"null"))
        got = self.worker(2, "result", "--operation", r["operation_id"], "--round", 1, "--artifacts", rc=4)
        self.assertEqual(got["reason"], "local_artifact_digest_mismatch")
        self.assertEqual(self.worker(2, "result", "--operation", r["operation_id"], "--round", 1)["verdict"], "MET")
        path.unlink()  # test a process exit after DB commit, before file publication
        self.assertEqual(self.worker(2, "result", "--operation", r["operation_id"], "--round", 1, "--artifacts")["status"],
                         "committed_artifacts_not_published")
        mismatch = self.worker(2, "result", "--operation", r["operation_id"], "--round", 1, "--restore-from", "-",
                               data=b'{"reply":"wrong","artifacts":{}}', rc=4)
        self.assertEqual(mismatch["reason"], "restore_digest_mismatch")
        same = json.dumps({"reply":"Local CLI test delivered data.",
                           "artifacts":{"guide.md":"外置目标","status.json":'{"ready":true}'}}, ensure_ascii=False)
        restored = self.worker(2, "result", "--operation", r["operation_id"], "--round", 1, "--restore-from", "-",
                               data=same.encode("utf-8"))
        self.assertEqual(restored["submission"]["artifacts"]["status.json"], '{"ready":true}')


if __name__ == "__main__":
    unittest.main()
