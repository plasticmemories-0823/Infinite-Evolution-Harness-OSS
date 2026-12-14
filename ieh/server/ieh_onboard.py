"""First-install delivery record for the authorized Dot host (Linux only).

No chat, storage, model, process or network client lives here. The host verifies
the original audience and authority, reads back its own writes, and supplies
domain-separated digests, never raw room IDs, receipts, messages or credentials.
A local digest is not authentication of a host. As with the connector, this
assumes a trusted local OS principal, a verified installation and local flock.
"""
from __future__ import annotations

import argparse
import fcntl
import os
from pathlib import Path
import re
import secrets
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import ieh_bundle as bundle
import ieh_connect as connection
from ieh_support import IEHError, canonical, exact, issha, loads, sha


SCHEMA = "ieh.onboarding/v1"
GUIDE = "ieh-user-guide.zh-CN.md"
ITEMS = ("manual", "message", "attachment")
STATE = "state.json"
INVALID = "onboarding_record_invalid"
BAD = "invalid_arguments"
BOUNDARY = dict(native_host_connected=False, automatic_dispatch=False,
                task_authorized=False, live_presence_verified=False)

# No account or changing receipt counts in the body. Report the actual current
# connection result separately. This body must be byte-stable across retries.
MESSAGE = (
    "IEH 已在本机安装并核验。安装本身不派工、不唤醒工位、不调用模型。模型预设不等于接通：0/6 表示尚无工位通过验证，6/6 还要看 6 号是否验收，不代表实时在线。\n\n"
    "直接在这里说：\n"
    "• “0：查进度。”0 号就是这个聊天入口。工作期间默认约每 5 分钟只读核对 1–6 号的记录，不找工位问。有新进展才报，只附匹配的新阶段性成品图。这需要宿主调度已获准并生效，安装不设定时任务。\n"
    "• “6：请核对这份报告。”接通后，交给 IEH 的工作默认按原话转达给 6 号，由 6 号分给直属的 1–5 号。\n"
    "• “0：排队两件：配图，给海报画背景；校对，检查标题错字。”任务名自定。排队不打断 6 号，上一项确认完成才转交下一条原文。\n"
    "• “重启所有工位。”只有你明确要求才换新会话，不继承旧聊天。保留父子关系、模型、思考档位、原目标和队列。在途结果不明时不重派；取消目标要另行指明。\n\n"
    "Goal：说明目标和验收条件。Plan：先看计划，你本人在原对话点批准，批准不等于开工。训练默认关闭，只评测流程，不训练模型权重。\n\n"
    "断线后先核对原目标和回执再恢复。可说“打开本机工作台”，没有原生 Dot 前端。离线可跳过去噪准备。有权限时，Dot 会把完整说明书存入你的私人文件库，并附回这里。随时可问“查 IEH 使用说明”。"
)


class OnboardError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def need(condition, code=INVALID):
    if not condition:
        raise OnboardError(code)


def digest(value):
    return issha(value) and value != "0" * 64


def _contents(root, prefix):
    """Revalidate the active payload and project only non-identifying facts."""
    pin = bundle.current(root)
    base = prefix / "releases" / pin / "ieh"
    need(issha(pin) and base == Path(__file__).resolve().parents[1],
         "onboarding_release_mismatch")
    with bundle.directory(root, "releases") as releases:
        bundle.release(releases, pin, pin)
        with bundle.directory(releases, pin, "ieh", "docs") as docs:
            guide = bundle.read(docs, GUIDE, (0o600,), 1 << 20)
    need(guide.decode("utf-8").strip(), "onboarding_manual_invalid")
    location = prefix / "connection"
    # status is read-only even for the first welcome. Never prepare, join,
    # accept, or create an active job as a side effect of document delivery.
    record = connection.connect(connection.arguments(["status", "--workspace", str(location)]))
    body = MESSAGE.encode("utf-8")
    parts = {
        "manual": {"path": "docs/" + GUIDE, "bytes": len(guide), "content_sha256": sha(guide)},
        "message": {"text": MESSAGE, "bytes": len(body), "content_sha256": sha(body)},
        "attachment": {"bytes": len(guide), "content_sha256": sha(guide)},
    }
    return pin, record, parts


def _fresh(ident):
    return dict(schema=SCHEMA, installation_id=ident, target_sha256=None, items={
        i: dict(status="pending", attempt_id=None, evidence_sha256=None,
                last_absence_sha256=None) for i in ITEMS
    })


