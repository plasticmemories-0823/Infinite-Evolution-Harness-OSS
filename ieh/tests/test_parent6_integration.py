"""Parent-6 candidate QA (stdlib only, private anonymous temporary state).

No user HOME/session/config is read; no real host, agents, or network are used.
Local fixture evidence must never be reported as native background execution.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest


PACKAGE = Path(__file__).resolve().parents[1]
GOAL_TEXT = "匿名验收：保留同一目标并补齐两件工件。\n"
GOAL_ID = hashlib.sha256(GOAL_TEXT.encode("utf-8")).hexdigest()
TOPOLOGY_SEATS = [1, 2, 3, 4, 5, 6]


class PrivateCLI(unittest.TestCase):
    def setUp(self):
        private = tempfile.TemporaryDirectory(prefix="ieh-parent6-qa-")
        self.addCleanup(private.cleanup)
        self.work = Path(private.name).resolve()
        self.home = self.work / "home"
        self.home.mkdir(mode=0o700)
        self.state = self.work / "state"
        self.env = {
            "PATH": str(Path(sys.executable).parent) + ":/usr/bin:/bin",
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "XDG_STATE_HOME": str(self.home / ".state"),
            "XDG_DATA_HOME": str(self.home / ".data"),
            "CODEX_HOME": str(self.home / ".codex"),
            "TMPDIR": str(self.work),
            "LANG": "C.UTF-8",
            "IEH_OFFLINE": "1",
        }

    def _run(self, argv, *, data=None):
        return subprocess.run(
            [str(word) for word in argv],
            input=None if data is None else json.dumps(data, ensure_ascii=False).encode("utf-8"),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=self.work, env=self.env, timeout=9, check=False,
        )

    def _json(self, proc, *, rc=0):
        self.assertEqual(proc.returncode, rc, (proc.args, proc.stdout, proc.stderr))
        try:
            row = json.loads(proc.stdout)
        except (ValueError, UnicodeError):
            self.fail(f"Expected one JSON object, got {proc.stdout!r} ({proc.stderr!r})")
        self.assertIs(type(row), dict)
        return row

    def _bin(self, name, *args, rc=0, data=None):
        path = PACKAGE / "bin" / name
        self.assertTrue(path.is_file(), f"Missing candidate CLI {path.name}")
        return self._json(self._run([path, *args], data=data), rc=rc)

    def _ieh(self, *args, rc=0, data=None):
        return self._bin("ieh", "--state", self.state, *args, rc=rc, data=data)

    def _private_input(self, name, data):
        dest = self.work / name
        fd = os.open(dest, os.O_WRONLY | os.O_EXCL | os.O_CREAT, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(data, out, ensure_ascii=False)
        return dest


class BaselineUserCLI(PrivateCLI):
    """Existing entrypoints only: runnable before new parent-6 modules land."""

    def test_user_goal_entry_stores_exact_bytes_but_does_not_claim_work(self):
        unset = self._bin("ieh-goal", "--status")
        self.assertEqual(unset["status"], "no_saved_goal")
        self.assertEqual(list(self.home.iterdir()), [])
        created = self._bin("ieh-goal", GOAL_TEXT)
        repeat = self._bin("ieh-goal", GOAL_TEXT)
        status = self._bin("ieh-goal", "--status")
        self.assertIs(created["created"], True)
        for actual in (created, repeat, status):
            self.assertEqual(actual["status"], "saved_pending_backend")
            self.assertEqual(actual["goal_text_sha256"], GOAL_ID)
            for field in ("runtime_authority", "started", "active_now_confirmed"):
                self.assertIs(actual[field], False)
        self.assertIs(repeat["created"], False)
        reject = self._bin("ieh-goal", GOAL_TEXT + "另一项", rc=2)
        self.assertEqual(reject["reason"], "different_saved_goal_kept")
        desired = self.home / ".ieh-goal" / "goal.txt"
        self.assertEqual(desired.read_bytes(), GOAL_TEXT.encode("utf-8"))
        self.assertEqual(stat.S_IMODE(desired.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(desired.parent.stat().st_mode), 0o700)

    def test_existing_onboarding_is_offline_and_idempotent(self):
        args = ("--state", self.state, "--offline", "--json")
        before = self._bin("ieh-help", *args, "status")
        self.assertEqual(before["status"], "not_started")
        self.assertFalse(self.state.exists())
        first = self._bin("ieh-help", *args, "start")
        again = self._bin("ieh-help", *args, "start")
        self.assertEqual((first["status"], again["status"]), ("first_use", "already_started"))
        self.assertIs(first["show_guide"], True)
        self.assertIs(again["show_guide"], False)
        for actual in (before, first, again):
            for key in ("model_called", "network_used", "work_started"):
                self.assertIs(actual[key], False)

    def test_existing_native_preview_is_not_confirmation(self):
        actual = self._ieh("turn-plan", "dot-native")
        self.assertEqual(actual["status"], "not_connected")
        self.assertEqual(actual["action"], "none")
        self.assertIs(actual["host_or_model_dispatched"], False)

    def test_legacy_external_goal_two_rounds_are_not_native_parent6(self):
        """Regression of the existing local operator path, not new feature proof."""
        specification = self._private_input("goal.json", {
            "goal": GOAL_TEXT, "context": "anonymous QA only",
            "artifacts": ["intro.md", "state.json"],
            "checks": [
                {"id": "description", "artifact": "intro.md", "kind": "text-contains", "value": "工作中"},
                {"id": "verified", "artifact": "state.json", "kind": "json-equals",
                 "pointer": "/working", "value": True},
            ], "holdout": [],
        })
        worker = ("--worker", "qa-seat-1")
        start = self._ieh("goal-loop", "start", "--spec", specification, "--provider", "external",
                          *worker, "--seconds", "60", "--max-turns", "8")
        self.assertEqual(start["status"], "queued")
        first = self._ieh("goal-loop", "claim", *worker)
        self.assertEqual(first["status"], "claimed")
        first_op = first["request"]["operation_id"]
        self.assertEqual(first["request"]["goal_id"], start["goal_id"])
        recovered = self._ieh("goal-loop", "claim", *worker, "--recover", first_op)
        self.assertEqual(recovered["status"], "reconcile_only")
        self.assertIsNone(recovered["request"])
        self.assertEqual(self._ieh("goal-loop", "claim", *worker)["status"], "in_flight")
        first_result = {"reply": "匿名第一轮", "artifacts": {"intro.md": "工作中\n"}}
        partial = self._ieh("goal-loop", "reply", first_op, *worker, "--result", "-", data=first_result)
        self.assertEqual(partial["verified_turns"], 1)
        self.assertIs(partial["latest"]["passed"], False)
        self.assertEqual(partial["status"], "queued")
        duplicate = self._ieh("goal-loop", "reply", first_op, *worker, "--result", "-", data=first_result)
        self.assertEqual(duplicate["status"], "already_committed")
        second = self._ieh("goal-loop", "claim", *worker)
        self.assertEqual(second["status"], "claimed")
        self.assertEqual(second["request"]["goal_id"], start["goal_id"])
        second_op = second["request"]["operation_id"]
        self.assertNotEqual(first_op, second_op)
        paused = self._ieh("goal-loop", "pause")
        self.assertEqual(paused["status"], "paused")
        self.assertIsNone(self._ieh("goal-loop", "claim", *worker)["request"])
        good = {"reply": "匿名第二轮", "artifacts": {"intro.md": "工作中\n", "state.json": '{"working":true}'}}
        blocked = self._ieh("goal-loop", "reply", second_op, *worker, "--result", "-", data=good, rc=4)
        self.assertEqual(blocked["reason"], "operation_not_accepting_results")
        resumed = self._ieh("goal-loop", "resume")
        self.assertEqual(resumed["operation_id"], second_op)
        complete = self._ieh("goal-loop", "reply", second_op, *worker, "--result", "-", data=good)
        self.assertEqual(complete["status"], "completed")
        self.assertEqual(self._ieh("goal-loop", "claim", *worker), {"request": None, "status": "completed"})
        evidence = self._ieh("goal-loop", "evidence")
        self.assertEqual([row["passed"] for row in evidence["rounds"]], [False, True])


class Parent6InitCLI(PrivateCLI):
    """Required product CLI contract; a missing command is a failure, not a skip."""

    def _assert_topology(self, value):
        roles = value["topology"]
        self.assertIs(type(roles), list)
        self.assertTrue(all(type(r["seat"]) is int for r in roles))
        self.assertEqual(sorted(r["seat"] for r in roles), TOPOLOGY_SEATS)
        self.assertEqual({r["seat"]: r["parent"] for r in roles},
                         {1: 6, 2: 6, 3: 6, 4: 6, 5: 6, 6: "root"})
        handoff = value["root_handoff_preview"]
        self.assertEqual((handoff["seat"], handoff["parent"]), (6, "root"))
        self.assertIs(handoff["spawn_args"]["fork_turns"] == "none", True)
        self.assertEqual(handoff["spawn_args"]["task_name"], "seat6")
        self.assertEqual(handoff["spawn_args"]["model"], value["selection"]["model"])
        self.assertEqual(handoff["spawn_args"]["reasoning_effort"], value["selection"]["effort"])

    def _assert_local_only(self, actual):
        self.assertEqual(actual["schema"], "ieh.parent6-init/v1")
        self.assertEqual((actual["status"], actual["reason"]), ("blocked", "host_unavailable"))
        self.assertIs(actual["local_initialized"], True)
        self.assertIs(actual["host_started"], False)
        self.assertIs(actual["handoff_permitted"], False)

    def test_default_topology_explicit_model_and_idempotent_rerun(self):
        first = self._ieh("init", "--model", "gpt-6.2-astra", "--effort", "max", rc=4)
        duplicate = self._ieh("init", "--model", "gpt-6.2-astra", "--effort", "max", rc=4)
        reuse = self._ieh("init", rc=4)
        for row in (first, duplicate, reuse):
            self._assert_local_only(row)
            self._assert_topology(row)
            self.assertEqual(row["selection"]["model"], "gpt-6.2-astra")
            self.assertEqual(row["selection"]["effort"], "max")
            self.assertEqual(row["init_id"], first["init_id"])
            self.assertEqual(row["root_handoff_preview"]["operation_id"],
                             first["root_handoff_preview"]["operation_id"])

    def test_fresh_default_does_not_claim_host_or_start_work(self):
        blocked = self._ieh("init", rc=4)
        self._assert_local_only(blocked)
        self._assert_topology(blocked)
        self.assertEqual(blocked["selection"], {"model": "gpt-6.3-astra", "effort": "persistent"})
        self.assertEqual(self._ieh("init", rc=4), blocked)
        self.assertEqual(self._ieh("turn-plan", "dot-native")["status"], "not_connected")
        self.assertEqual(list(self.home.iterdir()), [])

    def test_no_state_path_no_implicit_write(self):
        denied = self._bin("ieh", "init", rc=4)
        self.assertEqual(denied, {"status": "blocked", "reason": "state_not_configured"})
        self.assertEqual(list(self.work.iterdir()), [self.home])
        self.assertEqual(list(self.home.iterdir()), [])

    def test_cli_mcp_and_help_share_read_only_six_seat_default(self):
        plan = self._ieh("plan", "math")
        call = {"jsonrpc": "2.0", "method": "tools/call", "id": 1,
                "params": {"name": "ieh_plan_preview", "arguments": {"track": "math"}}}
        result = self._ieh("mcp-stdio", data=call)["result"]
        self.assertFalse(result["isError"])
        self.assertEqual(json.loads(result["content"][0]["text"]), plan)
        self.assertIs(plan["work_or_codex_tasks_started"], False)
        self.assertIs(plan["model_effective_verified"], False)
        roles = [("architecture", "架构"), ("backend-data", "后端与数据"),
                 ("frontend-interaction", "前端与交互"), ("independent-test", "测试与独立验证"),
                 ("integration-delivery", "集成与交付"), ("commander", "总指挥：拆解目标、派工并最终验收")]
        self.assertEqual([r["seat"] for r in plan["requested_seats"]], TOPOLOGY_SEATS)
        for row, (role, duty) in zip(plan["requested_seats"], roles):
            self.assertIn("duty", row)
            self.assertEqual((row["parent"], row["role"], row["duty"]),
                             ("root" if row["seat"] == 6 else 6, role, duty))
            self.assertEqual((row["model_requested"], row["effort_requested"], row["availability"]),
                             ("gpt-6.3-astra", "persistent", "unverified"))
        for args, source in (((), "packaged_request"), (("--config", self.work / "missing"), "documented_default")):
            help_data = self._bin("ieh-help", *args, "--json", "help")
            self.assertEqual(help_data["requested"], {
                "seats": 6, "model": "gpt-6.3-astra", "effort": "persistent",
                "source": source, "effective_verified": False,
            })
            self.assertFalse(help_data["work_started"] or help_data["model_called"] or help_data["network_used"])
        self.assertEqual(list(self.work.iterdir()), [self.home])
        self.assertEqual(list(self.home.iterdir()), [])

    def test_non_default_model_not_rewritten_by_default(self):
        chosen = self._ieh("init", "--model", "gpt-6.2-sol", "--effort", "xhigh", rc=4)
        self._assert_local_only(chosen)
        self._assert_topology(chosen)
        switch = self._ieh("init", "--model", "gpt-6.2-astra", "--effort", "max", rc=4)
        self.assertNotEqual(switch["reason"], "host_unavailable",
                            "conflicting desired model must not be treated as successful reinit")
        rerun = self._ieh("init", rc=4)
        self.assertEqual(rerun["init_id"], chosen["init_id"])
        self.assertEqual((rerun["selection"]["model"], rerun["selection"]["effort"]),
                         ("gpt-6.2-sol", "xhigh"))
        self.assertEqual(rerun["root_handoff_preview"], chosen["root_handoff_preview"])



class TopologyFixtureQA(PrivateCLI):
    """Verified role chaining using only a synthetic observation supplier."""

    def _judge(self, init_id, actor, seats, *, scope="anonymous-scope", complete=True, reserve=True):
        # Each observation is a distinct process; never load the system host.
        code = r"""
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from ieh_parent6_topology import HostObservation, SeatObservation, reconcile_host
q = json.load(sys.stdin)
seats = tuple(SeatObservation(**r) for r in q["seats"])
obs = HostObservation(q["init_id"], q["scope"], "fixture-root", q["actor"], seats, q["complete"])
v = reconcile_host(Path(sys.argv[2]), lambda _unused: obs, reserve=q["reserve"])
print(json.dumps(v))
"""
        response = self._run([sys.executable, "-I", "-B", "-c", code, PACKAGE / "server", self.state],
                             data={"init_id": init_id, "actor": actor, "seats": seats, "scope": scope,
                                   "complete": complete, "reserve": reserve})
        return self._json(response)

    @staticmethod
    def _established(reservation, parent, *, fork="none", phase="established"):
        n = reservation["seat"]
        args = reservation["spawn_args"]
        return {
            "seat": n, "instance": f"fixture-seat-{n}", "parent": parent, "phase": phase,
            "model": args["model"], "effort": args["reasoning_effort"],
            "operation_id": reservation["operation_id"], "fork_turns": fork,
        }

    def test_root_reserves_six_once_and_only_verified_six_can_allocate_children(self):
        start = self._ieh("init", "--model", "gpt-6.2-sol", "--effort", "xhigh", rc=4)
        init_id = start["init_id"]
        incomplete = self._judge(init_id, "fixture-root", [], complete=False)
        self.assertEqual(incomplete["reason"], "host_observation_unverified")
        self.assertFalse(incomplete["handoff_permitted"])
        first = self._judge(init_id, "fixture-root", [])
        self.assertEqual(first["status"], "handoff_reserved")
        p6 = first["handoff"]
        self.assertEqual((p6["seat"], p6["parent"]), (6, "root"))
        self.assertEqual(p6["operation_id"], start["root_handoff_preview"]["operation_id"])
        unknown = self._judge(init_id, "fixture-root", [])
        self.assertFalse(unknown["handoff_permitted"])
        self.assertEqual(unknown["observed_seats"][0], {"seat": 6, "status": "launch_unconfirmed"})
        fake_parent = self._established(p6, "fixture-root", fork="all")
        denied = self._judge(init_id, "fixture-seat-6", [fake_parent])
        self.assertEqual(denied["reason"], "init_parent_authority_unverified")
        p6_established = self._established(p6, "fixture-root")
        inventory = [p6_established]
        wrong_scope = self._judge(init_id, "fixture-root", inventory, scope="a-different-scope")
        self.assertEqual(wrong_scope["reason"], "host_scope_conflict")
        root_has_no_children = self._judge(init_id, "fixture-root", inventory)
        self.assertFalse(root_has_no_children["handoff_permitted"])
        operations = {p6["operation_id"]}
        for n in range(1, 6):
            with self.subTest(seat=n):
                child = self._judge(init_id, "fixture-seat-6", inventory)["handoff"]
                self.assertEqual((child["seat"], child["parent"]), (n, 6))
                self.assertEqual(child["spawn_args"], {"model": "gpt-6.2-sol",
                                 "reasoning_effort": "xhigh", "task_name": f"seat{n}", "fork_turns": "none"})
                self.assertNotIn(child["operation_id"], operations)
                operations.add(child["operation_id"])
                inventory.append(self._established(child, "fixture-seat-6"))
        verified = self._judge(init_id, "fixture-seat-6", inventory)
        self.assertEqual(verified["status"], "topology_verified")
        self.assertEqual({x["seat"] for x in verified["observed_seats"] if x["status"] == "verified"},
                         set(TOPOLOGY_SEATS))
        self.assertIs(verified["host_started"], False, "fixture inventory is not a work-start receipt")
        self.assertIs(verified["handoff"], None)
        # The real CLI still lacks a host bridge after this state-only fixture.
        self.assertEqual(self._ieh("init", rc=4)["reason"], "host_unavailable")



_FIXTURE_CLOCK = 1_800_000_000_000
_QA_OWNER = hashlib.sha256(b"IEH QA fixture authority, not a credential").hexdigest()
_FIXTURE_DIGEST = hashlib.sha256(b"anonymous evidence").hexdigest()
_STATE_ADAPTER = r"""
from ieh_parent6_state import Parent6State, StateError

