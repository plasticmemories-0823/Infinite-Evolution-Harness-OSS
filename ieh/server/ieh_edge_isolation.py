"""IEH owner-edge reuse of the .12 Workbench private evaluator adapter.
Pinned source: c6f90c32ca0ef67ffe27300d4435095bdca8ac03; keep goal process group.

The caller verifies the exact approved snapshot and platform file hashes.
This adapter never reads a key or trust record and never falls back to host
execution. Its only output is the fixed evaluator's bounded stdout.
"""

from __future__ import annotations

import os
from pathlib import Path
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time


class IsolationError(RuntimeError):
    """The fixed evaluator could not produce a valid bounded response."""


class IsolationUnavailable(IsolationError):
    """The trusted platform or mandatory isolation could not be established."""


_FILES = ("evaluate.py", "schema.json", "policy.json", "holdout.json")
_MAX_CANDIDATE = 1024 * 1024
_MAX_SNAPSHOT_FILE = 1024 * 1024
_MAX_STDOUT = 64 * 1024
_TIMEOUT_SECONDS = 12
_NS = ("user", "mnt", "net", "pid")
_UNSHARE = Path("/usr/bin/unshare")
_STOCK_ALIAS = Path("/usr/bin/python3")
_STOCK_ROOT = Path("/usr/lib")
_LINUX_LIBRARIES = (
    "/lib64/ld-linux-x86-64.so.2",
    "/lib/x86_64-linux-gnu/libc.so.6",
    "/lib/x86_64-linux-gnu/libm.so.6",
    "/lib/x86_64-linux-gnu/libz.so.1",
    "/lib/x86_64-linux-gnu/libexpat.so.1",
    "/lib/x86_64-linux-gnu/libffi.so.8",
    "/lib/x86_64-linux-gnu/libcrypto.so.3",
    "/lib/x86_64-linux-gnu/libssl.so.3",
    "/lib/x86_64-linux-gnu/libbz2.so.1.0",
    "/lib/x86_64-linux-gnu/liblzma.so.5",
    "/lib/x86_64-linux-gnu/libsqlite3.so.0",
)
_EXTENSIONS = {
    "_bz2", "_contextvars", "_ctypes", "_decimal", "_hashlib", "_lzma",
    "_ssl", "_zoneinfo", "_sqlite3", "_socket", "mmap", "resource", "termios",
}


def _trusted(path: Path) -> Path:
    resolved = path.resolve(strict=True)
    st = resolved.stat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid not in (0, 65534) or st.st_mode & 0o022:
        raise IsolationUnavailable("Untrusted system runtime file")
    if not resolved.is_relative_to("/usr"):
        raise IsolationUnavailable("System runtime file escaped its fixed prefix")
    return resolved


def _platform():
    if sys.platform != "linux" or os.uname().machine != "x86_64":
        raise IsolationUnavailable("Requires supported stock x86-64 Linux")
    try:
        unshare = _trusted(_UNSHARE)
        python = _trusted(_STOCK_ALIAS)
        if python.parent != Path("/usr/bin") or not python.name.startswith("python3.") or not python.name[8:].isdigit():
            raise IsolationUnavailable("Unrecognized stock CPython")
        stdlib = _STOCK_ROOT / python.name
        if stdlib.is_symlink() or not stdlib.is_dir():
            raise IsolationUnavailable("Stock standard library unavailable")
        files = {"/usr/bin/python3": python}
        for name in _LINUX_LIBRARIES:
            files[name] = _trusted(Path(name))
        for src in sorted(stdlib.rglob("*.py")):
            parts = src.relative_to(stdlib).parts
            if any(p in {"dist-packages", "site-packages", "__pycache__", "test", "tests"} for p in parts):
                continue
            if src.name == "sitecustomize.py" or src.name.startswith("_sysconfigdata__"):
                continue
            if src.is_symlink() or src.resolve() != src:
                raise IsolationUnavailable("Unexpected standard library file link")
            files[str(src)] = _trusted(src)
        for src in sorted((stdlib / "lib-dynload").glob("*.so")):
            if src.name.split(".", 1)[0] in _EXTENSIONS:
                files[str(src)] = _trusted(src)
        if not all(str(stdlib / f) in files for f in ("encodings/__init__.py", "json/__init__.py", "ctypes/__init__.py")):
            raise IsolationUnavailable("Incomplete stock standard library")
        return unshare, python, files
    except (OSError, ValueError, RuntimeError) as bad:
        if isinstance(bad, IsolationUnavailable):
            raise
        raise IsolationUnavailable("Stock evaluator runtime unavailable") from None


