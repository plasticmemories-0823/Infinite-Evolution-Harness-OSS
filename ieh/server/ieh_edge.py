"""Operator-only frozen contributions. Existing Goals execute only trusted readers."""
from __future__ import annotations
import base64
import os
from pathlib import Path
import re
import stat
import subprocess
from tempfile import TemporaryDirectory

from ieh_support import ROOT, EDGE_IDS, IEHError, canonical, dirname_safe, exact, loads, read, sha

POLICIES = ROOT / "config" / "ieh-edge-contracts.json"
LIMIT = 384 * 1024
_FILE = re.compile(r"(?:[a-zA-Z0-9_.+-]+/){1,10}[a-zA-Z0-9_.+-]{1,90}", re.ASCII)
_HEX = re.compile(r"[0-9a-f]{40}", re.ASCII)
_BAD_PUBLIC = re.compile(rb"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|(?:sk-(?:proj-|svcacct-)?|ghp_)[a-zA-Z0-9_-]{20,}|/home/agent/|/workspace/scratch/", re.ASCII)


def policy(task):
    raw = read(POLICIES, 8192, "edge_policy_unavailable")
    source = loads(raw, 8192, "edge_policy_unavailable")
    if task not in EDGE_IDS or not exact(source, "schema", "tasks") or source["schema"] != "ieh.owner-edge-registry/v1":
        raise IEHError("edge_policy_unavailable")
    try:
        row = source["tasks"][task]
        if not exact(row, "kind", "owner", "files") or not isinstance(row["files"], list):
            raise KeyError
        if any(not _FILE.fullmatch(f) or {"..", ".", ".git"} & set(f.split("/")) for f in row["files"]):
            raise KeyError
        if len(set(row["files"])) != len(row["files"]) or len(row["files"]) > 18:
            raise KeyError
    except (KeyError, TypeError, ValueError):
        raise IEHError("edge_policy_unavailable") from None
    return row, sha(raw)


def _store(state, task, create=False):
    policy(task)
    base = state.root / "ieh-edge-contracts"
    path = base / task
    for item in (base, path):
        if create:
            item.mkdir(mode=0o700, exist_ok=True)
        if not dirname_safe(item):
            if not create and not item.exists() and not item.is_symlink():
                return None
            raise IEHError("edge_state_unavailable")
    return path


def _data(path, limit):
    return loads(read(path, limit, "edge_state_unavailable", private=True), limit, "edge_state_unavailable")


def _once(path, body):
    data = canonical(body) + b"\n"
    if len(data) > LIMIT:
        raise IEHError("edge_contribution_too_large")
    with TemporaryDirectory(prefix="ieh-data-", dir=path.parent) as batch:
        temp = Path(batch) / "ieh-edge-data.json"
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(temp, path, follow_symlinks=False)
        except FileExistsError:
            if read(path, LIMIT, "edge_state_unavailable", private=True) != data:
                raise IEHError("edge_already_frozen") from None
    fd = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _git(checkout, state, *args, accepted=(0,), max_bytes=192 * 1024):
    git = ["/usr/bin/git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null",
           "-C", str(checkout), *args]
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "HOME": str(state.root), "GIT_TERMINAL_PROMPT": "0",
           "GIT_CONFIG_SYSTEM": "/dev/null", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_REPLACE_OBJECTS": "1"}
    try:
        run = subprocess.run(git, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             cwd=state.root, env=env, timeout=4)
    except (OSError, subprocess.SubprocessError):
        raise IEHError("edge_checkout_unavailable") from None
    if run.returncode not in accepted or len(run.stdout) > max_bytes:
        raise IEHError("edge_checkout_unavailable")
    return run.returncode, run.stdout


def _destination(path, task, state):
    full = path.absolute()
    try:
        # Operator cannot register an alias or another worker's directory.
        if full.resolve(strict=True) != full or full.name != task:
            raise IEHError("edge_checkout_scope_mismatch")
        st = full.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o022:
            raise IEHError("edge_checkout_scope_mismatch")
        _, reported = _git(full, state, "rev-parse", "--show-toplevel")
        if reported.rstrip(b"\n") != os.fsencode(full):
            raise IEHError("edge_checkout_scope_mismatch")
        return full
    except (OSError, ValueError):
        raise IEHError("edge_checkout_scope_mismatch") from None


def _digest(value):
    if not isinstance(value, str) or not _HEX.fullmatch(value):
        raise IEHError("edge_commit_invalid")
    return value


