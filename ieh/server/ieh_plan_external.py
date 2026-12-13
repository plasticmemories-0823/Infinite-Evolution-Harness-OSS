"""Retained Dot-room approval to a real external, read-only Plan action."""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import ieh_plan_draft as draft
import ieh_plan_dot_root as root
import ieh_plan_room_binding as bind
from ieh_plan_apply import _read_local, _write_local
from ieh_support import IEHError, ROOT, canonical, exact, issha, loads, sha, small

SCHEMA = "ieh.plan-external-doc-review/v1"
LOCAL = "ieh-plan-external-binding.json"
HOST = "ieh-plan-external-events.json"
ACTION = "read-candidate-readme-help"
FILES = ("README.md", "docs/ieh-help.zh-CN.md")
MAX_FILE = 512 * 1024
LIMIT = 24 * 1024
SOURCE = "external_local_readonly"
ID = re.compile(r"[a-f0-9]{32}")
WORK = ("goal_id", "seat", "work_operation_id")
ENV = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
NO_EFFECT = {"native_codex_or_work_proven": False, "new_task_created": False,
             "project_files_changed": False, "paid_api_called": False}


def need(ok, why):
    if not ok:
        raise IEHError(why)


def work_ok(work):
    return (exact(work, *WORK) and issha(work["goal_id"]) and small(work["seat"], 1, 6)
            and type(work["work_operation_id"]) is str and ID.fullmatch(work["work_operation_id"]) is not None)


def _absolute(path):
    need(path.is_absolute() and ".." not in path.parts and path.resolve() == path,
         "plan_external_private_absolute_directory_required")
    return path


def measure():
    """Always read only the action's fixed, contained project files."""
    rows = []
    for name in FILES:
        p = ROOT / name
        need(p.resolve(strict=True) == p, "plan_external_input_not_regular")
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            a = os.fstat(handle.fileno())
            need(stat.S_ISREG(a.st_mode) and 0 < a.st_size <= MAX_FILE, "plan_external_input_not_regular")
            data = handle.read(MAX_FILE + 1)
            b = os.fstat(handle.fileno())
            need(a.st_size == len(data) == b.st_size and a.st_mtime_ns == b.st_mtime_ns
                 and a.st_ctime_ns == b.st_ctime_ns, "plan_external_input_changed_during_read")
        rows.append({"file": name, "bytes": len(data), "sha256": sha(data)})
    return rows


def good_pins(rows):
    return (type(rows) is list and len(rows) == len(FILES)
            and all(exact(v, "file", "bytes", "sha256") and v["file"] == name
                    and small(v["bytes"], 1, MAX_FILE) and issha(v["sha256"])
                    for name, v in zip(FILES, rows)))


def _cap(value):
    need(issha(value), "plan_external_trusted_root_authority_required")
    return sha(canonical([SCHEMA, "trusted-root", value]))


def _local(folder, token=None):
    cfg = _read_local(folder, LOCAL)
    need(exact(cfg, "schema", "action", "work", "pins", "authority_sha256")
         and cfg["schema"] == SCHEMA and cfg["action"] == ACTION and work_ok(cfg["work"])
         and issha(cfg["authority_sha256"]) and good_pins(cfg["pins"]), "plan_external_invalid_binding")
    if token is not None:
        need(hmac.compare_digest(cfg["authority_sha256"], _cap(token)), "plan_external_trusted_root_authority_required")
    return cfg


def checklist(work, rows):
    """Version the actual bounded action and inspected bytes, not arbitrary executable text."""
    return {"title": "只读核验 IEH 候选 README 和帮助说明",
            "goal": ("在原对话批准后，仅核对候选中的 README.md 和 docs/ieh-help.zh-CN.md 可读且内容与展示版本一致。"
                     f"由外置工位 {work['seat']} 执行一次，目标 {work['goal_id'][:12]}，"
                     f"原工位操作 {work['work_operation_id'][:12]}，文件内容摘要 {sha(canonical(rows))[:16]}。"),
            "steps": [
                {"seat": work["seat"], "text": "仅在隔离本机读取两份文件，计算大小和 SHA-256；不联网、不读其它文件。"},
                {"seat": work["seat"], "text": "只在私有 Plan 验收目录写授权记录和核验回执，不改项目文件或现用配置。"},
                {"seat": work["seat"], "text": "核验完成即止，不开启新 Dot/Codex 任务、不唤醒其他工位、不开付费调用。"},
            ]}


