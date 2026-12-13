"""One local, single-revision Git worktree for an explicitly reviewed Plan.

Only the authenticated original-worker path calls materialize(). The recipe
child computes data; it has neither paths nor a Git or file-writing command.
No source checkout, source Git ref, hook, remote or project code is modified
or run. The host must select a trusted local, single-user Git checkout.
"""
from __future__ import annotations

import ast
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import unicodedata

import ieh_parent6_external as external
from ieh_plan_room_binding import clock_ms, need
from ieh_support import IEHError, exact, issha, sha, small

ACTION = "repo-replace-literal"
SCHEMA = "ieh.plan-repository/v1"
MAX_STEPS = 3
MAX_INPUT = 48 * 1024  # total bytes; input packet hex-encodes them
MAX_TREE = 32 * 1024 * 1024
MAX_ENTRIES = 4096
NAME = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,79}")
OID = re.compile(r"[a-f0-9]{40}(?:[a-f0-9]{24})?")
BRANCH = re.compile(r"ieh/plan-[0-9a-f]{32}")
EXTENSIONS = {".md", ".txt", ".json", ".py", ".js", ".mjs", ".css", ".html"}
_PRIVATE = re.compile(r"(?:^|[./_-])(?:credentials?|secrets?|tokens?|passwords?|id_rsa|private[_.-]?key)(?:[./_-]|$)", re.I)


def name_ok(name):
    return (type(name) is str and len(name) <= 88 and 1 <= len(name.split("/")) <= 8
            and all(NAME.fullmatch(p) for p in name.split("/"))
            and not _PRIVATE.search(name) and Path(name).suffix in EXTENSIONS)


def clean_steps(steps, allowed):
    need(len(steps) <= MAX_STEPS, "plan_repo_too_many_files")
    used = set()
    for step in steps:
        need(exact(step, "action", "input", "before", "after") and step["action"] == ACTION
             and name_ok(step["input"]) and step["input"] in allowed and step["input"] not in used,
             "plan_repo_one_edit_per_allowed_file_required")
        used.add(step["input"])
        # No stripping or normalisation of the literal bytes being approved.
        need(all(type(step[k]) is str and step[k].isprintable() and 1 <= len(step[k]) <= 72
                 and step[k].strip() and unicodedata.normalize("NFC", step[k]) == step[k]
                 and not any(x in step[k] for x in ('「', '」', '`'))
                 for k in ("before", "after")) and step["before"] != step["after"],
             "plan_repo_distinct_printable_literals_required")
    return [dict(s) for s in steps]


def is_plan(plan):
    return plan["steps"][0]["action"] == ACTION


def is_catalog(c):
    return type(c) is dict and c.get("schema") == SCHEMA


def _id(path):
    s = path.lstat()
    need(path.is_absolute() and path.resolve() == path and stat.S_ISDIR(s.st_mode)
         and s.st_uid == os.geteuid() and not s.st_mode & 0o022, "plan_repo_owned_directory_required")
    return [s.st_dev, s.st_ino]


def valid_catalog(c):
    return (is_catalog(c) and exact(c, "schema", "path", "origin_id", "git_id", "head", "parent",
                                   "parent_id", "branch", "allowed")
            and all(type(c[k]) is str and Path(c[k]).is_absolute() and ".." not in Path(c[k]).parts
                    for k in ("path", "parent")) and NAME.fullmatch(Path(c["path"]).name) is not None
            and all(type(c[k]) is list and len(c[k]) == 2
                    and all(type(n) is int and n >= 0 for n in c[k]) for k in ("origin_id", "git_id", "parent_id"))
            and type(c["head"]) is str and OID.fullmatch(c["head"]) is not None
            and type(c["branch"]) is str and BRANCH.fullmatch(c["branch"]) is not None
            and type(c["allowed"]) is list and 1 <= len(c["allowed"]) <= MAX_STEPS
            and all(name_ok(x) for x in c["allowed"]) and sorted(set(c["allowed"])) == c["allowed"])


