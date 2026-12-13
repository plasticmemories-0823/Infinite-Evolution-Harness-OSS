"""Synthetic conversational Plan rehearsal. Binds an owner choice to an inert reviewed draft."""
from __future__ import annotations
import argparse
from contextlib import contextmanager
from copy import deepcopy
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
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from ieh_plan_draft import _STATE_VERSION as _DRAFT_STORE, _append, _view
from ieh_support import IEHError, canonical, exact, issha, loads, sha

RECORD = "ieh.plan-conversation.local/v1"
VIEW = "ieh.plan-conversation.view/v1"
HANDOFF = "ieh.plan-conversation.handoff/v1"
FIXTURE = "ieh.synthetic.card-dashboard.v1"
QUESTIONS = {
    "coverage": {"text": "先只验移动端，还是同时检查移动和桌面？",
                 "choices": {"mobile": "移动端", "mobile_desktop": "移动和桌面"}},
    "focus": {"text": "优先核对文字是否被挤掉，还是优先核对卡片边界和换行？",
              "choices": {"readability": "文字可读", "boundary": "边界和换行"}},
}
INTENTS = {
    "只看移动端": ("coverage", "mobile"),
    "只验移动端": ("coverage", "mobile"),
    "只做移动端": ("coverage", "mobile"),
    "mobile only": ("coverage", "mobile"),
    "也检查桌面": ("coverage", "mobile_desktop"),
    "覆盖移动和桌面": ("coverage", "mobile_desktop"),
    "include desktop": ("coverage", "mobile_desktop"),
    "优先文字可读": ("focus", "readability"),
    "prioritize readability": ("focus", "readability"),
    "优先边界和换行": ("focus", "boundary"),
    "prioritize boundaries": ("focus", "boundary"),
}
FACTS = {"subject": "一份匿名卡片看板样例", "source": "compiled_first_party_synthetic_fixture",
         "findings": ["目前只有合成窄屏卡片样例；未读取真实仓库。", "文字裁切与换行是彼此独立的验证项。"],
         "available_viewports_px": [320, 375, 768, 1280], "repo_read": False, "repo_modified": False}
CONTEXTS = ("same-chat", "new-chat")
FILE = "ieh-plan-conversation.json"
LOCK = "ieh-plan-conversation.lock"
TEMP = re.compile(r"\.ieh-plan-conversation-[0-9a-f]{32}\.tmp\Z")
ID = re.compile(r"[0-9a-f]{32}\Z")
MAX_EVENTS = 48
MAX_RECORD = 32 * 1024
MAX_MESSAGE = 512
NO_RUN = {"goal_created": False, "goal_started": False, "budget_started": False,
          "dispatched": False, "external_session_created": False, "project_modified": False,
          "model_called": False, "is_execution_authority": False}
FIXTURE_SHA256 = sha(canonical({"facts": FACTS, "questions": QUESTIONS, "intents": INTENTS,
                                "fixture": FIXTURE, "procedure": "ieh.plan-conversation.reducer/v1"}))


def _private(fd):
    st = os.fstat(fd)
    if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or
            stat.S_IMODE(st.st_mode) & 0o077 or st.st_nlink != 1):
        raise IEHError("conversation_private_file_required")
    return st


@contextmanager
def _locked(path, *, write=False, create=False):
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    try:
        root = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        raise IEHError("conversation_not_found") from None
    try:
        owner = os.fstat(root)
        if owner.st_uid != os.geteuid() or stat.S_IMODE(owner.st_mode) & 0o077:
            raise IEHError("conversation_private_directory_required")
        flags = os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK | (os.O_RDWR if write else os.O_RDONLY)
        if create:
            if any(n not in (LOCK, FILE) and not TEMP.fullmatch(n) for n in os.listdir(root)):
                raise IEHError("conversation_dedicated_directory_required")
            flags |= os.O_CREAT
        try:
            fd = os.open(LOCK, flags, 0o600, dir_fd=root)
        except FileNotFoundError:
            raise IEHError("conversation_not_found") from None
        try:
            _private(fd)
            lock = (fcntl.LOCK_EX if write else fcntl.LOCK_SH) | fcntl.LOCK_NB
            until = time.monotonic() + 2.0
            while True:
                try:
                    fcntl.flock(fd, lock)
                    break
                except BlockingIOError:
                    if time.monotonic() >= until:
                        raise IEHError("conversation_busy") from None
                    time.sleep(.015)
            yield root
        finally:
            os.close(fd)
    finally:
        os.close(root)


