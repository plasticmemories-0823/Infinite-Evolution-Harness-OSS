"""Local plan review: save, revise, confirm and export data without implementing it."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import time
import unicodedata

if __name__ == "__main__":
    # The shell launcher deliberately selects isolated Python mode.
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from ieh_support import IEHError, canonical, exact, issha, loads, settings, sha, small


_STATE_VERSION = "ieh.plan-draft.state/v1"
VIEW_VERSION = "ieh.plan-draft.view/v1"
PROPOSAL_VERSION = "ieh.plan-draft.goal-proposal/v1"
_FILE = "ieh-plan-draft.json"
_LOCK = "ieh-plan-draft.lock"
_TEMP = re.compile(r"\.ieh-plan-draft-[0-9a-f]{32}\.tmp\Z")
_ID = re.compile(r"[0-9a-f]{32}\Z")
_STATUS = frozenset(("draft", "awaiting_confirmation", "confirmed"))
_CONTEXTS = ("same-chat", "new-chat")
MAX_REVISIONS = 24
MAX_STEPS = 16
MAX_INPUT = 128 * 1024
MAX_STATE = 3 * 1024 * 1024


def _text(value, limit):
    if type(value) is not str:
        raise IEHError("plan_text_invalid")
    # These are plain one-line fields; UI rendering must also use plain text.
    if any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in value):
        raise IEHError("plan_text_invalid")
    clean = unicodedata.normalize("NFC", value.strip())
    if not 1 <= len(clean) <= limit:
        raise IEHError("plan_text_invalid")
    return clean


def normalize(content, seat_count):
    if not exact(content, "title", "goal", "steps"):
        raise IEHError("plan_content_invalid")
    raw = content["steps"]
    if type(raw) is not list or not 1 <= len(raw) <= MAX_STEPS:
        raise IEHError("plan_steps_invalid")
    steps = []
    for line in raw:
        if not (exact(line, "text") or exact(line, "text", "seat")):
            raise IEHError("plan_step_invalid")
        seat = line.get("seat")
        if seat is not None and not small(seat, 1, seat_count):
            raise IEHError("plan_seat_not_configured")
        steps.append({"text": _text(line["text"], 280), "seat": seat})
    return {"title": _text(content["title"], 80), "goal": _text(content["goal"], 4000), "steps": steps}


def _distinct(state, version, predecessor, content):
    # The revision is content-bound, chained and per-plan. Re-entering the same wording is a new revision.
    document = {"contract": "ieh.plan-draft.revision/v1", "plan_id": state["plan_id"],
                "version": version, "previous_sha256": predecessor, "seat_count": state["seat_count"],
                "content": content}
    return sha(canonical(document))


def _append(state, content, for_review):
    history = state["revisions"]
    if len(history) >= MAX_REVISIONS:
        raise IEHError("plan_revision_limit")
    previous = history[-1]["revision_sha256"] if history else None
    payload = normalize(content, state["seat_count"])
    new = {"version": len(history) + 1, "previous_sha256": previous,
           "status": "awaiting_confirmation" if for_review else "draft",
           "content": payload, "implementation_context_preference": None}
    new["revision_sha256"] = _distinct(state, new["version"], previous, payload)
    history.append(new)
    return new


def _safe_file(fd):
    st = os.fstat(fd)
    if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid()
            or stat.S_IMODE(st.st_mode) & 0o077 or st.st_nlink != 1):
        raise IEHError("plan_private_file_required")
    return st


@contextmanager
def _directory(path, create):
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY | os.O_CLOEXEC)
    except FileNotFoundError:
        raise IEHError("plan_not_found") from None
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise IEHError("plan_private_directory_required")
        if create and any(name not in (_FILE, _LOCK) and not _TEMP.fullmatch(name) for name in os.listdir(fd)):
            raise IEHError("plan_dedicated_directory_required")
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _locked(path, *, writing=False, create=False):
    with _directory(path, create) as folder:
        flags = (os.O_RDWR if writing else os.O_RDONLY) | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
        if create:
            flags |= os.O_CREAT
        try:
            fd = os.open(_LOCK, flags, 0o600, dir_fd=folder)
        except FileNotFoundError:
            raise IEHError("plan_not_found") from None
        try:
            _safe_file(fd)
            flags = (fcntl.LOCK_EX if writing else fcntl.LOCK_SH) | fcntl.LOCK_NB
            deadline = time.monotonic() + 2.0
            while True:
                try:
                    fcntl.flock(fd, flags)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise IEHError("plan_state_busy") from None
                    time.sleep(0.015)
            yield folder
        finally:
            os.close(fd)


def _read_state(folder, allow_missing=False):
    try:
        fd = os.open(_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=folder)
    except FileNotFoundError:
        if allow_missing:
            return None
        raise IEHError("plan_not_found") from None
    with os.fdopen(fd, "rb") as handle:
        if _safe_file(handle.fileno()).st_size > MAX_STATE:
            raise IEHError("plan_state_invalid")
        state = loads(handle.read(MAX_STATE + 1), MAX_STATE, "plan_state_invalid")
    if (not exact(state, "schema", "plan_id", "seat_count", "revisions") or state["schema"] != _STATE_VERSION
            or type(state["plan_id"]) is not str or not _ID.fullmatch(state["plan_id"])
            or not small(state["seat_count"], 1, 6) or type(state["revisions"]) is not list
            or not 1 <= len(state["revisions"]) <= MAX_REVISIONS):
        raise IEHError("plan_state_invalid")
    before = None
    for version, old in enumerate(state["revisions"], 1):
        if (not exact(old, "version", "previous_sha256", "revision_sha256", "status", "content",
                      "implementation_context_preference")
                or not small(old["version"], version, version) or old["previous_sha256"] != before
                or type(old["status"]) is not str or old["status"] not in _STATUS
                or (old["status"] == "confirmed" and old["implementation_context_preference"] not in _CONTEXTS)
                or (old["status"] != "confirmed" and old["implementation_context_preference"] is not None)):
            raise IEHError("plan_state_invalid")
        try:
            clean = normalize(old["content"], state["seat_count"])
        except IEHError:
            raise IEHError("plan_state_invalid") from None
        if clean != old["content"] or old["revision_sha256"] != _distinct(state, version, before, clean):
            raise IEHError("plan_state_invalid")
        before = old["revision_sha256"]
    return state


def _write(folder, state):
    body = canonical(state)
    if len(body) > MAX_STATE:
        raise IEHError("plan_state_limit")
    pending = ".ieh-plan-draft-" + secrets.token_hex(16) + ".tmp"
    fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                 0o600, dir_fd=folder)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(body)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(pending, _FILE, src_dir_fd=folder, dst_dir_fd=folder)
        os.fsync(folder)
    finally:
        try:
            os.unlink(pending, dir_fd=folder)
        except FileNotFoundError:
            pass


def _view(state, entry):
    content = entry["content"]
    current = state["revisions"][-1]["revision_sha256"]
    return {"schema": VIEW_VERSION, "plan_id": state["plan_id"], "version": entry["version"],
            "revision_sha256": entry["revision_sha256"], "current_revision_sha256": current,
            "current": current == entry["revision_sha256"], "status": entry["status"],
            "title": content["title"], "goal": content["goal"], "seat_count": state["seat_count"],
            "steps": [{"id": f"step-{n}", **line} for n, line in enumerate(content["steps"], 1)],
            "implementation_context_preference": entry["implementation_context_preference"],
            "goal_started": False, "dispatched": False}


def _expect(known):
    if not issha(known):
        raise IEHError("plan_exact_revision_required")
    return known


def _active(state, known):
    chosen = state["revisions"][-1]
    if chosen["revision_sha256"] != _expect(known):
        raise IEHError("plan_revision_stale")
    return chosen


def create(path, payload, seat_count, for_review=False):
    state = {"schema": _STATE_VERSION, "plan_id": secrets.token_hex(16), "seat_count": seat_count, "revisions": []}
    current = _append(state, payload, for_review)
    with _locked(path, writing=True, create=True) as folder:
        if _read_state(folder, allow_missing=True) is not None:
            raise IEHError("plan_already_exists")
        _write(folder, state)
    return _view(state, current)


def revise(path, known, payload, for_review=False):
    with _locked(path, writing=True) as folder:
        state = _read_state(folder)
        _active(state, known)
        current = _append(state, payload, for_review)
        _write(folder, state)
        return _view(state, current)


def show(path, revision=None):
    with _locked(path) as folder:
        state = _read_state(folder)
        if revision is None:
            return _view(state, state["revisions"][-1])
        known = _expect(revision)
        for entry in state["revisions"]:
            if entry["revision_sha256"] == known:
                return _view(state, entry)
        raise IEHError("plan_revision_not_found")


def review(path, known):
    with _locked(path, writing=True) as folder:
        state = _read_state(folder)
        entry = _active(state, known)
        if entry["status"] == "confirmed":
            raise IEHError("plan_revision_already_confirmed")
        if entry["status"] == "draft":
            entry["status"] = "awaiting_confirmation"
            _write(folder, state)
        return _view(state, entry)


def confirm(path, known, context):
    if context not in _CONTEXTS:
        raise IEHError("plan_context_preference_invalid")
    with _locked(path, writing=True) as folder:
        state = _read_state(folder)
        entry = _active(state, known)
        if entry["status"] == "confirmed":
            raise IEHError("plan_revision_already_confirmed")
        if entry["status"] != "awaiting_confirmation":
            raise IEHError("plan_revision_not_presented")
        entry.update(status="confirmed", implementation_context_preference=context)
        _write(folder, state)
        return _view(state, entry)


def export(path, known):
    with _locked(path) as folder:
        state = _read_state(folder)
        entry = _active(state, known)
        if entry["status"] != "confirmed":
            raise IEHError("plan_confirmed_current_revision_required")
        v = _view(state, entry)
        # Export is inert JSON, not a transferable authority or a shortcut around a later Start decision.
        return {"schema": PROPOSAL_VERSION, "status": "not_running", "plan_id": v["plan_id"],
                "version": v["version"], "revision_sha256": v["revision_sha256"],
                "title": v["title"], "objective": v["goal"], "steps": v["steps"], "seat_count": v["seat_count"],
                "implementation_context_preference": v["implementation_context_preference"],
                "requires_explicit_goal_start": True, "is_execution_authority": False,
                "goal_created": False, "goal_started": False, "budget_started": False,
                "dispatched": False, "new_chat_created": False}


def _parser():
    class Parser(argparse.ArgumentParser):
        def error(self, _reason):
            self.exit(2, "ieh-plan-draft: invalid arguments; see --help\n")
    p = Parser(prog="ieh-plan-draft", description=__doc__, allow_abbrev=False)
    p.add_argument("--state", type=Path, required=True, help="Dedicated owner-private directory (one plan)")
    p.add_argument("--config", type=Path, help="Existing IEH config, read only at plan creation")
    sub = p.add_subparsers(dest="action", required=True, parser_class=Parser)
    new = sub.add_parser("create", help="Read a new checklist JSON from standard input")
    new.add_argument("--for-review", action="store_true", help="Mark the first revision as presented, not approved")
    edit = sub.add_parser("revise", help="Replace the current draft content with a new immutable revision via stdin")
    edit.add_argument("--expect", required=True, help="Exact latest revision SHA-256")
    edit.add_argument("--for-review", action="store_true", help="Mark the new revision as presented, not approved")
    inspect = sub.add_parser("show", help="Read the latest plan or one saved historical revision")
    inspect.add_argument("--revision", help="One exact earlier revision SHA-256")
    for name, help_text in (
            ("request-review", "Mark the displayed current revision as presented; no implementation"),
            ("confirm", "Owner confirms the latest presented revision only; no task starts"),
            ("export", "Read an inert, confirmed-current Goal proposal; not execution authority")):
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("--expect", required=True, help="Exact latest revision SHA-256")
        if name == "confirm":
            cmd.add_argument("--context", choices=_CONTEXTS, default=_CONTEXTS[0],
                             help="Preferred implementation chat if linked in future; no chat is created")
    return p


def main(argv=None):
    args = _parser().parse_args(argv)
    old_umask = os.umask(0o077)
    try:
        folder = args.state.absolute()
        if args.config is not None and args.action != "create":
            raise IEHError("plan_config_only_at_creation")
        if args.action in ("create", "revise"):
            data = loads(sys.stdin.buffer.read(MAX_INPUT + 1), MAX_INPUT, "plan_content_invalid")
            result = (create(folder, data, settings(args.config)["seats"], args.for_review)
                      if args.action == "create" else revise(folder, args.expect, data, args.for_review))
        elif args.action == "show":
            result = show(folder, args.revision)
        elif args.action == "request-review":
            result = review(folder, args.expect)
        elif args.action == "confirm":
            result = confirm(folder, args.expect, args.context)
        else:
            result = export(folder, args.expect)
        sys.stdout.buffer.write(canonical(result) + b"\n")
        return 0
    except (IEHError, OSError, ValueError, RuntimeError) as exc:
        reason = exc.code if isinstance(exc, IEHError) else "plan_private_state_unavailable"
        sys.stdout.buffer.write(canonical({"status": "rejected", "reason": reason, "goal_started": False,
                                           "dispatched": False}) + b"\n")
        return 4
    finally:
        os.umask(old_umask)


if __name__ == "__main__":
    raise SystemExit(main())
