"""Bounded, reusable Plan recipes. Text is review data, never interpreted as code."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import stat
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import ieh_parent6_external as external
import ieh_plan_repository as repo
from ieh_plan_room_binding import clock_ms
from ieh_plan_draft import _text
from ieh_support import IEHError, canonical, exact, issha, loads, sha, small


NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}\.(?:txt|md|json)\Z", re.ASCII)
FINGERPRINT = "file-fingerprint"
EXPECT_TEXT = "file-expect-text"
SUM = "sum-integers"
MAX_INPUTS = 6
MAX_FILE = 8192
MAX_STEPS = 6
MAX_PACKET = 128 * 1024
MAX_REPORT = 16 * 1024
MIN_NUMBER = -1_000_000_000
MAX_NUMBER = 1_000_000_000


def need(ok, reason):
    if not ok:
        raise IEHError(reason)


def name_ok(name):
    return type(name) is str and NAME.fullmatch(name) is not None


def clean_recipe(value, names):
    need(exact(value, "title", "objective", "steps"), "plan_work_invalid_recipe")
    need(type(value["steps"]) is list and 1 <= len(value["steps"]) <= MAX_STEPS, "plan_work_invalid_steps")
    if any(type(s) is dict and s.get("action") == repo.ACTION for s in value["steps"]):
        return {"title": _text(value["title"], 52), "objective": _text(value["objective"], 240),
                "steps": repo.clean_steps(value["steps"], names)}
    steps = []
    for s in value["steps"]:
        action = s.get("action") if type(s) is dict else None
        if action == SUM:
            need(exact(s, "action", "values") and type(s["values"]) is list and 1 <= len(s["values"]) <= 12
                 and all(small(n, MIN_NUMBER, MAX_NUMBER) for n in s["values"]), "plan_work_invalid_integer_values")
            steps.append(dict(s))
        elif action in (FINGERPRINT, EXPECT_TEXT):
            keys = ("action", "input") if action == FINGERPRINT else ("action", "input", "value")
            need(exact(s, *keys) and name_ok(s["input"]) and s["input"] in names,
                 "plan_work_input_not_in_original_worker_catalog")
            steps.append(dict(s) if action == FINGERPRINT else {**s, "value": _text(s["value"], 48)})
        else:
            raise IEHError("plan_work_unsupported_declarative_action")
    return {"title": _text(value["title"], 52), "objective": _text(value["objective"], 240), "steps": steps}


def check_catalog(path, allowed):
    need(type(allowed) is list and len(allowed) <= MAX_INPUTS and all(name_ok(n) for n in allowed)
         and len(allowed) == len(set(allowed)), "plan_work_invalid_catalog")
    if not allowed:
        need(path is None, "plan_work_catalog_not_needed")
        return None
    need(isinstance(path, Path), "plan_work_explicit_private_catalog_required")
    with external.private_dir(path) as fd:
        st = os.fstat(fd)
        return {"path": str(path), "device": st.st_dev, "inode": st.st_ino, "allowed": sorted(allowed)}


def prepare_inputs(catalog, recipe):
    """Read only referred logical names in the host's bound private directory."""
    need(repo.is_catalog(catalog) == repo.is_plan(recipe), "plan_repo_separate_catalog_required")
    if repo.is_catalog(catalog):
        return repo.prepare(catalog, recipe)
    names = sorted({s["input"] for s in recipe["steps"] if "input" in s})
    if not names:
        return {}, {}
    need(catalog is not None and all(n in catalog["allowed"] for n in names), "plan_work_input_out_of_scope")
    pins, payload = {}, {}
    with external.private_dir(Path(catalog["path"])) as directory:
        st = os.fstat(directory)
        need([st.st_dev, st.st_ino] == [catalog["device"], catalog["inode"]], "plan_work_catalog_replaced")
        for name in names:
            fd = os.open(name, os.O_RDONLY | external.FLAGS, dir_fd=directory)
            with os.fdopen(fd, "rb") as stream:
                first = os.fstat(stream.fileno())
                need(stat.S_ISREG(first.st_mode) and first.st_uid == os.geteuid()
                     and first.st_nlink == 1 and stat.S_IMODE(first.st_mode) == 0o600 and first.st_size <= MAX_FILE,
                     "plan_work_input_must_be_private_regular_file")
                raw = stream.read(MAX_FILE + 1)
                last = os.fstat(stream.fileno())
                need(first.st_size == len(raw) == last.st_size and first.st_mtime_ns == last.st_mtime_ns
                     and first.st_ctime_ns == last.st_ctime_ns, "plan_work_input_changed_during_read")
            pins[name] = {"bytes": len(raw), "sha256": sha(raw)}
            payload[name] = raw.hex()
    return pins, payload


def valid_pins(pins, recipe):
    if repo.is_plan(recipe):
        return repo.valid_pins(pins, recipe)
    names = {s["input"] for s in recipe["steps"] if "input" in s}
    return (type(pins) is dict and set(pins) == names and all(name_ok(name) and exact(pin, "bytes", "sha256")
            and small(pin["bytes"], 0, MAX_FILE) and issha(pin["sha256"]) for name, pin in pins.items()))


