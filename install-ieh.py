#!/usr/bin/python3 -IBS
"""Install a trusted Linux checkout into a dedicated prefix, then prepare (not spawn) a team.

Verify the installer against a trusted source *before* invoking it. Use an
independently obtained GitHub commit, or an independently trusted manifest pin.
No network, global shell changes, account credentials or user goals are needed.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
from contextlib import contextmanager

BASE = Path(__file__).resolve().parent
SOURCE = BASE / "ieh"
MANIFEST = "EXTERNAL-BUNDLE-MANIFEST.json"
# The verifier is reviewed separately. Feed these *exact* bytes to isolated
# Python, not a second lookup of a program or module in the candidate tree.
CHECKER = "65c86ccacad88d6533c7129191b13a4ad2df46318330aefef3209e699f676bdf"
SHA = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}")
FLAGS = os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
DIR = os.O_RDONLY | os.O_DIRECTORY | FLAGS
CHILD_ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "GIT_CONFIG_NOSYSTEM": "1",
             "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_NO_REPLACE_OBJECTS": "1",
             "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": ""}
INFO = {"installation_schema": "ieh.dot-install/v1", "guide": "ieh/docs/ieh-connect.zh-CN.md",
        "native_host_connected": False, "automatic_dispatch": False, "task_authorized": False}


class Stop(Exception):
    pass


def need(ok, why):
    if not ok:
        raise Stop(why)


class Parser(argparse.ArgumentParser):
    def error(self, _message):
        raise Stop("invalid_arguments")


class Once(argparse.Action):
    def __call__(self, parser, namespace, value, option_string=None):
        need(getattr(namespace, self.dest, None) is None, "invalid_arguments")
        setattr(namespace, self.dest, value)


def arguments(argv):
    p = Parser(description=__doc__, allow_abbrev=False)
    p.add_argument("--prefix", required=True, type=Path, action=Once, help="absolute, dedicated private directory")
    pin = p.add_mutually_exclusive_group(required=True)
    pin.add_argument("--commit", action=Once, help="exact independent Git commit; clean checkout")
    pin.add_argument("--manifest-sha256", action=Once, help="trusted source inventory pin, for non-Git use")
    p.add_argument("--model", action=Once)
    p.add_argument("--effort", action=Once)
    return p.parse_args(argv)


def read(path, limit):
    need(path.resolve(strict=True) == path, "untrusted_source")
    with os.fdopen(os.open(path, os.O_RDONLY | FLAGS), "rb") as f:
        a = os.fstat(f.fileno())
        need(stat.S_ISREG(a.st_mode) and a.st_uid == os.geteuid() and a.st_nlink == 1
             and not a.st_mode & 0o022 and 0 < a.st_size <= limit, "untrusted_source")
        b = f.read(limit + 1)
        need(len(b) == a.st_size and os.fstat(f.fileno()).st_ctime_ns == a.st_ctime_ns,
             "source_changed")
        return b


def git(*args):
    # No credential helpers, alternate repository discovery, replacements or fetch.
    need((BASE / ".git").is_dir() and not (BASE / ".git").is_symlink(), "clean_git_checkout_required")
    out = subprocess.run(["/usr/bin/git", "-C", BASE, "--no-replace-objects",
                          "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null",
                          "-c", "credential.helper=", *args], stdin=subprocess.DEVNULL,
                         capture_output=True, env=CHILD_ENV, timeout=15)
    need(out.returncode == 0, "trusted_git_object_missing")
    return out.stdout


def authenticate(args):
    if args.commit is not None:
        c = args.commit
        need(COMMIT.fullmatch(c) and git("rev-parse", "--verify", "HEAD") == (c + "\n").encode(),
             "commit_mismatch")
        need(git("cat-file", "blob", c + ":install-ieh.py") == read(BASE / "install-ieh.py", 128 * 1024),
             "installer_mismatch")
        pin = hashlib.sha256(git("cat-file", "blob", c + ":ieh/" + MANIFEST)).hexdigest()
    else:
        pin = args.manifest_sha256
        need(SHA.fullmatch(pin), "manifest_pin_required")
    checker = read(SOURCE / "server/ieh_bundle.py", 64 * 1024)
    need(hashlib.sha256(checker).hexdigest() == CHECKER, "bundle_verifier_mismatch")
    return pin, checker


def proc(cmd, payload=None):
    run = subprocess.run(cmd, input=payload if payload is not None else b"", env=CHILD_ENV,
                         capture_output=True, timeout=135, cwd="/")
    need(0 < len(run.stdout) <= 128 * 1024, "command_unconfirmed")
    result = json.loads(run.stdout)
    need(type(result) is dict, "command_unconfirmed")
    if run.returncode != 0:
        reason = result.get("reason")
        raise Stop(reason if type(reason) is str and re.fullmatch("[a-z0-9_]{2,80}", reason)
                   else "command_unconfirmed")
    return result


@contextmanager
def private_prefix(prefix, pin):
    need(prefix.anchor == "/" and len(prefix.parts) >= 3 and ".." not in prefix.parts
         and not prefix.is_relative_to(BASE) and not BASE.is_relative_to(prefix), "separate_prefix_required")
    fd = os.open("/", DIR)
    lock = None
    try:
        for i, part in enumerate(prefix.parts[1:], 2):
            if i == len(prefix.parts):
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                    os.fsync(fd)
                except FileExistsError:
                    pass
            child = os.open(part, DIR, dir_fd=fd)
            os.close(fd)
            fd = child
            info = os.fstat(fd)
            need(info.st_uid in (0, os.geteuid()) and
                 (not info.st_mode & 0o022 or info.st_mode & stat.S_ISVTX), "private_prefix_required")
        st = os.fstat(fd)
        need(st.st_uid == os.geteuid() and stat.S_IMODE(st.st_mode) == 0o700, "private_prefix_required")
        conflict = "existing_installation_conflict"

        def compatible():
            entries = set(os.listdir(fd))
            generations = {n for n in entries if re.fullmatch("ieh-next-[0-9a-f]{32}", n)}
            control = {".ieh-restarts"} & entries
            need(entries - generations - control <=
                 {"current", "releases", ".install.lock", "connection", "work", "onboarding"}, conflict)
            if generations or control:
                need(generations and control and {"current", "connection", "onboarding"} <= entries, conflict)
                for n in generations | control:
                    entry = os.stat(n, dir_fd=fd, follow_symlinks=False)
                    need(stat.S_ISDIR(entry.st_mode) and entry.st_uid == os.geteuid()
                         and stat.S_IMODE(entry.st_mode) == 0o700, conflict)
            if "current" in entries:
                cur = os.stat("current", dir_fd=fd, follow_symlinks=False)
                need(stat.S_ISLNK(cur.st_mode) and cur.st_uid == os.geteuid()
                     and os.readlink("current", dir_fd=fd) == "releases/" + pin, conflict)
            else:
                need(not entries & {"connection", "work"}, conflict)
            if "onboarding" in entries:
                state = os.stat("onboarding", dir_fd=fd, follow_symlinks=False)
                need("releases" in entries and ".install.lock" in entries and stat.S_ISDIR(state.st_mode)
                     and state.st_uid == os.geteuid() and stat.S_IMODE(state.st_mode) == 0o700, conflict)
            if "work" in entries:
                need("connection" in entries, conflict)
                work = os.stat("work", dir_fd=fd, follow_symlinks=False)
                need(stat.S_ISDIR(work.st_mode) and work.st_uid == os.geteuid()
                     and stat.S_IMODE(work.st_mode) == 0o700, conflict)
            if "releases" in entries:
                child = os.open("releases", DIR, dir_fd=fd)
                try:
                    need(set(os.listdir(child)) <= {pin} or "current" in entries, conflict)
                finally:
                    os.close(child)
            return "current" in entries

        compatible()
        lock = os.open(".install.lock", os.O_RDWR | os.O_CREAT | FLAGS, 0o600, dir_fd=fd)
        ls = os.fstat(lock)
        need(stat.S_ISREG(ls.st_mode) and ls.st_uid == os.geteuid() and ls.st_nlink == 1
             and stat.S_IMODE(ls.st_mode) == 0o600, "install_lock_invalid")
        end = time.monotonic() + 30
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                need(time.monotonic() < end, "install_busy")
                time.sleep(.05)
        yield compatible()
        need(os.path.samestat(st, prefix.stat(follow_symlinks=False))
             and os.path.samestat(ls, os.stat(".install.lock", dir_fd=fd, follow_symlinks=False))
             and compatible(), "prefix_changed")
    finally:
        if lock is not None:
            os.close(lock)
        os.close(fd)


def first_delivery(prefix, pin, existing):
    """Seed a pristine marker before the first activation, never on a retry.

    A repeat installer can observe the host ledger, not reset it. In particular
    a lost receipt or audience cannot be repaired by repeating the installer.
    """
    parent = os.open(prefix, DIR)
    try:
        if not existing:
            try:
                os.mkdir("onboarding", 0o700, dir_fd=parent)
                os.fsync(parent)
            except FileExistsError:
                pass
        fd = os.open("onboarding", DIR, dir_fd=parent)
        try:
            st = os.fstat(fd)
            need(st.st_uid == os.geteuid() and stat.S_IMODE(st.st_mode) == 0o700,
                 "onboarding_directory_invalid")
            initial = json.dumps({"first_for": pin, "directory": str(st.st_ino)},
                                 sort_keys=True).encode() + b"\n"
            if existing:
                # A crash between activate and prepare can leave a pristine
                # seed. Once a host has begun, never recreate a missing
                # connection underneath its receipts (even an empty dir).
                old = read(prefix / "onboarding/state.json", 8192)
                if old != initial:
                    scope = os.open("connection", DIR, dir_fd=parent)
                    try:
                        need("connect.json" in os.listdir(scope), "onboarding_scope_missing")
                    finally:
                        os.close(scope)
                return
            entries = os.listdir(fd)
            if not entries:
                mode = FLAGS | os.O_WRONLY | os.O_CREAT | os.O_EXCL
                with os.fdopen(os.open("state.json", mode, 0o600, dir_fd=fd), "wb") as f:
                    f.write(initial)
                    f.flush()
                    os.fsync(f.fileno())
                os.fsync(fd)
            else:
                need(entries == ["state.json"] and read(prefix / "onboarding/state.json", 512) == initial,
                     "onboarding_record_conflict")
        finally:
            os.close(fd)
    finally:
        os.close(parent)


def install(a):
    need(sys.platform == "linux" and sys.version_info >= (3, 10), "linux_python_310_required")
    need(sys.flags.isolated and sys.flags.no_site, "run_python_with_I_B_S")
    pin, verifier = authenticate(a)

    def bundle(action, *extra):
        cmd = ["/usr/bin/python3", "-I", "-S", "-B", "-", action, "--manifest-sha256", pin]
        if action in ("verify", "stage"):
            cmd += ["--source", SOURCE]
        if action != "verify":
            cmd += ["--prefix", a.prefix]
        r = proc(cmd + list(extra), verifier)
        need(r.get("schema") == "ieh.bundle-cli/v1" and r.get("action") == action
             and r.get("version") == r.get("manifest_sha256") == pin
             and r.get("native_host_verified") is False, "release_unconfirmed")
        return r

    verified = bundle("verify")
    with private_prefix(a.prefix, pin) as existing:
        if not existing:
            bundle("stage")
        first_delivery(a.prefix, pin, existing)
        if not existing:
            bundle("activate", "--expect-current", "none")
        check = bundle("status")
        need(check["status"] == "current_verified" and verified["files"] == check["files"],
             "release_unconfirmed")
        suffix = "connection"
        original = a.prefix / suffix
        if existing:
            cursor = proc([a.prefix / "releases" / pin / "ieh/bin/ieh-restart", "locate",
                           "--workspace", original])
            suffix = cursor.get("workspace_suffix")
            need(cursor.get("status") == "located" and type(suffix) is str
                 and re.fullmatch("connection|ieh-next-[0-9a-f]{32}", suffix),
                 "restart_reconciliation_required")
        command = [a.prefix / "releases" / pin / "ieh/bin/ieh-connect", "prepare",
                   "--workspace", a.prefix / suffix]
        for opt in ("model", "effort"):
            value = getattr(a, opt)
            if value is not None:
                command.extend(["--" + opt, value])
        report = proc(command)
        need(report.get("schema") == "ieh.connect/v1" and report.get("native_host_connected") is False
             and report.get("automatic_dispatch") is False and report.get("task_authorized") is False,
             "connection_unconfirmed")
        need(report.get("restart_state", "current") == "current", "restart_reconciliation_required")
        # Separate from connector next_actions: no host identity, task or
        # worker request is a precondition for a private first-use guide.
        guide = proc([a.prefix / "releases" / pin / "ieh/bin/ieh-onboard",
                      "status", "--prefix", a.prefix])
        need(guide.get("schema") == "ieh.onboarding/v1" and guide.get("manifest_sha256") == pin
             and guide.get("granted") is False and guide.get("automatic_dispatch") is False
             and guide.get("installation") == "current_verified", "onboarding_unconfirmed")
        bundle("status")
    return {**report, **INFO, "onboarding": guide, "installation": "current_verified", "manifest_sha256": pin,
            "files": check["files"], "workspace_suffix": suffix,
            "launcher_suffix": "current/ieh/bin/ieh-connect", "reused_release": existing}


def main():
    os.umask(0o077)
    try:
        report, code = install(arguments(sys.argv[1:])), 0
    except Stop as err:
        code = 2 if str(err) == "invalid_arguments" else 4
        report = dict(INFO, status="blocked", reason=str(err), next_actions=[])
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError):
        code = 4
        report = dict(INFO, status="blocked", reason="installation_unconfirmed", next_actions=[])
    print(json.dumps(report, sort_keys=True, ensure_ascii=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