def _read(root, allow_missing=False):
    try:
        fd = os.open(FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=root)
    except FileNotFoundError:
        if allow_missing:
            return None
        raise IEHError("conversation_not_found") from None
    with os.fdopen(fd, "rb") as stream:
        if _private(stream.fileno()).st_size > MAX_RECORD:
            raise IEHError("conversation_record_invalid")
        v = loads(stream.read(MAX_RECORD + 1), MAX_RECORD, "conversation_record_invalid")
    if (not exact(v, "schema", "fixture_sha256", "conversation_id", "owner_uid", "events")
            or v["schema"] != RECORD or v["fixture_sha256"] != FIXTURE_SHA256
            or type(v["conversation_id"]) is not str or not ID.fullmatch(v["conversation_id"])
            or type(v["owner_uid"]) is not int or v["owner_uid"] != os.geteuid()
            or type(v["events"]) is not list or len(v["events"]) > MAX_EVENTS):
        raise IEHError("conversation_record_invalid")
    return v


def _write(root, v):
    body = canonical(v)
    if len(body) > MAX_RECORD:
        raise IEHError("conversation_record_limit")
    staging = ".ieh-plan-conversation-" + secrets.token_hex(16) + ".tmp"
    fd = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                 0o600, dir_fd=root)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(body)
            f.flush()
            os.fsync(f.fileno())
        os.replace(staging, FILE, src_dir_fd=root, dst_dir_fd=root)
        os.fsync(root)
    finally:
        try:
            os.unlink(staging, dir_fd=root)
        except FileNotFoundError:
            pass


def _owner_scope(doc):
    # A local correlation digest scoped to this state only, not remote proof of who acted.
    return sha(canonical({"scope": "private-os-owner", "conversation_id": doc["conversation_id"],
                          "owner_uid": doc["owner_uid"]}))


def _planning_copy(doc):
    return {"schema": _DRAFT_STORE, "plan_id": sha(("draft:" + doc["conversation_id"]).encode("ascii"))[:32],
            "seat_count": 6, "revisions": []}


def _payload(settings):
    mobile = settings["coverage"] == "mobile"
    readability = settings["focus"] == "readability"
    platform = "只检查 320px 和 375px 移动端" if mobile else "覆盖 320px、375px、768px、1280px"
    guard = "先核对真实文字是否截断，再看换行" if readability else "先检查卡片边界、间距与换行，再核对文字"
    return {"title": "匿名卡片看板检查计划", "goal": platform + "；" + guard + "。只拟定方案，不实施。",
            "steps": [{"text": platform + "，记录匿名场景"}, {"text": guard}, {"text": "列出拟改内容，请操作者决定是否实施"}]}


def _current(v):
    if not v["store"]["revisions"]:
        return None
    return v["store"]["revisions"][-1]


def _exact_revision(v, expected):
    if not issha(expected):
        raise IEHError("conversation_exact_revision_required")
    draft = _current(v)
    if draft is None:
        raise IEHError("conversation_no_reviewed_proposal")
    if draft["revision_sha256"] != expected:
        raise IEHError("conversation_revision_stale")
    return draft


def _free(v):
    if v["implementation"] is not None:
        raise IEHError("conversation_handoff_frozen")


def _next_question(v):
    return next((q for q in QUESTIONS if q not in v["answers"]), None)


def _next_sha(v, answers):
    store = deepcopy(v["store"])
    return _append(store,_payload(answers),True)["revision_sha256"]


def _append_presented(v, expected):
    draft = _append(v["store"],_payload(v["answers"]),True)
    if not issha(expected) or draft["revision_sha256"] != expected:
        raise IEHError("conversation_presented_revision_mismatch")