def _valid(state, ident):
    need(exact(state, "schema", "installation_id", "target_sha256", "items")
         and state["schema"] == SCHEMA and state["installation_id"] == ident
         and exact(state["items"], *ITEMS))
    target, items = state["target_sha256"], state["items"]
    need(digest(target) and target != ident)
    attempts, proofs = set(), set()
    for key in ITEMS:
        row = items[key]
        need(exact(row, "status", "attempt_id", "evidence_sha256", "last_absence_sha256"))
        stage = row["status"]
        need(stage in ("pending", "sending", "verified"))
        for name, required in (("attempt_id", stage != "pending"),
                               ("evidence_sha256", stage == "verified")):
            need(digest(row[name]) if required else row[name] is None)
        if row["attempt_id"]:
            attempts.add(row["attempt_id"])
        for field in ("evidence_sha256", "last_absence_sha256"):
            value = row[field]
            if value is not None:
                need(digest(value) and value not in proofs)
                proofs.add(value)
    need((attempts or proofs) and not attempts.intersection(proofs)
         and not ({ident, target} & (proofs | attempts)))
    if items["attachment"]["status"] != "pending":
        need(items["manual"]["status"] == "verified")


def _load(fd, pin, ident):
    for name in os.listdir(fd):
        need(name == STATE or re.fullmatch(r"\.new-[0-9a-f]{32}", name))
        need(connection.private(os.stat(name, dir_fd=fd, follow_symlinks=False)))
    raw = bundle.read(fd, STATE, (0o600,), 8192)
    obj = loads(raw, 8192, INVALID)
    # Only the installer can create the initial marker, before activation.
    # Losing a state file after activation is never interpreted as first use.
    if obj == dict(first_for=pin, directory=str(os.fstat(fd).st_ino)):
        return _fresh(ident), raw
    need(exact(obj, "record", "record_sha256")
         and obj["record_sha256"] == sha(canonical(obj["record"])))
    _valid(obj["record"], ident)
    return obj["record"], raw


def _save(fd, previous, state):
    raw = canonical(dict(record=state, record_sha256=sha(canonical(state)))) + b"\n"
    name = ".new-" + secrets.token_hex(16)
    bundle.write(fd, name, raw)
    need(bundle.read(fd, STATE, (0o600,), 8192) == previous)
    os.replace(name, STATE, src_dir_fd=fd, dst_dir_fd=fd)
    os.fsync(fd)
    need(bundle.read(fd, STATE, (0o600,), 8192) == raw)


def _change(action, req, state, parts):
    """Return True only to the sole claimant; no TTL or automatic reissue."""
    need(type(req) is dict, BAD)
    need(req.get("installation_id") == state["installation_id"], "onboarding_wrong_installation")
    target, item = req.get("target_sha256"), req.get("item")
    need(digest(target) and target != state["installation_id"], BAD)
    need(state["target_sha256"] in (None, target), "onboarding_wrong_audience")
    rows = state["items"]
    if action == "begin":
        need(exact(req, "installation_id", "target_sha256", "item")
             and item in (*ITEMS, "combined"), BAD)
        keys = ("message", "attachment") if item == "combined" else (item,)
        if any(rows[k]["status"] != "pending" for k in keys):
            return False
        if "attachment" in keys:
            need(rows["manual"]["status"] == "verified", "onboarding_manual_not_verified")
        state["target_sha256"] = target
        attempt = secrets.token_hex(32)
        for key in keys:
            rows[key].update(status="sending", attempt_id=attempt)
        return True

    result = req.get("result")
    need(item in ITEMS and result in ("found", "unknown", "absent"), BAD)
    checks = ("writer_stopped", "authoritative_absence", "retry_authorized") if result == "absent" else ()
    need(exact(req, "installation_id", "target_sha256", "item", "result",
               "attempt_id", "content_sha256", "evidence_sha256", *checks), BAD)
    need(all(req[k] is True for k in checks), "onboarding_retry_unconfirmed")
    row, proof = rows[item], req["evidence_sha256"]
    need(digest(req["attempt_id"]) and req["attempt_id"] == row["attempt_id"],
         "onboarding_attempt_mismatch")
    need(req["content_sha256"] == parts[item]["content_sha256"], "onboarding_content_mismatch")
    if row["status"] == "verified":
        need(result == "found" and proof == row["evidence_sha256"], "onboarding_receipt_conflict")
        return False
    need(row["status"] == "sending", "onboarding_no_active_write")
    if result == "unknown":
        need(proof is None, BAD)
        return False
    # Different evidence domains even for a single host card with an attachment.
    need(digest(proof) and proof not in {p["content_sha256"] for p in parts.values()}
         and not any(proof in r.values() for r in rows.values())
         and proof not in (state["installation_id"], target), "onboarding_evidence_invalid")
    if result == "found":
        row.update(status="verified", evidence_sha256=proof)
    else:
        row.update(status="pending", attempt_id=None, last_absence_sha256=proof)
    return False