def platform_dependencies() -> dict[str, str]:
    """Stable labels -> trusted absolute paths; only the harness hashes these."""
    unshare, python, files = _platform()
    result = {
        "namespace_launcher": str(unshare),
        "stock_cpython": str(python),
        "adapter": str(Path(__file__).resolve(strict=True)),
    }
    result.update({
        "runtime." + dest[1:].replace("/", "."): str(src) for dest, src in files.items()
        if src != python
    })
    return result


def _namespace(fd_name: str) -> str:
    return os.readlink("/proc/self/ns/" + fd_name)


def _copy_snapshot(snapshot: Path, work: Path) -> None:
    root = os.open(snapshot, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        status = os.fstat(root)
        if status.st_uid != os.getuid() or status.st_mode & 0o077 or set(os.listdir(root)) != set(_FILES):
            raise IsolationError("Evaluator snapshot must be private and exact")
        for name in _FILES:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=root)
            with os.fdopen(fd, "rb") as source:
                st = os.fstat(source.fileno())
                if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o022:
                    raise IsolationError("Evaluator snapshot must contain regular local files")
                text = source.read(_MAX_SNAPSHOT_FILE + 1)
                if not text or len(text) > _MAX_SNAPSHOT_FILE:
                    raise IsolationError("Evaluator snapshot file violates size limit")
            dst = work / name
            dst.write_bytes(text)
            dst.chmod(0o444)
    finally:
        os.close(root)


def _drop_kernel_privileges() -> None:
    import ctypes
    import errno

    lib = ctypes.CDLL(None, use_errno=True)
    for cap in range(64):
        if lib.prctl(24, cap, 0, 0, 0) != 0 and ctypes.get_errno() != errno.EINVAL:
            raise RuntimeError("Could not drop capability bounding set")

    class Header(ctypes.Structure):
        _fields_ = [("version", ctypes.c_uint32), ("pid", ctypes.c_int)]

    class Data(ctypes.Structure):
        _fields_ = [(key, ctypes.c_uint32) for key in ("effective", "permitted", "inheritable")]

    if lib.prctl(38, 1, 0, 0, 0) != 0 or lib.prctl(47, 4, 0, 0, 0) != 0:
        raise RuntimeError("Could not disable privilege gain")
    if lib.capset(ctypes.byref(Header(0x20080522, 0)), ctypes.byref((Data * 2)())) != 0:
        raise RuntimeError("Could not drop capabilities")


def _launch(root: str, ready: int, old: list[str]) -> None:
    import resource

    if os.getuid() != 0 or os.getpid() != 1 or len(old) != len(_NS):
        raise RuntimeError("Missing private UID and PID")
    if any(not before or _namespace(name) == before for name, before in zip(_NS, old)):
        raise RuntimeError("Required namespace was not established")
    os.chroot(root)
    os.chdir("/work")
    _drop_kernel_privileges()
    for name, lim in (
        (resource.RLIMIT_CORE, 0),
        (resource.RLIMIT_CPU, 6),
        (resource.RLIMIT_FSIZE, 65536),
        (resource.RLIMIT_AS, 256 * 1024 * 1024),
        (resource.RLIMIT_NOFILE, 24),
    ):
        resource.setrlimit(name, (lim, lim))
    # Mark successful sandbox setup; never pass this descriptor to the evaluator.
    os.write(ready, b"1")
    os.close(ready)
    exe = "/usr/bin/python3"
    os.execve(exe, [exe, "-I", "-S", "-B", "-X", "utf8", "/work/evaluate.py"], {})