def prepare(path, *, room, owner, work, token):
    need(bind.identifier(room) and bind.identifier(owner) and work_ok(work), "plan_external_exact_scope_required")
    cfg = {"schema": SCHEMA, "action": ACTION, "work": work, "pins": measure(), "authority_sha256": _cap(token)}
    draft.create(_absolute(path), checklist(work, cfg["pins"]), 6, for_review=True)
    snap = bind.review_snapshot(path)
    with draft._locked(path, writing=True) as fd:
        need(_read_local(fd, LOCAL, missing=True) is None, "plan_external_already_initialized")
        _write_local(fd, LOCAL, cfg)
        _write_local(fd, root.CONFIG, {"room_id": room, "owner_id": owner, "snapshot": snap,
                                     "created_ms": bind.clock_ms(), "ack": None})
    return root.output_question(snap)


def _reobserve(path, known, token):
    with draft._locked(_absolute(path), writing=True) as fd:
        cfg = _local(fd, token)
        rec = _read_local(fd, root.CONFIG)
        need(exact(rec, "room_id", "owner_id", "snapshot", "created_ms", "ack"), "plan_external_bad_room_record")
        old = bind.read(fd, root.root_scope(rec))
        need(old is None or old["operation"] is None, "plan_external_previous_claim_no_revision")
        saved = draft._read_state(fd)
        draft._active(saved, known)
        cfg["pins"] = measure()
        entry = draft._append(saved, checklist(cfg["work"], cfg["pins"]), True)
        draft._write(fd, saved)
        shown = draft._view(saved, entry)
        snap = {"plan_id": shown["plan_id"], "revision_sha256": shown["revision_sha256"],
                "review_sha256": sha(canonical(shown)), "plan_scope_sha256": bind.draft_scope(fd, shown["plan_id"]),
                "draft": shown}
        _write_local(fd, LOCAL, cfg)
        _write_local(fd, root.CONFIG, {**rec, "snapshot": snap, "created_ms": bind.clock_ms(), "ack": None})
    return root.output_question(snap)


def _signed(frame, seed):
    return {"frame": frame, "mac": hmac.digest(bytes.fromhex(seed), canonical(frame), "sha256").hex()}


def _netns():
    return os.readlink("/proc/self/ns/net")


def _worker(raw):
    """Child-only private pipe contract, never a user-input execution mode."""
    need(exact(raw, "job", "seed", "parent_netns") and issha(raw["seed"]), "plan_external_invalid_pipe")
    job = raw["job"]
    need(exact(job, "operation", "work", "pins", "expires_ms", "turn_id") and work_ok(job["work"])
         and good_pins(job["pins"]) and bind.identifier(job["turn_id"])
         and small(job["expires_ms"], bind.clock_ms() + 1, bind.clock_ms() + root.TTL_MS)
         and _netns() != raw["parent_netns"], "plan_external_worker_not_isolated")
    operation = job["operation"]
    need(exact(operation, "operation_id", "room_id", "thread_id", "plan_id", "revision_sha256")
         and issha(operation["operation_id"]) and issha(operation["revision_sha256"])
         and all(bind.identifier(operation[k]) for k in ("room_id", "thread_id", "plan_id")),
         "plan_external_worker_bad_operation")
    context = {"contract_sha256": sha(canonical(job)), "worker_pid": os.getpid(),
               "network_namespace": _netns(), "operation_id": operation["operation_id"]}
    _emit(_signed({**context, "kind": "STARTED", "at_ms": bind.clock_ms(), "rows": None}, raw["seed"]))
    actual = measure()
    need(actual == job["pins"], "plan_external_input_changed")
    _emit(_signed({**context, "kind": "COMPLETED", "at_ms": bind.clock_ms(), "rows": actual}, raw["seed"]))


def _emit(value):
    sys.stdout.buffer.write(canonical(value) + b"\n")
    sys.stdout.buffer.flush()


def _decode_events(output, seed, job, before, parent_netns, *, completed):
    if not output or len(output) > LIMIT:
        return []
    frames = []
    job_hash = sha(canonical(job))
    for line in output.splitlines()[:2]:
        try:
            envelope = loads(line, LIMIT, "plan_external_bad_child_receipt")
            need(exact(envelope, "frame", "mac") and issha(envelope["mac"])
                 and hmac.compare_digest(envelope["mac"], _signed(envelope["frame"], seed)["mac"]),
                 "plan_external_bad_child_receipt")
            frame = envelope["frame"]
            need(exact(frame, "contract_sha256", "worker_pid", "network_namespace", "operation_id",
                       "kind", "at_ms", "rows")
                 and frame["contract_sha256"] == job_hash and frame["operation_id"] == job["operation"]["operation_id"]
                 and small(frame["worker_pid"], 1, 1 << 31)
                 and type(frame["network_namespace"]) is str and frame["network_namespace"] != parent_netns
                 and small(frame["at_ms"], before, min(bind.clock_ms(), job["expires_ms"])),
                 "plan_external_bad_child_receipt")
            if not frames:
                need(frame["kind"] == "STARTED" and frame["rows"] is None, "plan_external_missing_started")
            else:
                need(completed and frame["kind"] == "COMPLETED" and frame["rows"] == job["pins"]
                     and frame["at_ms"] >= frames[0]["at_ms"] and
                     all(frame[x] == frames[0][x] for x in ("worker_pid", "network_namespace")),
                     "plan_external_bad_child_terminal")
        except IEHError:
            break
        frames.append(frame)
    return frames