def _freeze(checkout, commit, task, row, state):
    _digest(commit)
    _, typ = _git(checkout, state, "cat-file", "-t", commit)
    if typ.strip() != b"commit":
        raise IEHError("edge_commit_invalid")
    files = {}
    for path in row["files"]:
        _, tree = _git(checkout, state, "ls-tree", "-z", commit, "--", path)
        if not tree:
            files[path] = None
            continue
        if tree.count(b"\0") != 1:
            raise IEHError("edge_contribution_path_invalid")
        match = re.fullmatch(rb"100(?:644|755) blob ([0-9a-f]{40})\t([^\0]+)\0", tree)
        if not match or match[2] != path.encode("ascii"):
            raise IEHError("edge_contribution_path_invalid")
        blob = match[1].decode("ascii")
        _, size = _git(checkout, state, "cat-file", "-s", blob)
        if not size.strip().isdigit() or int(size.strip()) > 65536:
            raise IEHError("edge_contribution_too_large")
        _, body = _git(checkout, state, "cat-file", "blob", blob, max_bytes=65536)
        if b"\0" in body or _BAD_PUBLIC.search(body):
            raise IEHError("edge_contribution_not_public_text")
        try:
            body.decode("utf-8", "strict")
        except UnicodeError:
            raise IEHError("edge_contribution_not_public_text") from None
        files[path] = {"blob": blob, "sha256": sha(body), "b64": base64.b64encode(body).decode("ascii")}
    frozen = {"schema": "ieh.edge-snapshot/v1", "task": task, "commit": commit, "files": files}
    if len(canonical(frozen)) + 1 > LIMIT:
        raise IEHError("edge_contribution_too_large")
    return frozen


def register(state, task, path, commit):
    row, lock = policy(task)
    if not row["files"]:
        raise IEHError("edge_paths_wait_for_owner")
    check = _destination(path, task, state)
    frozen = _freeze(check, commit, task, row, state)
    place = _store(state, task, True)
    _once(place / "ieh-edge-baseline.json", frozen)
    _once(place / "ieh-edge-binding.json", {"task": task, "checkout": str(check), "baseline": _digest(commit),
                                            "policy_sha256": lock, "baseline_sha256": sha(canonical(frozen))})
    return edge_status(state, task)


def _binding(state, task):
    place = _store(state, task)
    if place is None or not (place / "ieh-edge-binding.json").exists():
        return place, None
    binding = _data(place / "ieh-edge-binding.json", 4096)
    _, expected = policy(task)
    if binding.get("task") != task or binding.get("policy_sha256") != expected:
        raise IEHError("edge_policy_changed")
    return place, binding


def admit(state, task, candidate):
    row, _ = policy(task)
    place, binding = _binding(state, task)
    if binding is None:
        raise IEHError("edge_registration_missing")
    check = _destination(Path(binding["checkout"]), task, state)
    _digest(candidate)
    base = _digest(binding["baseline"])
    if candidate == base or _git(check, state, "merge-base", "--is-ancestor", base, candidate, accepted=(0, 1))[0]:
        raise IEHError("edge_candidate_not_descended_from_baseline")
    _, changed = _git(check, state, "diff", "--name-only", "-z", "--no-ext-diff", base, candidate, "--")
    allowed = {name.encode("ascii") for name in row["files"]}
    got = set(changed.rstrip(b"\0").split(b"\0")) if changed else set()
    if not got or not got <= allowed:
        raise IEHError("edge_candidate_exceeds_scope")
    frozen = _freeze(check, candidate, task, row, state)
    _once(place / "ieh-edge-candidate.json", frozen)
    return edge_status(state, task)


def edge_status(state, task):
    _, policy_sha = policy(task)
    row, _ = policy(task)
    result = {"task": task, "owner": row["owner"], "policy_sha256": policy_sha, "status": "waiting",
              "reason": "registration_missing", "external_model_started": False}
    if not row["files"]:
        return {**result, "reason": "owner_paths_not_yet_locked"}
    place, bound = _binding(state, task)
    if bound is None:
        return result
    result.update(baseline_commit=bound["baseline"], reason="candidate_not_admitted")
    if (place / "ieh-edge-candidate.json").exists():
        picked = _data(place / "ieh-edge-candidate.json", LIMIT)
        result.update(status="ready", candidate_commit=_digest(picked["commit"]), reason="frozen_candidate_admitted")
    return result


def ready_for(state, task, stage):
    record = edge_status(state, task)
    if stage == 3:
        kind = policy(task)[0]["kind"]
        if kind == "help":
            return record.get("candidate_commit") == "eb4441cef30b0e23236e809a88393ffc9f324c22"
        if kind == "data":
            return record.get("candidate_commit") == "7ac3b91445193b04e52fe3fc0f69bf97fb4f4381"
        if kind == "ui":
            from ieh_edge_ui_witness import witness
            confirmed = witness()
            return confirmed.get("status") == "observed" and confirmed.get("ui_commit") == record.get("candidate_commit")
        if kind not in ("docs", "guide"):
            return False
    return (stage == 1 and "baseline_commit" in record) or record["status"] == "ready"


def snapshot(state, task, stage):
    place, bound = _binding(state, task)
    if bound is None:
        raise IEHError("edge_registration_missing")
    stem = "baseline" if stage == 1 else "candidate"
    doc = _data(place / f"ieh-edge-{stem}.json", LIMIT)
    if doc.get("task") != task or doc.get("schema") != "ieh.edge-snapshot/v1":
        raise IEHError("edge_state_unavailable")
    if stage == 1 and sha(canonical(doc)) != bound["baseline_sha256"]:
        raise IEHError("edge_state_unavailable")
    commit = _digest(doc.get("commit"))
    role, _ = policy(task)
    check = _destination(Path(bound["checkout"]), task, state)
    if sha(canonical(_freeze(check, commit, task, role, state))) != sha(canonical(doc)):
        raise IEHError("edge_snapshot_not_matching_approved_git")
    return doc
