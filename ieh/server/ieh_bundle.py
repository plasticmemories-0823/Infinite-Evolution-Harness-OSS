"""Verify, stage and switch an external IEH bundle. Never import the candidate."""
import argparse
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys


MANIFEST = "EXTERNAL-BUNDLE-MANIFEST.json"
RECEIPT = "receipt.json"
SCHEMA = "ieh.private-external-release/v1"
SHA = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}")
NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,119}")
FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
MODES = {"0o600": 0o600, "0o644": 0o644, "0o700": 0o700, "0o755": 0o755}


class Denied(ValueError):
    pass


def check(condition, reason):
    if not condition:
        raise Denied(reason)


def digest(value):
    return type(value) is str and SHA.fullmatch(value) is not None


def unique(pairs):
    result = dict(pairs)
    check(len(result) == len(pairs), "duplicate_json_key")
    return result


def parse(raw):
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                     parse_constant=lambda _: check(False, "invalid_document"))
    check(type(obj) is dict, "invalid_document")
    return obj


@contextmanager
def directory(root, *parts, private=True):
    """Resolve every component relative to an already opened directory."""
    if isinstance(root, Path):
        check(root.anchor == "/" and root != Path("/") and ".." not in root.parts, "absolute_path_required")
        parts = root.parts[1:]
        fd = os.open("/", FLAGS | os.O_DIRECTORY)
    else:
        fd = os.dup(root)
    try:
        for part in parts:
            child = os.open(part, FLAGS | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        st = os.fstat(fd)
        check(st.st_uid == os.geteuid() and stat.S_IMODE(st.st_mode) in
              ((0o700,) if private else (0o700, 0o755)), "unsafe_directory")
        yield fd
    finally:
        os.close(fd)


def read(fd, name, modes, limit):
    st = os.stat(name, dir_fd=fd, follow_symlinks=False)
    check(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == os.geteuid()
          and stat.S_IMODE(st.st_mode) in modes and st.st_size <= limit, "unsafe_file_or_mode")
    with os.fdopen(os.open(name, FLAGS, dir_fd=fd), "rb") as f:
        raw = f.read(limit + 1)
        end = os.fstat(f.fileno())
        check(os.path.samestat(st, end) and st.st_size == len(raw) == end.st_size
              and st.st_ctime_ns == end.st_ctime_ns, "file_changed_during_read")
        return raw


def inventory(data):
    doc = parse(data)
    rows = doc.get("files")
    check(doc.get("schema") == "ieh.external-linux-source-bundle/v1"
          and type(rows) is list and 1 <= len(rows) <= 4096, "invalid_manifest")
    tree = {MANIFEST: (0o600, len(data), sha256(data).hexdigest())}
    total = 0
    for row in rows:
        check(type(row) is dict and set(row) == {"path", "size", "mode", "sha256"}
              and type(row["path"]) is str and type(row["size"]) is int and 0 <= row["size"] <= (16 << 20)
              and type(row["mode"]) is str and row["mode"] in MODES and digest(row["sha256"]),
              "invalid_manifest_record")
        total += row["size"]
        path = row["path"].split("/")
        check(total <= (64 << 20) and len(row["path"]) <= 512 and len(path) <= 16
              and all(NAME.fullmatch(p) for p in path), "invalid_manifest_path_or_limit")
        node = tree
        for part in path[:-1]:
            node = node.setdefault(part, {})
            check(type(node) is dict, "file_directory_collision")
        check(path[-1] not in node, "duplicate_or_reserved_path")
        node[path[-1]] = (MODES[row["mode"]], row["size"], row["sha256"])
    check(type(tree.get("bin")) is dict and type(tree["bin"].get("ieh")) is tuple
          and tree["bin"]["ieh"][0] & 0o100, "missing_bundle_launcher")
    return tree, len(rows)


def bundle(fd, pin, policy):
    """Build a bounded byte snapshot. No second source read during staging."""
    check(digest(pin), "manifest_sha256_required")
    private = policy != "checkout"
    raw = read(fd, MANIFEST, (0o600,) if private else (0o600, 0o644), 2 << 20)
    check(sha256(raw).hexdigest() == pin, "manifest_sha256_mismatch")
    tree, count = inventory(raw)

    def walk(parent, expected):
        stamp = os.fstat(parent).st_ctime_ns
        check(set(os.listdir(parent)) == set(expected), "incomplete_or_extra_entries")
        for name, value in expected.items():
            if isinstance(value, dict):
                with directory(parent, name, private=private) as child:
                    walk(child, value)
                continue
            declared, size, wanted = value
            mode = 0o700 if declared & 0o100 else 0o600
            allowed = (mode,) if private else (mode, 0o755 if mode == 0o700 else 0o644)
            if policy == "legacy" and (expected is not tree or name != MANIFEST):
                allowed = (declared,)
            data = read(parent, name, allowed, size)
            check(len(data) == size and sha256(data).hexdigest() == wanted, "file_size_or_sha256_mismatch")
            expected[name] = (mode, data)
        check(os.fstat(parent).st_ctime_ns == stamp, "directory_changed_during_read")

    walk(fd, tree)
    return tree, count


def write(fd, name, data, mode=0o600):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    with os.fdopen(os.open(name, flags, mode, dir_fd=fd), "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def materialize(fd, tree):
    for name, value in tree.items():
        if isinstance(value, dict):
            os.mkdir(name, 0o700, dir_fd=fd)
            with directory(fd, name) as child:
                materialize(child, value)
        else:
            mode, data = value
            write(fd, name, data, mode)
    os.fsync(fd)


def receipt(version, pin, count):
    return {"schema": SCHEMA, "version": version, "manifest_sha256": pin, "files": count,
            "native_host_verified": False}


def release(releases, version, pin):
    check(digest(pin) and (COMMIT.fullmatch(version) or version == pin), "version_or_pin_mismatch")
    with directory(releases, version) as root:
        check(set(os.listdir(root)) == {RECEIPT, "ieh"}, "unmanaged_release")
        record = parse(read(root, RECEIPT, (0o600,), 65536))
        legacy = "schema" not in record and COMMIT.fullmatch(version) is not None
        with directory(root, "ieh") as code:
            _, count = bundle(code, pin, "legacy" if legacy else "installed")
        if legacy:
            check(set(record) == {"commit", "tree", "files", "manifest_sha256", "checks", "native_host_verified"}
                  and record["commit"] == version and type(record["tree"]) is str and COMMIT.fullmatch(record["tree"])
                  and type(record["files"]) is int and record["files"] == count and record["manifest_sha256"] == pin
                  and type(record["checks"]) is dict and len(record["checks"]) == 6
                  and all(k.strip() and digest(v) for k, v in record["checks"].items())
                  and record["native_host_verified"] is False, "unrecognized_legacy_receipt")
        else:
            check(record == receipt(version, pin, count) and type(record["files"]) is int
                  and record["native_host_verified"] is False, "unrecognized_install_receipt")
        return count


def stage(parent, version, pin, tree, count):
    # Never make a dangling current link live as a side effect of staging.
    if current(parent) == version:
        with directory(parent, "releases") as releases:
            check(release(releases, version, pin) == count, "release_conflict")
            return "already_staged"
    try:
        os.mkdir("releases", 0o700, dir_fd=parent)
        os.fsync(parent)
    except FileExistsError:
        pass
    with directory(parent, "releases") as releases:
        try:
            # Reserve the name atomically; never clobber even an empty foreign directory.
            os.mkdir(version, 0o700, dir_fd=releases)
        except FileExistsError:
            check(release(releases, version, pin) == count, "release_conflict")
            return "already_staged"
        with directory(releases, version) as root:
            os.mkdir("ieh", 0o700, dir_fd=root)
            with directory(root, "ieh") as code:
                materialize(code, tree)
                bundle(code, pin, "installed")
            # No completion marker until all files are durable and independently reread.
            write(root, RECEIPT, json.dumps(receipt(version, pin, count), sort_keys=True).encode())
            os.fsync(root)
        os.fsync(releases)
        release(releases, version, pin)
    return "staged"


def current(parent):
    try:
        info = os.stat("current", dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return "none"
    check(stat.S_ISLNK(info.st_mode) and info.st_uid == os.geteuid() and info.st_nlink == 1,
          "unmanaged_current")
    target = os.readlink("current", dir_fd=parent)
    version = target.removeprefix("releases/")
    check(target == "releases/" + version and (digest(version) or COMMIT.fullmatch(version)),
          "unmanaged_current")
    return version


def switch(parent, args, version, pin):
    old = current(parent)
    check(old == args.expect_current, "current_changed")
    check(args.action != "rollback" or old != "none", "rollback_requires_current")
    with directory(parent, "releases") as releases:
        if old != "none":
            known = args.expect_current_manifest_sha256
            check(not COMMIT.fullmatch(old) or digest(known), "current_manifest_sha256_required")
            release(releases, old, old if known is None else known)
        else:
            check(args.expect_current_manifest_sha256 is None, "unexpected_current_manifest")
        count = release(releases, version, pin)
    check(current(parent) == old, "current_changed")
    target = "releases/" + version
    if old == version:
        return "unchanged", count
    if old == "none":
        os.symlink(target, "current", dir_fd=parent)
    else:
        temp = ".ieh-switch-" + secrets.token_hex(16)
        os.symlink(target, temp, dir_fd=parent)
        try:
            check(current(parent) == old, "current_changed")
            os.replace(temp, "current", src_dir_fd=parent, dst_dir_fd=parent)
        except BaseException:
            os.unlink(temp, dir_fd=parent)
            raise
    os.fsync(parent)
    check(current(parent) == version, "switch_unconfirmed")
    return ("rolled_back" if args.action == "rollback" else "activated"), count


def run(a):
    pin = a.manifest_sha256
    version = pin if a.version is None else a.version
    check(digest(pin) and (COMMIT.fullmatch(version) or version == pin), "version_or_pin_mismatch")
    if a.action in ("verify", "stage"):
        with directory(a.source, private=False) as source:
            tree, count = bundle(source, pin, "checkout")
        if a.action == "verify":
            return "verified", count, version
        check(a.prefix != a.source and a.prefix not in a.source.parents and a.source not in a.prefix.parents,
              "separate_prefix_required")
    with directory(a.prefix) as parent:
        fcntl.flock(parent, fcntl.LOCK_EX)
        if a.action == "stage":
            return stage(parent, version, pin, tree, count), count, version
        if a.action == "status":
            check(current(parent) == version, "current_changed")
            with directory(parent, "releases") as releases:
                return "current_verified", release(releases, version, pin), version
        status, count = switch(parent, a, version, pin)
        return status, count, version


def main():
    parser = argparse.ArgumentParser(prog="ieh-bundle", description=__doc__, allow_abbrev=False)
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("verify", "stage", "status", "activate", "rollback"):
        cmd = actions.add_parser(action, allow_abbrev=False)
        cmd.add_argument("--manifest-sha256", required=True, help="independently trusted raw manifest SHA-256")
        cmd.add_argument("--version", help="40-char commit label, otherwise defaults to manifest SHA-256")
        if action in ("verify", "stage"):
            cmd.add_argument("--source", type=Path, required=True, help="absolute path to the checkout's ieh directory")
        if action != "verify":
            cmd.add_argument("--prefix", type=Path, required=True, help="existing private 0700 directory")
        if action in ("activate", "rollback"):
            cmd.add_argument("--expect-current", required=True, help="the exact current version, or none")
            cmd.add_argument("--expect-current-manifest-sha256", help="required for 40-char current versions")
    a = parser.parse_args()
    os.umask(0o077)
    report = {"schema": "ieh.bundle-cli/v1", "action": a.action, "native_host_verified": False}
    try:
        status, count, version = run(a)
    except (ValueError, OSError, RecursionError) as err:
        reason = str(err) if isinstance(err, Denied) else "bundle_or_filesystem_unconfirmed"
        print(json.dumps(dict(report, status="unconfirmed", reason=reason)))
        return 4
    print(json.dumps(dict(report, status=status, files=count, version=version, manifest_sha256=a.manifest_sha256)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