def synthetically_verified(frame, proof):
    keys = ("goal_id", "seat", "binding_id", "round", "operation_id", "receipt_id",
            "sequence", "kind", "source", "evidence_sha256", "observed_at_ms")
    return type(proof) is dict and proof == {key: frame[key] for key in keys}

state = Parent6State(Path(sys.argv[2]), receipt_verifier=synthetically_verified,
                     clock_ms=lambda: q["clock"], read_only=q["read_only"])
try:
    if q["method"] == "bootstrap":
        from ieh_parent6_continue import bootstrap_saved_goal
        result = bootstrap_saved_goal(state, parent_authority=q["kwargs"]["parent_authority"],
                                      expected_goal_id=q["goal"])
    else:
        result = getattr(state, q["method"])(q["goal"], **q["kwargs"])
except StateError as exc:
    result = {"qa_error": exc.code}
print(json.dumps(result, ensure_ascii=False, sort_keys=True))
"""


class PrivateLedgerCLI(PrivateCLI):
    """Anonymous shared runner; candidate modules execute in clean subprocesses."""

    def setUp(self):
        super().setUp()
        self.db = self.work / "goal-account.db"

    def _case_process(self, body, data, *, rc=0):
        prelude = r"""
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
q = json.load(sys.stdin)
"""
        process = self._run([sys.executable, "-I", "-B", "-c", prelude + body,
                             PACKAGE / "server", self.db], data=data)
        return self._json(process, rc=rc)

    def _state_call(self, method, *, goal=GOAL_ID, clock=_FIXTURE_CLOCK, read_only=False, **kwargs):
        return self._case_process(_STATE_ADAPTER, {"method": method, "goal": goal,
                                  "clock": clock, "read_only": read_only, "kwargs": kwargs})

    def _init(self, seats=(1, 2, 3, 4, 5)):
        created = self._bin("ieh-goal", GOAL_TEXT)
        self.assertEqual(created["goal_text_sha256"], GOAL_ID)
        first = self._state_call("bootstrap", parent_authority=_QA_OWNER)
        self.assertEqual((first["goal_id"], first["goal_text"]), (GOAL_ID, GOAL_TEXT))
        self.assertEqual((first["parent_seat"], first["child_seats"]), (6, [1, 2, 3, 4, 5]))
        self.assertEqual(first["status"], "ACTIVE")
        self.assertEqual(stat.S_IMODE(self.db.stat().st_mode), 0o600)
        for seat in seats:
            row = self._state_call("bind_worker", seat=seat, binding_id=self._binding(seat),
                                   parent_authority=_QA_OWNER)
            self.assertEqual((row["seat"], row["binding_id"]), (seat, self._binding(seat)))
        return self._state_call("snapshot", read_only=True)

    @staticmethod
    def _binding(n):
        return f"qa-seat-{n}-binding"

    def _authorization(self, seat, number, *, req=None, prior=None, epoch=1, parent=_QA_OWNER):
        return self._state_call(
            "authorize_round", seat=seat, binding_id=self._binding(seat), expected_round=number,
            request_id=req or f"qa-seat-{seat}-round-{number}", parent_authority=parent,
            expected_epoch=epoch, after_operation_id=prior,
        )

    def _claim(self, op):
        return self._state_call(
            "claim_dispatch", parent_authority=_QA_OWNER, expected_epoch=op["goal_epoch"],
            **{k: op[k] for k in ("seat", "binding_id", "round", "operation_id", "request_id")},
        )

    def _receipt(self, op, seq, kind, *, receipt_id=None, time_ms=_FIXTURE_CLOCK,
                 source="fixture", authentic=True, **alter):
        fields = {k: op[k] for k in ("goal_id", "seat", "binding_id", "round", "operation_id")}
        fields.update(sequence=seq, kind=kind, source=source, evidence_sha256=_FIXTURE_DIGEST,
                      receipt_id=receipt_id or f"qa-r-{op['operation_id']}-{seq}",
                      observed_at_ms=time_ms)
        fields.update(alter)
        proof = fields.copy() if authentic else {"claimed_owner_visible": True}
        goal_id = fields.pop("goal_id")
        return self._state_call("record_receipt", goal=goal_id, proof=proof, **fields)

    @staticmethod
    def _worker(snapshot, seat):
        return next(worker for worker in snapshot["workers"] if worker["seat"] == seat)


class Parent6StateFixture(PrivateLedgerCLI):
    """Cross-process ledger verification, with test-only proof injection."""

    def test_authorize_then_restart_and_unknown_dispatch_never_claims_twice(self):
        self._init(seats=(1,))
        op = self._authorization(1, 1)
        op_id = op["operation_id"]
        self.assertEqual(op["dispatch_state"], "UNCLAIMED")
        self.assertIsNone(op["started_receipt_id"])
        # All calls exec separate interpreters. Restart after durable authorization.
        retry = self._authorization(1, 1)
        self.assertEqual((retry["disposition"], retry["operation_id"]), ("replayed", op_id))
        self.assertEqual(self._claim(retry)["disposition"], "claimed")
        # Claim persisted; assume external ACK was lost. Never give another send permission.
        again = self._claim(op)
        self.assertEqual((again["disposition"], again["operation_id"]),
                         ("already_attempted", op_id))
        self.assertEqual(self._authorization(1, 2, prior=op_id), {"qa_error": "round_in_flight"})
        reopened = self._state_call("snapshot", read_only=True)
        current = self._worker(reopened, 1)["operation"]
        self.assertEqual((reopened["goal_id"], reopened["goal_text"]), (GOAL_ID, GOAL_TEXT))
        self.assertEqual((current["operation_id"], current["dispatch_state"], current["status"]),
                         (op_id, "ATTEMPTED", "AUTHORIZED"))
        self.assertIsNone(current["started_receipt_id"])
        self.assertEqual(self._authorization(1, 2, prior=op_id, parent="0" * 64),
                         {"qa_error": "parent_authority_denied"})

    def test_exact_receipts_are_ordered_idempotent_and_never_cross_scope_or_epochs(self):
        self._init(seats=(1, 2))
        op = self._authorization(1, 1)
        self.assertEqual(self._claim(op)["disposition"], "claimed")
        t_id = "anonymous-start-receipt"
        self.assertIn("qa_error", self._receipt(op, 2, "SUCCEEDED"))
        self.assertIn("qa_error", self._receipt(op, 1, "STARTED", authentic=False))
        self.assertIn("qa_error", self._receipt(op, 1, "STARTED", binding_id=self._binding(2)))
        self.assertIn("qa_error", self._receipt(op, 1, "STARTED", goal_id="1" * 64))
        self.assertIn("qa_error", self._receipt(op, 1, "STARTED", operation_id="1" * 32))
        self.assertIn("qa_error", self._receipt(op, 1, "STARTED", time_ms=_FIXTURE_CLOCK - 1))
        row = self._receipt(op, 1, "STARTED", receipt_id=t_id)
        self.assertEqual((row["status"], row["disposition"]), ("STARTED", "applied"))
        duplicate = self._receipt(op, 1, "STARTED", receipt_id=t_id)
        self.assertEqual((duplicate["last_sequence"], duplicate["disposition"]), (1, "replayed"))
        self.assertIn("qa_error", self._receipt(op, 1, "STARTED", receipt_id=t_id, evidence_sha256="0" * 64))
        self.assertIn("qa_error", self._receipt(op, 3, "PROGRESS"))
        self.assertIn("qa_error", self._receipt(op, 2, "PROGRESS", source="manual_relay"))
        self.assertEqual(self._receipt(op, 2, "PROGRESS")["last_sequence"], 2)
        self.assertEqual(self._receipt(op, 3, "RETRYABLE_FAILED")["authorization"], "CLOSED")
        second = self._authorization(1, 2, prior=op["operation_id"])
        self.assertNotEqual(op["operation_id"], second["operation_id"])
        self.assertEqual((second["round"], second["goal_id"]), (2, GOAL_ID))
        before = self._state_call("snapshot", read_only=True)
        self.assertIn("qa_error", self._receipt(op, 4, "SUCCEEDED", receipt_id="delayed-from-previous"))
        self.assertEqual(self._state_call("snapshot", read_only=True), before)
        paused = self._state_call("pause", parent_authority=_QA_OWNER)
        self.assertEqual(paused["status"], "PAUSED")
        self.assertIn("qa_error", self._authorization(2, 1, epoch=paused["goal_epoch"]))
        self.assertIn("qa_error", self._receipt(second, 1, "STARTED", receipt_id="late-paused"))
        resumed = self._state_call("resume", parent_authority=_QA_OWNER)
        self.assertEqual(resumed["status"], "ACTIVE")
        self.assertGreater(resumed["goal_epoch"], paused["goal_epoch"])
        self.assertIn("qa_error", self._receipt(second, 1, "STARTED", receipt_id="late-after-resume"))
        new = self._authorization(2, 1, epoch=resumed["goal_epoch"])
        self.assertEqual((new["seat"], new["goal_id"]), (2, GOAL_ID))
        done = self._state_call("accept", parent_authority=_QA_OWNER)
        self.assertEqual(done["status"], "ACCEPTED")
        self.assertIn("qa_error", self._authorization(3, 1, epoch=done["goal_epoch"]))
        self.assertIn("qa_error", self._receipt(new, 1, "STARTED"))
        self.assertIn("qa_error", self._state_call("resume", parent_authority=_QA_OWNER))

    def test_no_native_host_cli_does_not_create_claim_or_start(self):
        unset = self._bin("ieh-parent6", "status", "--state", self.db, rc=2)
        self.assertEqual((unset["reason"], unset["status"]), ("no_saved_goal", "denied"))
        self.assertFalse(self.db.exists())
        saved = self._bin("ieh-goal", GOAL_TEXT)
        self.assertTrue(saved["saved"])
        absent = self._bin("ieh-parent6", "step", "--state", self.db, "--seat", "1", rc=2)
        self.assertFalse(absent["official_host_connected"])
        self.assertFalse(self.db.exists())
        scope = self._init(seats=(1,))
        self.assertEqual(scope["goal_id"], GOAL_ID)
        self._authorization(1, 1)
        before = self.db.read_bytes()
        hidden_goal = self._bin("ieh-parent6", "status", "--state", self.db,
                                "--goal-id", "2" * 64, rc=2)
        self.assertEqual(hidden_goal["reason"], "saved_goal_mismatch")
        status = self._bin("ieh-parent6", "status", "--state", self.db, "--goal-id", GOAL_ID)
        self.assertIn(status["status"], ("read_only_status", "host_unavailable"))
        self.assertEqual(sorted(row["seat"] for row in status["workers"]), [1, 2, 3, 4, 5])
        try_step = self._bin("ieh-parent6", "step", "--state", self.db, "--seat", "1", rc=3)
        self.assertEqual(try_step["status"], "host_unavailable")
        for result in (status, try_step):
            self.assertEqual(result["goal_id"], GOAL_ID)
            self.assertIs(result["official_host_connected"], False)
            self.assertIs(result["runtime_authority"], False)
            self.assertIs(result["active_now_confirmed"], False)
            self.assertFalse(any(row["active_now_confirmed"] for row in result["workers"]))
        self.assertEqual(self.db.read_bytes(), before)
        self.assertNotIn(GOAL_TEXT.strip(), json.dumps(status, ensure_ascii=False))

    def test_status_projection_only_fresh_exact_host_work_and_no_fixture_claim(self):
        self._init(seats=(1, 2, 3, 4, 5))
        op = self._authorization(1, 1)
        self._claim(op)
        self._receipt(op, 1, "STARTED", source="host")
        fixture = self._authorization(2, 1)
        self._claim(fixture)
        self._receipt(fixture, 1, "STARTED", source="fixture")
        queued = self._authorization(3, 1)
        self._claim(queued)
        terminal = self._authorization(4, 1)
        self._claim(terminal)
        self._receipt(terminal, 1, "STARTED", source="host")
        self._receipt(terminal, 2, "SUCCEEDED", source="host")
        code = r"""