class ReadOnlyWorkerPort(root.BoundRootPort):
    def start_existing_once(self, scope, operation, shown, approved):
        limit = approved["not_after_ms"]
        if (self.selection is None or approved["card_id"] != self.selection["reply_to"]
                or approved["choice_message_id"] != self.selection["message_id"]
                or approved["review_sha256"] != sha(canonical(shown)) or bind.clock_ms() >= limit):
            return False
        # The existing room binding already holds the one-shot plan lock here.
        with draft._directory(self.path, False) as fd:
            cfg = _local(fd)
            need(bind.draft_scope(fd, shown["plan_id"]) == self.record["snapshot"]["plan_scope_sha256"],
                 "plan_external_original_directory_required")
            if (_read_local(fd, HOST, missing=True) is not None or measure() != cfg["pins"]
                    or checklist(cfg["work"],cfg["pins"]) != {
                        "title":shown["title"],"goal":shown["goal"],
                        "steps":[{"text":step["text"],"seat":step["seat"]} for step in shown["steps"]]}):
                return False
            job = {"operation": operation, "work": cfg["work"], "pins": cfg["pins"], "expires_ms": limit,
                   "turn_id": "external-local-worker-" + secrets.token_hex(16)}
            seed, namespace, before = secrets.token_hex(32), _netns(), bind.clock_ms()
            if limit <= before:
                return False
            wrapper = ["/usr/bin/unshare", "-Urn", "--", sys.executable, "-I", "-B",
                       str(Path(__file__).resolve()), "_worker"]
            payload = canonical({"job":job, "seed":seed, "parent_netns":namespace})
            try:
                run = subprocess.run(wrapper, cwd=ROOT, env=ENV, input=payload, capture_output=True,
                                     timeout=min(6.0, max(.001, (limit - before) / 1000)))
                observations = _decode_events(run.stdout,seed,job,before,namespace,completed=run.returncode == 0)
            except subprocess.TimeoutExpired as exc:
                observations = _decode_events(exc.output,seed,job,before,namespace,completed=False)
            if not observations:
                raise TimeoutError  # Durable reservation already exists; no repeat.
            started = {**operation,"turn_id":job["turn_id"],"phase":"started","result":None}
            events = [started]
            if len(observations)==2 and measure() == cfg["pins"]:
                result = {"summary":"本机隔离工作进程已读回并核对候选 README 与帮助说明。",
                          "artifact_sha256":sha(canonical(cfg["pins"]))}
                events.append({**started,"phase":"completed","result":result})
            _write_local(fd, HOST, {"schema":SCHEMA, "source":SOURCE, "work":cfg["work"],"events":events,
                                   "receipt_digests":[sha(canonical(x)) for x in observations[:len(events)]],
                                   "started_at_ms":observations[0]["at_ms"]})
        return True

    def lookup_existing_events(self, scope, operation):
        with draft._directory(self.path, False) as fd:
            h = _read_local(fd, HOST, missing=True)
            if h is None:
                return None
            cfg = _local(fd)
            need(exact(h,"schema","source","work","events","started_at_ms","receipt_digests")
                 and h["schema"] == SCHEMA and h["source"] == SOURCE and h["work"] == cfg["work"]
                 and small(h["started_at_ms"], self.record["ack"]["shown_ms"],
                           self.record["ack"]["shown_ms"] + root.TTL_MS)
                 and type(h["events"]) is list and len(h["events"]) in (1,2)
                 and type(h["receipt_digests"]) is list and len(h["receipt_digests"]) == len(h["events"])
                 and all(issha(d) for d in h["receipt_digests"])
                 and h["events"][0]["operation_id"] == operation["operation_id"],
                 "plan_external_bad_stored_worker_receipt")
            if len(h["events"]) == 2:
                need(h["events"][-1]["result"]["artifact_sha256"] == sha(canonical(cfg["pins"])),
                     "plan_external_worker_artifact_mismatch")
            return h["events"]


