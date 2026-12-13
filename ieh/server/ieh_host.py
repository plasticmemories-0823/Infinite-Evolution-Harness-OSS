"""Finite local foreground host transport; not a service or Dot wake integration."""
from __future__ import annotations

import fcntl
import os
import re
import stat
import subprocess
from tempfile import TemporaryDirectory
import time

from ieh_goal import _home as goal_home, _lock, _read, _stop_group, _write_once
from ieh_modes import ModeError
from ieh_support import ROOT, IEHError, dirname_safe


_POLL = 0.04
_WAIT = {"paused", "waiting_input", "waiting_approval", "training_in_flight"}
_END = {"off", "target_ended", "revoked", "expired", "start_limit"}


def _format(view, **extra):
    return {"status": view["status"], "starts": view["starts"], **extra}


def _home(state, grant_id, create=False):
    if type(grant_id) is not str or not re.fullmatch(r"[0-9a-f]{48}", grant_id):
        raise IEHError("host_journal_invalid")
    parent = state.root / "ieh-host-evidence"
    target = parent / ("ieh-grant-" + grant_id)
    for item in (parent, target):
        if create:
            item.mkdir(mode=0o700, exist_ok=True)
        if not dirname_safe(item):
            if not create and not item.exists() and not item.is_symlink():
                return None
            raise IEHError("host_journal_invalid")
    return target


def _record(stage, number):
    return "ieh-host-start-%02d-%s.json" % (number, stage)


def host_evidence(state):
    view = state.host_status()
    data = {"grant": view, "launch_records": [], "exit_records": [],
            "host_transport": "bounded_local_foreground", "dot_host_connected": False}
    if view["grant_id"] is None:
        return data
    home = _home(state, view["grant_id"])
    if home is not None:
        for i in range(1, view["starts"] + 1):
            for stage, column in (("launch", "launch_records"), ("exit", "exit_records")):
                receipt = _read(home, _record(stage, i))
                if receipt is not None:
                    data[column].append(receipt)
    return data


def _runner_free(state, generation):
    """Do not spend a start while an older authorized goal process holds a lock."""
    home = goal_home(state, generation, False)
    if home is None:
        return True
    for label in ("ieh-goal-run.lock", "ieh-goal-worker.lock"):
        try:
            fd = os.open(home / label, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
        except FileNotFoundError:
            continue
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or info.st_mode & 0o077 or info.st_nlink != 1):
                raise IEHError("host_journal_invalid")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
        finally:
            os.close(fd)
    return True


def dry_run(state):
    view = state.host_status()
    status = view["status"]
    if status == "armed":
        action = "launch_once" if _runner_free(state, view["goal_generation"]) else "wait"
    elif status in _WAIT:
        action = "wait"
    else:
        action = "none"
    return _format(view, action=action, launched=False, dry_run=True, dot_host_connected=False)


def _launch(state, home, grant_id, generation, number):
    initial = state.status()["goal"]
    if not initial or initial["goal_generation"] != generation:
        raise IEHError("host_authority_unavailable")
    starting_checks = initial["checks"]
    rd, wr = os.pipe2(os.O_CLOEXEC)
    proc = None
    forced = None
    returncode = None
    try:
        with TemporaryDirectory(prefix="ieh-local-host-", dir=state.root) as private:
            env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "HOME": private, "TMPDIR": private}
            try:
                state.host_validate(grant_id)
                proc = subprocess.Popen(
                    ["/usr/bin/python3", "-I", "-B", str(ROOT / "server" / "ieh_main.py"),
                     "--state", str(state.root), "_goal-hosted", generation, grant_id, str(rd), str(number)],
                    cwd=private, env=env, pass_fds=(rd,), start_new_session=True, close_fds=True,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
            except ModeError:
                forced = "host_authority_unavailable"
            except OSError:
                forced = "supervisor_launch_unavailable"
            os.close(rd)
            rd = None
            if proc is not None:
                _write_once(home, _record("launch", number),
                            {"start": number, "supervisor_pid": proc.pid, "checkpoint_before": starting_checks})
                while proc.poll() is None:
                    latest = state.host_status()
                    goal = state.status()["goal"]
                    if latest["grant_id"] != grant_id or latest["status"] in {"revoked", "expired"}:
                        forced = "host_authority_unavailable"
                    elif not goal or goal["goal_generation"] != generation or goal["status"] in {"cancelled", "expired"}:
                        forced = "target_stopped"
                    elif latest["status"] in _WAIT:
                        forced = "host_waiting_for_operator"
                    if forced:
                        # Stop outer supervision; its inherited live pipe in the
                        # worker also goes away. The grant itself is independent.
                        _stop_group(proc)
                        break
                    time.sleep(_POLL)
                returncode = proc.returncode
                if returncode is not None and returncode < 0:
                    _stop_group(proc)
    finally:
        if rd is not None:
            os.close(rd)
        os.close(wr)
        if proc is not None and proc.poll() is None:
            _stop_group(proc)
    goal = state.status()["goal"]
    finished_checks = goal["checks"] if goal and generation == goal["goal_generation"] else starting_checks
    if forced is None:
        forced = "supervisor_signalled" if returncode is not None and returncode < 0 else "supervisor_exited"
    _write_once(home, _record("exit", number), {
        "start": number, "supervisor_pid": proc.pid if proc is not None else None,
        "exit_signal": -returncode if returncode is not None and returncode < 0 else None,
        "returncode": returncode, "reason": forced, "checkpoint_after": finished_checks,
    })


def run_host(state, *, once=False):
    view = state.host_status()
    if view["status"] in _END or (once and view["status"] in _WAIT):
        return _format(view)
    grant_id = view["grant_id"]
    generation = view["goal_generation"]
    home = _home(state, grant_id, True)
    try:
        own = _lock(home, "ieh-host-run.lock")
    except BlockingIOError:
        return _format(state.host_status(), local_host_already_running=True)
    try:
        while True:
            view = state.host_status()
            if view["grant_id"] != grant_id:
                return _format(view, old_grant_stopped=True)
            if view["status"] in _END:
                return _format(view)
            if view["status"] in _WAIT or not _runner_free(state, generation):
                if once:
                    return _format(view, deferred=True)
                time.sleep(_POLL)
                continue
            try:
                number = state.host_reserve(grant_id)
            except ModeError:
                # An operator or clock may win the race after the read view.
                latest = state.host_status()
                if latest == view:
                    raise IEHError("host_authority_unavailable") from None
                continue
            _launch(state, home, grant_id, generation, number)
            if once:
                return _format(state.host_status())
            wait = time.monotonic() + 0.10 * (2 ** (number - 1))
            while time.monotonic() < wait:
                current = state.host_status()
                if current["grant_id"] != grant_id or current["status"] in _END:
                    break
                time.sleep(_POLL)
    finally:
        os.close(own)