def _view(state, parts, record, pin, granted):
    rows = state["items"]
    pending = [k for k in ITEMS if rows[k]["status"] == "pending"]
    uncertain = [k for k in ITEMS if rows[k]["status"] == "sending"]
    status = ("sending" if uncertain else "delivered" if not pending else
              "partial" if len(pending) < len(ITEMS) else "pending")
    return dict(schema=SCHEMA, status=status, granted=granted,
                installation="current_verified", manifest_sha256=pin,
                installation_id=state["installation_id"], target_sha256=state["target_sha256"],
                connection_status=record["status"], external_verified_count=record["external_verified_count"],
                accepted_evidence_verified=record["accepted_evidence_verified"],
                pending=pending, uncertain=uncertain, evidence_source="host_reported_readback",
                host_launcher_suffix="current/ieh/bin/ieh-onboard-dot",
                host_handoff=dict(caller="0", audience="original_private_chat",
                                  action="none" if status == "delivered" else "next",
                                  before_connection=True,
                                  connection_requires_separate_authorization=True),
                **BOUNDARY, **{k: {**parts[k], **rows[k]} for k in ITEMS})


def run(action: str, prefix: Path, request: dict | None = None):
    """Installed host bridge API. Only begin + granted:true permits an attempt."""
    try:
        prefix = Path(prefix)
        need(action in ("status", "begin", "reconcile")
             and (action != "status" or request is None)
             and prefix.anchor == "/" and len(prefix.parts) >= 3 and ".." not in prefix.parts
             and str(prefix).isprintable(), BAD)
        with connection.directory(prefix) as root:
            # Shared with bundle switch/rollback. No lockfile creation on read.
            connection.take_lock(root, fcntl.LOCK_SH if action == "status" else fcntl.LOCK_EX)
            pin, record, parts = _contents(root, prefix)
            with bundle.directory(root, "onboarding") as delivery:
                root_st, book_st = os.fstat(root), os.fstat(delivery)
                ident = sha(canonical([SCHEMA, str(prefix), root_st.st_dev, root_st.st_ino,
                                       book_st.st_dev, book_st.st_ino, pin, record["connection_id"]]))
                state, raw = _load(delivery, pin, ident)
                before = canonical(state)
                granted = action != "status" and _change(action, request, state, parts)
                if canonical(state) != before:
                    _valid(state, ident)
                    _save(delivery, raw, state)
                with connection.directory(prefix) as again, bundle.directory(again, "onboarding") as folder:
                    need(os.path.samestat(root_st, os.fstat(again))
                         and os.path.samestat(book_st, os.fstat(folder))
                         and bundle.current(again) == pin, "onboarding_scope_changed")
                return _view(state, parts, record, pin, granted)
    except OnboardError:
        raise
    except IEHError as exc:
        raise OnboardError(INVALID if exc.code == INVALID else "onboarding_installation_unconfirmed") from None
    except Exception:
        # Never echo an unexpected local backend failure or its arguments.
        raise OnboardError("onboarding_state_unavailable") from None


class _Parser(argparse.ArgumentParser):
    def error(self, _):
        raise OnboardError(BAD)


def main(argv=None):
    os.umask(0o077)
    parser = _Parser(prog="ieh-onboard", allow_abbrev=False,
                     description="Local first-install receipts only. No delivery or task execution.")
    parser.add_argument("action", choices=("status", "begin", "reconcile"))
    parser.add_argument("--prefix", action=connection.Once, required=True, metavar="ABS")
    try:
        args = parser.parse_args(argv)
        data = None if args.action == "status" else loads(sys.stdin.buffer.read(4097), 4096, BAD)
        result, code = run(args.action, Path(args.prefix), data), 0
    except (OnboardError, connection.Usage, IEHError, OSError) as err:
        reason = getattr(err, "code", BAD)
        result = dict(schema=SCHEMA, status="blocked", granted=False, reason=reason, **BOUNDARY)
        code = 2 if reason == BAD else 4
    sys.stdout.buffer.write(canonical(result) + b"\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