def _apply(v, event):
    kind = event.get("type") if type(event) is dict else None
    _free(v)
    if kind == "investigation" and exact(event, "type") and not v["investigated"]:
        v["investigated"] = True
    elif kind == "question" and exact(event, "type", "question") and v["investigated"] and v["question"] is None:
        if event["question"] not in QUESTIONS or event["question"] != _next_question(v):
            raise IEHError("conversation_unexpected_question")
        v["question"] = event["question"]
    elif kind == "answer" and exact(event, "type", "question", "choice"):
        q, reply = event["question"], event["choice"]
        if (type(q) is not str or q != v["question"] or type(reply) is not str or
                reply not in QUESTIONS[q]["choices"]):
            raise IEHError("conversation_no_matching_question")
        v["answers"][q] = reply
        v["question"] = None
    elif kind == "presented" and exact(event, "type", "revision_sha256"):
        if not v["investigated"] or v["question"] is not None or _next_question(v) is not None:
            raise IEHError("conversation_clarification_required")
        if _current(v) is not None:
            raise IEHError("conversation_proposal_exists")
        _append_presented(v,event["revision_sha256"])
    elif kind == "refinement_question" and exact(event,"type","revision_sha256"):
        _exact_revision(v,event["revision_sha256"])
        if v["refinement_pending"]:
            raise IEHError("conversation_refinement_clarification_required")
        v["refinement_pending"] = True
    elif kind == "keep" and exact(event,"type","revision_sha256"):
        _exact_revision(v,event["revision_sha256"])
        if not v["refinement_pending"]:
            raise IEHError("conversation_no_pending_refinement")
        v["refinement_pending"] = False
    elif kind == "refinement" and exact(event, "type", "previous_sha256", "setting", "value", "revision_sha256"):
        _exact_revision(v,event["previous_sha256"])
        setting, value = event["setting"], event["value"]
        if (type(setting) is not str or setting not in QUESTIONS or type(value) is not str
                or value not in QUESTIONS[setting]["choices"] or v["answers"][setting] == value):
            raise IEHError("conversation_refinement_invalid")
        v["answers"][setting] = value
        _append_presented(v,event["revision_sha256"])
        v["refinement_pending"] = False
    elif kind == "implementation_selected" and exact(event, "type", "revision_sha256", "context_preference"):
        d = _exact_revision(v, event["revision_sha256"])
        pref = event["context_preference"]
        if v["refinement_pending"]:
            raise IEHError("conversation_refinement_clarification_required")
        if d["status"] != "awaiting_confirmation" or pref not in CONTEXTS or v["question"] is not None:
            raise IEHError("conversation_implementation_choice_invalid")
        # This is the user-facing implement choice and the revision confirmation, not two separate approvals.
        d.update(status="confirmed", implementation_context_preference=pref)
        v["implementation"] = {"revision_sha256": event["revision_sha256"], "context_preference": pref}
    else:
        raise IEHError("conversation_transition_not_allowed")


def _replay(doc):
    v = {"store": _planning_copy(doc), "investigated": False, "question": None, "answers": {},
         "implementation": None, "refinement_pending": False}
    for event in doc["events"]:
        try:
            _apply(v, event)
        except (IEHError, TypeError, ValueError, KeyError):
            raise IEHError("conversation_record_history_invalid") from None
    return v


def _commit(root, doc, v, event):
    if len(doc["events"]) >= MAX_EVENTS:
        raise IEHError("conversation_record_limit")
    _apply(v,event)
    doc["events"].append(event)
    _write(root,doc)


def _scope(doc):
    return {"conversation_id": doc["conversation_id"], "owner_scope_sha256": _owner_scope(doc),
            "fixture_id": FIXTURE, "fixture_sha256": FIXTURE_SHA256, "synthetic": True, **NO_RUN}


def _result(doc, v):
    d = _current(v)
    phase = ("handoff_prepared" if v["implementation"] else
             "awaiting_refinement_clarification" if v["refinement_pending"] else
             "awaiting_implementation_choice" if d else "awaiting_investigation" if not v["investigated"] else
             "awaiting_clarification" if _next_question(v) else "ready_to_present")
    question = (_refinement_question() if v["refinement_pending"] else
                None if v["question"] is None else _question_view(v["question"]))
    return {"schema": VIEW, "phase": phase, "pending_question": question,
            "draft": _view(v["store"], d) if d else None, **_scope(doc)}