def catalog(repo, head, parent, allowed):
    need(isinstance(repo, Path) and isinstance(parent, Path) and type(allowed) is list
         and all(name_ok(x) for x in allowed), "plan_repo_explicit_checkout_and_private_destination_required")
    with external.private_dir(parent):
        pass
    c = {"schema": SCHEMA, "path": str(repo), "origin_id": _id(repo), "git_id": _id(repo / ".git"),
         "head": head, "parent": str(parent), "parent_id": _id(parent),
         "branch": "ieh/plan-" + secrets.token_hex(16), "allowed": sorted(allowed)}
    need(valid_catalog(c), "plan_repo_exact_head_and_allowed_files_required")
    return c


def _git(folder, *args, data=b"", expires_ms=None):
    # No shell, inherited Git overrides, network, lazy object fetch, hooks,
    # user config, fsmonitor or pager. Source operations are plumbing only.
    cmd = ["/usr/bin/unshare", "-Urn", "--", "/usr/bin/git", "--no-pager", "--no-replace-objects",
           "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "core.autocrlf=false",
           "-c", "core.attributesFile=/dev/null", "-c", "submodule.recurse=false",
           "-c", "gc.auto=0", "-C", str(folder), *args]
    env = {"PATH": "/usr/bin:/bin", "LANG": "C", "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0",
           "GIT_ALLOW_PROTOCOL": "", "GIT_ATTR_NOSYSTEM": "1", "GIT_LITERAL_PATHSPECS": "1"}
    seconds = 6 if expires_ms is None else min(6, (expires_ms - clock_ms()) / 1000)
    need(seconds > 0, "plan_repo_edit_expired_or_changed")
    try:
        p = subprocess.run(cmd, env=env, cwd="/", input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=seconds, check=False)
    except subprocess.TimeoutExpired:
        raise IEHError("plan_repo_git_timeout_reconcile_only") from None
    need(p.returncode == 0, "plan_repo_isolated_git_unavailable_or_mismatch")
    return p.stdout


def _line(folder, *args):
    return os.fsdecode(_git(folder, *args)).removesuffix("\n")


def _root(c):
    return Path(c["parent"]) / c["branch"].split("/")[1]


def _parent(c):
    parent = Path(c["parent"])
    with external.private_dir(parent):
        need(_id(parent) == c["parent_id"], "plan_repo_destination_changed")


def _head(c, *, vacant=True):
    repo = Path(c["path"])
    need(_id(repo) == c["origin_id"] and _id(repo / ".git") == c["git_id"],
         "plan_repo_source_identity_changed")
    _parent(c)
    need(not vacant or not os.path.lexists(_root(c)), "plan_repo_destination_exists_reconcile_only")
    need(_line(repo, "rev-parse", "--verify", "HEAD^{commit}") == c["head"],
         "plan_repo_head_changed_revise_required")
    return repo


def _file(folder, name):
    path = folder / name
    need(path.resolve() == path, "plan_repo_linked_path_forbidden")
    with os.fdopen(os.open(path, os.O_RDONLY | external.FLAGS), "rb") as f:
        s = os.fstat(f.fileno())
        need(stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and s.st_uid == os.geteuid() and not s.st_mode & 0o133
             and 0 < s.st_size <= MAX_INPUT + 512, "plan_repo_regular_text_required")
        data = f.read(MAX_INPUT + 513)
        need(len(data) == s.st_size and os.fstat(f.fileno()).st_ctime_ns == s.st_ctime_ns,
             "plan_repo_input_changed")
    return data


def _tree(c):
    repo = _head(c)
    root = _line(repo, "rev-parse", "--verify", c["head"] + "^{tree}")
    need(OID.fullmatch(root), "plan_repo_invalid_tree")
    ids, files, total = {c["head"], root}, {}, 0
    lines = _git(repo, "ls-tree", "-rtzl", "--full-tree", c["head"]).split(b"\x00")
    need(1 < len(lines) <= MAX_ENTRIES + 1 and lines.pop() == b"", "plan_repo_snapshot_too_large")
    for row in lines:
        meta, name = row.split(b"\t", 1)
        mode, obj, oid, size = meta.decode("ascii").split()
        parts = name.lower().split(b"/")
        need(OID.fullmatch(oid) and not any(p in (b"", b".", b"..", b".git", b".gitattributes", b".gitmodules")
                                           for p in parts)
             and ((mode == "040000" and obj == "tree" and size == "-")
                  or (mode in ("100644", "100755") and obj == "blob" and size.isdecimal())),
             "plan_repo_unsupported_tree_entry")
        if obj == "blob":
            total += int(size)
            files[name] = (mode, oid, int(size))
        ids.add(oid)
    need(total <= MAX_TREE, "plan_repo_snapshot_too_large")
    return files, ids