def review_lines(recipe, pins):
    descriptions = []
    for s in recipe["steps"]:
        if s["action"] == SUM:
            values = ", ".join(str(n) for n in s["values"])
            descriptions.append(f"计算整数和：[{values}]。")
        else:
            pin = pins[s["input"]]
            shown = f'「{s["input"]}」（{pin["bytes"]} 字节；SHA-256 {pin["sha256"]}）'
            descriptions.append(f'只读计算 {shown} 的大小和 SHA-256。' if s["action"] == FINGERPRINT else
                                f'只读确认 {shown} 包含字面文本 {json.dumps(s["value"], ensure_ascii=False)}。')
    return descriptions


def _results(recipe, inputs):
    rows = []
    for index, s in enumerate(recipe["steps"], 1):
        action = s["action"]
        if action == SUM:
            value = sum(s["values"])
        else:
            data = inputs[s["input"]]
            if action == FINGERPRINT:
                value = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            elif action == repo.ACTION:
                # Compute the proposed bytes only. The original worker, not
                # this subprocess or a JSON sender, owns the output directory.
                after = repo.edited(s, data)
                value = {"bytes": len(after), "sha256": sha(after)}
            else:
                # A literal UTF-8 byte match, not regex, templating or HTML.
                value = s["value"].encode("utf-8") in data
        rows.append({"step": index, "action": action, "value": value})
    return rows


def good_results(recipe, pins, rows):
    if type(rows) is not list or len(rows) != len(recipe["steps"]):
        return False
    for index, (row, spec) in enumerate(zip(rows, recipe["steps"]), 1):
        if (not exact(row, "step", "action", "value") or type(row["step"]) is not int
                or row["step"] != index or row["action"] != spec["action"]):
            return False
        value = row["value"]
        if spec["action"] == SUM and not small(value, MIN_NUMBER * 12, MAX_NUMBER * 12):
            return False
        if spec["action"] == FINGERPRINT and canonical(value) != canonical(pins[spec["input"]]):
            return False
        if spec["action"] == EXPECT_TEXT and type(value) is not bool:
            return False
        if spec["action"] == repo.ACTION:
            p = pins[spec["input"]]
            if canonical(value) != canonical({"bytes": p["after_bytes"], "sha256": p["after_sha256"]}):
                return False
    return True


def checks_passed(rows):
    return all(row["value"] is not False for row in rows)


def netns():
    return os.readlink("/proc/self/ns/net")


def sign(payload, seed):
    return hmac.digest(bytes.fromhex(seed), canonical(payload), "sha256").hex()


def work_digest(job):
    return sha(canonical(job))


def _read_line():
    raw = sys.stdin.buffer.readline(MAX_PACKET + 1)
    need(raw.endswith(b"\n") and len(raw) <= MAX_PACKET, "plan_work_invalid_child_packet")
    return loads(raw, MAX_PACKET, "plan_work_invalid_child_packet")


def _send(frame, seed):
    sys.stdout.buffer.write(canonical({"frame": frame, "mac": sign(frame, seed)}) + b"\n")
    sys.stdout.buffer.flush()


def _child():
    # The only child callable. The parent owns and validates the private pipe;
    # direct invocations can emit bytes but cannot admit them into the ledgers.
    first = _read_line()
    need(exact(first, "job", "seed", "parent_netns") and issha(first["seed"])
         and netns() != first["parent_netns"], "plan_work_child_not_isolated")
    job = first["job"]
    need(exact(job, "operation_id", "intent_sha256", "revision_sha256", "scope_sha256",
               "expires_ms", "recipe", "pins") and all(issha(job[k]) for k in
               ("operation_id", "intent_sha256", "revision_sha256", "scope_sha256"))
         and small(job["expires_ms"], clock_ms() + 1, clock_ms() + 10 * 60_000),
         "plan_work_bad_child_contract")
    need(type(job["pins"]) is dict and clean_recipe(job["recipe"], job["pins"]) == job["recipe"]
         and valid_pins(job["pins"], job["recipe"]), "plan_work_bad_child_contract")
    shared = {"job_sha256": work_digest(job), "pid": os.getpid(), "network_namespace": netns()}
    _send({**shared, "kind": "STARTED", "at_ms": clock_ms(), "rows": None}, first["seed"])
    release = _read_line()  # No computation before STARTED is durably observed and released.
    need(exact(release, "inputs") and type(release["inputs"]) is dict and set(release["inputs"]) == set(job["pins"])
         and clock_ms() < job["expires_ms"], "plan_work_child_not_released")
    inputs = {}
    for name, value in release["inputs"].items():
        pin = job["pins"][name]
        need(type(value) is str and len(value) == pin["bytes"] * 2, "plan_work_child_input_mismatch")
        data = bytes.fromhex(value)
        need(len(data) == pin["bytes"] and sha(data) == pin["sha256"], "plan_work_child_input_mismatch")
        inputs[name] = data
    rows = _results(job["recipe"], inputs)
    _send({**shared, "kind": "COMPLETED" if checks_passed(rows) else "FAILED",
           "at_ms": clock_ms(), "rows": rows}, first["seed"])


if __name__ == "__main__":
    try:
        need(sys.argv[1:] == ["_isolated_worker"], "plan_work_private_child_only")
        _child()
    except (OSError, ValueError, IEHError):
        raise SystemExit(4)