def _kill(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        proc.kill()
    except ProcessLookupError:
        pass
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        raise IsolationError("Isolated evaluator did not stop in time") from None


def _run(argv: list[str], cwd: Path, payload, pipe: tuple[int, int]) -> bytes:
    seen = bytearray()
    output = bytearray()
    deadline = time.monotonic() + _TIMEOUT_SECONDS
    rd, wr = pipe
    try:
        proc = subprocess.Popen(argv, cwd=cwd, env={}, stdin=payload, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, start_new_session=False,
                                close_fds=True, pass_fds=(wr,))
    except OSError:
        os.close(wr)
        raise IsolationUnavailable("Could not start the private evaluator") from None
    os.close(wr)
    assert proc.stdout is not None
    try:
        with selectors.DefaultSelector() as sel:
            sel.register(rd, selectors.EVENT_READ, "ready")
            sel.register(proc.stdout, selectors.EVENT_READ, "stdout")
            while sel.get_map():
                remaining = deadline - time.monotonic()
                pairs = sel.select(max(0, remaining))
                if not pairs or remaining <= 0:
                    raise IsolationError("Isolated evaluator timed out")
                for k, _ in pairs:
                    data = os.read(k.fd, 4096)
                    if not data:
                        sel.unregister(k.fileobj)
                    elif k.data == "ready":
                        seen.extend(data)
                        if len(seen) > 1:
                            raise IsolationUnavailable("Invalid isolation handshake")
                    else:
                        if len(output) + len(data) > _MAX_STDOUT:
                            raise IsolationError("Isolated evaluator output is too large")
                        output.extend(data)
        try:
            code = proc.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            raise IsolationError("Isolated evaluator timed out") from None
        if seen != b"1":
            raise IsolationUnavailable("Mandatory evaluation namespaces or chroot unavailable")
        if code:
            raise IsolationError("Isolated evaluator failed")
        return bytes(output)
    finally:
        proc.stdout.close()
        _kill(proc)


def evaluate_snapshot(snapshot: Path, candidate: bytes) -> bytes:
    """Run only approved evaluate.py, with candidate bytes as isolated stdin."""
    if not isinstance(candidate, bytes) or len(candidate) > _MAX_CANDIDATE:
        raise IsolationError("Candidate violates evaluator input limit")
    unshare, python, files = _platform()
    try:
        old = [_namespace(name) for name in _NS]
    except OSError:
        raise IsolationUnavailable("Cannot verify parent namespace identities") from None
    try:
        with tempfile.TemporaryDirectory(prefix="ieh-edge-eval-", dir="/tmp") as td:
            top = Path(td)
            jail = top / "root"
            work = jail / "work"
            work.mkdir(parents=True)
            _copy_snapshot(Path(snapshot), work)
            for dest, src in files.items():
                path = jail / dest[1:]
                path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, path)
                path.chmod(0o555 if src == python or dest.startswith("/lib64/ld-linux") else 0o444)
            payload_path = top / "stdin"
            payload_path.write_bytes(candidate)
            adapter = Path(__file__).resolve(strict=True)
            with payload_path.open("rb") as payload:
                rd, wr = os.pipe()
                try:
                    argv = [str(unshare), "--user", "--map-root-user", "--mount",
                            "--propagation", "private", "--net", "--pid", "--fork", "--kill-child",
                            str(python), "-I", "-S", "-B", str(adapter), "--launch",
                            str(jail), str(wr), *old]
                    return _run(argv, top, payload, (rd, wr))
                finally:
                    os.close(rd)
    except OSError:
        raise IsolationError("Could not prepare the private evaluator") from None


if __name__ == "__main__":
    if len(sys.argv) != 8 or sys.argv[1] != "--launch":
        sys.exit(125)
    try:
        _launch(sys.argv[2], int(sys.argv[3]), sys.argv[4:])
    except Exception:
        sys.exit(125)
