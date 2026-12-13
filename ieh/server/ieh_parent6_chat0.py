"""Local Dot Chat routing, separate from every parent-6 workstation capability."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
import time

if __name__ == "__main__":  # Shell entry isolates Python from the caller's PYTHONPATH.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from ieh_parent6_status import EVIDENCE_TTL_MS, FRAME_TTL_MS, SCHEMA as STATUS_SCHEMA, SEATS, read_state_file

SCHEMA = "ieh.parent6-chat0/v1"
_ADDRESS = re.compile(r"\A\s*0(?:号)?(?=\Z|[\s,，:：])")
_TIGHT_ADDRESS = re.compile(
    r"\A\s*0(?:号)?(?=(?:做[的得]?(?:怎么样|如何)(?:了)?|"
    r"做到哪(?:了|儿|一步)?|(?:当前)?进度(?:怎么样(?:了)?|如何)?|(?:审片|评审)(?:进度|状态|进展))[\s。？！?!]*\Z)"
)
_DELIMITERS = re.compile(r"\A[\s,，:：]+")
_GOAL = re.compile(r"(?:[a-f0-9]{24}|[a-f0-9]{64})")
_SAVED_GOAL = re.compile(r"[a-f0-9]{64}")
_OPERATION = re.compile(r"[a-f0-9]{32}")
_REF = re.compile(r"r-[a-f0-9]{32}")
_COUNTER = re.compile(r"[1-9][0-9]{0,18}")
_MAX_COUNTER = "9223372036854775807"
_MAX_TIME = 8_640_000_000_000_000

_PROGRESS = re.compile(
    r"(?:做[的得]?(?:怎么样|如何)|做到.{0,5}(?:哪|什么程度|怎么样|如何)|还差(?:什么|多少)|"
    r"(?:工作|工位|项目|目标|当前|最新|实际|推进|现在|[1-6]\s*号)(?:的)?(?:进度|近况|状态)|"
    r"(?:汇报|报告|说说|看看|查(?:看|一下)?|读一下|告诉我).{0,8}(?:进度|工位状态|做到哪)|"
    r"进度.{0,6}(?:如何|怎么样|到哪|多少)|还在(?:推进|工作|运行)|"
    r"(?:工位|[1-6]\s*号).{0,8}(?:都在|在不在|在做|忙不忙|工作吗)|"
    r"(?:都|全部)(?:在|还在)(?:工作|运行|推进)|(?:完成|做完|做好|结束)(?:了)?(?:吗|没(?:有)?)|"
    r"(?:goal|work)\s+(?:progress|status)|(?:how is|check|show|report).{0,24}(?:progress|status))",
    re.IGNORECASE,
)
_SHORT_PROGRESS = frozenset(("进度", "状态", "近况", "进展", "汇报进度", "汇报一下", "status", "progress"))
_MUTATION = re.compile(
    r"\A(?:\s*(?:请|麻烦|帮我|帮忙|立刻|马上|先|重新|再(?:次)?|然后|同时|接着|能不能|可不可以|please\b))*\s*"
    r"(?:停掉|停工|停止|暂停|终止|取消|关闭|启动|开始派|重启|恢复|唤醒|派工|派发|改写|写|生成|解释|翻译|教我|聊聊|讨论|举例|"
    r"(?:把|让|叫|通知|催|联系)\s*(?:工位|工作站)?\s*[1-6](?![0-9])|"
    r"(?:把|给)\s*(?:工位|工作站)|(?:去)?(?:问(?:问|一下)?|联系|找)\s*(?:工位|工作站|工作中的)|"
    r"(?:stop|pause|cancel|resume|(?:re-?)?dispatch|restart|contact)\b)",
    re.IGNORECASE,
)
_CLAUSE = re.compile(r"[,，。；;！!？?\n]+|然后|接着")
_REVIEW_TOPIC = re.compile(r"审片|评审")
_REVIEW_QUERY = re.compile(
    r"\A\s*(?:请\s*|麻烦\s*)?(?:(?:帮我\s*)?(?:查看|查一下|看一下|看看|说说|告诉我)\s*)?"
    r"(?:(?:当前|现在|最新)\s*)?(?:审片|评审)(?:的)?\s*(?:进度|状态|进展|怎么样了?|到哪了?|通过了吗|办完了吗)"
    r"[\s。！？!?]*\Z"
)
_TRAINING_QUERY = re.compile(
    r"(?:训练(?:模式)?|training)[^，。；;,]{0,16}"
    r"(?:进度|进展|状态|验证结果|改进如何|有没有改进|候选有没有|出来了吗|待批准|做到哪|到哪|做完|怎么样|status|progress)"
    r"|(?:进度|进展|状态|查询|查看|看看)[^，。；;,]{0,8}(?:训练(?:模式)?|training)(?:进度|状态|进展)?",
    re.IGNORECASE,
)
_TRAINING_CLAUSE = re.compile(r"[,，。；;！!？?\n]+|然后|接着|并(?:且)?|同时|再(?:次)?")
_TRAINING_CONTROL = re.compile(
    r"\A\s*(?:(?:请|麻烦|帮我|先|现在|立即|去|直接|再)\s*)*"
    r"(?:重跑|重新训练|重新评估|开始训练|运行训练|执行训练|启动训练|开启训练|启用|停用|关闭|"
    r"批准|拒绝|应用|发布|合并|提交|消费|run\b|approve\b|reject\b|apply\b)",
    re.IGNORECASE,
)
_LABEL = {
    "STARTED": ("working", "工作中", "开工"),
    "PROGRESS": ("working", "工作中", "有进展回执"),
    "SUCCEEDED": ("idle", "空闲", "已完成"),
    "RETRYABLE_FAILED": ("idle", "空闲", "待重试"),
    "FAILED": ("idle", "空闲", "失败"),
}
_UNCONFIRMED = "当前目标的工位进度无法确认。"
_EXTERNAL_UNAVAILABLE = "暂时读不到外置状态源，当前目标的工位进度无法确认。"
_EXTERNAL_NO_FRESH = "当前目标的外置状态已接入但没有新鲜回执，工位当前状态无法确认。"
_EXTERNAL_INACTIVE = {"PAUSED": "已暂停", "CANCELLED": "已取消", "ACCEPTED": "已验收"}
_HISTORY_LABEL = {
    "STARTED": "曾开工", "PROGRESS": "有进展回执", "SUCCEEDED": "已完成",
    "RETRYABLE_FAILED": "未通过（当时可重试）", "FAILED": "失败",
}


def parse_chat0(text):
    """Return the local body, or None when this message does not address Chat 0."""
    if type(text) is not str:
        return None
    match = _ADDRESS.match(text) or _TIGHT_ADDRESS.match(text)
    if not match:
        return None
    return _DELIMITERS.sub("", text[match.end():]).rstrip()


def _is_progress(body):
    if any(_MUTATION.match(part) for part in _CLAUSE.split(body)):
        return False
    bare = body.rstrip("。！？?! .")
    return bare.casefold() in _SHORT_PROGRESS or _PROGRESS.search(body) is not None


def _match(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None


def _time(value):
    return type(value) is int and 0 < value <= _MAX_TIME


def _counter(value):
    return _match(_COUNTER, value) and (len(value) < 19 or value <= _MAX_COUNTER)


def _receipt_label(row, observed, frame_until, now):
    until = row.get("valid_until_ms")
    item = row.get("receipt")
    if (type(item) is not dict or not _time(until) or not now < until <= frame_until
            or not _match(_REF, item.get("receipt_ref")) or not _match(_OPERATION, item.get("operation_id"))
            or not _counter(item.get("round")) or not _counter(item.get("sequence"))
            or item.get("source") not in ("host", "manual_relay", "external_pull")):
        return None
    stamp = item.get("at_ms")
    if not _time(stamp) or stamp > observed or until > stamp + EVIDENCE_TTL_MS:
        return None
    kind = item.get("kind")
    tag = _LABEL.get(kind) if type(kind) is str else None
    if tag is None or tag[0] != row.get("status"):
        return None
    started = row.get("started_at_ms")
    seq = item["sequence"]
    if kind == "STARTED":
        if seq != "1" or not _time(started) or started != stamp:
            return None
    elif seq == "1" or (kind == "PROGRESS" and (not _time(started) or started > stamp)):
        return None
    source = {"manual_relay": "，6 号核对", "external_pull": "，外置回执"}.get(item["source"], "")
    return f"{row['seat']} 号{tag[1]}（第 {item['round']} 轮{tag[2]}{source}）"


def _history_label(row, observed):
    item = row.get("historical")
    if (row.get("status") != "unknown" or row.get("reason") != "expired"
            or any(field not in row or row[field] is not None
                   for field in ("receipt", "valid_until_ms", "started_at_ms"))
            or type(item) is not dict or set(item) != {"kind", "round", "at_ms"}
            or not _counter(item.get("round")) or not _time(item.get("at_ms"))
            or observed < item["at_ms"] + EVIDENCE_TTL_MS):
        return None
    tag = _HISTORY_LABEL.get(item["kind"]) if type(item["kind"]) is str else None
    if tag is None:
        return None
    return f"{row['seat']} 号上次第 {item['round']} 轮{tag}"


def _summary(data, goal_id, now):
    if (type(data) is not dict or data.get("schema") != STATUS_SCHEMA
            or data.get("goal_id") != goal_id or not _time(now)):
        return _UNCONFIRMED
    observed = data.get("observed_at_ms")
    until = data.get("valid_until_ms")
    if not _time(observed) or not _time(until) or not observed <= now < until <= observed + FRAME_TTL_MS:
        return _UNCONFIRMED
    rows = data.get("seats")
    if type(rows) is not list or len(rows) != len(SEATS):
        return _UNCONFIRMED
    by_seat = {}
    for row in rows:
        if type(row) is not dict:
            return _UNCONFIRMED
        seat = row.get("seat")
        if type(seat) is not int or seat not in SEATS or seat in by_seat:
            return _UNCONFIRMED
        by_seat[seat] = row

    # Only the authorized external reader adds this context. Legacy frames
    # keep their original display and cannot use the external history field.
    external = "external_context" in data
    if external:
        context = data["external_context"]
        if (not _match(_SAVED_GOAL, goal_id) or type(context) is not dict
                or set(context) != {"availability", "goal_phase"}):
            return _UNCONFIRMED
        availability, phase = context["availability"], context["goal_phase"]
        if type(availability) is not str:
            return _UNCONFIRMED
        if availability == "unavailable" and phase is None:
            return _EXTERNAL_UNAVAILABLE
        if availability != "available" or type(phase) is not str:
            return _UNCONFIRMED
        if phase in _EXTERNAL_INACTIVE:
            return f"当前目标{_EXTERNAL_INACTIVE[phase]}，外置状态已接入，工位当前状态无法确认。"
        if phase != "ACTIVE":
            return _UNCONFIRMED

    confirmed, unknown, history = [], [], []
    for seat in SEATS:
        row = by_seat[seat]
        receipt = row.get("receipt")
        label = (_receipt_label(row, observed, until, now)
                 if not external or (type(receipt) is dict and receipt.get("source") == "external_pull")
                 else None)
        if label is not None:
            confirmed.append(label)
            continue
        unknown.append(str(seat))
        if external:
            old = _history_label(row, observed)
            if old is not None:
                history.append(old)
    if not confirmed:
        summary = _EXTERNAL_NO_FRESH if external else _UNCONFIRMED
    else:
        if unknown:
            confirmed.append("、".join(unknown) + " 号无法确认")
        summary = "当前目标：" + "；".join(confirmed) + "。"
    if history:
        summary += "历史回执（当前状态不明）：" + "；".join(history) + "。"
    return summary


class _ExternalProgress:
    # Only the verified, fixed local reader creates this type. A dict supplied
    # by an injected generic reader or worker text cannot add these facts.
    __slots__ = ("frame", "continuity", "project")
    def __init__(self, frame, continuity, project):
        self.frame,self.continuity,self.project=frame,continuity,project


def _continuity_note(local, goal_id, now):
    frame,proof=local.frame,local.continuity
    observed,until=proof.get("observed_at_ms"),proof.get("valid_until_ms")
    if (proof.get("schema")!="ieh.parent6-continuity/v1" or proof.get("status")!="observed"
            or proof.get("goal_id")!=goal_id or proof.get("project_id")!=local.project
            or proof.get("goal_phase")!="ACTIVE" or proof.get("plan_state")!="not_configured"
            or proof.get("dispatch_performed") is not False or proof.get("messages_sent")!=0
            or not _time(observed) or not _time(until) or not observed<=now<until<=observed+FRAME_TTL_MS
            or observed!=frame.get("observed_at_ms")):
        return ""
    rows=proof.get("lanes")
    if type(rows) is not list or len(rows)!=5:
        return ""
    live={row["seat"]:row for row in frame["seats"]}
    verified={}
    for row in rows:
        if (type(row) is not dict or type(row.get("seat")) is not int or not 1<=row["seat"]<=5
                or row["seat"] in verified):
            return ""
        verified[row["seat"]]=row
    found=[]
    for seat,row in sorted(verified.items()):
        actual=live.get(seat)
        n=row.get("round")
        if (not actual or type(n) is not int or not 1<=n<=int(_MAX_COUNTER)
                or not _match(_OPERATION,row.get("operation_id"))
                or row.get("active_work_confirmed") is not False or row.get("can_offer") is not False):
            continue
        checkpoint=actual.get("receipt")
        state,reason=row.get("state"),actual.get("reason")
        if state=="queued" and reason=="awaiting_start" and checkpoint is None:
            meaning="已排队但未开工（续做故障）"
        elif state=="awaiting_reconciliation" and reason=="awaiting_reconciliation" and checkpoint is None:
            meaning="等待原操作对账，当前未确认运行"
        elif state=="stale_receipt" and reason=="expired" and checkpoint is None:
            history=actual.get("historical")
            if (type(history) is not dict or history.get("round")!=str(n)
                    or history.get("kind") not in ("STARTED","PROGRESS")
                    or _history_label(actual,observed) is None):
                continue
            meaning="开工回执已过期，当前无法确认"
        elif (state=="no_approved_successor" and reason=="settled" and type(checkpoint) is dict
              and checkpoint.get("operation_id")==row.get("operation_id")
              and checkpoint.get("round")==str(n) and checkpoint.get("kind")=="SUCCEEDED"
              and _receipt_label(actual,observed,frame["valid_until_ms"],now) is not None):
            meaning="本轮已结算，尚无获准的下一轮"
        else:
            continue
        found.append(f"{seat} 号第 {n} 轮{meaning}")
    return "续做证据："+"；".join(found)+"。" if found else ""


def _reply(kind, summary):
    addressed = kind != "not_addressed"
    return {
        "schema": SCHEMA, "addressed": addressed, "actor": "dot_chat" if addressed else None,
        "kind": kind, "summary": summary,
    }


def route_chat0(text, *, goal_id=None, load_status=None, now_ms=None, load_training_status=None,
                load_review_status=None):
    """Classify one incoming message. Only a progress query may perform one status read.

    The host owns the viewer/current-Goal authorization and injects only the status
    reader, not a clock-based scheduler, a workstation object or a messaging tool.
    """
    body = parse_chat0(text)
    if body is None:
        return _reply("not_addressed", "这条消息没有寻址 0 号 Dot Chat。")
    if _REVIEW_TOPIC.search(body):
        # This never borrows the ordinary progress/training reader. Requesting
        # review status mixed with a render, approval or any other instruction
        # is ordinary chat and opens no status source.
        if not _REVIEW_QUERY.fullmatch(body):
            return _reply("chat", "这是 0 号 Dot Chat 消息，不会派给工位。")
        from ieh_workflow_review_view import review_summary
        view=None
        if _match(_SAVED_GOAL,goal_id) and callable(load_review_status):
            try:
                view=load_review_status()
            except Exception:
                pass
        return _reply("progress",review_summary(view,expected_goal_id=goal_id))
    if _TRAINING_QUERY.search(body):
        if any(_MUTATION.match(part) or _TRAINING_CONTROL.match(part) for part in _TRAINING_CLAUSE.split(body)):
            return _reply("chat", "这是 0 号 Dot Chat 消息，不会派给工位。")
        from ieh_training_mode_status import UNCONFIRMED, chat0_training_summary
        if not callable(load_training_status):
            return _reply("progress", UNCONFIRMED)
        try:
            view = load_training_status()
        except Exception:
            return _reply("progress", UNCONFIRMED)
        return _reply("progress", chat0_training_summary(view))
    if not _is_progress(body):
        return _reply("chat", "这是 0 号 Dot Chat 消息，不会派给工位。")
    if not _match(_GOAL, goal_id) or not callable(load_status):
        return _reply("progress", _UNCONFIRMED)
    try:
        view = load_status(goal_id)
    except Exception:  # Unavailable/untrusted source must not trigger a fallback ping.
        return _reply("progress", _UNCONFIRMED)
    now = time.time_ns() // 1_000_000 if now_ms is None else now_ms
    if type(view) is _ExternalProgress:
        summary=_summary(view.frame,goal_id,now)
        if summary not in (_UNCONFIRMED,_EXTERNAL_UNAVAILABLE):
            summary+=_continuity_note(view,goal_id,now)
        return _reply("progress",summary)
    return _reply("progress", _summary(view, goal_id, now))


def _read_asserted_current(path, goal_id):
    """The caller cannot turn --goal-id into an old-goal selector."""
    from ieh_goal_user_entry import show_goal

    def confirmed_id():
        return show_goal().get("goal_text_sha256")

    if confirmed_id() != goal_id:
        return None  # Do not even open the ledger for a mismatch.
    snapshot = read_state_file(path, goal_id)
    # Discard a read whose canonical owner Goal changed while it was in flight.
    return snapshot if confirmed_id() == goal_id else None


def _read_external_current(state_dir, project_id, goal_id, *, now_ms=None):
    from ieh_parent6_external_status import DB_NAME, _private_database_identity, _project_for, read_external_status
    now=time.time_ns()//1_000_000 if now_ms is None else now_ms
    def ordinary():
        return read_external_status(state_dir,goal_id,project_id=project_id,now_ms=now)
    try:
        from ieh_goal_user_entry import show_goal
        from ieh_parent6_continuity import read_status
        path=Path(state_dir)
        if (not _match(_SAVED_GOAL,project_id) or show_goal().get("goal_text_sha256")!=goal_id
                or _project_for(path,goal_id)!=project_id):
            return ordinary()
        identity=_private_database_identity(path/DB_NAME)
        if identity is None:
            return ordinary()
        frame=ordinary()
        if frame.get("external_context")!={"availability":"available","goal_phase":"ACTIVE"}:
            return frame
        # No plan path, parent credential, work body, external message, or
        # dispatch handle is passed or discovered during this read.
        extra=read_status(path,goal_id,project_id=project_id,now_ms=now)
        if (type(extra) is not dict or _private_database_identity(path/DB_NAME)!=identity
                or _project_for(path,goal_id)!=project_id or show_goal().get("goal_text_sha256")!=goal_id):
            return ordinary()
        return _ExternalProgress(frame,extra,project_id)
    except (ImportError,OSError,TypeError,ValueError,LookupError,RuntimeError):
        return ordinary()


def read_host_status(database=None, goal_id=None, external_state=None, external_project=None):
    """Fixed-scope MCP reader; only trusted host startup config supplies bindings."""
    if external_state is not None or external_project is not None:
        # Even an unavailable explicit external selection never reads another source.
        return route_chat0("0 进度", goal_id=goal_id,
                           load_status=lambda expected: _read_external_current(external_state, external_project, expected))
    reader = None
    if type(database) is str and _match(_SAVED_GOAL, goal_id):
        path = Path(database)
        if path.is_absolute() and ".." not in path.parts:
            reader = lambda expected: _read_asserted_current(path, expected)
    return route_chat0("0 进度", goal_id=goal_id, load_status=reader)


def _read_training_current(state_dir, scope_id):
    from ieh_training_mode_status import read_training_status
    return read_training_status(state_dir, scope_id)


def read_host_training_status(state_dir=None, scope_id=None):
    return route_chat0("0 训练进度", load_training_status=lambda: _read_training_current(state_dir, scope_id))


def main(argv=None):
    parser = argparse.ArgumentParser(allow_abbrev=False, description="Classify a 0号 Dot Chat message; no workstation actions")
    incoming = parser.add_mutually_exclusive_group(required=True)
    incoming.add_argument("--text", help="one incoming message")
    incoming.add_argument("--stdin", action="store_true", help="read the message from standard input")
    parser.add_argument("--goal-id", help="assert the current owner's saved Goal SHA-256; never selects old Goals")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--database", help="this Goal's private local state database, opened read-only")
    source.add_argument("--external-state", help="this Goal's private external runner state directory, read only")
    source.add_argument("--training-state", help="this run's private local Training state directory")
    parser.add_argument("--training-scope-id", help="this run's exact local Training scope ID")
    parser.add_argument("--external-project-id", help="this external runner's exact enrolled project ID")
    parser.add_argument("--plain", action="store_true", help="print only the Chinese summary")
    args = parser.parse_args(argv)
    if args.external_state is not None or args.external_project_id is not None:
        reader = lambda goal_id: _read_external_current(args.external_state, args.external_project_id, goal_id)
    else:
        reader = (lambda goal_id: _read_asserted_current(args.database, goal_id)) if args.database else None
    text = sys.stdin.read() if args.stdin else args.text
    training_reader = (lambda: _read_training_current(args.training_state, args.training_scope_id)
                       ) if args.training_state is not None or args.training_scope_id is not None else None
    result = route_chat0(text, goal_id=args.goal_id, load_status=reader, load_training_status=training_reader)
    print(result["summary"] if args.plain else json.dumps(result, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
