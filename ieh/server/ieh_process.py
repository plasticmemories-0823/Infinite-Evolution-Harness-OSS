"""Bounded cancellable local process used by fixed IEH witnesses."""
from __future__ import annotations
import os
from pathlib import Path
import selectors
import signal
import subprocess
from tempfile import TemporaryDirectory
import time
from ieh_support import IEHError

_MAX_CHILD = 384 * 1024


def run_child(argv, data, state, guard, *, timeout=40, limit=_MAX_CHILD, own_group=True):
    """Restricted local control. Never returns untrusted commands, paths, stdout, or stderr as diagnostics."""
    guard()
    try:
        with TemporaryDirectory(prefix="ieh-run-", dir=state.root) as temp:
            home = Path(temp)
            # Previous tasks, secrets, HOME, credentials, and descriptors are not inherited.
            env = {"PATH": "/usr/bin:/bin", "HOME": temp, "XDG_CONFIG_HOME": temp, "XDG_CACHE_HOME": temp,
                   "XDG_DATA_HOME": temp, "TMPDIR": temp, "LC_ALL": "C"}
            input_file = home / "ieh-stdin.json"
            input_file.write_bytes(data)
            with input_file.open("rb") as inp:
                proc = subprocess.Popen(argv, stdin=inp, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        env=env, cwd=home, start_new_session=own_group, close_fds=True)
            try:
                out = bytearray()
                expires = time.monotonic() + timeout
                with selectors.DefaultSelector() as selector:
                    selector.register(proc.stdout, selectors.EVENT_READ)
                    while True:
                        guard()
                        remaining = expires - time.monotonic()
                        if remaining <= 0:
                            raise IEHError("evaluation_timeout")
                        events = selector.select(timeout=min(remaining, 0.08))
                        if not events:
                            continue
                        portion = os.read(proc.stdout.fileno(), 8192)
                        if not portion:
                            break
                        out.extend(portion)
                        if len(out) > limit:
                            raise IEHError("evaluation_unavailable")
                while proc.poll() is None:
                    guard()
                    if time.monotonic() >= expires:
                        raise IEHError("evaluation_timeout")
                    time.sleep(0.04)
                guard()
                if proc.returncode:
                    raise IEHError("evaluation_failed")
                return bytes(out)
            finally:
                proc.stdout.close()
                try:
                    if own_group:
                        os.killpg(proc.pid, signal.SIGKILL)
                    elif proc.poll() is None:
                        proc.kill()
                except ProcessLookupError:
                    pass
                proc.wait(timeout=3)
    except (OSError, subprocess.SubprocessError):
        raise IEHError("boundary_unavailable") from None