import hashlib
from ieh_parent6_status import read_state_file
p = Path(sys.argv[2])
before = hashlib.sha256(p.read_bytes()).hexdigest()
values = {}
for name, args in q["checks"].items():
    values[name] = read_state_file(p, q["goal"], **args)
print(json.dumps({"unchanged": before == hashlib.sha256(p.read_bytes()).hexdigest(), "frames": values}))
"""
        data = {"goal": GOAL_ID, "checks": {
            "now": {"now_ms": _FIXTURE_CLOCK + 1},
            "offline": {"now_ms": _FIXTURE_CLOCK + 1, "source_online": False},
            "aged": {"now_ms": _FIXTURE_CLOCK + 30_000},
        }}
        result = self._case_process(code, data)
        self.assertTrue(result["unchanged"])
        now = result["frames"]["now"]
        self.assertEqual(now["goal_id"], GOAL_ID)
        self.assertEqual([row["seat"] for row in now["seats"]], [6, 1, 2, 3, 4, 5])
        self.assertEqual({row["seat"]: row["status"] for row in now["seats"]},
                         {6: "unknown", 1: "working", 2: "unknown",
                          3: "unknown", 4: "idle", 5: "unknown"})
        receipt = next(row["receipt"] for row in now["seats"] if row["seat"] == 1)
        self.assertEqual(receipt["operation_id"], op["operation_id"])
        self.assertEqual(receipt["kind"], "STARTED")
        self.assertNotIn("binding_id", receipt)
        self.assertNotIn(GOAL_TEXT.strip(), json.dumps(now, ensure_ascii=False))
        for frame in (result["frames"]["offline"], result["frames"]["aged"]):
            self.assertTrue(all(row["status"] == "unknown" and row["receipt"] is None for row in frame["seats"]))



_CONTINUATION_ADAPTER = r"""
import os
from dataclasses import asdict
from ieh_parent6_continue import ContinuationController, FenceReceipt, HostUnavailable, Observation, ParentDecision, Receipt
from ieh_parent6_state import Parent6State

