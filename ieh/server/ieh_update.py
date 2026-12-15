"""Update only the verified local IEH release selector. Never load candidate code."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import secrets
import stat
import sys
import time
from types import SimpleNamespace

import ieh_bundle as bundle

SCHEMA = "ieh.update/v1"
INFO = {"schema": SCHEMA, "connection_reset": False, "work_state_touched": False,
        "tasks_started": False, "running_processes_restarted": False,
        "native_host_connected": False, "automatic_dispatch": False, "network_used": False}
LOCK_TIME = 20
DIR = bundle.FLAGS | os.O_DIRECTORY


class Unconfirmed(ValueError):
    pass


class Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            raise argparse.ArgumentError(self, "option may be given only once")
        setattr(namespace, self.dest, values)


def parser(commands):
    update = commands.add_parser("update", allow_abbrev=False,
        help="Verify, switch or roll back only an existing local IEH code release",
        description="Use a separately trusted official manifest pin. Never reads work state or executes downloaded code.")
    sub = update.add_subparsers(dest="update_action", required=True)
    for kind in ("status", "apply", "rollback"):
        a = sub.add_parser(kind, allow_abbrev=False)
        a.add_argument("--prefix", type=Path, action=Once, help="existing installation prefix; inferred from installed IEH")
        if kind == "status":
            a.add_argument("--current-manifest-sha256", action=Once,
                           help="independent pin required for a legacy 40-character current version")
        else:
            a.add_argument("--manifest-sha256", action=Once, required=True,
                           help="the official, independently obtained 64-character raw manifest digest")
            a.add_argument("--expect-current", action=Once, required=True,
                           help="exact current release ID observed before authorizing this switch")
            a.add_argument("--expect-current-manifest-sha256", action=Once,
                           help="independent current manifest pin for a 40-character release ID")
            if kind == "apply":
                a.add_argument("--source", type=Path, action=Once, required=True,
                               help="absolute path to a separate prepared public checkout's ieh directory")
            else:
                a.add_argument("--version", action=Once, help="legacy 40-character target version; default is the pin")


def _need(ok, reason):
    bundle.check(ok, reason)


def _version(value):
    return type(value) is str and (bundle.digest(value) or bundle.COMMIT.fullmatch(value) is not None)


def _pin(version, supplied):
    _need(_version(version), "existing_verified_current_required")
    if bundle.digest(version):
        _need(supplied in (None, version), "current_manifest_sha256_mismatch")
        return version
    _need(bundle.digest(supplied), "current_manifest_sha256_required")
    return supplied


def _absolute(path):
    _need(path.anchor == "/" and len(path.parts) >= 3 and ".." not in path.parts, "absolute_private_path_required")
    return path


def _prefix(path):
    if path is not None:
        return _absolute(path)
    code = Path(__file__).resolve().parents[1]
    root = code.parent
    _need(code.name == "ieh" and _version(root.name) and root.parent.name == "releases",
          "explicit_existing_installation_prefix_required")
    return _absolute(root.parent.parent)


def _lock(fd, how):
    end = time.monotonic() + LOCK_TIME
    while True:
        try:
            fcntl.flock(fd, how | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            _need(time.monotonic() < end, "installation_busy_read_status_first")
            time.sleep(.05)


@contextmanager
def _managed(prefix, writing=False):
    # Preserve the ordinary installer lock order; the directory flock is also
    # the lock used by existing ieh-bundle writes. Never touch a state lock.
    with bundle.directory(prefix) as parent:
        lock = None
        try:
            if writing:
                try:
                    lock = os.open(".install.lock", os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                                   dir_fd=parent)
                except FileNotFoundError:
                    # Legacy installations managed solely by ieh-bundle.
                    pass
                if lock is not None:
                    before = os.fstat(lock)
                    _need(stat.S_ISREG(before.st_mode) and before.st_uid == os.geteuid()
                          and before.st_nlink == 1 and stat.S_IMODE(before.st_mode) == 0o600,
                          "install_lock_invalid")
                    _lock(lock, fcntl.LOCK_EX)
            _lock(parent, fcntl.LOCK_EX if writing else fcntl.LOCK_SH)
            _need(os.path.samestat(os.fstat(parent), prefix.stat(follow_symlinks=False)), "prefix_changed")
            if lock is not None:
                _need(os.path.samestat(os.fstat(lock), os.stat(".install.lock", dir_fd=parent,
                                                             follow_symlinks=False)), "install_lock_changed")
            yield parent
        finally:
            if lock is not None:
                os.close(lock)


def _exists(parent, name):
    try:
        os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return True


def _discard_own_temp(parent, name):
    # Only an unpredictable directory created by this invocation. Do not
    # clean orphaned/possibly active work of another invocation.
    with bundle.directory(parent, name) as fd:
        for leaf in os.listdir(fd):
            kind = os.stat(leaf, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISDIR(kind.st_mode):
                _discard_own_temp(fd, leaf)
            else:
                _need(stat.S_ISREG(kind.st_mode), "unrecognized_update_temp_entry")
                os.unlink(leaf, dir_fd=fd)
    os.rmdir(name, dir_fd=parent)
    os.fsync(parent)


def _stage_complete(releases, version, pin, tree, count):
    if _exists(releases, version):
        _need(bundle.release(releases, version, pin) == count, "release_conflict")
        return False
    name = ".ieh-update-stage-" + secrets.token_hex(16)
    os.mkdir(name, 0o700, dir_fd=releases)
    try:
        with bundle.directory(releases, name) as tmp:
            # Original verifier/materializer writes and re-reads its completion
            # receipt, but only beneath this own unpublished temporary root.
            _need(bundle.stage(tmp, version, pin, tree, count) == "staged", "stage_unconfirmed")
            with bundle.directory(tmp, "releases") as staged:
                _need(bundle.release(staged, version, pin) == count, "stage_unconfirmed")
                _need(not _exists(releases, version), "release_conflict")
                # All compatible writers share the same parent directory lock.
                # A process interruption cannot expose a partially written release.
                os.rename(version, version, src_dir_fd=staged, dst_dir_fd=releases)
                os.fsync(releases)
                os.fsync(staged)
        _need(bundle.release(releases, version, pin) == count, "stage_unconfirmed")
        return True
    finally:
        try:
            _discard_own_temp(releases, name)
        except (OSError, bundle.Denied):
            # An orphan is not a release. Never infer authorization to remove
            # it on a later run or to publish it without complete verification.
            pass


def _details(action, status, version, pin, files, **details):
    return dict(INFO, action=action, status=status, version=version, manifest_sha256=pin,
                files=files, current_verified=True, **details)


def _current(parent):
    found = bundle.current(parent)
    _need(found != "none", "existing_verified_current_required")
    return found


def execute(a):
    _need(sys.platform == "linux" and sys.version_info >= (3, 10), "linux_python_310_required")
    prefix = _prefix(a.prefix)
    action = a.update_action
    if action == "status":
        with _managed(prefix) as parent:
            version = _current(parent)
            pin = _pin(version, a.current_manifest_sha256)
            with bundle.directory(parent, "releases") as releases:
                count = bundle.release(releases, version, pin)
            return _details(action, "current_verified", version, pin, count)

    target_pin = a.manifest_sha256
    _need(bundle.digest(target_pin), "manifest_sha256_required")
    expected = a.expect_current
    expected_pin = _pin(expected, a.expect_current_manifest_sha256)
    target = (a.version or target_pin) if action == "rollback" else target_pin
    _need(_version(target) and (bundle.COMMIT.fullmatch(target) or target == target_pin), "version_or_pin_mismatch")
    if expected == target:
        _need(expected_pin == target_pin, "version_or_pin_mismatch")

    tree = count = None
    if action == "apply":
        path = _absolute(a.source)
        _need(not prefix.is_relative_to(path) and not path.is_relative_to(prefix), "separate_source_required")
        with bundle.directory(path, private=False) as source:
            tree, count = bundle.bundle(source, target_pin, "checkout")

    with _managed(prefix, writing=True) as parent:
        old = _current(parent)
        _need(old in (expected, target), "current_changed")
        with bundle.directory(parent, "releases") as releases:
            if old == target:
                files = bundle.release(releases, target, target_pin)
                _need(count in (None, files), "release_conflict")
                return _details(action, "unchanged", target, target_pin, files, previous_version=old,
                                source="pinned_local_bundle" if tree is not None else "retained_verified_bundle")
            bundle.release(releases, old, expected_pin)
            if tree is not None:
                _stage_complete(releases, target, target_pin, tree, count)
            files = bundle.release(releases, target, target_pin)
        # A thrown error in or after this block cannot be taken as proof that
        # current never moved. Only an independent status read can resolve it.
        opts = SimpleNamespace(action="activate" if action == "apply" else "rollback",
                               expect_current=old, expect_current_manifest_sha256=expected_pin)
        try:
            disposition, observed = bundle.switch(parent, opts, target, target_pin)
            _need(disposition in ("activated", "rolled_back") and observed == files, "switch_unconfirmed")
            _need(_current(parent) == target, "switch_unconfirmed")
            with bundle.directory(parent, "releases") as releases:
                _need(bundle.release(releases, target, target_pin) == files, "switch_unconfirmed")
        except (OSError, ValueError, RecursionError, KeyboardInterrupt) as exc:
            raise Unconfirmed("current_switch_unconfirmed_read_status") from exc
        return _details(action, "updated" if action == "apply" else "rolled_back", target, target_pin, files,
                        previous_version=old, previous_manifest_sha256=expected_pin,
                        source="pinned_local_bundle" if tree is not None else "retained_verified_bundle")


def report(a):
    try:
        return execute(a), 0
    except bundle.Denied as error:
        return dict(INFO, action=a.update_action, status="blocked", reason=str(error)), 4
    except (Unconfirmed, KeyboardInterrupt):
        return dict(INFO, action=a.update_action, status="reconcile_required",
                    reason="current_switch_unconfirmed_read_status"), 4
    except (ValueError, OSError, RecursionError):
        return dict(INFO, action=a.update_action, status="blocked", reason="bundle_or_filesystem_unconfirmed"), 4
