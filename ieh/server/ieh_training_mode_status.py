"""Owner-scoped read projection of the current local Training round for Chat 0."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import stat
import sys
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from ieh_support import IEHError

SOURCE_SCHEMA = "ieh.training-mode-status/v1"
SCHEMA = "ieh.training-chat0-view/v1"
OBSERVATION_TTL_MS = 15_000
UNCONFIRMED = "当前轮训练进度无法确认。"
_SHA = re.compile(r"[0-9a-f]{64}")
_SOURCE_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_MAX_TIME = 8_640_000_000_000_000
_MAX_REVISION = (1 << 53) - 1
_NO_EFFECT = ("model_weights_changed", "runtime_changed", "network_used", "applied",
              "published", "git_pr_created", "read_only_live_worker_status")
_PHASE = frozenset(("off", "enabled", "selected", "evaluating", "pending_review",
                    "rejected", "reconcile_required"))


def _valid(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None


def valid_scope(value):
    return _valid(_SHA, value)


def _int(value, limit, *, minimum=1):
    return type(value) is int and minimum <= value <= limit


def _result(phase="unknown", *, candidate=None, improved=None, review=None, summary=UNCONFIRMED):
    return {"schema": SCHEMA, "status": "unknown" if phase == "unknown" else "confirmed",
            "phase": phase, "candidate_present": candidate, "independently_verified": improved,
            "review_required": review, "applied_to_live": None, "summary": summary}


def project_training_status(snapshot, scope_id, *, now_ms=None):
    """Only project a current, trusted, exact-scope training-mode read receipt."""
    now = time.time_ns() // 1_000_000 if now_ms is None else now_ms
    if (not valid_scope(scope_id) or type(snapshot) is not dict
            or snapshot.get("schema") != SOURCE_SCHEMA or snapshot.get("scope_id") != scope_id
            or not _int(now, _MAX_TIME)
            or not _int(snapshot.get("revision"), _MAX_REVISION, minimum=0)
            or snapshot.get("local_only") is not True
            or any(snapshot.get(field) is not False for field in _NO_EFFECT)):
        return _result()
    observed, updated = snapshot.get("observed_at_ms"), snapshot.get("updated_at_ms")
    if (not _int(observed, now) or not _int(updated, observed)
            or now - observed >= OBSERVATION_TTL_MS):
        return _result()
    phase = snapshot.get("phase")
    enabled = snapshot.get("enabled")
    verification = snapshot.get("independently_verified")
    review = snapshot.get("review_required")
    candidate = snapshot.get("candidate_sha256")
    evidence = snapshot.get("independent_evidence_sha256")
    selected = snapshot.get("selected_source")
    has_candidate = _valid(_SHA, candidate)
    has_evidence = _valid(_SHA, evidence)
    has_source = _valid(_SOURCE_ID, selected)
    if (type(phase) is not str or phase not in _PHASE or type(enabled) is not bool
            or type(verification) is not bool or type(review) is not bool
            or (candidate is not None and not has_candidate) or (evidence is not None and not has_evidence)
            or (selected is not None and not has_source)):
        return _result()
    if phase == "off":
        if enabled or review:
            return _result()
        return _result("off", summary="本轮训练未启用。")
    if not enabled:
        return _result()
    if phase == "pending_review":
        if not (has_source and has_candidate and has_evidence and evidence != candidate and verification and review):
            return _result()
        return _result(phase, candidate=True, improved=True, review=True,
                       summary="训练候选的改进已独立验证，等待批准。这不代表已应用到现用。")
    if phase == "rejected":
        if review:
            return _result()
        return _result(phase, candidate=has_candidate, improved=False, review=False,
                       summary="本轮训练候选已拒绝；不能据此认定现用方案有变化。")
    if phase == "reconcile_required":
        return _result(summary="本轮训练仍待对账，当前进度无法确认。")
    if review or verification or has_evidence:
        return _result()
    if phase == "evaluating" and has_source:
        return _result(phase, candidate=has_candidate, improved=False, review=False,
                       summary="本轮最后记录是候选评估，当前是否仍在执行无法确认；改进尚未验证。")
    if phase == "selected" and has_source:
        return _result(phase, candidate=has_candidate, improved=False, review=False,
                       summary=("本轮已记录训练候选，尚未独立验证改进。" if has_candidate else
                                "本轮已选定训练来源，尚无已验证候选。"))
    if phase == "enabled" and selected is None and candidate is None:
        return _result(phase, candidate=False, improved=False, review=False,
                       summary="本轮训练已启用，尚未选出候选。")
    return _result()


def _private_state_path(state_dir):
    if not isinstance(state_dir, (str, Path)):
        return None
    path = Path(state_dir)
    if not path.is_absolute() or ".." in path.parts or path.resolve(strict=True) != path:
        return None
    st = path.lstat()
    if not (stat.S_ISDIR(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o700 and st.st_uid == os.geteuid()):
        return None
    return path


def read_training_status(state_dir, scope_id, *, now_ms=None):
    """One read of the preconfigured exact local run; no discovery or fallback."""
    if not valid_scope(scope_id):
        return _result()
    try:
        path = _private_state_path(state_dir)
        if path is None:
            return _result()
        from ieh_training_mode import read_status
        snapshot = read_status(path, expected_scope_id=scope_id)
    except (ImportError, OSError, IEHError, ValueError, LookupError, RuntimeError):
        return _result()
    return project_training_status(snapshot, scope_id, now_ms=now_ms)


_SAFE_SUMMARIES = frozenset((
    UNCONFIRMED, "本轮训练未启用。", "本轮训练候选已拒绝；不能据此认定现用方案有变化。",
    "训练候选的改进已独立验证，等待批准。这不代表已应用到现用。",
    "本轮训练仍待对账，当前进度无法确认。",
    "本轮最后记录是候选评估，当前是否仍在执行无法确认；改进尚未验证。",
    "本轮已记录训练候选，尚未独立验证改进。", "本轮已选定训练来源，尚无已验证候选。",
    "本轮训练已启用，尚未选出候选。",
))


def chat0_training_summary(value):
    if type(value) is dict and value.get("schema") == SCHEMA and value.get("applied_to_live") is None:
        summary = value.get("summary")
        if type(summary) is str and summary in _SAFE_SUMMARIES:
            return summary
    return UNCONFIRMED


def main(argv=None):
    parser = argparse.ArgumentParser(allow_abbrev=False, description="View one current isolated IEH Training scope")
    parser.add_argument("--state", required=True, help="exact private local Training state directory")
    parser.add_argument("--scope-id", required=True, help="exact scope ID given by this Training session")
    parser.add_argument("--plain", action="store_true", help="return only the Chinese summary")
    args = parser.parse_args(argv)
    value = read_training_status(args.state, args.scope_id)
    print(value["summary"] if args.plain else json.dumps(value, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