def _access(path, token=None):
    with draft._locked(_absolute(path)) as fd:
        return _local(fd,token)


def progress(path):
    cfg = _access(path)
    rec = root.load_record(path)
    metadata = {**NO_EFFECT,"source":SOURCE,**cfg["work"],"revision_sha256":rec["snapshot"]["revision_sha256"],
                "frozen_inputs_sha256":sha(canonical(cfg["pins"]))}
    if rec["ack"] is None:
        return {"schema":SCHEMA,"status":"awaiting_visible_card","start_observed":False,**metadata}
    port=ReadOnlyWorkerPort(path,rec)
    card=rec["ack"]["message_id"]
    with draft._locked(path) as fd:
        record=bind.read(fd,root.root_scope(rec))
        need(record is not None and record["offer"]["card_id"]==card and
             bind.same_offer(fd,bind.active(fd),record["offer"]), "plan_external_card_stale")
        if not record["operation"]:
            return {"schema":SCHEMA,**bind.projection(record,state="awaiting_owner_choice"),**metadata}
        events=port.lookup_existing_events(root.root_scope(rec),bind.expected_receipt(record))
        if events is not None:
            bind.verified_events(record,events)
            record={**record,"events":events}
        host = _read_local(fd, HOST, missing=True)
        return {**bind.projection(record),**metadata,
                "started_at_ms":host["started_at_ms"] if host else None,
                "worker_receipt_sha256":host["receipt_digests"] if host else [],
                "checked_files":cfg["pins"] if events and len(events)==2 else None}


def apply(path, packet, token):
    cfg=_access(path, token)
    rec=root.load_record(path)
    need(exact(packet,"verified_reply","current_work","revision_sha256")
         and packet["current_work"]==cfg["work"]
         and packet["revision_sha256"]==rec["snapshot"]["revision_sha256"], "plan_external_live_goal_revision_mismatch")
    chosen=root.intake_answer(rec,packet["verified_reply"])
    view=bind.apply_owner_reply(path,ReadOnlyWorkerPort(path,rec,chosen),room_id=rec["room_id"],
                                card_id=chosen["reply_to"],message_id=chosen["message_id"])
    return {**progress(path),"start_invoked_now":view["start_invoked_now"]}


def _cli():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument("--plan-state",type=Path,required=True)
    p.add_argument("--host-fd",type=int,help="private verified root operator capability, not a chat argument")
    verbs=p.add_subparsers(dest="action",required=True)
    new=verbs.add_parser("draft")
    for arg in ("room","owner","goal-id","work-operation"):
        new.add_argument("--"+arg,required=True)
    new.add_argument("--seat",required=True,type=int)
    revise=verbs.add_parser("revise")
    revise.add_argument("--expect",required=True)
    for name in ("register","apply","status"):
        verbs.add_parser(name)
    args=p.parse_args()
    try:
        if args.action=="status":
            result=progress(args.plan_state)
        else:
            need(args.host_fd is not None and args.host_fd>2,"plan_external_trusted_root_authority_required")
            token=os.read(args.host_fd,129).decode("ascii").strip()
            _cap(token)
            if args.action=="draft":
                result=prepare(args.plan_state,room=args.room,owner=args.owner,
                               work=dict(goal_id=args.goal_id,seat=args.seat,work_operation_id=args.work_operation),token=token)
            elif args.action=="revise":
                result=_reobserve(args.plan_state,args.expect,token)
            else:
                data=loads(sys.stdin.buffer.read(LIMIT+1),LIMIT,"plan_external_bad_verified_host_input")
                if args.action=="register":
                    _access(args.plan_state,token)
                    result={**root.register(args.plan_state,data),**NO_EFFECT,"source":SOURCE}
                else:
                    result=apply(args.plan_state,data,token)
        _emit(result)
        return 0
    except (IEHError,OSError,UnicodeError,ValueError,TypeError,KeyError):
        why=sys.exc_info()[1]
        _emit({"schema":SCHEMA,"status":"blocked","reason":getattr(why,"code","plan_external_unavailable"),**NO_EFFECT})
        return 4


if __name__=="__main__":
    if sys.argv[1:]==["_worker"]:
        try:
            _worker(loads(sys.stdin.buffer.read(LIMIT+1),LIMIT,"plan_external_invalid_pipe"))
        except (IEHError,OSError,ValueError):
            raise SystemExit(4) from None
    else:
        raise SystemExit(_cli())
