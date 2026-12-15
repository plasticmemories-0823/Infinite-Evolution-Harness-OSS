"""Independent parent-6 external CLI qualification, no live credentials or plugin.

All commands run shipped candidate launchers with a new private HOME and state.
Test credentials and artifacts are anonymous. The application receives no
model/API, plugin, existing workstations or existing session access.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import stat
import subprocess
import sys
import tempfile
import threading
import unittest


PACKAGE = Path(__file__).resolve().parents[1]
GOAL = "匿名外置验收：保留同一个目标，补齐说明和可读状态。\n"
GOAL_ID = hashlib.sha256(GOAL.encode("utf-8")).hexdigest()
INTRO = "外置独立验收\n"
NOT_READY = {"reply": "匿名说明未达标", "artifacts": {"intro.md": INTRO}}
READY = {"reply": "匿名说明和状态完整", "artifacts": {"intro.md": INTRO, "states.json": '{"ready":true}'}}
RULES = {
    "schema": "ieh.parent6-external-rules/v1",
    "artifacts": ["intro.md", "states.json"],
    "checks": [
        {"id": "description", "artifact": "intro.md", "kind": "text-contains", "value": "外置独立验收"},
        {"id": "ready", "artifact": "states.json", "kind": "json-equals", "pointer": "/ready", "value": True},
    ],
}


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")


class ExternalSandbox(unittest.TestCase):
    def setUp(self):
        outside = os.getenv("IEH_QA_OUTER_NETNS")
        if outside is not None:
            self.assertNotEqual(os.readlink("/proc/self/ns/net"), outside,
                                "run this qualification in a separate no-egress network namespace")
        td = tempfile.TemporaryDirectory(prefix="ieh-external-integration-")
        self.addCleanup(td.cleanup)
        self.base = Path(td.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir(mode=0o700)
        self.cwd = self.base / "elsewhere"
        self.cwd.mkdir(mode=0o700)
        self.state = self.base / "state"
        self.rules = self.base / "rules.json"
        self.env = {
            "HOME": str(self.home),
            "PATH": str(Path(sys.executable).parent) + ":/usr/bin:/bin",
            "LANG": "C.UTF-8", "IEH_OFFLINE": "1", "TMPDIR": str(self.base),
            "CODEX_HOME": str(self.home / "unconfigured-codex"),
            "XDG_CONFIG_HOME": str(self.home / "unconfigured-config"),
        }
        self.owner = secrets.token_hex(32)
        self.unrelated = secrets.token_hex(32)
        self.seats = {}

    def _file(self, dest, body):
        descriptor = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(body)
        return dest

    @contextmanager
    def _capability_fd(self, text):
        read_fd, write_fd = os.pipe2(os.O_CLOEXEC)
        try:
            with os.fdopen(write_fd, "wb") as stream:
                stream.write(text.encode("ascii") + b"\n")
            yield read_fd
        finally:
            os.close(read_fd)

    def _call(self, command, *, body=None, fds=()):
        return subprocess.run(
            [str(a) for a in command],
            input=None if body is None else encode(body) + b"\n",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.env, cwd=self.cwd,
            pass_fds=fds, check=False, timeout=12,
        )

    def _json(self, proc, *, rc=0, stderr=True):
        self.assertNotIn(self.owner.encode("ascii"), proc.stdout + proc.stderr,
                         "the synthetic parent capability leaked from CLI")
        self.assertNotIn(self.unrelated.encode("ascii"), proc.stdout + proc.stderr,
                         "the synthetic wrong capability leaked from CLI")
        self.assertEqual(proc.returncode, rc, (proc.args[0], proc.stdout, proc.stderr if stderr else b""))
        try:
            data = json.loads(proc.stdout)
        except (ValueError, UnicodeError):
            self.fail(f"expected JSON from the candidate CLI: {proc.stdout!r}")
        self.assertIs(type(data), dict)
        return data

    def _goal_file(self):
        result = self._json(self._call([PACKAGE / "bin" / "ieh-goal", GOAL]))
        self.assertEqual(result["goal_text_sha256"], GOAL_ID)
        return result

    @staticmethod
    def _private_snapshot(root):
        if not root.exists():
            return {}
        result = {}
        for path in root.rglob("*"):
            s = path.lstat()
            digest = hashlib.sha256(path.read_bytes()).hexdigest() if stat.S_ISREG(s.st_mode) else None
            result[str(path.relative_to(root))] = (stat.S_IMODE(s.st_mode), s.st_ino, s.st_ctime_ns, digest)
        return result

    @staticmethod
    def _simultaneous(first, second):
        rendezvous = threading.Barrier(2, timeout=5)
        def begin(fn):
            rendezvous.wait()
            return fn()
        with ThreadPoolExecutor(max_workers=2) as pool:
            f = pool.submit(begin, first)
            g = pool.submit(begin, second)
            return f.result(timeout=20), g.result(timeout=20)



BIN = PACKAGE / "bin" / "ieh-parent6-external"
DB = "ieh-parent6-external.sqlite3"
SPOOL = "ieh-parent6-external-artifacts"

class ExternalIntegration(ExternalSandbox):
    def setUp(self):
        super().setUp()
        self.state.mkdir(mode=0o700)
        self._file(self.rules, encode(RULES))
        self.assertTrue(BIN.is_file() and os.access(BIN, os.X_OK), "candidate launcher was not packaged")

    def _base(self, state=None):
        return [BIN, "--state", state if state is not None else self.state]

    def _reply(self, proc, *, rc=0):
        result = self._json(proc, rc=rc)
        self.assertEqual(result.get("schema"), "ieh.parent6-external-cli/v1")
        self.assertEqual(result.get("source"), "external_pull")
        self.assertIs(result.get("native_host_connected"), False)
        self.assertIs(result.get("background_wake"), False)
        return result

    def _parent(self, *argv, key=None, state=None, rc=0):
        with self._capability_fd(self.owner if key is None else key) as fd:
            return self._reply(self._call(self._base(state) + ["--parent-key-fd", fd, *argv], fds=(fd,)), rc=rc)

    def _worker(self, n, *argv, token=None, ticket=None, body=None, rc=0, state=None):
        capability = self.seats[n] if token is None else token
        options = ["--token-file", capability]
        if ticket is not None:
            options += ["--claim-file", ticket]
        return self._reply(self._call(self._base(state) + options + list(argv), body=body), rc=rc)

    def _prepared(self, seats=(1,)):
        saved = self._goal_file()
        self.assertIs(saved["started"], False)
        scope = self._parent("setup", "--rules", self.rules)
        self.assertEqual((scope["status"], scope["goal_id"]), ("setup_ready", GOAL_ID))
        self.assertEqual((scope["parent_seat"], scope["children"]), (6, [1, 2, 3, 4, 5]))
        self.assertRegex(scope["project_id"], r"^[a-f0-9]{64}$")
        self.assertRegex(scope["rules_sha256"], r"^[a-f0-9]{64}$")
        self.project = scope["project_id"]
        self.rules_sha = scope["rules_sha256"]
        for n in seats:
            self._assign(n)
        return scope

    @staticmethod
    def _worker_id(n):
        return f"qa-existing-seat-{n}"

    @staticmethod
    def _binding(n):
        return f"qa-anonymous-runtime-binding-{n}"

    def _assign(self, n, *, file=None, worker=None, binding=None, rc=0):
        directory = self.base / f"worker-{n}"
        directory.mkdir(mode=0o700, exist_ok=True)
        token_file = directory / "grant.json" if file is None else file
        out = self._parent("assign", "--seat", n, "--worker", worker or self._worker_id(n),
                           "--binding", binding or self._binding(n), "--token-out", token_file, rc=rc)
        if rc == 0:
            self.assertEqual((out["status"], out["goal_id"], out["project_id"], out["seat"]),
                             ("worker_granted", GOAL_ID, self.project, n))
            self.assertTrue(out["token_written"])
            self.assertEqual(stat.S_IMODE(token_file.lstat().st_mode), 0o600)
            self.seats[n] = token_file
        return out

    def _claim(self, n=1, *, ticket=None, number=None):
        out = self._worker(n, "claim", ticket=ticket)
        self.assertEqual(out["status"], "claimed")
        request = out["request"]
        self.assertEqual((request["goal_id"], request["project_id"], request["seat"], request["rules_sha256"]),
                         (GOAL_ID, self.project, n, self.rules_sha))
        self.assertEqual((request["goal"], request["checks"], request["artifacts"]),
                         (GOAL, RULES["checks"], RULES["artifacts"]))
        if number is not None:
            self.assertEqual(request["round"], number)
        self.assertRegex(request["operation_id"], r"^[a-f0-9]{32}$")
        return request

    def _started(self, op, *, ticket=None):
        value = self._worker(op["seat"], "started", "--operation", op["operation_id"], ticket=ticket)
        self.assertEqual(value["status"], "started")
        self.assertEqual(value["operation"]["started_source"], "external_pull")
        self.assertEqual(value["operation"]["operation_id"], op["operation_id"])
        return value

    def _submit(self, op, body, *, ticket=None, rc=0):
        value = self._worker(op["seat"], "submit", "--operation", op["operation_id"], "--result", "-",
                             ticket=ticket, body=body, rc=rc)
        if rc == 0:
            self.assertEqual((value["status"], value["goal_id"], value["seat"]),
                             ("submission_recorded", GOAL_ID, op["seat"]))
            self.assertEqual(value["operation"]["operation_id"], op["operation_id"])
            self.assertRegex(value["verdict_evidence_sha256"], r"^[a-f0-9]{64}$")
        return value

    def _result(self, op, *, expected=None):
        value = self._worker(op["seat"], "result", "--operation", op["operation_id"], "--round", op["round"],
                             "--artifacts")
        self.assertEqual((value["status"], value["operation_id"], value["round"]),
                         ("result", op["operation_id"], op["round"]))
        if expected is not None:
            self.assertEqual(value["submission"], expected)
        return value

    def _review(self, op, report, *, rc=0, key=None):
        return self._parent("offer", "--seat", op["seat"], "--after", op["operation_id"],
                            "--review-verdict-sha256", report["verdict_evidence_sha256"], rc=rc, key=key)

    def _accept(self, op, *, rc=0):
        return self._parent("accept", "--seat", op["seat"], "--operation", op["operation_id"], rc=rc)

    def _op_status(self, seat):
        rows = self._parent("status")["workers"]
        self.assertEqual(sorted(row["seat"] for row in rows), [1, 2, 3, 4, 5])
        return next(row["operation"] for row in rows if row["seat"] == seat)

    def _chat0(self, message, project=None, *, external=None):
        cmd = [PACKAGE / "bin" / "ieh-chat0", "--text", message, "--goal-id", GOAL_ID,
               "--external-state", str(self.state if external is None else external),
               "--external-project-id", self.project if project is None else project]
        data = self._json(self._call(cmd))
        self.assertEqual(set(data), {"schema", "addressed", "actor", "kind", "summary"})
        self.assertEqual((data["schema"], data["actor"]), ("ieh.parent6-chat0/v1", "dot_chat"))
        return data

    def test_first_setup_requires_current_goal_and_freezes_public_rules_without_registry_or_api(self):
        denied = self._parent("setup", "--rules", self.rules, rc=4)
        self.assertEqual(denied["reason"], "no_current_saved_goal")
        self.assertFalse((self.state / DB).exists())
        self._goal_file()
        pending = self._parent("setup")
        self.assertEqual(pending["status"], "pending_owner_rules")
        self.project = pending["project_id"]
        empty = self._assign(1, rc=4)
        self.assertEqual(empty["reason"], "pending_owner_rules")
        self.assertFalse((self.base / "worker-1" / "grant.json").exists())
        start = self._parent("setup", "--rules", self.rules)
        self.assertEqual(start["status"], "setup_ready")
        self.rules_sha = start["rules_sha256"]
        self.assertEqual(start["project_id"], pending["project_id"])
        again = self._parent("setup", "--rules", self.rules)
        self.assertEqual((again["goal_id"], again["project_id"], again["rules_sha256"]),
                         (GOAL_ID, self.project, self.rules_sha))
        self.rules.write_bytes(encode({
            **RULES, "checks": [{**RULES["checks"][0], "value": "changed-on-disk"}],
        }))
        rejected = self._parent("setup", "--rules", self.rules, rc=4)
        self.assertEqual(rejected["status"], "denied")
        self.assertEqual(self._parent("status")["rules_sha256"], self.rules_sha)
        self._assign(1)
        op = self._claim(1, number=1)
        self._started(op)
        result = self._submit(op, NOT_READY)
        self.assertEqual(result["verdict"], "UNMET")
        self.assertIsNone(result["next_operation"])
        self.assertTrue(result["needs_parent_review"])
        for path in ("CODEX_HOME", "XDG_CONFIG_HOME"):
            self.assertFalse(Path(self.env[path]).exists(), "external CLI must need no local plugin/config installer")
        self.assertEqual(stat.S_IMODE((self.state / DB).lstat().st_mode), 0o600)

    def test_five_exact_worker_bindings_no_sixth_child_or_parent_key_in_state_or_token(self):
        self._prepared(seats=(1, 2, 3, 4, 5))
        seat_operations, grant_ids = set(), set()
        for n in range(1, 6):
            token = json.loads(self.seats[n].read_bytes())
            self.assertEqual(set(token), {"schema", "goal_id", "project_id", "seat", "worker_id",
                                         "binding_id", "worker_grant"})
            self.assertEqual((token["goal_id"], token["project_id"], token["seat"], token["worker_id"],
                              token["binding_id"]),
                             (GOAL_ID, self.project, n, self._worker_id(n), self._binding(n)))
            grant_ids.add(token["worker_grant"])
            op = self._claim(n, number=1)
            seat_operations.add(op["operation_id"])
            status = self._worker(n, "status")
            self.assertEqual((status["seat"], status["operation"]["operation_id"]), (n, op["operation_id"]))
        self.assertEqual(len(seat_operations), 5)
        self.assertEqual(len(grant_ids), 5)
        self.assertNotIn(self.owner, grant_ids)
        self.assertEqual(self._parent("assign", "--seat", 6, "--worker", "bad", "--binding", "bad",
                                      "--token-out", self.base / "denied.json", rc=4)["status"], "denied")
        for path in self.base.rglob("*"):
            if path.is_file() and not path.is_symlink():
                raw = path.read_bytes()
                self.assertNotIn(self.owner.encode("ascii"), raw, "parent capability must only arrive via inherited FD")
                if self.state in path.parents:
                    for secret in grant_ids:
                        self.assertNotIn(secret.encode("ascii"), raw, "worker grant plaintext was stored in shared state")

    def test_no_authority_cross_seat_cross_volume_wrong_operation_or_bogus_ticket(self):
        self._prepared(seats=(1, 2))
        before = self._private_snapshot(self.state)
        self.assertEqual(self._reply(self._call(self._base() + ["claim"]), rc=4)["reason"],
                         "exactly_one_explicit_role_capability_required")
        self.assertEqual(self._worker(1, "pause", rc=4)["reason"], "action_not_permitted_for_role")
        child1 = json.loads(self.seats[1].read_bytes())
        child2 = json.loads(self.seats[2].read_bytes())
        denied = self._parent("pause", key=child1["worker_grant"], rc=4)
        self.assertEqual(denied["status"], "denied")
        forged = self._file(self.seats[2].parent / "forged.json",
                            encode({**child2, "worker_grant": child1["worker_grant"]}))
        self.assertEqual(self._worker(2, "claim", token=forged, rc=4)["status"], "denied")
        other_volume = self.base / "not-this-volume"
        other_volume.mkdir(mode=0o700)
        wrong_volume = self._worker(1, "claim", state=other_volume, rc=4)
        self.assertEqual(wrong_volume["reason"], "worker_grant_not_for_this_private_volume")
        self.assertEqual(self._private_snapshot(other_volume), {})
        self.assertEqual(self._private_snapshot(self.state), before)
        op = self._claim(1, number=1)
        own = self._op_status(2)
        self.assertNotEqual(op["operation_id"], own["operation_id"])
        self.assertEqual(self._worker(2, "started", "--operation", op["operation_id"], rc=4)["status"], "denied")
        self.assertEqual(self._worker(1, "started", "--operation", own["operation_id"], rc=4)["status"], "denied")
        self.assertEqual(self._submit(op, READY, rc=4)["reason"], "trusted_worker_started_required")
        self._started(op)
        forged_payload = {**READY, "passed": True}
        self.assertEqual(self._submit(op, forged_payload, rc=4)["reason"], "invalid_bounded_artifact_submission")
        real_ticket = json.loads(self.seats[1].with_name("grant.json.claim").read_bytes())
        fake_ticket = self._file(self.seats[1].parent / "false-ticket.json",
                                  encode({**real_ticket, "claim_ticket": self.unrelated}))
        stable = self._private_snapshot(self.state)
        self.assertEqual(self._submit(op, READY, ticket=fake_ticket, rc=4)["status"], "denied")
        self.assertEqual(self._private_snapshot(self.state), stable, "invalid ticket cannot write an artifact spool")
        self.assertEqual(self._submit(op, READY)["verdict"], "MET")
        self.assertEqual(
            self._worker(2, "result", "--operation", op["operation_id"], "--round", 1, "--artifacts", rc=4)["status"],
            "denied",
        )
        self._result(op, expected=READY)

    def test_two_exec_processes_racing_exact_claim_have_one_winner(self):
        self._prepared()
        target = self._op_status(1)
        names = [self.seats[1].parent / f"racing-child-{n}.claim" for n in (1, 2)]
        answers = self._simultaneous(lambda: self._worker(1, "claim", ticket=names[0]),
                                     lambda: self._worker(1, "claim", ticket=names[1]))
        matches = [i for i, out in enumerate(answers) if out["status"] == "claimed"]
        self.assertEqual(len(matches), 1, answers)
        winner, = matches
        other = 1 - winner
        self.assertEqual((answers[other]["status"], answers[other]["request"]), ("already_attempted", None))
        op = answers[winner]["request"]
        self.assertEqual(op["operation_id"], target["operation_id"])
        self.assertEqual(self._op_status(1)["status"], "AUTHORIZED", "a claim is not a STARTED receipt")
        self.assertEqual(self._worker(1, "started", "--operation", op["operation_id"],
                                      ticket=names[other], rc=4)["status"], "denied")
        self._started(op, ticket=names[winner])
        self.assertEqual(self._submit(op, READY, ticket=names[winner])["verdict"], "MET")
        self._result(op, expected=READY)

    def test_failed_round_needs_parent_before_new_work_and_only_parent_acceptance_stops_all(self):
        self._prepared(seats=(1, 2, 3, 4, 5))
        op1 = self._claim(1, number=1)
        self._started(op1)
        bad = self._submit(op1, NOT_READY)
        self.assertEqual(bad["verdict"], "UNMET")
        self.assertIsNone(bad["next_operation"], "a worker only reports its own result")
        self.assertTrue(bad["needs_parent_review"])
        self.assertEqual(self._accept(op1, rc=4)["status"], "denied")
        self.assertIsNone(self._worker(1, "claim")["request"])
        chosen = self._review(op1, bad)
        op2 = self._claim(1, number=2)
        self.assertEqual(op2["operation_id"], chosen["operation"]["operation_id"])
        self.assertNotEqual(op1["operation_id"], op2["operation_id"])
        self.assertEqual((op2["after_operation_id"], op2["after_operation_round"]), (op1["operation_id"], 1))
        self._started(op2)
        good = self._submit(op2, READY)
        self.assertEqual(good["verdict"], "MET")
        self.assertIsNone(good["next_operation"])
        self.assertEqual(self._parent("status")["goal_status"], "ACTIVE",
                         "child MET does not itself accept the Goal")
        self.assertEqual([self._result(op)["verdict"] for op in (op1, op2)], ["UNMET", "MET"])
        self._result(op2, expected=READY)
        not_whole = self._accept(op2, rc=4)
        self.assertEqual(not_whole["reason"], "external_global_acceptance_pending")
        for n in (2, 3, 4, 5):
            enrolled = self._claim(n, number=1)
            self._started(enrolled)
            self.assertEqual(self._submit(enrolled, READY)["verdict"], "MET")
        self.assertEqual(self._parent("status")["goal_status"], "ACTIVE",
                         "all seats pass, but only Parent 6 can close the Goal")
        accepted = self._accept(op2)
        self.assertEqual((accepted["status"], accepted["goal_status"], accepted["operation_id"]),
                         ("goal_accepted", "ACCEPTED", op2["operation_id"]))
        for n in range(1, 6):
            blocked = self._worker(n, "claim")
            self.assertEqual((blocked["status"], blocked["request"]), ("goal_not_active", None))

    def test_ambiguous_attempt_remains_same_operation_across_pause_resume_and_revoke(self):
        self._prepared(seats=(1, 2))
        uncertain = self._claim(1, number=1)
        self._started(uncertain)
        self.assertEqual(self._parent("pause")["goal_status"], "PAUSED")
        self.assertEqual(self._worker(1, "claim")["status"], "goal_not_active")
        self.assertEqual(self._submit(uncertain, READY, rc=4)["status"], "denied")
        self.assertEqual(self._parent("resume")["goal_status"], "ACTIVE")
        interrupted = self._op_status(1)
        self.assertEqual(interrupted["operation_id"], uncertain["operation_id"])
        self.assertIs(interrupted["needs_reconciliation"], True)
        self.assertIsNone(self._worker(1, "claim")["request"])
        same_worker = self._assign(1)
        self.assertEqual(same_worker["operation"]["operation_id"], uncertain["operation_id"])
        self.assertEqual(self._parent("revoke", "--seat", 1)["status"], "worker_revoked")
        self.assertEqual(self._worker(1, "claim", rc=4)["status"], "denied")
        self.assertEqual(self._assign(1, file=self.seats[1].parent / "new-worker.json",
                                      worker="different-worker", binding="different-binding", rc=4)["status"],
                         "denied")
        self.assertEqual(self._op_status(1)["operation_id"], uncertain["operation_id"])

    def test_distinct_unmet_artifacts_keep_the_same_goal_past_small_fixed_round_caps(self):
        self._prepared()
        ids = []
        prior = None
        for number in range(1, 13):
            op = self._claim(1, number=number)
            self.assertEqual(op["after_operation_id"], prior)
            self._started(op)
            body = {**NOT_READY, "artifacts": {"intro.md": INTRO + f"匿名实际变更 {number:02d}\n"}}
            reply = self._submit(op, body)
            self.assertEqual(reply["verdict"], "UNMET")
            self.assertIsNone(reply["next_operation"])
            self.assertTrue(reply["needs_parent_review"])
            self.assertEqual(self._review(op, reply)["operation"]["round"], number + 1)
            ids.append(op["operation_id"])
            prior = op["operation_id"]
        self.assertEqual(len(set(ids)), 12)
        last = self._claim(1, number=13)
        self._started(last)
        self.assertEqual(self._submit(last, READY)["verdict"], "MET")
        self.assertEqual(self._accept(last)["goal_status"], "ACCEPTED")

    def test_repeated_same_independent_unmet_evidence_does_not_self_spin(self):
        self._prepared()
        op1 = self._claim(1, number=1)
        self._started(op1)
        first = self._submit(op1, NOT_READY)
        self.assertIsNone(first["next_operation"])
        self._review(op1, first)
        op2 = self._claim(1, number=2)
        self._started(op2)
        second = self._submit(op2, {**NOT_READY, "reply": "只改回复措辞，工件没有改善"})
        self.assertEqual(second["verdict"], "UNMET")
        self.assertEqual(second["verdict_evidence_sha256"], first["verdict_evidence_sha256"])
        self.assertIsNone(second["next_operation"])
        self.assertIsNone(self._worker(1, "claim")["request"])
        self.assertEqual(self._parent("status")["goal_status"], "ACTIVE")

    def test_review_requires_owner_exact_original_artifact_and_no_peer_work(self):
        self._prepared(seats=(1,2))
        one=self._claim(1,number=1)
        self._started(one)
        bad=self._submit(one,NOT_READY)
        self.assertEqual((bad["verdict"],bad["next_operation"],bad["needs_parent_review"]),("UNMET",None,True))
        other=self._op_status(2)
        self.assertNotEqual(one["operation_id"],other["operation_id"])
        receipt=self._worker(2,"result","--operation",one["operation_id"],"--round",1,"--artifacts",rc=4)
        self.assertEqual(receipt["reason"],"stale_or_wrong_external_operation")
        self.assertEqual(self._worker(1,"offer","--seat",2,"--after",other["operation_id"],rc=4)["status"],"denied")
        self.assertEqual(self._parent("offer","--seat",1,"--after",one["operation_id"],rc=4)["reason"],
                         "parent6_exact_unmet_review_required")
        with self._capability_fd(json.loads(self.seats[1].read_bytes())["worker_grant"]) as fd:
            wrong=self._reply(self._call(self._base()+["--parent-key-fd",fd,"offer","--seat",1,"--after",
                        one["operation_id"],"--review-verdict-sha256",bad["verdict_evidence_sha256"]],fds=(fd,)),rc=4)
        self.assertEqual(wrong["reason"],"parent_authority_denied")
        self.assertEqual(self._review(one,{**bad,"verdict_evidence_sha256":"a"*64},rc=4)["reason"],
                         "parent6_exact_unmet_review_required")
        exact=self.state/SPOOL/f"{one['operation_id']}.{bad['submission_sha256']}.json"
        detached=self.base/"temporarily-unavailable-original-body.json"
        os.replace(exact, detached)
        before=self._private_snapshot(self.state)
        self.assertEqual(self._review(one,bad,rc=4)["reason"],"committed_artifacts_not_published")
        self.assertEqual(self._private_snapshot(self.state),before)
        os.replace(detached,exact)
        allowed=self._review(one,bad)
        new=self._claim(1,number=2)
        self.assertEqual(new["operation_id"],allowed["operation"]["operation_id"])
        self.assertEqual(self._op_status(2),other)
        self.assertEqual(self._review(one,bad,rc=4)["status"],"denied")

    def test_exact_committed_artifact_can_be_restored_without_executing_operation_again(self):
        self._prepared()
        op = self._claim(1, number=1)
        self._started(op)
        passed = self._submit(op, READY)
        digest = passed["submission_sha256"]
        exact = self.state / SPOOL / f"{op['operation_id']}.{digest}.json"
        self.assertTrue(exact.is_file())
        # Model the window after the ledger committed but before body publication.
        # We only relocate this test's anonymous artifact; the ledger is intact.
        os.replace(exact, self.base / "isolated-committed-body.json")
        ledger_digest = hashlib.sha256((self.state / DB).read_bytes()).hexdigest()
        args = ("result", "--operation", op["operation_id"], "--round", op["round"])
        missing = self._worker(1, *args, "--artifacts")
        self.assertEqual(missing["status"], "committed_artifacts_not_published")
        self.assertEqual(missing["submission_sha256"], digest)
        self.assertEqual(missing["verdict"], "MET")
        self.assertIs(missing["restore_requires_exact_committed_digest"], True)
        different = {**READY, "reply": "not the byte-equivalent committed submission"}
        refused = self._worker(1, *args, "--restore-from", "-", body=different, rc=4)
        self.assertEqual(refused["reason"], "restore_digest_mismatch")
        self.assertFalse(exact.exists())
        restored = self._worker(1, *args, "--restore-from", "-", body=READY)
        self.assertEqual((restored["status"], restored["submission_sha256"], restored["submission"]),
                         ("result", digest, READY))
        self.assertEqual(hashlib.sha256((self.state / DB).read_bytes()).hexdigest(), ledger_digest)
        self.assertIsNone(self._worker(1, "claim")["request"])
        self.assertEqual(self._op_status(1)["operation_id"], op["operation_id"])

    def test_chat0_only_reads_exact_current_external_receipts_and_never_changes_work(self):
        self._prepared(seats=(1, 2))
        op = self._claim(1, number=1)
        state_before = self._private_snapshot(self.state)
        queued = self._chat0("0 做的怎么样了")
        self.assertIn("无法确认", queued["summary"])
        self.assertNotIn("工作中", queued["summary"])
        self.assertEqual(self._private_snapshot(self.state), state_before)
        self._started(op)
        initial = self._private_snapshot(self.state)
        report = self._chat0("0 做的怎么样了")
        self.assertEqual(report["kind"], "progress")
        self.assertRegex(report["summary"], r"(?<!\d)1\s*号工作中")
        self.assertIn("外置回执", report["summary"])
        self.assertNotIn(op["operation_id"], report["summary"])
        self.assertNotIn(self._binding(1), report["summary"])
        self.assertNotIn(GOAL.strip(), report["summary"])
        self.assertNotIn(str(self.state), report["summary"])
        for message in ("0 你好", "0 重新派工给 1 号，再汇报进度"):
            self.assertEqual(self._chat0(message)["kind"], "chat")
        for kwargs in ({"project": "b" * 64}, {"external": self.base / "absent-state"}):
            unavailable = self._chat0("0 进度", **kwargs)
            self.assertIn("无法确认", unavailable["summary"])
            self.assertNotIn("工作中", unavailable["summary"])
        copied = self.base / "copied-elsewhere"
        copied.mkdir(mode=0o700)
        self._file(copied / DB, (self.state / DB).read_bytes())
        copy_baseline = self._private_snapshot(copied)
        replay = self._chat0("0 进度", external=copied)
        self.assertIn("无法确认", replay["summary"])
        self.assertNotIn("工作中", replay["summary"])
        self.assertEqual(self._private_snapshot(copied), copy_baseline)
        stale_command = [sys.executable, "-I", "-B", "-c",
            "import json,sys,time;sys.path.insert(0,sys.argv[1]);"
            "from ieh_parent6_external_status import read_external_status;"
            "print(json.dumps(read_external_status(sys.argv[2],sys.argv[3],project_id=sys.argv[4],"
            "now_ms=time.time_ns()//1_000_000+60_000)))",
            PACKAGE / "server", self.state, GOAL_ID, self.project]
        stale = self._json(self._call(stale_command))
        self.assertTrue(all(row["status"] == "unknown" and row["receipt"] is None for row in stale["seats"]))
        self.assertEqual(self._private_snapshot(self.state), initial)
        self.assertFalse((self.base / "absent-state").exists())
        self.assertEqual(self._op_status(2)["dispatch_state"], "UNCLAIMED")


if __name__ == "__main__":
    unittest.main()
