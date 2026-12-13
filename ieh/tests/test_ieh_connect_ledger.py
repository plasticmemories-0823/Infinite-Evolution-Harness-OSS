"""Ledger fault injection only; synthetic rows are NOT host evidence.

Tests run under the real connector lock in disposable, private directories.
Integration of the external commands is exercised by the first-run suite.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))

import ieh_connect as cli
import ieh_connect_ledger as ledger
from ieh_support import IEHError, canonical, sha

OWNER = "root/fixture"
TEAM = {n: f"{OWNER}/test_{n}" for n in range(1, 6)}
PROOF = sha(b"fixture: review")
MET = "verified_met"


class Interrupt(Exception):
    pass


class LocalProtocol:
    """Deterministic isolated test double with an interruptible result channel."""
    def __init__(self, case):
        self.case = case
        self.calls = []
        self.ops = {}
        self.accepts = 0
        self.fail_after = None
        self.mutate = None

    def __call__(self, action, path, connection, owner, *args, **kwargs):
        self.calls.append(action)
        self.case.assertEqual((path, connection, owner), (self.case.path, self.case.connection, OWNER))
        intent = self.case.intent()
        base = dict(connection_id=connection, parent=owner, goal_id=sha(b"fixture: goal"),
                    project_id=sha(b"fixture: project"), rules_sha256=sha(b"fixture: rules"))
        if action == "setup":
            roster = kwargs["bindings"]
            self.case.assertEqual(ledger._agents(intent), roster)
            for n, agent in roster.items():
                identity = dict(base, seat=n, agent=agent)
                self.ops.setdefault(n, dict(
                    seat=n, agent=agent, round=1, operation_id=f"{n:032x}", state="unclaimed",
                    binding_id=sha(canonical(["ieh.connect-binding/v1", identity])),
                    submission_sha256=None, verdict_evidence_sha256=None))
        if action == "join":
            n, actor = args
            row = self.ops[n]
            self.case.assertTrue(intent["workers"][str(n)]["joining"])
            self.case.assertEqual(actor, row["agent"])
            self.case.assertEqual(kwargs["expected_operation"], row["operation_id"])
            row.update(state=MET, submission_sha256=sha(f"{n}:result".encode()),
                       verdict_evidence_sha256=sha(f"{n}:evidence".encode()))
        if action == "verify":
            self.case.assertEqual((intent["review"], kwargs["expected_proof"]), (PROOF, PROOF))
            self.accepts += 1
        if self.fail_after == action:
            self.fail_after = None
            raise Interrupt()
        accepted = bool(self.accepts)
        rows = [self.ops[args[0]]] if action == "join" else list(self.ops.values())
        ready = len(rows) == 5 and all(x["state"] == MET for x in rows)
        result = dict(base, goal_status="ACCEPTED" if accepted else "ACTIVE",
                      goal_epoch=2 if accepted else 1, workers=copy.deepcopy(rows),
                      reconciliation_sha256=PROOF if ready and not accepted else None,
                      accepted_evidence_verified=accepted and action != "join")
        if self.mutate:
            self.mutate(result)
        return result


class LedgerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="ieh-ledger-fixture-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).absolute()
        self.path = self.root / "isolated connection"
        self.ledger = self.path / ledger._FILE
        self.api = LocalProtocol(self)
        m = patch.object(ledger, "_probe", self.api)
        m.start()
        self.addCleanup(m.stop)
        self.connection = cli.connect(cli.arguments(
            ["prepare", "--workspace", str(self.path)]))["connection_id"]

    def intent(self):
        return json.loads(self.ledger.read_text(encoding="utf8"))

    def do(self, action="status", **kw):
        with cli.locked(self.path, action, {}) as (fd, _):
            state = ledger.dispatch(action, self.path, cli.read_config(fd, self.path), **kw)
        self.assertFalse(state["native_host_connected"])
        self.assertEqual([r["seat"] for r in state["workers"]], list(range(1, 6)))
        self.assertFalse(set(("scope", "external", "review", "goal_id", "project_id")) & set(state))
        return cli.public_view(state)

    def parent(self, bindings=None):
        return self.do("parent", agent="/" + OWNER, bindings=bindings)

    def join(self, n):
        return self.do("join", seat=n, parent=OWNER, agent="/" + TEAM[n])

    def complete(self):
        self.parent(TEAM)
        for n in TEAM:
            self.join(n)

    def reject(self, *args, **kwargs):
        with self.assertRaises(IEHError):
            self.do(*args, **kwargs)

    def test_no_goal_or_worker_created_by_prepare_status_or_verify(self):
        before = sorted(self.path.iterdir())
        for action in ("status", "verify"):
            view = self.do(action)
            self.assertEqual((view["status"], view["external_verified_count"]), ("prepared", 0))
            self.assertEqual(view["pending_seats"], list(TEAM))
        self.reject("join", parent=OWNER, seat=1, agent=TEAM[1])
        self.assertEqual(before, sorted(self.path.iterdir()))
        self.assertFalse(self.api.calls)

    def test_parent_registers_grants_not_successes(self):
        self.assertEqual(self.parent()["external_verified_count"], 1)
        self.assertEqual(self.parent({3: TEAM[3]})["workers"][2]["status"], "unclaimed")
        self.assertEqual(self.join(3)["pending_seats"], [1, 2, 4, 5])
        result = self.parent({1: TEAM[1]})
        self.assertEqual(result["external_verified_count"], 2)
        self.assertEqual(self.do("verify")["status"], "waiting")
        self.assertEqual(self.api.accepts, 0)
        self.assertEqual(ledger._agents(self.intent()), {n: TEAM[n] for n in (1, 3)})
        self.assertEqual(self.ledger.stat().st_mode & 0o777, 0o600)

    def test_identity_canonicalization_excludes_paths_and_ambiguous_slots(self):
        for name in (None, "", "/root", "/root/", "root/a/b", "root/.", "root/..", "root/a b",
                     "root/\n", "//root/x", "root/x\\y", "root/渚", "root/" + "a" * 65):
            self.reject("parent", agent=name)
        for n in (0, 6, True, "1", 1.0):
            self.reject("parent", agent=OWNER, bindings={n: TEAM[1]})
        for name in (OWNER, "root/notmine/x", OWNER + "//x", OWNER + "/x/z", TEAM[1] + "\r"):
            self.reject("parent", agent=OWNER, bindings={1: name})
        self.reject("parent", agent=OWNER, bindings={1: TEAM[1], 2: "/" + TEAM[1]})
        self.assertFalse(self.ledger.exists())
        self.assertFalse(self.api.calls)

    def test_cross_parent_slot_and_agent_conflicts_are_side_effect_free(self):
        self.parent({1: TEAM[1]})
        old = self.ledger.read_bytes()
        self.api.calls.clear()
        self.reject("parent", agent="root/other")
        self.reject("parent", agent=OWNER, bindings={1: TEAM[2]})
        self.reject("parent", agent=OWNER, bindings={2: TEAM[1]})
        self.reject("join", parent="root/other", seat=1, agent="root/other/test_1")
        self.reject("join", parent=OWNER, seat=1, agent=TEAM[2])
        self.reject("join", parent=OWNER, seat=2, agent=TEAM[2])
        self.reject("verify", parent=OWNER, agent=TEAM[1], seat=1)
        self.assertFalse(self.api.calls)
        self.assertEqual(self.ledger.read_bytes(), old)

    def test_exact_quorum_live_evidence_rechecks_and_read_only_status(self):
        self.complete()
        self.assertEqual(self.do()["status"], "ready_to_verify")
        self.assertEqual(self.api.accepts, 0)
        result = self.do("verify")
        self.assertEqual((result["status"], result["external_verified_count"]), ("external_verified", 6))
        self.assertTrue(result["accepted_evidence_verified"])
        old = self.ledger.stat()
        self.api.calls.clear()
        for action in ("status", "verify"):
            self.assertEqual(self.do(action), result)
        self.assertEqual(self.api.calls, ["observe", "observe"])
        self.assertEqual(self.api.accepts, 1)
        self.assertEqual(self.ledger.stat().st_mtime_ns, old.st_mtime_ns)
        self.assertEqual(self.ledger.stat().st_ino, old.st_ino)
        self.api.mutate = lambda x: x.update(accepted_evidence_verified=False)
        self.reject()
        self.reject("verify")

    def test_child_replay_uses_worker_credentials_only_even_after_acceptance(self):
        self.complete()
        self.do("verify")
        old = self.ledger.read_bytes()
        self.api.calls.clear()
        result = self.join(1)
        self.assertFalse(result["accepted_evidence_verified"])
        self.assertEqual(result["workers"][0]["status"], MET)
        self.assertEqual(self.api.calls, ["join"])
        self.assertEqual(old, self.ledger.read_bytes())

    def test_parent_loss_resumes_exact_owner_without_stealing_or_dispatching(self):
        self.api.fail_after = "setup"
        with self.assertRaises(Interrupt):
            self.parent({1: TEAM[1]})
        self.assertEqual(self.do()["status"], "parent_pending")
        self.reject("parent", agent="root/replacement")
        self.reject("join", seat=1, parent=OWNER, agent=TEAM[1])
        self.assertEqual(self.parent()["workers"][0]["status"], "unclaimed")
        self.assertEqual(self.api.calls, ["setup", "setup"])
        self.api.fail_after = "setup"
        with self.assertRaises(Interrupt):
            self.parent({2: TEAM[2]})
        self.assertEqual(self.do()["workers"][1]["status"], "binding")
        self.reject("join", seat=2, parent=OWNER, agent=TEAM[2])
        self.assertEqual(self.parent()["workers"][1]["status"], "unclaimed")

    def test_child_result_loss_is_reconciled_not_redispatched(self):
        self.parent(TEAM)
        self.api.fail_after = "join"
        with self.assertRaises(Interrupt):
            self.join(2)
        old = self.ledger.read_bytes()
        self.assertEqual(self.do()["workers"][1]["status"], MET)
        self.assertEqual(self.ledger.read_bytes(), old)
        self.reject("join", parent=OWNER, agent=TEAM[3], seat=2)
        self.assertEqual(self.join(2)["external_verified_count"], 2)
        self.assertEqual(self.api.calls, ["setup", "join", "observe", "join"])

    def test_parent_lost_acceptance_reply_cannot_accept_twice(self):
        self.complete()
        self.api.fail_after = "verify"
        with self.assertRaises(Interrupt):
            self.do("verify")
        old = self.ledger.read_bytes()
        self.assertFalse(self.intent()["accepted"])
        self.assertTrue(self.do()["accepted_evidence_verified"])
        self.assertEqual(old, self.ledger.read_bytes())
        self.assertTrue(self.do("verify")["accepted_evidence_verified"])
        self.assertTrue(self.intent()["accepted"])
        self.assertEqual(self.api.accepts, 1)

    def test_visibility_alone_does_not_count_as_proof(self):
        self.parent({1: TEAM[1]})
        self.api.ops[1]["state"] = "claimed"
        self.reject()  # no pre-recorded worker intent
        self.api.ops[1]["state"] = "unclaimed"
        for phase in ("claimed", "started"):
            self.api.mutate = lambda x: x["workers"][0].update(
                state=phase, submission_sha256=None, verdict_evidence_sha256=None)
            view = self.join(1)
            self.assertEqual(view["external_verified_count"], 1)
            self.assertEqual(view["workers"][0]["status"], phase)
        self.api.mutate = None
        self.assertEqual(self.join(1)["external_verified_count"], 2)

    def test_rollback_replacement_changed_evidence_and_phantom_acceptance_denied(self):
        self.complete()
        old = self.ledger.read_bytes()
        for mutation in (
            lambda d: d.update(goal_id="e" * 64),
            lambda d: d.update(goal_epoch=True),
            lambda d: d.update(project_id="f" * 64),
            lambda d: d.update(rules_sha256="a" * 64),
            lambda d: d.update(extra="not on the wire"),
            lambda d: d["workers"].pop(),
            lambda d: d["workers"].__setitem__(0, d["workers"][1]),
            lambda d: d["workers"][0].update(round=True),
            lambda d: d["workers"][0].update(operation_id="a" * 32),
            lambda d: d["workers"][0].update(binding_id="a" * 64),
            lambda d: d["workers"][0].update(state="started", submission_sha256=None,
                                             verdict_evidence_sha256=None),
            lambda d: d["workers"][0].update(verdict_evidence_sha256=None),
            lambda d: d["workers"][0].update(submission_sha256="a" * 64),
            lambda d: d.update(goal_status="ACCEPTED", goal_epoch=2,
                               accepted_evidence_verified=True, reconciliation_sha256=None),
        ):
            self.api.mutate = mutation
            self.reject("verify")
            self.assertEqual(old, self.ledger.read_bytes())
        self.assertEqual(self.api.accepts, 0)

    def test_unsolicited_sibling_or_replaced_child_operation_not_recorded(self):
        self.parent(TEAM)
        self.api.mutate = lambda x: x["workers"].append(self.api.ops[2])
        self.reject("join", parent=OWNER, seat=1, agent=TEAM[1])
        self.api.mutate = lambda x: x["workers"][0].update(operation_id="a" * 32)
        self.reject("join", parent=OWNER, seat=1, agent=TEAM[1])
        self.assertEqual(self.intent()["workers"]["1"]["entry"]["state"], "unclaimed")

    def test_workspace_copy_ledger_deletion_and_corruption_fail_closed(self):
        self.parent(TEAM)
        other = self.root / "copy"
        shutil.copytree(self.path, other)
        with cli.directory(other) as fd, self.assertRaises(IEHError):
            cli.read_config(fd, other)
        original = self.ledger.read_bytes()
        self.ledger.write_bytes(original.replace(b"root/fixture", b"root/replace"))
        self.reject("parent", agent=OWNER)
        self.ledger.unlink()
        (self.path / "probe").mkdir(0o700)
        self.reject("parent", agent=OWNER)
        self.assertEqual(self.api.calls, ["setup"])

    def test_ledger_link_non_private_or_fifo_rejected_without_writing(self):
        self.parent()
        self.ledger.chmod(0o640)
        self.reject()
        self.ledger.chmod(0o600)
        copy_path = self.root / "elsewhere"
        os.link(self.ledger, copy_path)
        self.reject()
        self.ledger.unlink()
        self.ledger.symlink_to(copy_path)
        self.reject("parent", agent=OWNER)
        self.ledger.unlink()
        os.mkfifo(self.ledger, 0o600)
        self.reject()
        self.assertEqual(self.api.calls, ["setup"])

    def test_failed_publication_is_atomic_without_attempting_probe(self):
        self.parent()
        old = self.ledger.read_bytes()
        with patch.object(os, "replace", side_effect=OSError("fixture private text")):
            with self.assertRaises(IEHError) as caught:
                self.parent(TEAM)
        self.assertNotIn("private text", str(caught.exception))
        self.assertEqual(self.ledger.read_bytes(), old)
        self.assertFalse(list(self.path.glob(".ledger-new-*")))
        self.assertEqual(self.api.calls, ["setup", "observe"])


if __name__ == "__main__":
    unittest.main()
