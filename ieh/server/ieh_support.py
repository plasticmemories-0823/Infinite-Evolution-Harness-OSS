"""Small, bounded, data-only helpers shared by the local IEH shell."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat


ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = ROOT / "config" / "ieh-default.json"
HEX = re.compile(r"[0-9a-f]{64}", re.ASCII)
MODEL = re.compile(r"[a-z0-9][a-z0-9.-]{0,47}", re.ASCII)
EDGE_IDS = ("ieh-edge-seat1-docs", "ieh-edge-seat3-help", "ieh-edge-seat4-ui", "ieh-edge-seat5-data", "ieh-edge-seat6-guide")
TRACKS = ("receipt-timing", "math", "format", "ui", "backend") + EDGE_IDS
EFFORTS = ("low", "medium", "high", "xhigh", "max", "ultra", "persistent")
# Requested assignments only. Neither a role nor a duty proves a live worker.
SEAT_ROLES = {
    1: "architecture",
    2: "backend-data",
    3: "frontend-interaction",
    4: "independent-test",
    5: "integration-delivery",
    6: "commander",
}
SEAT_DUTIES = {
    1: "架构",
    2: "后端与数据",
    3: "前端与交互",
    4: "测试与独立验证",
    5: "集成与交付",
    6: "总指挥：拆解目标、派工并最终验收",
}
CANDIDATE_SCHEMA = "dwb.training.receipt-timing/v1"
BASELINE = {"schema": CANDIDATE_SCHEMA, "active_poll_ms": 400, "idle_poll_ms": 1200}


class IEHError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def canonical(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def issha(value):
    return type(value) is str and HEX.fullmatch(value) is not None


def exact(data, *fields):
    return type(data) is dict and set(data) == set(fields)


def small(value, lower, upper):
    return type(value) is int and lower <= value <= upper


def _unique(items):
    out = {}
    for key, value in items:
        if key in out:
            raise ValueError
        out[key] = value
    return out


def _not_numeric(_):
    raise ValueError


def _int(value):
    if len(value) > 16:
        raise ValueError
    return int(value)


def loads(data, limit, reason):
    try:
        if not 0 < len(data) <= limit:
            raise ValueError
        value = json.loads(data.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_not_numeric,
                           parse_float=_not_numeric, parse_int=_int)
        if type(value) is not dict:
            raise ValueError
        return value
    except (ValueError, UnicodeError, RecursionError):
        raise IEHError(reason) from None


def read(path, limit, reason, *, private=False):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as file:
            st = os.fstat(file.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
                raise OSError
            if private and (st.st_uid != os.geteuid() or st.st_mode & 0o077 or st.st_nlink != 1):
                raise OSError
            data = file.read(limit + 1)
            if not 0 < len(data) <= limit:
                raise OSError
            return data
    except OSError:
        raise IEHError(reason) from None


def candidate(data):
    if (not exact(data, "schema", "active_poll_ms", "idle_poll_ms") or data["schema"] != CANDIDATE_SCHEMA
            or not small(data["active_poll_ms"], 100, 1000) or not small(data["idle_poll_ms"], 600, 2400)
            or data["active_poll_ms"] > data["idle_poll_ms"]):
        raise IEHError("unsupported_candidate_scope")
    return data


_OPERATOR_PATHS = ("workbench_wheel", "workbench_site", "workbench_state", "qt_path", "knowledge_snapshot", "codex_binary")


def valid_selection(model, effort):
    """Validate a requested profile, never attest to model availability or actual use."""
    return (type(model) is str and bool(MODEL.fullmatch(model))
            and type(effort) is str and effort in EFFORTS
            and (effort not in ("ultra", "persistent") or model == "gpt-6.3-astra"))


def settings(path=None):
    out = loads(read(DEFAULTS, 8192, "configuration_invalid"), 8192, "configuration_invalid")
    fields = set(out)
    if path is not None:
        custom = loads(read(path, 8192, "configuration_invalid", private=True), 8192, "configuration_invalid")
        if not set(custom) <= fields | set(_OPERATOR_PATHS):
            raise IEHError("configuration_invalid")
        out.update(custom)
        # v1 accepted model-only overrides. Keep their previous implicit max
        # when that model does not support the new default; never rewrite an
        # explicit effort. Init validates its explicit pair separately.
        if ("requested_model" in custom and "requested_effort" not in custom
                and out["requested_effort"] in ("ultra", "persistent")
                and not valid_selection(out["requested_model"], out["requested_effort"])):
            out["requested_effort"] = "max"
    if (out["schema"] != "ieh.config/v1" or not valid_selection(
            out["requested_model"], out["requested_effort"])
            or not small(out["seats"], 1, 6)
            or not small(out["training_max_attempts"], 1, 16)
            or not small(out["goal_seconds"], 1, 3600) or not small(out["training_seconds"], 1, 3600)):
        raise IEHError("configuration_invalid")
    for entry in _OPERATOR_PATHS:
        if entry in out:
            name = out[entry]
            if type(name) is not str or len(name) > 512 or "\0" in name or not Path(name).is_absolute():
                raise IEHError("configuration_invalid")
            out[entry] = Path(name)
    return out


def dirname_safe(path):
    try:
        st = path.lstat()
        return stat.S_ISDIR(st.st_mode) and st.st_uid == os.geteuid() and not st.st_mode & 0o077
    except OSError:
        return False
