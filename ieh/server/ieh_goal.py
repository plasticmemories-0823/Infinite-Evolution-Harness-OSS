"""Durable local goal lifecycle, leased workers, and evidence-backed recovery."""
from __future__ import annotations

import fcntl
import base64
import os
from pathlib import Path
import re
import select
import signal
import stat
import subprocess
from tempfile import TemporaryDirectory
import time

from ieh_modes import ModeError
from ieh_support import ROOT, EDGE_IDS, IEHError, canonical, dirname_safe, loads, read, sha
from ieh_process import run_child
import ieh_task_registry as registry
import ieh_edge as edge


_ATTEMPTS_PER_STALLED_TURN = 3
_STAGES = 3
_SHORT_IDLE = 0.04
# A leased worker observes an idle boundary before running its first action.
# This is also an opportunity for pending input/approval to revoke the lease.
_IDLE_BEFORE_EXECUTE = 0.22
_OPERATOR_STOPS = {"goal_stopped", "user_action_pending", "local_work_pending",
                   "supervisor_unavailable", "host_authority_unavailable", "turn_authority_unavailable"}


def _snapshot(state, generation):
    status = state.status()
    goal = status["goal"]
    if not goal or goal["goal_generation"] != generation:
        raise IEHError("goal_stopped")
    return goal, status["training"]["in_flight"]


def _live_pipe(fd, reason):
    try:
        if type(fd) is not int or fd < 3 or not stat.S_ISFIFO(os.fstat(fd).st_mode):
            raise IEHError(reason)
        if select.select([fd], [], [], 0)[0]:
            raise IEHError(reason)
    except (OSError, ValueError):
        raise IEHError(reason) from None


def _host_authority(state, host_id, host_lease, host_start, *, terminal=False):
    if host_id is None and host_lease is None and host_start is None:
        return
    _live_pipe(host_lease, "host_authority_unavailable")
    if type(host_start) is not int or host_start < 1:
        raise IEHError("host_authority_unavailable")
    try:
        state.host_validate(host_id, terminal=terminal, start=host_start)
    except ModeError:
        raise IEHError("host_authority_unavailable") from None


def _turn_authority(state, request_id, *, terminal=False):
    if request_id is not None:
        try:
            state.turn_validate(request_id, terminal=terminal)
        except ModeError:
            raise IEHError("turn_authority_unavailable") from None


def _guard(state, generation, epoch, lease_fd=None, *, terminal=False, host_id=None, host_lease=None, host_start=None,
           turn_request=None):
    if lease_fd is not None:
        _live_pipe(lease_fd, "supervisor_unavailable")
    view, busy = _snapshot(state, generation)
    allowed = ("running", "budget_limited") if terminal else ("running",)
    if view["status"] not in allowed:
        raise IEHError("goal_stopped")
    if view["user_gate"] != "clear" or view["gate_epoch"] != epoch:
        raise IEHError("user_action_pending")
    if busy:
        raise IEHError("local_work_pending")
    _host_authority(state, host_id, host_lease, host_start, terminal=terminal)
    _turn_authority(state, turn_request, terminal=terminal)
    return view