def _refinement_question():
    return {"id":"refinement","text":"这只是固定场景。你是想调整覆盖范围，还是检查顺序？",
            "examples":["只看移动端","也检查桌面","优先边界和换行","优先文字可读"],
            "may_explicitly_keep_current_draft": True}


def _question_view(key):
    return {"id": key, "text": QUESTIONS[key]["text"],
            "choices": [{"value": value, "label": name} for value, name in QUESTIONS[key]["choices"].items()]}


def _handoff(doc, v, known):
    d = _exact_revision(v, known)
    item = v["implementation"]
    if item is None:
        raise IEHError("conversation_implementation_not_chosen")
    view = _view(v["store"], d)
    immutable = {"owner_scope_sha256": _owner_scope(doc), "conversation_id": doc["conversation_id"],
                 "plan_id": view["plan_id"], "revision_sha256": item["revision_sha256"],
                 "context_preference": item["context_preference"], "fixture_sha256": FIXTURE_SHA256}
    return {"schema": HANDOFF, "status": "not_running",
            "proposal_id": sha(canonical({"schema": HANDOFF, **immutable})), **immutable,
            "title": view["title"], "objective": view["goal"], "steps": view["steps"],
            "requires_separate_authorized_start": True, "internal_implementation_choice_recorded": True,
            "new_context_proposed_only": item["context_preference"] == "new-chat",
            "authorization_can_replace_goal_identity": False, **NO_RUN}


def _require_scope(doc, supplied):
    if type(supplied) is not str or not ID.fullmatch(supplied) or doc["conversation_id"] != supplied:
        raise IEHError("conversation_scope_mismatch")


def _refinement(raw):
    try:
        if not 1 <= len(raw) <= MAX_MESSAGE:
            raise ValueError
        phrase = unicodedata.normalize("NFC", raw.decode("utf-8")).strip()
        if any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in phrase):
            raise ValueError
    except (ValueError, UnicodeError):
        raise IEHError("conversation_refinement_text_invalid") from None
    return INTENTS.get(phrase.casefold().rstrip("。.!！"))


def execute(args):
    folder = args.state.absolute()
    if args.action == "open":
        if args.conversation is not None:
            raise IEHError("conversation_open_owns_new_scope")
        with _locked(folder,write=True,create=True) as root:
            if _read(root,allow_missing=True) is not None:
                raise IEHError("conversation_already_exists")
            doc = {"schema": RECORD, "fixture_sha256": FIXTURE_SHA256, "owner_uid": os.geteuid(),
                   "conversation_id": secrets.token_hex(16), "events": []}
            _write(root, doc)
            return _result(doc, _replay(doc))
    with _locked(folder,write=args.action not in ("show","handoff","history")) as root:
        doc = _read(root)
        _require_scope(doc, args.conversation)
        v = _replay(doc)
        if args.action == "show":
            return _result(doc,v)
        if args.action == "history":
            if not issha(args.revision):
                raise IEHError("conversation_exact_revision_required")
            prior = next((x for x in v["store"]["revisions"] if x["revision_sha256"] == args.revision), None)
            if prior is None:
                raise IEHError("conversation_revision_not_found")
            return {"schema":VIEW,"phase":"reference_only","pending_question":None,
                    "draft":_view(v["store"],prior), **_scope(doc)}
        if args.action == "handoff":
            return _handoff(doc,v,args.expect)
        if args.action == "investigate":
            if not v["investigated"]:
                _commit(root,doc,v,{"type":"investigation"})
            return {**_result(doc,v), "investigation": FACTS}
        if args.action == "ask":
            if not v["investigated"]:
                raise IEHError("conversation_investigation_required")
            key = _next_question(v)
            if key is not None and v["question"] is None:
                _commit(root,doc,v,{"type":"question","question":key})
            return _result(doc,v)
        if args.action == "answer":
            _commit(root,doc,v,{"type":"answer","question":args.question,"choice":args.choice})
            return _result(doc,v)
        if args.action == "present":
            if not v["investigated"] or v["question"] is not None or _next_question(v) is not None:
                raise IEHError("conversation_clarification_required")
            _commit(root,doc,v,{"type":"presented","revision_sha256":_next_sha(v,v["answers"])})
            return _result(doc,v)
        if args.action == "keep":
            _commit(root,doc,v,{"type":"keep","revision_sha256":args.expect})
            return _result(doc,v)
        if args.action == "refine":
            _free(v)
            _exact_revision(v,args.expect)
            change = _refinement(sys.stdin.buffer.read(MAX_MESSAGE+1))
            if change is None:
                if not v["refinement_pending"]:
                    _commit(root,doc,v,{"type":"refinement_question","revision_sha256":args.expect})
                return {**_result(doc,v),"refinement_status":"needs_clarification"}
            field, value = change
            if v["answers"][field] == value:
                return {**_result(doc,v),"refinement_status":"unchanged"}
            revised_answers = {**v["answers"],field:value}
            _commit(root,doc,v,{"type":"refinement","previous_sha256":args.expect,"setting":field,"value":value,
                                 "revision_sha256":_next_sha(v,revised_answers)})
            return {**_result(doc,v),"refinement_status":"presented_new_revision"}
        if args.action == "choose":
            old = v["implementation"]
            _exact_revision(v,args.expect)
            if args.decision != "implement":
                raise IEHError("conversation_explicit_implementation_choice_required")
            if old is not None:
                if args.context != old["context_preference"]:
                    raise IEHError("conversation_implementation_choice_already_bound")
                return _handoff(doc,v,args.expect)
            _commit(root,doc,v,{"type":"implementation_selected","revision_sha256":args.expect,
                                 "context_preference":args.context})
            return _handoff(doc,v,args.expect)
    raise IEHError("conversation_transition_not_allowed")