FIXTURE = "fixture"
def verify_frame(frame, proof):
    return (
        frame["source"] == FIXTURE
        and type(proof) is dict
        and proof == {k: v for k, v in frame.items() if k != "schema"}
    )

db = Path(sys.argv[2])
journal = db.parent / "fixture-dispatch.ndjson"
state = Parent6State(db, receipt_verifier=verify_frame, clock_ms=lambda: q["clock"])

def receipt(op, ordinal, label):
    frame = dict(goal_id=op.goal_id, seat=op.seat, binding_id=op.binding_id, round=op.round,
                 operation_id=op.operation_id, receipt_id=f"fixture-{op.operation_id}-{ordinal}",
                 sequence=ordinal, kind=label, source=FIXTURE, evidence_sha256=q["digest"],
                 observed_at_ms=q["clock"])
    return Receipt(frame["receipt_id"], ordinal, label, q["digest"], q["clock"], frame)

class SyntheticHost:
    # In this process only. The journal intentionally does not deduplicate
    # submissions: an accidental retry will be recorded and fail the test.
    def lookup(self, op):
        disposition = q.get("lookup", "NOT_FOUND")
        events, fence = (), None
        if disposition in {"FOUND", "FENCED"}:
            sent = [json.loads(line) for line in journal.read_text().splitlines()]
            assert sum(row["operation_id"] == op.operation_id for row in sent) == 1
        if disposition == "FOUND":
            events = (receipt(op, 1, "STARTED"), receipt(op, 2, "SUCCEEDED"))
        if disposition == "FENCED":
            proof = dict(goal_id=op.goal_id, seat=op.seat, binding_id=op.binding_id, round=op.round,
                         operation_id=op.operation_id, receipt_id=f"fence-{op.operation_id}",
                         result="EXACT_TERMINAL_AND_FENCED", source=FIXTURE,
                         observed_at_ms=q["clock"], evidence_sha256=q["digest"])
            fence = FenceReceipt(proof["receipt_id"], proof["result"], q["digest"], q["clock"],
                                 proof if not q.get("untrusted_fence") else {"looks_fenced": True})
        return ("fixture-observation", Observation(
            op.identity if not q.get("wrong_scope") else ("another-goal",),
            disposition, receipts=events, source=FIXTURE, fence=fence))
    def submit(self, op):
        current = state.snapshot(op.goal_id)
        worker = next(w for w in current["workers"] if w["seat"] == op.seat)
        assert current["goal_epoch"] == op.goal_epoch and current["status"] == "ACTIVE"
        assert worker["binding_id"] == op.binding_id
        assert worker["operation"]["operation_id"] == op.operation_id
        assert worker["operation"]["dispatch_state"] == "ATTEMPTED"
        row = {"goal_id": op.goal_id, "seat": op.seat, "binding_id": op.binding_id,
               "goal_epoch": op.goal_epoch, "round": op.round, "operation_id": op.operation_id,
               "request_id": op.request_id, "after_operation_id": op.handoff.after_operation_id}
        fd = os.open(journal, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(json.dumps(row) + "\n")
            out.flush()
            os.fsync(out.fileno())
        if q["mode"] == "crash_after_local_effect":
            os._exit(91)
        if q["mode"] == "lose_ack":
            raise HostUnavailable("anonymous fixture dropped response")
        events = (receipt(op, 1, "STARTED"), receipt(op, 2, "SUCCEEDED"))
        return ("fixture-observation", Observation(op.identity, "FOUND", events, FIXTURE))

def verify_observation(op, raw):
    if type(raw) is tuple and len(raw) == 2 and raw[0] == "fixture-observation":
        return raw[1]
    return None

c = ContinuationController(state, parent_authority=q["owner"],
                           assess=lambda ref: ParentDecision(ref, q["verdict"]),
                           host=None if q["mode"] == "no_adapter" else SyntheticHost(),
                           verify_observation=verify_observation, evidence_source=FIXTURE)
if q["action"] == "reserve":
    value = asdict(c.reserve_initial(q["goal"], seat=q["seat"], lane=FIXTURE))
elif q["action"] == "replace":
    value = asdict(c.reserve_replacement(q["goal"], seat=q["seat"], lane=FIXTURE))
else:
    value = c.step(q["goal"], seat=q["seat"])
print(json.dumps(value))
"""


class Parent6ControllerFixture(PrivateLedgerCLI):
    """Actual controller and durable store, local fixture transport and assessor."""

    def _journal(self):
        ledger = self.work / "fixture-dispatch.ndjson"
        return [] if not ledger.exists() else [json.loads(line) for line in ledger.read_text().splitlines()]

    def _drive(self, seat, action="step", mode="ok", lookup="NOT_FOUND", verdict="UNMET",
               wrong_scope=False, expect_crash=False, untrusted_fence=False):
        kwargs = {"goal": GOAL_ID, "owner": _QA_OWNER, "clock": _FIXTURE_CLOCK, "digest": _FIXTURE_DIGEST,
                  "seat": seat, "action": action, "mode": mode, "lookup": lookup, "verdict": verdict,
                  "wrong_scope": wrong_scope, "untrusted_fence": untrusted_fence}
        if expect_crash:
            head = "import json,sys\nfrom pathlib import Path\nsys.path.insert(0,sys.argv[1])\nq=json.load(sys.stdin)\n"
            p = self._run([sys.executable, "-I", "-B", "-c", head + _CONTINUATION_ADAPTER,
                           PACKAGE / "server", self.db], data=kwargs)
            self.assertEqual(p.returncode, 91, (p.stdout, p.stderr))
            self.assertEqual(p.stdout, b"", "the controller never received an ACK")
            return None
        return self._case_process(_CONTINUATION_ADAPTER, kwargs)

    def test_all_five_children_continue_same_goal_four_rounds_then_global_accept(self):
        self._init()
        ops = {}
        for seat in range(1, 6):
            begin = self._drive(seat, action="reserve")
            self.assertEqual((begin["goal_id"], begin["seat"], begin["round"]), (GOAL_ID, seat, 1))
            self.assertEqual(self._drive(seat, action="reserve")["operation_id"], begin["operation_id"])
            self.assertEqual(len(self._journal()), seat - 1, "reservation alone did not submit")
            sent = self._drive(seat)
            self.assertEqual(sent["new_receipt_kinds"], ["STARTED", "SUCCEEDED"])
            self.assertIs(sent["active_now_confirmed"], False)
            self.assertEqual(sent["evidence_source"], "fixture")
            self.assertEqual(sent["operation_id"], begin["operation_id"])
            ops[seat] = sent["operation_id"]
        for number in (2, 3, 4):
            for seat in range(1, 6):
                with self.subTest(seat=seat, round=number):
                    length = len(self._journal())
                    waiting = self._drive(seat, verdict="UNKNOWN")
                    self.assertEqual(waiting["status"], "awaiting_current_parent_verdict")
                    self.assertEqual(len(self._journal()), length)
                    next_op = self._drive(seat)
                    self.assertEqual(next_op["status"], "handoff_reserved")
                    self.assertFalse(next_op["attempted"])
                    self.assertEqual((next_op["goal_id"], next_op["round"]), (GOAL_ID, number))
                    self.assertEqual(len(self._journal()), length)
                    # New controller process reconstructs the same reserved handoff.
                    sent = self._drive(seat)
                    self.assertEqual(sent["status"], "linked_host_receipts")
                    self.assertEqual(sent["operation_id"], next_op["operation_id"])
                    event = self._journal()[-1]
                    self.assertEqual(event["after_operation_id"], ops[seat])
                    self.assertEqual(event["binding_id"], self._binding(seat))
                    ops[seat] = sent["operation_id"]
        rows = self._journal()
        self.assertEqual(len(rows), 20)
        self.assertEqual(len({e["operation_id"] for e in rows}), 20)
        self.assertEqual({e["goal_id"] for e in rows}, {GOAL_ID})
        self.assertEqual(self._state_call("snapshot", read_only=True)["status"], "ACTIVE",
                         "child SUCCEEDED was not owner acceptance")
        # A different worker has already reserved work; global acceptance must fence it.
        outstanding = self._drive(5)
        self.assertEqual(outstanding["status"], "handoff_reserved")
        self.assertEqual(outstanding["round"], 5)
        accept = self._drive(1, verdict="MET")
        self.assertEqual(accept["status"], "goal_accepted")
        done = self._state_call("snapshot", read_only=True)
        self.assertEqual(done["status"], "ACCEPTED")
        for seat in range(1, 6):
            self.assertEqual(self._drive(seat)["status"], "goal_not_active")
        self.assertEqual(len(self._journal()), 20)

    def test_forged_scope_no_send_and_reserved_operation_recovers_from_restart(self):
        self._init(seats=(1,))
        op = self._drive(1, action="reserve")
        wrong = self._drive(1, wrong_scope=True)
        self.assertEqual(wrong["status"], "host_evidence_unverified")
        no_host = self._drive(1, mode="no_adapter")
        self.assertEqual(no_host["status"], "host_unavailable")
        self.assertEqual(no_host["operation_id"], op["operation_id"])
        self.assertEqual(self._journal(), [])
        restarted = self._drive(1)
        self.assertEqual(restarted["operation_id"], op["operation_id"])
        self.assertEqual([e["operation_id"] for e in self._journal()], [op["operation_id"]])

    def test_crash_after_possible_send_only_reconciles_even_after_pause_resume(self):
        self._init(seats=(1,))
        after = self._drive(1, action="reserve")
        self._drive(1, mode="crash_after_local_effect", expect_crash=True)
        self.assertEqual(len(self._journal()), 1)
        unknown = self._drive(1, lookup="UNKNOWN")
        self.assertEqual((unknown["status"], unknown["operation_id"]),
                         ("reconcile_only", after["operation_id"]))
        none = self._drive(1, lookup="NOT_FOUND")
        self.assertEqual((none["status"], none["operation_id"]),
                         ("reconcile_only", after["operation_id"]))
        self.assertEqual(len(self._journal()), 1)
        paused = self._state_call("pause", parent_authority=_QA_OWNER)
        self.assertEqual(self._drive(1)["status"], "goal_not_active")
        resumed = self._state_call("resume", parent_authority=_QA_OWNER)
        self.assertGreater(resumed["goal_epoch"], paused["goal_epoch"])
        result = self._drive(1)
        self.assertNotEqual(result["status"], "handoff_reserved")
        self.assertEqual(len(self._journal()), 1)
        # Local pause/revoke did not prove the possibly-sent host operation stopped.
        result = self._authorization(1, 2, prior=after["operation_id"], epoch=resumed["goal_epoch"])
        self.assertIn("qa_error", result, "a fresh epoch cannot bypass an unresolved prior attempt")



        fake_fence = self._drive(1, lookup="FENCED", untrusted_fence=True)
        self.assertEqual(fake_fence["status"], "host_fence_rejected")
        self.assertIn("qa_error", self._authorization(1, 2, prior=after["operation_id"], epoch=resumed["goal_epoch"]))
        proven_fence = self._drive(1, lookup="FENCED")
        self.assertEqual(proven_fence["status"], "old_operation_fenced")
        self.assertTrue(proven_fence["replacement_requires_parent"])
        self.assertEqual(len(self._journal()), 1)
        not_automatic = self._drive(1)
        self.assertEqual(not_automatic["status"], "awaiting_trusted_start_and_terminal")
        replacement = self._drive(1, action="replace")
        self.assertEqual((replacement["goal_id"], replacement["goal_epoch"], replacement["round"]),
                         (GOAL_ID, resumed["goal_epoch"], 2))
        self.assertNotEqual(replacement["operation_id"], after["operation_id"])
        self.assertEqual(replacement["handoff"]["after_operation_id"], after["operation_id"])
        self.assertEqual(len(self._journal()), 1)
        self._drive(1)
        self.assertEqual([row["operation_id"] for row in self._journal()],
                         [after["operation_id"], replacement["operation_id"]])

    def test_delayed_trusted_result_recovers_existing_operation_without_duplicate_send(self):
        self._init(seats=(1,))
        initial = self._drive(1, action="reserve")
        lost = self._drive(1, mode="lose_ack")
        self.assertEqual(lost["status"], "awaiting_reconciliation")
        self.assertEqual(len(self._journal()), 1)
        recovered = self._drive(1, lookup="FOUND")
        self.assertEqual(recovered["status"], "linked_host_receipts")
        self.assertEqual(recovered["operation_id"], initial["operation_id"])
        self.assertEqual(recovered["new_receipt_kinds"], ["STARTED", "SUCCEEDED"])
        next_turn = self._drive(1)
        self.assertEqual((next_turn["status"], next_turn["round"]), ("handoff_reserved", 2))
        self.assertEqual([row["operation_id"] for row in self._journal()], [initial["operation_id"]])

    def test_paused_settled_operation_resumes_under_new_epoch_without_new_goal(self):
        self._init(seats=(1,))
        op = self._drive(1, action="reserve")
        self.assertEqual(self._drive(1)["operation_id"], op["operation_id"])
        pause = self._state_call("pause", parent_authority=_QA_OWNER)
        self.assertEqual(self._drive(1)["status"], "goal_not_active")
        self.assertEqual(len(self._journal()), 1)
        resume = self._state_call("resume", parent_authority=_QA_OWNER)
        self.assertGreater(resume["goal_epoch"], pause["goal_epoch"])
        reserved = self._drive(1)
        self.assertEqual((reserved["status"], reserved["goal_id"], reserved["round"]),
                         ("handoff_reserved", GOAL_ID, 2))
        self._drive(1)
        self.assertEqual(self._journal()[-1]["goal_epoch"], resume["goal_epoch"])
        self.assertEqual(self._journal()[-1]["after_operation_id"], op["operation_id"])


_RELAY_ADAPTER = r"""
import hashlib
from dataclasses import replace
from ieh_parent6_route_policy import (
    MONITOR, RelayClaims, RelayPolicy, RelayRef, RelayRequest, VerifiedRelay, DeliveredRelay,
    check_monitor_receipt,
)
p = Path(sys.argv[2]).parent
claims = RelayClaims(p)
sent = []
hash_of = lambda payload: hashlib.sha256(payload).hexdigest()
g = q["goal"]
body = "请把这句匿名验收内容原样转给 6 号。".encode("utf-8")
exact_forward = RelayRef(g, "fixture-forward", "dot", "seat6",
                         "explicit_owner_forward", "fixture-owner-room", "fixture-owner-bubble",
                         hash_of(body), "fixture-dot-instance", "fixture-six-instance")
reply_bytes = "6 号对同一条请求的匿名回执。".encode("utf-8")
exact_reply = RelayRef(g, "fixture-reply", "seat6", "dot",
                       "corresponding_reply", "fixture-owner-room", "fixture-owner-bubble",
                       hash_of(reply_bytes), "fixture-six-instance", "fixture-dot-instance",
                       reply_to_route_id="fixture-forward")
proofs = {"verified-exact-forward": exact_forward, "verified-exact-reply": exact_reply}
clock = lambda: q["clock"]

def verify(ref, witness):
    # Fixture stands in for the trusted owner conversation source; it cannot
    # confer proof on its own "visible": true or a self-constructed receipt.
    if type(witness) is str and witness in proofs:
        return VerifiedRelay(proofs[witness], q["clock"] + 90)
    return None

def deliver(ref, payload):
    sent.append({"route_id": ref.route_id, "payload_sha256": hash_of(payload)})
    if ref.route_id == "fixture-lost-ack":
        raise OSError("fixture attempted delivery, acknowledgement dropped")
    return DeliveredRelay(ref, "fixture-visible-message-" + str(len(sent)))

policy = RelayPolicy(claims, verify=verify, deliver=deliver, clock_ms=clock)
rows = {}
def attempt(name, ref, payload, proof=None, selected=policy):
    rows[name] = selected.relay(RelayRequest(ref, payload), proof=proof)

attempt("no_adapter", exact_forward, body, "verified-exact-forward", RelayPolicy(claims))
attempt("uncalled", exact_forward, body)
attempt("claimed_visibility", exact_forward, body, {"visible": True, "owner": True})
attempt("typed_forgery", exact_forward, body, VerifiedRelay(exact_forward, q["clock"] + 90))
attempt("changed_bytes", exact_forward, body + b".", "verified-exact-forward")
attempt("changed_digest", replace(exact_forward, payload_sha256=hash_of(body + b".")),
        body + b".", "verified-exact-forward")
attempt("implicit", replace(exact_forward, kind="background_message"), body, "verified-exact-forward")
attempt("other_goal", replace(exact_forward, goal_id="1" * 64), body, "verified-exact-forward")
attempt("wrong_visible_room", replace(exact_forward, conversation_ref="not-the-approved-room"),
        body, "verified-exact-forward")
attempt("unsolicited_reply", exact_reply, reply_bytes, "verified-exact-reply")

attempt("allowed", exact_forward, body, "verified-exact-forward")
reopened = RelayPolicy(RelayClaims(p), verify=verify, deliver=deliver, clock_ms=clock)
attempt("replayed", exact_forward, body, "verified-exact-forward", reopened)
another_route = replace(exact_forward, route_id="replay-new-route-id")
proofs["independent-duplicate-attempt"] = another_route
attempt("replay_other_id", another_route, body, "independent-duplicate-attempt", reopened)
invalid_reply = replace(exact_reply, conversation_ref="different-private-chat")
proofs["different-chat-proof"] = invalid_reply
attempt("reply_wrong_scope", invalid_reply, reply_bytes, "different-chat-proof")
bad_binding_reply = replace(exact_reply, source_binding_ref="unbound-parent")
proofs["different-parent-proof"] = bad_binding_reply
attempt("reply_wrong_binding", bad_binding_reply, reply_bytes, "different-parent-proof")
attempt("allowed_reply", exact_reply, reply_bytes, "verified-exact-reply", reopened)
attempt("replayed_reply", exact_reply, reply_bytes, "verified-exact-reply", reopened)

lost = replace(exact_forward, route_id="fixture-lost-ack", owner_message_ref="an-explicit-new-owner-message")
proofs["exact-lost-ack-witness"] = lost
attempt("lost_reply", lost, body, "exact-lost-ack-witness", reopened)
attempt("no_replay_after_loss", lost, body, "exact-lost-ack-witness",
        RelayPolicy(RelayClaims(p), verify=verify, deliver=deliver, clock_ms=clock))
# An attempted or unconfirmed delivery is not a routing authorization for its reply.
unsure = replace(exact_reply, route_id="reply-to-unconfirmed", owner_message_ref=lost.owner_message_ref,
                 reply_to_route_id=lost.route_id)
proofs["reply-to-unconfirmed"] = unsure
attempt("no_reply_without_delivery", unsure, reply_bytes, "reply-to-unconfirmed")

base_frame = dict(schema=MONITOR, goal_id=g, parent_seat=6, child_seat=1, binding_sha256=q["digest"],
                  operation_sha256=q["digest"], receipt_sha256=q["digest"], sequence=1,
                  kind="STARTED", evidence_sha256=q["digest"], observed_at_ms=q["clock"])
monitor = {
    "valid": [check_monitor_receipt(dict(base_frame, child_seat=seat),
                verify=lambda row, proof: row["goal_id"] == g and row["child_seat"] == proof, proof=seat)
              for seat in (1, 2, 3, 4, 5)],
    "no_source": check_monitor_receipt(base_frame),
    "hidden_text": check_monitor_receipt(dict(base_frame, text=body.decode()), verify=lambda *args: True),
    "wrong_goal": check_monitor_receipt(dict(base_frame, goal_id="1"*64),
               verify=lambda row, proof: row["goal_id"] == g),
    "wrong_child": check_monitor_receipt(dict(base_frame, child_seat=6), verify=lambda *args: True),
}
tags = ("claim", "forward-once", "reply-once", "delivered")
stored = b"".join(path.read_bytes() for path in p.iterdir() if path.name.startswith(tags))
print(json.dumps({"routes": rows, "sent": sent, "monitor": monitor,
                  "digest_only": all(v not in stored for v in (
                      body, reply_bytes, b"fixture-owner-room", b"fixture-owner-bubble", b"fixture-six-instance")),
                  "privacy_fixture_only": True}))
"""


class Parent6RelayFixture(PrivateLedgerCLI):
    """Explicit owner-exact relay and structured monitor policy (no actual delivery)."""

    def test_init_declares_ieh_only_no_hidden_root_parent_conversation(self):
        init = self._ieh("init", "--model", "gpt-6.2-astra", "--effort", "max", rc=4)
        self.assertEqual(init["root_seat6_communication"], {
            "policy": "explicit_user_visible_relay_only", "requires_explicit_user_request": True,
            "requires_verified_user_conversation": True, "background_message_allowed": False,
            "status_receipt_is_user_message": False, "platform_enforced": False,
        })

    def test_default_denial_exact_visible_relay_scope_replay_and_monitor_separation(self):
        result = self._case_process(_RELAY_ADAPTER, {
            "goal": GOAL_ID, "clock": _FIXTURE_CLOCK, "digest": _FIXTURE_DIGEST,
        })
        self.assertTrue(result["privacy_fixture_only"])
        rows = result["routes"]
        self.assertEqual(rows["no_adapter"]["status"], "trusted_owner_visible_route_unavailable")
        self.assertEqual(rows["lost_reply"]["status"], "delivery_unconfirmed_do_not_replay")
        delivered = {name for name, actual in rows.items() if actual["delivered"] is True}
        self.assertEqual(delivered, {"allowed", "allowed_reply"})
        self.assertTrue(all(actual["platform_enforced"] is False for actual in rows.values()))
        self.assertEqual([row["route_id"] for row in result["sent"]],
                         ["fixture-forward", "fixture-reply", "fixture-lost-ack"])
        self.assertTrue(result["digest_only"])
        self.assertEqual(result["monitor"]["valid"], [True] * 5)
        self.assertTrue(all(result["monitor"][key] is False
                            for key in ("no_source", "hidden_text", "wrong_goal", "wrong_child")))



_CHAT0_SEED = r"""
import hashlib
from ieh_parent6_state import Parent6State
def verified(frame, proof):
    return proof == {k: v for k, v in frame.items() if k != "schema"}
clock = [q["now"] - 45_000]
state = Parent6State(Path(sys.argv[2]), receipt_verifier=verified, clock_ms=lambda: clock[0])
goal, older, owner = q["goal"], q["old"], q["owner"]
state.initialize(goal, q["goal_text"], parent_authority=owner)
state.initialize(older, q["old_text"], parent_authority=owner)
def prepare(ref, seat, status):
    binding = f"PRIVATE-BINDING-CHAT0-{seat}"
    state.bind_worker(ref, seat=seat, binding_id=binding, parent_authority=owner)
    identifier = f"PRIVATE-REQUEST-CHAT0-{seat}"
    op = state.authorize_round(ref, seat=seat, binding_id=binding, expected_round=1,
                               request_id=identifier, parent_authority=owner)
    op_id = op["operation_id"]
    if status == "unclaimed":
        return op_id
    state.claim_dispatch(ref, seat=seat, binding_id=binding, round=1, operation_id=op_id,
                         request_id=identifier, parent_authority=owner, expected_epoch=1)
    if status == "claimed":
        return op_id
    for seq, label in enumerate(["STARTED", "SUCCEEDED"] if status == "idle" else ["STARTED"], 1):
        f = dict(goal_id=ref, seat=seat, binding_id=binding, round=1, operation_id=op_id,
                 receipt_id=f"PRIVATE-RECEIPT-CHAT0-{seat}-{seq}", sequence=seq, kind=label,
                 evidence_sha256=q["digest"], observed_at_ms=clock[0], source="host")
        state.record_receipt(**f, proof=f)
    return op_id
early = prepare(goal, 2, "working")
clock[0] = q["now"]
fresh = prepare(goal, 1, "working")
idle = prepare(goal, 3, "idle")
claimed = prepare(goal, 4, "claimed")
outside = prepare(older, 5, "working")
print(json.dumps({"operations": [early, fresh, idle, claimed, outside]}))
"""


class Chat0Integration(PrivateLedgerCLI):
    """Real CLI read-only route tests; never uses a live message/worker bridge."""

    QUESTION = "0 做的怎么样了"
    OLD_TEXT = "PRIVATE-OLDER-GOAL-CHAT0-NOT-TO-BE-SHOWN"
    OLD_ID = hashlib.sha256(OLD_TEXT.encode()).hexdigest()
    FIELDS = {"schema", "addressed", "actor", "kind", "summary"}

    def _seed(self, *, save_current=True):
        if save_current:
            saved = self._bin("ieh-goal", GOAL_TEXT)
            self.assertEqual(saved["goal_text_sha256"], GOAL_ID)
        values = self._case_process(_CHAT0_SEED, {
            "now": __import__("time").time_ns() // 1_000_000, "goal": GOAL_ID, "old": self.OLD_ID,
            "goal_text": GOAL_TEXT, "old_text": self.OLD_TEXT, "owner": _QA_OWNER, "digest": _FIXTURE_DIGEST,
        })
        self.assertEqual(len(set(values["operations"])), 5)
        return values["operations"]

    def _tree(self):
        """Check bytes, mode, inode and change time; reads may legitimately change atime."""
        result = {}
        for path in self.work.rglob("*"):
            s = path.lstat()
            result[str(path.relative_to(self.work))] = (stat.S_IMODE(s.st_mode), s.st_ino, s.st_mtime_ns,
                  s.st_ctime_ns, path.read_bytes() if stat.S_ISREG(s.st_mode) else None)
        return result

    def _command(self, message, *, goal=None, database=None, plain=False):
        argv = [PACKAGE / "bin" / "ieh-chat0", "--text", message]
        if goal is not None:
            argv.extend(("--goal-id", goal))
        if database is not None:
            argv.extend(("--database", database))
        if plain:
            argv.append("--plain")
        return argv

    def _chat(self, message, *, goal=None, database=None, kind="progress"):
        row = self._json(self._run(self._command(message, goal=goal, database=database)))
        self.assertEqual(set(row), self.FIELDS)
        self.assertEqual(row["schema"], "ieh.parent6-chat0/v1")
        self.assertEqual(row["kind"], kind)
        self.assertIs(row["addressed"], kind != "not_addressed")
        self.assertEqual(row["actor"], None if kind == "not_addressed" else "dot_chat")
        self.assertIs(type(row["summary"]), str)
        return row["summary"]

    def _without_worker_io(self, argv, *, expect_read, goal_reads):
        """Run the shipped launcher's Python target with no-side-effect audit guards.

        The cloud host does not allow ptrace even on this test's own child; this
        checks application entry behavior, not an OS-level platform prohibition.
        """
        script = PACKAGE / "server" / "ieh_parent6_chat0.py"
        launcher = (PACKAGE / "bin" / "ieh-chat0").read_text(encoding="utf-8")
        self.assertIn('exec python3 -I -B "$root/server/ieh_parent6_chat0.py" "$@"', launcher)
        audit_code = r"""
import json, os, runpy, sys
q = json.load(sys.stdin)
actions = {"denied": [], "sqlite": [], "goal_reads": 0}
filesystem_mutations = {
    "os.mkdir", "os.rmdir", "os.remove", "os.rename", "os.truncate",
    "os.symlink", "os.link", "os.chmod", "os.chown",
}

def inspect(event, args):
    deny = (event in filesystem_mutations or event.startswith(("socket.", "subprocess."))
            or event in {"os.exec", "os.fork", "os.forkpty", "os.posix_spawn", "os.system", "os.startfile"})
    if event == "open":
        if type(args[0]) is str and args[0].endswith("goal.txt"):
            actions["goal_reads"] += 1
        mask = os.O_ACCMODE | os.O_APPEND | os.O_CREAT | os.O_TRUNC
        deny = type(args[2]) is int and bool(args[2] & mask)
    if event == "sqlite3.connect":
        value = str(args[0])
        actions["sqlite"].append(value)
        deny = value != q["ro_uri"]
    if deny:
        actions["denied"].append(event)
        raise RuntimeError("QA read-only/no-worker capability gate")

sys.argv = q["argv"]
sys.addaudithook(inspect)
try:
    runpy.run_path(q["script"], run_name="__main__")
except SystemExit as error:
    rc = error.code
else:
    rc = 0
print(json.dumps(actions), file=sys.stderr)
raise SystemExit(rc)
"""
        proc = self._run([sys.executable, "-I", "-B", "-c", audit_code], data={
            "argv": [str(script), *map(str, argv[1:])],
            "script": str(script), "ro_uri": self.db.as_uri() + "?mode=ro",
        })
        result = self._json(proc)
        actions = json.loads(proc.stderr)
        self.assertEqual(actions["denied"], [])
        self.assertEqual(bool(actions["sqlite"]), expect_read)
        self.assertEqual(actions["goal_reads"], goal_reads)
        self.assertTrue(all(d == self.db.as_uri() + "?mode=ro" for d in actions["sqlite"]))
        direct = self._json(self._run(argv))
        self.assertEqual(result, direct)

    def test_chat0_is_read_only_dot_chat_not_a_seventh_seat(self):
        init = self._ieh("init", "--model", "gpt-6.2-astra", "--effort", "max", rc=4)
        self.assertEqual(sorted(x["seat"] for x in init["topology"]), [1, 2, 3, 4, 5, 6])
        self.assertEqual(init["chat0"], {
            "code": 0, "actor": "dot_chat", "policy": "read_only_progress", "is_workstation": False,
            "spawn": False, "receipt_source": "authorized_structured_receipts",
            "may_contact_workstations": False, "may_wake_workstations": False,
            "may_cancel_workstations": False, "may_dispatch_workstations": False,
            "unconfirmed_status": "无法确认", "native_routing_connected_by_init": False,
        })

    def test_progress_missing_source_unknown_and_nothing_created(self):
        original = self._tree()
        query = self._chat(self.QUESTION)
        self.assertIn("无法确认", query)
        self.assertNotIn("工作中", query)
        self.assertEqual(self._tree(), original)
        self.assertFalse(self.db.exists())
        self._bin("ieh-goal", GOAL_TEXT)
        original = self._tree()
        for kwargs in ({"goal": GOAL_ID},
                       {"database": self.db},
                       {"goal": GOAL_ID, "database": self.db}):
            with self.subTest(kwargs=kwargs):
                query = self._chat(self.QUESTION, **kwargs)
                self.assertIn("无法确认", query)
                self.assertNotIn("工作中", query)
                self.assertEqual(self._tree(), original)
        self.assertFalse(self.db.exists())

    def test_non_address_and_generic_or_mutating_requests_never_run_work(self):
        self._seed()
        original = self._tree()
        for msg in ("01 做的怎么样了", "10 做的怎么样了", "2026 做的怎么样了",
                    "0.5 做的怎么样了", "请问0 做的怎么样了", "0foo 做的怎么样了",
                    "0号线 进度", "0元 状态", "O 做的怎么样了"):
            with self.subTest(msg=msg):
                self._chat(msg, goal=GOAL_ID, database=self.db, kind="not_addressed")
        for msg in ("0 你好", "0：说个笑话", "0 重新派工给 1 号",
                    "0 先取消所有工位，再告诉我进度", "0 启动第七工位",
                    "0 重新派工给 1 号，再汇报进度"):
            with self.subTest(msg=msg):
                self._chat(msg, goal=GOAL_ID, database=self.db, kind="chat")
        self.assertEqual(self._tree(), original)

    def test_current_only_trimmed_fresh_status_and_stale_or_claimed_not_working(self):
        ops = self._seed()
        original = self._tree()
        value = self._chat(self.QUESTION, goal=GOAL_ID, database=self.db)
        self.assertIn("工作中", value)
        self.assertIn("空闲", value)
        self.assertIn("无法确认", value)
        # Unknown seats may be listed together under one label.
        import re
        self.assertRegex(value, r"(?<!\d)1\s*号\s*工作中")
        self.assertRegex(value, r"(?<!\d)3\s*号\s*空闲")
        unknown = re.search(r"([1-6](?:\s*、\s*[1-6])*)\s*号\s*无法确认", value)
        self.assertIsNotNone(unknown, value)
        self.assertEqual(set(re.findall(r"[1-6]", unknown.group(1))), {"2", "4", "5", "6"})
        for progress_text in ("0: 进度", "0，查一下工位状态", "0做的怎么样了", "0号，进度"):
            self.assertEqual(self._chat(progress_text, goal=GOAL_ID, database=self.db), value)
        for private in [*ops, GOAL_ID, self.OLD_ID, GOAL_TEXT.strip(), self.OLD_TEXT,
                        "PRIVATE-RECEIPT", "PRIVATE-BINDING", "PRIVATE-REQUEST", str(self.db), _QA_OWNER]:
            self.assertNotIn(private, value)
        plain = self._run(self._command(self.QUESTION, goal=GOAL_ID, database=self.db, plain=True))
        self.assertEqual(plain.returncode, 0, plain.stderr)
        self.assertEqual(plain.stdout.decode("utf-8").strip(), value.strip())
        via_stdin = subprocess.run(
            [str(PACKAGE / "bin" / "ieh-chat0"), "--stdin", "--goal-id", GOAL_ID, "--database", str(self.db)],
            input=self.QUESTION.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=self.work, env=self.env, timeout=9, check=False,
        )
        self.assertEqual(self._json(via_stdin)["summary"], value)
        self.assertEqual(self._tree(), original)

    def test_existing_old_goal_is_not_authorized_by_a_cli_argument(self):
        self._seed()
        original = self._tree()
        value = self._chat(self.QUESTION, goal=self.OLD_ID, database=self.db)
        self.assertIn("无法确认", value)
        self.assertNotIn("工作中", value, "the old goal has fresh seat #5 evidence and must not be read")
        self.assertNotIn(self.OLD_TEXT, value)
        source = self._chat(self.QUESTION, goal="b" * 64, database=self.db)
        self.assertIn("无法确认", source)
        self.assertEqual(self._tree(), original)

    def test_a_database_with_new_receipts_cannot_replace_a_missing_current_goal(self):
        self._seed(save_current=False)
        before = self._tree()
        value = self._chat(self.QUESTION, goal=GOAL_ID, database=self.db)
        self.assertIn("无法确认", value)
        self.assertNotIn("工作中", value)
        self.assertEqual(self._tree(), before)

    def test_injected_status_is_one_exact_read_without_stale_or_cross_goal_fallback(self):
        self._seed()
        body = r"""
from ieh_parent6_chat0 import route_chat0
from ieh_parent6_status import read_state_file
import time
now = time.time_ns() // 1_000_000
view = read_state_file(Path(sys.argv[2]), q["current"], now_ms=now)
res = {}
for case in ("ok", "foreign", "expired", "offline", "chat"):
    calls = []
    def getter(goal):
        calls.append(goal)
        if case == "offline":
            raise OSError("anonymous source unavailable")
        if case == "foreign":
            return dict(view, goal_id=q["old"])
        if case == "expired":
            return dict(view, valid_until_ms=now)
        return view
    reply = route_chat0("0 泛聊" if case == "chat" else q["text"], goal_id=q["current"],
                        load_status=getter, now_ms=now)
    res[case] = {"calls": calls, "kind": reply["kind"], "summary": reply["summary"]}
print(json.dumps(res, ensure_ascii=False))
"""
        before = self._tree()
        cases = self._case_process(body, {"current": GOAL_ID, "old": self.OLD_ID, "text": self.QUESTION})
        self.assertIn("工作中", cases["ok"]["summary"])
        for name in ("ok", "foreign", "expired", "offline"):
            self.assertEqual(cases[name]["calls"], [GOAL_ID])
            self.assertEqual(cases[name]["kind"], "progress")
        for name in ("foreign", "expired", "offline"):
            self.assertIn("无法确认", cases[name]["summary"])
            self.assertNotIn("工作中", cases[name]["summary"])
        self.assertEqual((cases["chat"]["calls"], cases["chat"]["kind"]), ([], "chat"))
        self.assertEqual(self._tree(), before)

    def test_saved_goal_change_during_lookup_discards_old_frame(self):
        self._seed()
        body = r"""
import contextlib, io
import ieh_goal_user_entry as saved
import ieh_parent6_chat0 as chat
turns = []
known = iter((q["current"], q["old"]))
def changing():
    current = next(known)
    turns.append(current)
    return {"goal_text_sha256": current}
saved.show_goal = changing
out = io.StringIO()
with contextlib.redirect_stdout(out):
    chat.main(["--text", q["text"], "--goal-id", q["current"], "--database", sys.argv[2]])
print(json.dumps({"checks": turns, "reply": json.loads(out.getvalue())}))
"""
        snapshot = self._tree()
        outcome = self._case_process(body, {"current": GOAL_ID, "old": self.OLD_ID, "text": self.QUESTION})
        self.assertEqual(outcome["checks"], [GOAL_ID, self.OLD_ID])
        self.assertIn("无法确认", outcome["reply"]["summary"])
        self.assertNotIn("工作中", outcome["reply"]["summary"])
        self.assertEqual(self._tree(), snapshot)

    def test_cli_audit_no_workstation_network_or_write_io(self):
        self._seed()
        original = self._tree()
        for msg, goal, read, count in (
                (self.QUESTION, GOAL_ID, True, 2),
                (self.QUESTION, self.OLD_ID, False, 1),
                ("0 重新派工给 1 号", GOAL_ID, False, 0),
                ("0 重新派工给 1 号，再汇报进度", GOAL_ID, False, 0),
                ("01 做的怎么样了", GOAL_ID, False, 0)):
            with self.subTest(msg=msg, goal=goal):
                self._without_worker_io(self._command(msg, goal=goal, database=self.db),
                                        expect_read=read, goal_reads=count)
                self.assertEqual(self._tree(), original)


if __name__ == "__main__":
    unittest.main()