def _write_once(home, filename, value):
    payload = canonical(value) + b"\n"
    if len(payload) > 4096:
        raise IEHError("goal_journal_invalid")
    dest = home / filename
    with TemporaryDirectory(prefix="ieh-goal-write-", dir=home) as stage:
        path = Path(stage) / "ieh-atomic-record"
        with path.open("xb") as out:
            out.write(payload)
            out.flush()
            os.fsync(out.fileno())
        try:
            os.link(path, dest, follow_symlinks=False)
        except FileExistsError:
            if read(dest, 4096, "goal_journal_invalid", private=True) != payload:
                raise IEHError("goal_journal_conflict") from None
    fd = os.open(home, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _home(state, generation, create):
    if type(generation) is not str or re.fullmatch(r"[0-9a-f]{24}", generation) is None:
        raise IEHError("goal_journal_invalid")
    parent = state.root / "ieh-goal-evidence"
    result = parent / ("ieh-goal-" + generation)
    if create:
        parent.mkdir(mode=0o700, exist_ok=True)
    if not dirname_safe(parent):
        if not create and not parent.exists():
            return None
        raise IEHError("goal_journal_invalid")
    if create:
        result.mkdir(mode=0o700, exist_ok=True)
    if not dirname_safe(result):
        if not create and not result.exists():
            return None
        raise IEHError("goal_journal_invalid")
    return result


def _lock(home, name):
    fd = os.open(home / name, os.O_NOFOLLOW | os.O_CLOEXEC | os.O_CREAT | os.O_RDWR, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077 or info.st_nlink != 1:
            raise IEHError("goal_journal_invalid")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except BaseException:
        os.close(fd)
        raise


def _turn_name(index, kind, attempt=None):
    return "ieh-turn-%02d%s-%s.json" % (index, "" if attempt is None else "-attempt-%d" % attempt, kind)


def _read(home, name):
    path = home / name
    if not path.exists() and not path.is_symlink():
        return None
    return loads(read(path, 4096, "goal_journal_invalid", private=True), 4096, "goal_journal_invalid")


def _gap(guard, delay):
    expires = time.monotonic() + delay
    while time.monotonic() < expires:
        guard()
        time.sleep(0.02)
    guard()


def _approved_record(home, task, policy, index):
    previous = _read(home, _turn_name(index, "evidence"))
    if previous is None:
        return None
    if previous.get("turn") != index or previous.get("task") != task.slug or previous.get("policy_sha256") != policy:
        raise IEHError("goal_policy_changed")
    return registry.evidence(task, index, previous.get("observation"))


def leased_worker(state, generation, epoch, lease_fd, index, attempt, host_id=None, host_lease=None, host_start=None,
                  turn_request=None):
    """Execute exactly one registered turn. It cannot open a goal or an outside task."""
    if not 1 <= index <= _STAGES or not 1 <= attempt <= _ATTEMPTS_PER_STALLED_TURN:
        raise IEHError("goal_worker_scope_invalid")

    def guard():
        return _guard(state, generation, epoch, lease_fd, host_id=host_id, host_lease=host_lease,
                      host_start=host_start, turn_request=turn_request)

    view = guard()
    if index != view["checks"] + 1:
        raise IEHError("goal_checkpoint_changed")
    home = _home(state, generation, False)
    if home is None:
        raise IEHError("goal_worker_scope_invalid")
    try:
        lock = _lock(home, "ieh-goal-worker.lock")
    except BlockingIOError:
        raise IEHError("local_work_pending") from None
    try:
        view = guard()
        if index != view["checks"] + 1:
            raise IEHError("goal_checkpoint_changed")
        task, policy = registry.load(view["track"])
        phase, method = task.phase(index)
        seen = _approved_record(home, task, policy, index)
        reused = seen is not None
        if seen is None:
            _write_once(home, _turn_name(index, "intent", attempt),
                        {"turn": index, "attempt": attempt, "task": task.slug, "phase": phase, "method": method,
                         "policy_sha256": policy, "worker_pid": os.getpid(), "gate_epoch": epoch,
                         "checkpoint": "before_actual_process",
                         **({"observed_started_utc_ms": time.time_ns() // 1_000_000} if task.slug in EDGE_IDS else {})})
            _gap(guard, _IDLE_BEFORE_EXECUTE)
            executor, verifier = task.commands(index)
            frozen_edge = edge.snapshot(state, task.slug, index) if task.slug in EDGE_IDS else None
            exec_in = canonical(frozen_edge) if frozen_edge else b""
            work_began = time.monotonic_ns()
            observed = run_child(executor, exec_in, state, guard, timeout=6, limit=65536, own_group=False)
            check_in = observed if not frozen_edge else canonical({
                "snapshot_b64": base64.b64encode(exec_in).decode("ascii"),
                "exec_b64": base64.b64encode(observed).decode("ascii"),
            })
            independently_checked = run_child(verifier, check_in, state, guard,
                                              timeout=20 if task.slug in ("ieh-edge-seat3-help", "ieh-edge-seat5-data") else 6,
                                              limit=4096, own_group=False)
            seen = registry.evidence(task, index, loads(independently_checked, 4096, "goal_evidence_invalid"))
            if registry.load(task.slug)[1] != policy:
                raise IEHError("goal_policy_changed")
            guard()
            _write_once(home, _turn_name(index, "evidence"),
                        {"turn": index, "task": task.slug, "policy_sha256": policy, "attempt": attempt,
                         "worker_pid": os.getpid(), "checkpoint": "after_independent_verification",
                         "executor_output_sha256": sha(observed), "observation": seen,
                         **({"source_commit": frozen_edge["commit"], "snapshot_sha256": sha(exec_in),
                             "verified_at_utc_ms": time.time_ns() // 1_000_000,
                             "evaluation_work_ms": (time.monotonic_ns() - work_began) // 1_000_000}
                            if frozen_edge else {})})
        if (index == 1 and seen["status"] != "reject") or (index != 1 and seen["status"] != "pass"):
            raise IEHError("goal_verification_failed")
        guard()
        snapshot = state.checkpoint(phase + "-" + seen["status"], generation, epoch, host_id=host_id, host_start=host_start,
                                    turn_request=turn_request, observation_sha256=seen["observation_sha256"])
        if index == _STAGES:
            _guard(state, generation, epoch, lease_fd, terminal=True, host_id=host_id, host_lease=host_lease,
                   host_start=host_start, turn_request=turn_request)
            snapshot = state.goal_verdict("completed", generation, epoch, host_id=host_id, host_start=host_start,
                                          turn_request=turn_request)
        return {"status": snapshot["status"], "turn": index, "verified_record_reused": reused}
    except (IEHError, ModeError) as error:
        code = getattr(error, "code", "goal_stopped")
        if code not in _OPERATOR_STOPS:
            _write_once(home, _turn_name(index, "failure", attempt),
                        {"turn": index, "attempt": attempt, "reason": code, "worker_pid": os.getpid()})
        raise
    finally:
        os.close(lock)


def _stop_group(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait(timeout=3)


def _spawn(state, generation, epoch, track, stage, attempt, home, host_id=None, host_lease=None, host_start=None,
           turn_request=None):
    rd, wr = os.pipe2(os.O_CLOEXEC)
    proc = None
    stopped_by = None
    try:
        with TemporaryDirectory(prefix="ieh-lease-", dir=state.root) as cwd:
            env = {"PATH": "/usr/bin:/bin", "HOME": cwd, "LC_ALL": "C", "TMPDIR": cwd}
            try:
                args = ["/usr/bin/python3", "-I", "-B", str(ROOT / "server" / "ieh_main.py"),
                        "--state", str(state.root), "_goal-worker", generation, str(epoch), str(rd),
                        str(stage), str(attempt)]
                descriptors = (rd,)
                if host_id is not None:
                    _host_authority(state, host_id, host_lease, host_start)
                    args += ["--host-id", host_id, "--host-lease", str(host_lease), "--host-start", str(host_start)]
                    descriptors += (host_lease,)
                if turn_request is not None:
                    _turn_authority(state, turn_request)
                    args += ["--turn-request", turn_request]
                proc = subprocess.Popen(
                    args, cwd=cwd, env=env, pass_fds=descriptors, start_new_session=True, close_fds=True,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
            except OSError:
                raise IEHError("goal_worker_unavailable") from None
            os.close(rd)
            rd = None
            _write_once(home, _turn_name(stage, "dispatch", attempt),
                        {"turn": stage, "attempt": attempt, "track": track, "gate_epoch": epoch,
                         "worker_pid": proc.pid})
            while proc.poll() is None:
                view, busy = _snapshot(state, generation)
                if view["status"] not in {"running", "budget_limited", "completed"}:
                    stopped_by = "goal_stopped"
                elif view["user_gate"] != "clear" or view["gate_epoch"] != epoch:
                    stopped_by = "user_action_pending"
                elif busy:
                    stopped_by = "local_work_pending"
                elif host_id is not None and view["status"] != "completed":
                    try:
                        _host_authority(state, host_id, host_lease, host_start, terminal=True)
                    except IEHError:
                        stopped_by = "host_authority_unavailable"
                if turn_request is not None and view["status"] != "completed" and not stopped_by:
                    try:
                        _turn_authority(state, turn_request, terminal=True)
                    except IEHError:
                        stopped_by = "turn_authority_unavailable"
                if stopped_by:
                    _stop_group(proc)
                    break
                time.sleep(_SHORT_IDLE)
            code = proc.returncode
            if code is not None and code < 0:
                # A worker may die between executor launch and its own finally.
                # All trusted children inherit this *dedicated* worker group.
                _stop_group(proc)
            return proc.pid, code, stopped_by
    finally:
        if rd is not None:
            os.close(rd)
        os.close(wr)
        if proc is not None and proc.poll() is None:
            _stop_group(proc)


def evidence(state, *, read_only=False):
    view = state.status(read_only=read_only)["goal"]
    found = {"rounds": [], "intents": [], "failures": [], "recoveries": [], "dispatches": []}
    if not view:
        return {"goal": None, **found}
    home = _home(state, view["goal_generation"], False)
    if home is None:
        return {"goal": view, **found}
    for index in range(1, _STAGES + 1):
        item = _read(home, _turn_name(index, "evidence"))
        if item is not None:
            found["rounds"].append(item)
        for attempt in range(1, _ATTEMPTS_PER_STALLED_TURN + 1):
            for name, group in (("intent", "intents"), ("failure", "failures"), ("recovery", "recoveries"),
                                ("dispatch", "dispatches")):
                item = _read(home, _turn_name(index, name, attempt))
                if item is not None:
                    found[group].append(item)
    result = {"goal": view, **found}
    if view["track"] in EDGE_IDS:
        target = edge.edge_status(state, view["track"])
        step = view["checks"] + 1
        if view["status"] in ("running", "paused") and step <= _STAGES and not edge.ready_for(state, view["track"], step):
            target["status"] = "waiting"
            if step == 3 and target["reason"] == "frozen_candidate_admitted":
                target["reason"] = "independent_functional_witness_not_configured"
        result["edge"] = target
    return result


def hosted_supervisor(state, generation, grant_id, lease_fd, start):
    _live_pipe(lease_fd, "host_authority_unavailable")
    _snapshot(state, generation)
    state.host_claim(grant_id, start)
    return run_goal(state, host_id=grant_id, host_lease=lease_fd, host_start=start, expected_generation=generation)


def run_goal(state, *, one_turn=False, host_id=None, host_lease=None, host_start=None, expected_generation=None,
             turn_request=None):
    """Stay online for the current goal; automatically replace an abandoned worker."""
    if turn_request is not None:
        if not one_turn or host_id is not None:
            raise IEHError("turn_authority_scope_mismatch")
        _turn_authority(state, turn_request)
    initial = state.status()["goal"]
    if not initial or initial["status"] not in ("running", "budget_limited"):
        return {"status": initial["status"] if initial else "no_goal", "new_rounds": 0}
    if initial["status"] == "budget_limited" and initial["checks"] < _STAGES:
        return {"status": "budget_limited", "new_rounds": 0}
    generation = initial["goal_generation"]
    if expected_generation is not None and expected_generation != generation:
        return {"status": "host_authority_unavailable", "new_rounds": 0}
    if host_id is not None or host_lease is not None:
        _host_authority(state, host_id, host_lease, host_start, terminal=True)
    home = _home(state, generation, True)
    try:
        lock = _lock(home, "ieh-goal-run.lock")
    except BlockingIOError:
        return {"status": "local_work_pending", "new_rounds": 0}
    start_checks = initial["checks"]
    try:
        while True:
            view, busy = _snapshot(state, generation)
            steps = view["checks"] - start_checks
            if turn_request is not None and steps > 0:
                return {"status": view["status"], "new_rounds": steps}
            _turn_authority(state, turn_request)
            if view["status"] not in {"running", "budget_limited"}:
                return {"status": view["status"], "new_rounds": steps}
            if view["status"] == "budget_limited" and view["checks"] < _STAGES:
                return {"status": "budget_limited", "new_rounds": steps}
            if view["user_gate"] != "clear":
                # Hosted mode parks in the parent adapter, not another process.
                if host_id is not None or turn_request is not None:
                    return {"status": "user_action_pending", "new_rounds": steps}
                time.sleep(_SHORT_IDLE)
                continue
            _host_authority(state, host_id, host_lease, host_start, terminal=True)
            if busy:
                return {"status": "local_work_pending", "new_rounds": steps}
            epoch = view["gate_epoch"]
            task, policy = registry.load(view["track"])
            for number in range(1, view["checks"] + 1):
                saved = _approved_record(home, task, policy, number)
                if not saved or saved["status"] != ("reject" if number == 1 else "pass"):
                    raise IEHError("goal_evidence_invalid")
            if view["checks"] == _STAGES:
                proof = _approved_record(home, task, policy, _STAGES)
                if proof and proof["status"] == "pass":
                    end = state.goal_verdict("completed", generation, epoch, host_id=host_id, host_start=host_start)
                    return {"status": end["status"], "new_rounds": steps}
                raise IEHError("goal_evidence_invalid")
            if one_turn and steps > 0:
                return {"status": view["status"], "new_rounds": steps}
            stage = view["checks"] + 1
            if task.slug in EDGE_IDS and not edge.ready_for(state, task.slug, stage):
                if one_turn:
                    return {"status": "waiting", "new_rounds": steps}
                time.sleep(0.10)
                continue
            attempt = next((a for a in range(1, _ATTEMPTS_PER_STALLED_TURN + 1)
                            if _read(home, _turn_name(stage, "dispatch", a)) is None), None)
            if attempt is None:
                raise IEHError("repeated_no_progress")
            try:
                _guard(state, generation, epoch, host_id=host_id, host_lease=host_lease, host_start=host_start,
                       turn_request=turn_request)
            except IEHError as error:
                if error.code == "user_action_pending":
                    continue
                raise
            pid, code, stopped = _spawn(state, generation, epoch, task.slug, stage, attempt, home,
                                        host_id, host_lease, host_start, turn_request)
            after, _ = _snapshot(state, generation)
            if turn_request is not None:
                if after["checks"] == view["checks"]:
                    return {"status": "turn_unconfirmed", "new_rounds": steps}
                return {"status": after["status"], "new_rounds": after["checks"] - start_checks}
            failure = _read(home, _turn_name(stage, "failure", attempt))
            if after["checks"] == view["checks"] and not stopped and code == 0:
                failure = {"reason": "worker_exited_without_checkpoint"}
            if code != 0 or failure:
                elapsed_progress = after["checks"] > view["checks"]
                transition = ("preserve_completed_turn" if elapsed_progress else
                              "hold_for_operator" if stopped else "retry_from_checkpoint")
                _write_once(home, _turn_name(stage, "recovery", attempt),
                            {"turn": stage, "attempt": attempt, "worker_pid": pid,
                             "exit_signal": -code if code is not None and code < 0 else None,
                             "checkpoint_before": view["checks"], "checkpoint_after": after["checks"],
                             "action": transition})
                if failure and failure["reason"] in {"goal_verification_failed", "goal_policy_changed",
                                                     "goal_evidence_invalid", "goal_checkpoint_changed"}:
                    raise IEHError(failure["reason"])
                if not stopped and not elapsed_progress:
                    until = time.monotonic() + 0.12 * (2 ** (attempt - 1))
                    while time.monotonic() < until:
                        observed, _ = _snapshot(state, generation)
                        if observed["status"] != "running" or observed["user_gate"] != "clear":
                            break
                        time.sleep(_SHORT_IDLE)
    except (IEHError, ModeError, OSError, subprocess.SubprocessError) as error:
        code = getattr(error, "code", "goal_boundary_unavailable")
        snapshot = state.status()["goal"]
        if snapshot and snapshot["goal_generation"] == generation:
            if (snapshot["status"] == "running" and snapshot["user_gate"] == "clear"
                    and code not in _OPERATOR_STOPS and turn_request is None):
                try:
                    snapshot = state.goal_verdict("blocked", generation, snapshot["gate_epoch"],
                                                  host_id=host_id, host_start=host_start)
                except ModeError:
                    snapshot = state.status()["goal"] or snapshot
            return {"status": snapshot["status"], "reason": code,
                    "new_rounds": max(0, snapshot["checks"] - start_checks)}
        return {"status": "goal_replaced", "reason": code, "new_rounds": 0}
    finally:
        os.close(lock)