def _unique_keys(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError
    return obj


def _finite(text):
    n = float(text)
    if not math.isfinite(n):
        raise ValueError
    return n


def edited(step, raw):
    old, new = step["before"].encode(), step["after"].encode()
    need(b"\x00" not in raw and raw.find(old) == raw.rfind(old) != -1, "plan_repo_unique_literal_required")
    result = raw.replace(old, new, 1)
    try:
        text = result.decode("utf-8")
        if step["input"].endswith(".py"):
            ast.parse(text)
        elif step["input"].endswith(".json"):
            json.loads(text, object_pairs_hook=_unique_keys, parse_constant=_finite, parse_float=_finite)
    except (ValueError, SyntaxError, RecursionError):
        raise IEHError("plan_repo_invalid_result_text_or_syntax") from None
    return result


def prepare(c, plan):
    """Pin exact tracked blobs AND working bytes before review and before claim."""
    need(valid_catalog(c) and is_plan(plan), "plan_repo_binding_required")
    repo = Path(c["path"])
    files, _ = _tree(c)
    pins, payload, total = {}, {}, 0
    for s in plan["steps"]:
        name = s["input"]
        entry = files.get(name.encode())
        need(name in c["allowed"] and entry and entry[0] == "100644" and entry[2] <= MAX_INPUT,
             "plan_repo_tracked_plain_file_required")
        raw = _file(repo, name)
        total += len(raw)
        need(total <= MAX_INPUT and raw == _git(repo, "cat-file", "blob", entry[1]),
             "plan_repo_dirty_or_oversized_input")
        result = edited(s, raw)
        pins[name] = {"bytes": len(raw), "sha256": sha(raw), "after_bytes": len(result), "after_sha256": sha(result)}
        payload[name] = raw.hex()
    _head(c)
    return pins, payload


def valid_pins(pins, plan):
    return (type(pins) is dict and set(pins) == {x["input"] for x in plan["steps"]}
            and all(exact(p, "bytes", "sha256", "after_bytes", "after_sha256")
                    and small(p["bytes"], 1, MAX_INPUT) and small(p["after_bytes"], 1, MAX_INPUT + 512)
                    and issha(p["sha256"]) and issha(p["after_sha256"]) and p["sha256"] != p["after_sha256"]
                    for p in pins.values()) and sum(p["bytes"] for p in pins.values()) <= MAX_INPUT)


def review_lines(c, plan):
    return [f'仅复制本机仓库 {Path(c["path"]).name} 已提交的 HEAD {c["head"]} 快照，'
            f'在私有独立 Git 工作树的新分支 {c["branch"]} 修改以下各一处字面文本：',
            *(f'{s["input"]}：「{s["before"]}」→「{s["after"]}」。' for s in plan["steps"]),
            "批准只交接，由原工位领取、启动、校验差异。仅修改隔离副本；不执行项目代码，不改源仓库，不提交、合并或推送。"]


def _import(c, root, check):
    # Build a new, self-contained *single-commit* store. No clone, copying
    # .git/config, history, alternates, source refs, remotes or hardlinks.
    _, objects = _tree(c)
    pack = _git(Path(c["path"]), "pack-objects", "--stdout", "--no-reuse-delta", "--threads=1",
                data=("\n".join(sorted(objects)) + "\n").encode("ascii"))
    need(len(pack) <= MAX_TREE + 8 * 1024 * 1024, "plan_repo_snapshot_too_large")
    check(vacant=True)
    root.mkdir(mode=0o700)
    mirror = root / "base.git"
    fmt = "sha1" if len(c["head"]) == 40 else "sha256"
    _git(root, "init", "--bare", "--template=", "--object-format=" + fmt, "--", str(mirror),
         expires_ms=check(vacant=False))
    _git(mirror, "index-pack", "--stdin", data=pack, expires_ms=check(vacant=False))
    check(vacant=False)
    (mirror / "shallow").write_text(c["head"] + "\n", encoding="ascii")
    _git(mirror, "worktree", "add", "--no-track", "-b", c["branch"], "--", str(root / "worktree"), c["head"],
         expires_ms=check(vacant=False))


def valid_evidence(a, c, pins):
    return (exact(a, "branch", "base_head", "worktree_id", "edited_files", "diff_sha256", "config_sha256")
            and a["branch"] == c["branch"] and a["base_head"] == c["head"]
            and issha(a["diff_sha256"]) and issha(a["config_sha256"]) and type(a["edited_files"]) is int
            and a["edited_files"] == len(pins) and type(a["worktree_id"]) is list
            and len(a["worktree_id"]) == 2 and all(type(n) is int and n >= 0 for n in a["worktree_id"]))


def verify(c, pins, previous=None):
    """Read back identity, branch, exact changed set, bytes and diff without refreshing the index."""
    _parent(c)
    root, branch = _root(c), c["branch"]
    wt = root / "worktree"
    identity = _id(wt)
    mirror = root / "base.git"
    admin = mirror / "worktrees" / "worktree"
    # Never pass a replaced checkout, linked gitfile or changed configuration
    # to Git for historical verification. Refuse before any Git invocation.
    conf = sha(_file(mirror, "config"))
    need((previous is None or (previous["config_sha256"] == conf and previous["worktree_id"] == identity))
         and _file(wt, ".git") == b"gitdir: " + os.fsencode(admin) + b"\n"
         and _file(admin, "commondir") == b"../..\n"
         and not os.path.lexists(admin / "config.worktree") and not os.path.lexists(mirror / "info/attributes"),
         "plan_repo_output_configuration_changed")
    need(_line(wt, "rev-parse", "--verify", "HEAD^{commit}") == c["head"]
         and _line(wt, "symbolic-ref", "HEAD") == "refs/heads/" + branch
         and _line(wt, "rev-parse", "--path-format=absolute", "--git-common-dir") == str(root / "base.git"),
         "plan_repo_output_branch_mismatch")
    changed = _git(wt, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored")
    need(sorted(changed.split(b"\0")) == sorted([b""] + [b" M " + n.encode() for n in pins]),
         "plan_repo_output_scope_mismatch")
    for name, pin in pins.items():
        data = _file(wt, name)
        need(len(data) == pin["after_bytes"] and sha(data) == pin["after_sha256"], "plan_repo_output_mismatch")
    diff = _git(wt, "diff", "--no-ext-diff", "--no-textconv", "--no-color", "--binary", "--full-index", "HEAD", "--")
    need(diff and _id(wt) == identity, "plan_repo_missing_output")
    return {"base_head": c["head"], "branch": branch, "worktree_id": identity, "config_sha256": conf,
            "diff_sha256": sha(diff), "edited_files": len(pins)}


def materialize(c, plan, pins, expires_ms, check_worker):
    """Called under the original Plan lock after durably witnessed STARTED only."""
    def check(*, vacant):
        _head(c, vacant=vacant)
        check_worker()
        need(clock_ms() < expires_ms, "plan_repo_edit_expired_or_changed")
        return expires_ms

    need(prepare(c, plan)[0] == pins and clock_ms() < expires_ms, "plan_repo_live_input_required")
    root = _root(c)
    _import(c, root, check)
    wt = root / "worktree"
    for step in plan["steps"]:
        name = step["input"]
        before = _file(wt, name)
        need(sha(before) == pins[name]["sha256"], "plan_repo_checkout_input_mismatch")
        after = edited(step, before)
        check(vacant=False)
        need(sha(after) == pins[name]["after_sha256"], "plan_repo_edit_expired_or_changed")
        dest = wt / name
        tmp = dest.with_name(".ieh-stage-" + secrets.token_hex(12))
        with tmp.open("xb") as stream:
            stream.write(after)
            stream.flush()
            os.fsync(stream.fileno())
        check(vacant=False)
        os.replace(tmp, dest)
    check(vacant=False)
    return verify(c, pins)