def _parser():
    class Parser(argparse.ArgumentParser):
        def error(self, _why):
            self.exit(2,"ieh-plan-conversation: invalid arguments; see --help\n")
    p = Parser(prog="ieh-plan-conversation", description=__doc__, allow_abbrev=False)
    p.add_argument("--state",type=Path,required=True,help="Dedicated owner-private directory (one synthetic conversation)")
    p.add_argument("--conversation",help="Exact synthetic conversation ID returned by open")
    sub = p.add_subparsers(dest="action",required=True,parser_class=Parser)
    for step in ("open","show","investigate","ask","present"):
        sub.add_parser(step)
    answer = sub.add_parser("answer")
    answer.add_argument("--question",required=True)
    answer.add_argument("--choice",required=True)
    refine = sub.add_parser("refine",help="Recognize only a bounded utterance about the fixed scenario on stdin")
    refine.add_argument("--expect",required=True,help="Exact reviewed revision")
    keep = sub.add_parser("keep",help="Explicitly keep this revision and clear its pending refinement question")
    keep.add_argument("--expect",required=True,help="Exact currently displayed revision")
    choose = sub.add_parser("choose",help="Explicit implement choice, in the selected context, without any work starting")
    choose.add_argument("--decision",required=True)
    choose.add_argument("--expect",required=True,help="Exact reviewed revision")
    choose.add_argument("--context",choices=CONTEXTS,default=CONTEXTS[0])
    handoff = sub.add_parser("handoff",help="Read the same inert handoff; does not consume it or grant authority")
    handoff.add_argument("--expect",required=True,help="Exact reviewed revision")
    old = sub.add_parser("history",help="Read one historical draft revision, for reference only")
    old.add_argument("--revision",required=True)
    return p


def main(argv=None):
    args = _parser().parse_args(argv)
    old = os.umask(0o077)
    try:
        result = execute(args)
        sys.stdout.buffer.write(canonical(result) + b"\n")
        return 0
    except (IEHError,OSError,ValueError,TypeError,RuntimeError,KeyError) as exc:
        reason = exc.code if isinstance(exc, IEHError) else "conversation_private_state_unavailable"
        sys.stdout.buffer.write(canonical({"status":"rejected","reason":reason,**NO_RUN}) + b"\n")
        return 4
    finally:
        os.umask(old)


if __name__ == "__main__":
    raise SystemExit(main())
