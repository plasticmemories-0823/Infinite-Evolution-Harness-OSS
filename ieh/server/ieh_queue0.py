"""A private, ordered handoff from Dot 0 to its authorized parent 6.

The host, not this CLI, reads the original private user conversation, understands
names and boundaries, checks actual receipts and talks to the assigned parent.
Raw UTF-8 data travels in private files only. CLI requests are small projections.
Only a successful *prepare* response with granted=true authorizes the host to
hand off that file, exactly once, to the named generation under its send fence.

Trust boundary: trusted host/OS principal, isolated queue and independent key.
Never expose the key, this directory or a general signing oracle to a worker.
A MAC binds a fresh observation by that host, not a live connection. A hostile
local principal with the key or the ability to roll back the entire filesystem
is out of scope. No process creation, network, worker wake-up or model calls.
"""
from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager, nullcontext
import fcntl
import hmac
import os
from pathlib import Path
import re
import secrets
import sys
import tempfile
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import ieh_bundle as files
from ieh_support import IEHError, canonical, exact, issha, loads, sha


SCHEMA = "ieh.queue0/v1"
ACTIONS = ("init", "status", "enqueue", "prepare", "observe", "complete",
           "rebind", "confirm-absent", "refresh-epoch", "bind-current")
CONTEXT = ("target_sha256", "parent_sha256", "queue_id", "revision",
           "observed_at_ms", "evidence_sha256")
HANDOFF = ("head_id", "attempt_id", "content_sha256", "recipient_sha256")
BOUNDARY = dict(schema=SCHEMA, native_host_connected=False, automatic_dispatch=False,
                background_wake=False, caller=0)
MAX_MESSAGE = 4 << 20
MAX_REQUEST = 256 << 10
MAX_LEDGER = 24 << 20
FRESH_MS = 120_000
CURRENT = "commit.json"
STATE = ("even.json", "odd.json")
BAD = "invalid_queue_request"
DAMAGED = "private_queue_unverified"
STAGE = re.compile(r"\.new-[a-f0-9]{32}")


def need(value, reason=BAD):
    if not value:
        raise IEHError(reason)


def digest(d):
    return issha(d) and d != "0" * 64


def number(n):
    return type(n) is int and 0 < n < (1 << 53)


def _ms():
    return time.time_ns() // 1_000_000


def _mac(key, purpose, data):
    return hmac.digest(key, canonical([SCHEMA, purpose, data]), "sha256").hex()


def sign(key: bytes, action: str, request: dict) -> dict:
    """Trusted host only, after independent scope/receipt verification.

    No CLI signing endpoint: do not sign content supplied by a chat participant.
    """
    need(type(key) is bytes and len(key) == 32 and any(key), "invalid_queue_key")
    need(action in ACTIONS and action != "status" and type(request) is dict and "mac" not in request)
    return dict(request, mac=_mac(key, action, request))


def _authenticate(action, key, obj):
    need(type(obj) is dict and digest(obj.get("target_sha256")), "original_private_chat_required")
    if action == "status":
        need(exact(obj, "target_sha256"))
        return obj
    data = dict(obj)
    signature = data.pop("mac", None)
    need(digest(signature) and hmac.compare_digest(signature, sign(key, action, data)["mac"]),
         "authenticated_host_required")
    return data


def _work(w):
    need(exact(w, "kind", "id", "project_id", "epoch") and w["kind"] in ("goal", "task")
         and digest(w["id"]) and digest(w["project_id"]) and number(w["epoch"]), "work_scope_required")
    return w


def _terminal(w, receipt):
    if w["kind"] == "goal":
        # NOT parent_acceptance_ready, a worker's MET, an old success, or a
        # missing worker. Global acceptance advances this exact epoch by one.
        need(exact(receipt, "goal_id", "project_id", "goal_status", "goal_epoch",
                   "pending_seats", "accepted_evidence_verified")
             and receipt["goal_id"] == w["id"] and receipt["project_id"] == w["project_id"]
             and receipt["goal_status"] == "ACCEPTED" and number(receipt["goal_epoch"])
             and receipt["goal_epoch"] == w["epoch"] + 1 and receipt["pending_seats"] == []
             and receipt["accepted_evidence_verified"] is True, "accepted_goal_receipt_required")
    else:
        need(exact(receipt, "task_id", "project_id", "task_epoch", "status", "terminal_verified")
             and receipt["task_id"] == w["id"] and receipt["project_id"] == w["project_id"]
             and number(receipt["task_epoch"]) and receipt["task_epoch"] == w["epoch"]
             and receipt["status"] == "COMPLETED" and receipt["terminal_verified"] is True,
             "verified_task_completion_required")


def goal_completion(work, report):
    """Build the three proof fields from the host's actual read-only reconcile.

    The caller must authenticate origin (the pinned installation and original
    ledger) first. Never take an untrusted JSON 'receipt' and sign it.
    """
    need(_work(work)["kind"] == "goal" and type(report) is dict
         and report.get("schema") == "ieh.parent6-external-cli/v1"
         and report.get("status") == "reconciliation_observed"
         and report.get("source") == "external_pull"
         and report.get("parent_acceptance_ready") is False
         and report.get("redispatch_authorized") is False, "external_reconciliation_required")
    receipt = {k: report.get(k) for k in ("goal_id", "project_id", "goal_status", "goal_epoch",
                                         "pending_seats", "accepted_evidence_verified")}
    _terminal(work, receipt)
    workers = report.get("workers")
    need(type(workers) is list and len(workers) == 5 and
         all(type(row) is dict and type(row.get("seat")) is int and row["seat"] == i
             and row.get("state") in ("verified_met", "not_enrolled", "revoked")
             and row.get("active_work_confirmed") is False for i, row in enumerate(workers, 1))
         and any(r["state"] == "verified_met" for r in workers)
         and all(row["state"] != "verified_met" or
                 (number(row.get("operation_epoch")) and row["operation_epoch"] == work["epoch"])
                 for row in workers), "external_reconciliation_required")
    stamp = report.get("checked_at_ms")
    need(number(stamp) and 0 <= _ms() - stamp <= FRESH_MS, "fresh_host_evidence_required")
    return dict(receipt=receipt, observed_at_ms=stamp, evidence_sha256=sha(canonical(report)))


def _outside(file, queue):
    path = Path(file)
    need(path.anchor == "/" and ".." not in path.parts and path.name
         and path != queue and queue not in path.parents, "separate_private_file_required")
    return path


def _read_private(path, limit):
    with files.directory(path.parent) as folder:
        return files.read(folder, path.name, (0o600,), limit)


def _document(folder, name, limit):
    raw = files.read(folder, name, (0o600,), limit)
    doc = loads(raw, limit, DAMAGED)
    need(canonical(doc) == raw, DAMAGED)
    return doc, raw


def _replace(folder, name, payload):
    tmp = ".new-" + secrets.token_hex(16)
    files.write(folder, tmp, payload)
    try:
        os.replace(tmp, name, src_dir_fd=folder, dst_dir_fd=folder)
        os.fsync(folder)
    finally:
        try:
            os.unlink(tmp, dir_fd=folder)
        except FileNotFoundError:
            pass


def _directory_binding(folder):
    s = os.fstat(folder)
    return [str(s.st_dev), str(s.st_ino)]


def _load(folder, key):
    names = set(os.listdir(folder))
    if not names:
        return None
    for name in names:
        need(name in (CURRENT, *STATE) or STAGE.fullmatch(name), DAMAGED)
        st = os.stat(name, dir_fd=folder, follow_symlinks=False)
        need(st.st_uid == os.geteuid() and st.st_nlink == 1 and st.st_mode == 0o100600, DAMAGED)
    need(CURRENT in names, DAMAGED)
    mark, _ = _document(folder, CURRENT, 1024)
    signature = mark.pop("mac", None)
    need(exact(mark, "revision", "digest", "directory")
         and number(mark["revision"]) and digest(mark["digest"]) and digest(signature)
         and mark["directory"] == _directory_binding(folder)
         and hmac.compare_digest(signature, _mac(key, "ledger", mark)), DAMAGED)
    state, raw = _document(folder, STATE[mark["revision"] % 2], MAX_LEDGER)
    need(hmac.compare_digest(mark["digest"], sha(raw)) and state.get("schema") == SCHEMA
         and state.get("revision") == mark["revision"], DAMAGED)
    return state


def _commit(folder, key, state):
    # Never truncate the committed image in place. A crash before the pointer
    # swap leaves the old slot authoritative; after it, sending is irrevocably
    # in doubt even when the CLI's stdout or the private export was lost.
    state["revision"] += 1
    data = canonical(state)
    need(len(data) <= MAX_LEDGER, "queue_storage_limit")
    index = state["revision"] % 2
    _replace(folder, STATE[index], data)
    mark = dict(revision=state["revision"], digest=sha(data), directory=_directory_binding(folder))
    _replace(folder, CURRENT, canonical(dict(mark, mac=_mac(key, "ledger", mark))))
    need(state == _load(folder, key), DAMAGED)
    if state["revision"] > 1:
        # After retirement keep only idempotency keys and digests, not another
        # body in the old slot. Clean only the exact prior slot in this queue.
        os.unlink(STATE[1-index], dir_fd=folder)
        os.fsync(folder)


def _init(r):
    need(exact(r, "target_sha256", "parent_sha256", "predecessor") and digest(r["parent_sha256"]))
    return dict(schema=SCHEMA, queue_id=secrets.token_hex(32), revision=0,
                target_sha256=r["target_sha256"], parent_sha256=r["parent_sha256"],
                origin=sha(canonical(r)), generations=[r["parent_sha256"]], state="waiting",
                work=_work(r["predecessor"]), items=[], sources={}, attempt=None, completed=[],
                events={}, last_seen=0, last_completed=None)


def semantic_message(message_file, target_sha256, message_sha256, spans):
    """Dot 0 supplies (semantic_name, start, end) from its private chat reading.

    Offsets here count Unicode code points, NOT UTF-16 units or UTF-8 bytes.
    Include labels/punctuation if the user wrote them as part of a task.
    The CLI accepts the resulting byte offsets; the body never enters argv,
    this projection, a worker's status output or a second recipient's file.
    """
    need(digest(target_sha256) and digest(message_sha256) and type(spans) in (list, tuple) and spans)
    source = _read_private(Path(message_file), MAX_MESSAGE)
    text = source.decode("utf-8", "strict")
    parts, cursor, offset = [], 0, 0
    for row in spans:
        need(type(row) in (list, tuple) and len(row) == 3)
        name, first, end = row
        need(type(name) is str and name.strip() and type(first) is int and type(end) is int
             and cursor <= first < end <= len(text) and text[first:end].strip(), "invalid_message_part")
        begin = offset + len(text[cursor:first].encode("utf-8"))
        offset = begin + len(text[first:end].encode("utf-8"))
        label = sha(canonical([SCHEMA, "name", target_sha256, message_sha256, name]))
        parts.append(dict(start=begin, end=offset, name_sha256=label))
        cursor = end
    return dict(target_sha256=target_sha256, message_sha256=message_sha256,
                raw_sha256=sha(source), parts=parts)


def _enqueue(s, r, path):
    need(exact(r, "target_sha256", "message_sha256", "raw_sha256", "parts")
         and digest(r["message_sha256"]) and digest(r["raw_sha256"])
         and type(r["parts"]) is list and r["parts"], "signed_message_parts_required")
    raw = _read_private(path, MAX_MESSAGE)
    need(sha(raw) == r["raw_sha256"], "original_bytes_changed")
    raw.decode("utf-8", "strict")
    message, packet = r["message_sha256"], sha(canonical(r))
    if message in s["sources"]:
        need(packet == s["sources"][message], "original_message_conflict")
        return "already_enqueued"
    # Dot 0 chooses semantic task names and *byte* boundaries. No regex on
    # task names, normalization, strip, splitlines, re-encoding or delimiter
    # insertion. Non-task text outside the ranges never enters the queue.
    last = 0
    for part in r["parts"]:
        need(exact(part, "start", "end", "name_sha256") and digest(part["name_sha256"]),
             "invalid_message_part")
        a, b = part["start"], part["end"]
        need(type(a) is int and type(b) is int and last <= a < b <= len(raw), "invalid_message_part")
        body = raw[a:b]
        need(body.decode("utf-8", "strict").strip(), "empty_message_part")
        identity = sha(canonical([SCHEMA, s["queue_id"], s["target_sha256"], message, a, b]))
        s["items"].append(dict(id=identity, content_sha256=sha(body), name_sha256=part["name_sha256"],
                               body=base64.b64encode(body).decode("ascii")))
        last = b
    s["sources"][message] = packet
    return "enqueued"


def _head(s):
    return s["items"][0]["id"] if s["items"] else None


def _same_attempt(s, r):
    a = s["attempt"]
    need(a and r["attempt_id"] == a["id"] and r["head_id"] == _head(s)
         and r["content_sha256"] == s["items"][0]["content_sha256"]
         and r["recipient_sha256"] == a["recipient"], "wrong_original_delivery")


def _check_context(s, r, action):
    need(r.get("parent_sha256") == s["parent_sha256"] and r.get("queue_id") == s["queue_id"]
         and number(r.get("revision")) and r["revision"] == s["revision"], "stale_queue_view")
    t, evidence = r.get("observed_at_ms"), r.get("evidence_sha256")
    need(number(t) and t >= s["last_seen"] and 0 <= _ms()-t <= FRESH_MS, "fresh_host_evidence_required")
    need(digest(evidence) and evidence not in s["events"]
         and evidence not in (s["queue_id"], s["target_sha256"], s["parent_sha256"], _head(s),
                              r.get("attempt_id"), r.get("content_sha256")), "unique_host_evidence_required")
    s["events"][evidence] = sha(canonical([action, r]))
    s["last_seen"] = t


def _work_ref(w):
    return sha(canonical([w["kind"], w["project_id"], w["id"]]))


def _control(s, action, r):
    _check_context(s, r, action)
    phase = s["state"]
    if action == "bind-current":
        # A later, unrelated job was started directly while the FIFO was
        # drained. Pin that new predecessor before accepting the next batch.
        # Preserve all original message identities and retired work scopes.
        need(exact(r, *CONTEXT, "work", "active_confirmed") and r["active_confirmed"] is True
             and phase == "ready" and not s["items"] and s["attempt"] is None
             and s["work"] is None and s["last_completed"]
             and _work_ref(_work(r["work"])) not in s["completed"],
             "drained_queue_and_distinct_active_work_required")
        origin = dict(target_sha256=s["target_sha256"], parent_sha256=s["parent_sha256"],
                      predecessor=r["work"])
        s.update(state="waiting", work=r["work"], origin=sha(canonical(origin)), last_completed=None)
        return "predecessor_bound"
    if action == "complete":
        need(exact(r, *CONTEXT, "work", "attempt_id", "receipt")
             and phase in ("waiting", "running") and _work(r["work"]) == s["work"]
             and r["attempt_id"] == (s["attempt"]["id"] if s["attempt"] else None),
             "current_work_required")
        _terminal(s["work"], r["receipt"])
        s["completed"].append(_work_ref(s["work"]))
        if phase == "running":
            s["items"].pop(0)
        s.update(state="ready", work=None, attempt=None, last_completed=r["evidence_sha256"])
        return "completed"
    if action == "prepare":
        need(exact(r, *CONTEXT, "head_id", "host_idle") and r["host_idle"] is True
             and phase == "ready" and s["items"] and r["head_id"] == _head(s)
             and s["last_completed"], "wait_for_verified_predecessor")
        s.update(state="sending", attempt=dict(id=secrets.token_hex(32), recipient=s["parent_sha256"]))
        return "prepared"
    if action == "observe":
        need(exact(r, *CONTEXT, *HANDOFF, "work", "status")
             and phase == "sending" and r["status"] == "RECEIVED", "confirmed_receipt_required")
        _same_attempt(s, r)
        w = _work(r["work"])
        need(_work_ref(w) not in s["completed"] and
             (w["kind"] != "goal" or w["id"] == r["content_sha256"]), "distinct_bound_work_required")
        s.update(state="running", work=w)
        return "received"
    if action == "confirm-absent":
        need(exact(r, *CONTEXT, *HANDOFF, "writer_stopped", "authoritative_absence", "retry_authorized")
             and phase == "sending" and r["writer_stopped"] is True
             and r["authoritative_absence"] is True and r["retry_authorized"] is True,
             "conclusive_non_delivery_required")
        _same_attempt(s, r)
        s.update(state="ready", attempt=None)
        return "absence_confirmed"
    if action == "rebind":
        need(exact(r, *CONTEXT, "new_parent_sha256", "previous_fenced", "context_inherited")
             and r["previous_fenced"] is True and r["context_inherited"] is False
             and digest(r["new_parent_sha256"]) and r["new_parent_sha256"] not in s["generations"],
             "verified_parent_rotation_required")
        s["generations"].append(r["new_parent_sha256"])
        s["parent_sha256"] = r["new_parent_sha256"]
        return "rebound"
    need(action == "refresh-epoch" and exact(r, *CONTEXT, "work", "new_epoch", "continuation_verified")
         and phase in ("waiting", "running") and _work(r["work"]) == s["work"]
         and s["work"]["kind"] == "goal" and r["continuation_verified"] is True
         and number(r["new_epoch"]) and r["new_epoch"] > s["work"]["epoch"],
         "verified_same_goal_continuation_required")
    s["work"]["epoch"] = r["new_epoch"]
    return "epoch_updated"


def _view(s, status, granted=False):
    a = s["attempt"]
    # No tails, task names, text, paths or raw message references on stdout.
    return dict(**BOUNDARY, status=status, state=s["state"], granted=granted,
                queue_id=s["queue_id"], revision=s["revision"], pending=len(s["items"]),
                parent_sha256=s["parent_sha256"], head_id=_head(s), work=s["work"],
                recipient_sha256=a["recipient"] if a else None, attempt_id=a["id"] if a else None,
                content_sha256=s["items"][0]["content_sha256"] if a else None)


def _export(folder, name, item):
    data = base64.b64decode(item["body"], validate=True)
    need(sha(data) == item["content_sha256"], DAMAGED)
    # O_EXCL; never replace a previous handoff or follow a user-supplied link.
    files.write(folder, name, data)
    os.fsync(folder)
    need(files.read(folder, name, (0o600,), MAX_MESSAGE) == data, "export_not_confirmed")


@contextmanager
def _fence(path, *, rotate):
    # Senders never hold the queue lock during a host call. Only an explicit
    # parent rotation or negative receipt needs to exclude in-process sends.
    # The host must keep the same independent key file across restarts.
    with files.directory(path.parent) as fd:
        handle = os.open(path.name, files.FLAGS, dir_fd=fd)
        try:
            info = os.fstat(handle)
            need(info.st_uid == os.geteuid() and info.st_mode == 0o100600
                 and info.st_nlink == 1 and info.st_size == 32, "invalid_queue_key")
            try:
                mode = fcntl.LOCK_EX if rotate else fcntl.LOCK_SH
                fcntl.flock(handle, mode | fcntl.LOCK_NB)
            except BlockingIOError:
                raise IEHError("send_or_rotation_in_progress") from None
            yield
        finally:
            os.close(handle)


def run(action, queue, key_file, request, *, message_file=None, out=None):
    """Single serialized transition. Only the host may consume a granted file."""
    queue = Path(queue)
    need(action in ACTIONS and (message_file is not None) == (action == "enqueue")
         and (out is not None) == (action == "prepare"))
    key_path = _outside(key_file, queue)
    key = _read_private(key_path, 32)
    need(len(key) == 32 and any(key), "invalid_queue_key")
    r = _authenticate(action, key, request)
    fence = _fence(key_path, rotate=True) if action in ('rebind', 'confirm-absent') else nullcontext()
    with fence, files.directory(queue) as folder:
        fcntl.flock(folder, fcntl.LOCK_SH if action == "status" else fcntl.LOCK_EX)
        s = _load(folder, key)
        if s is None:
            need(action == "init", "queue_not_initialized")
            s = _init(r)
            _commit(folder, key, s)
            return _view(s, "initialized")
        need(s["target_sha256"] == r["target_sha256"], "original_private_chat_required")
        if action == "status":
            return _view(s, "queue_status")
        if action == "init":
            need(s["origin"] == sha(canonical(r)) and s["parent_sha256"] == r["parent_sha256"],
                 "already_bound")
            return _view(s, "already_initialized")
        if action == "enqueue":
            source = _outside(message_file, queue)
            need(source != key_path, "separate_private_file_required")
            result = _enqueue(s, r, source)
            if result != "already_enqueued":
                _commit(folder, key, s)
            return _view(s, result)
        result = _control(s, action, r)
        if action != "prepare":
            _commit(folder, key, s)
            return _view(s, result)
        destination = _outside(out, queue)
        with files.directory(destination.parent) as handoff:
            need(not os.path.samestat(os.fstat(folder), os.fstat(handoff)), "separate_private_file_required")
            try:
                os.stat(destination.name, dir_fd=handoff, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise IEHError("fresh_private_output_required")
            _commit(folder, key, s)
            _export(handoff, destination.name, s["items"][0])
        return _view(s, result, granted=True)


class Queue0:
    """Trusted-root convenience adapter, never a worker capability.

    Initialize once with the independently checked predecessor. Enqueue
    whole signed source messages on arrival, without polling or waking 6.
    In a separate authorized monitoring turn invoke pump(host) once. No
    internal polling loop and no recursive drain, even if a task is instant.

    Host callbacks must authenticate the original private account, parent
    generation and actual tools. Each observation returns a new checked-at
    timestamp and receipt digest, or None when still unavailable. Never
    provide a proxy that signs user supplied fields or treats an idle/error
    response as completion. The host's send must itself fence to the named
    current generation and attempt, including across changes in other apps.

      goal(work) -> full CLI parent reconcile (fresh ACCEPTED only)
      task(target, parent, work, attempt) -> observation + attempt_id, receipt
      idle(target, parent) -> observation + host_idle:true
      send(target, recipient, attempt, body:bytes) -> not evidence
      lookup(target, recipient, attempt) -> observation (recipient_sha256
        instead of parent_sha256) + attempt_id, status:'RECEIVED', work,
        body:bytes independently read from the actual recipient

    observation = {target_sha256,parent_sha256,observed_at_ms,evidence_sha256}.
    Dot 6 receives only body, not queue data, key, paths or adjacent fragments.
    Restart, explicit negative receipt and epoch repair use the same CLI CAS.
    """

    def __init__(self, queue, key_file, target_sha256, parent_sha256):
        need(digest(target_sha256) and digest(parent_sha256))
        self.queue = Path(queue)
        self.key_file = _outside(key_file, self.queue)
        self.target = target_sha256
        self.parent = parent_sha256

    def _write(self, action, fields, view=None, **filespec):
        request = dict(fields, target_sha256=self.target)
        if view is not None:
            need(view["parent_sha256"] == self.parent, "stale_queue_view")
            request.update(parent_sha256=self.parent, queue_id=view["queue_id"], revision=view["revision"])
        signed = sign(_read_private(self.key_file, 32), action, request)
        return run(action, self.queue, self.key_file, signed, **filespec)

    def initialize(self, predecessor):
        return self._write("init", dict(parent_sha256=self.parent, predecessor=predecessor))

    def bind_current(self, work, *, observed_at_ms, evidence_sha256):
        """Pin a newly verified active job on a fully drained queue, before intake."""
        return self._write("bind-current", dict(work=work, active_confirmed=True,
                                                observed_at_ms=observed_at_ms,
                                                evidence_sha256=evidence_sha256), self.status())

    def enqueue(self, message_file, message_sha256, spans):
        path = _outside(message_file, self.queue)
        need(path != self.key_file, "separate_private_file_required")
        r = semantic_message(path, self.target, message_sha256, spans)
        return self._write("enqueue", r, message_file=path)

    def status(self):
        view = run("status", self.queue, self.key_file, {"target_sha256": self.target})
        need(view["parent_sha256"] == self.parent, "stale_queue_view")
        return view

    def _observation(self, raw, *fields, recipient=None):
        key = "parent_sha256" if recipient is None else "recipient_sha256"
        need(exact(raw, "target_sha256", key, "observed_at_ms", "evidence_sha256", *fields)
             and raw["target_sha256"] == self.target and raw[key] == (recipient or self.parent),
             "original_host_receipt_required")
        return {k: raw[k] for k in ("observed_at_ms", "evidence_sha256", *fields)}

    def _finish(self, host, view):
        work, attempt = view["work"], view["attempt_id"]
        if work["kind"] == "goal":
            snapshot = host.goal(dict(work))
            if snapshot is None:
                return view
            proof = goal_completion(work, snapshot)
        else:
            report = host.task(self.target, self.parent, dict(work), attempt)
            if report is None:
                return view
            proof = self._observation(report, "attempt_id", "receipt")
            need(proof.pop("attempt_id") == attempt, "wrong_original_delivery")
        return self._write("complete", dict(proof, work=work, attempt_id=attempt), view)

    def _readback(self, host, view):
        recipient, attempt = view["recipient_sha256"], view["attempt_id"]
        observed = host.lookup(self.target, recipient, attempt)
        if observed is None:
            return self.status()
        proof = self._observation(observed, "body", "attempt_id", "work", "status", recipient=recipient)
        body = proof.pop("body")
        need(type(body) is bytes and sha(body) == view["content_sha256"]
             and proof["attempt_id"] == attempt, "wrong_original_delivery")
        proof.update(head_id=view["head_id"], content_sha256=view["content_sha256"],
                     recipient_sha256=recipient)
        return self._write("observe", proof, view)

    def pump(self, host):
        """Advance at most one dispatch. Exceptions are never an instruction to retry."""
        try:
            view = self.status()
            if not view["pending"]:
                return view
            if view["state"] in ("waiting", "running"):
                view = self._finish(host, view)
            if view["state"] == "sending":
                return self._readback(host, view)
            if view["state"] != "ready" or not view["pending"]:
                return view
            idle = host.idle(self.target, self.parent)
            if idle is None:
                return view
            proof = self._observation(idle, "host_idle")
            with tempfile.TemporaryDirectory(dir=self.key_file.parent, prefix=".handoff-") as tmp:
                path = Path(tmp) / "one"
                grant = self._write("prepare", dict(proof, head_id=view["head_id"]), view, out=path)
                need(grant["granted"] is True, "no_handoff_grant")
                body = _read_private(path, MAX_MESSAGE)
                need(sha(body) == grant["content_sha256"], DAMAGED)
            # Recheck after I/O. An append is harmless: the single-flight
            # attempt, rather than the number of trailing items, is the CAS.
            with _fence(self.key_file, rotate=False):
                live = self.status()
                need(live["state"] == "sending" and live["attempt_id"] == grant["attempt_id"]
                     and live["recipient_sha256"] == self.parent, "stale_queue_view")
                host.send(self.target, self.parent, grant["attempt_id"], body)
            view = self.status()
            if view["state"] == "sending" and view["attempt_id"] == grant["attempt_id"]:
                return self._readback(host, view)
            return view
        except IEHError:
            raise
        except Exception:
            # A tool's error may include a body, token, account or path.
            raise IEHError("host_action_unconfirmed_check_status") from None


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's default error can echo accidental secrets or raw text.
        raise IEHError(BAD)


def main(argv=None):
    parser = _Parser(prog="ieh-queue0", allow_abbrev=False,
                     description="Private Dot 0 FIFO. Signed projections on stdin; no IPC to seat 6.")
    parser.add_argument("action", choices=ACTIONS)
    parser.add_argument("--queue", type=Path, required=True, help="existing empty private 0700 directory at init")
    parser.add_argument("--key-file", type=Path, required=True, help="private 32-byte host key outside the queue")
    parser.add_argument("--message-file", type=Path, help="enqueue only: original private UTF-8 file")
    parser.add_argument("--out", type=Path, help="prepare only: fresh private file for the one granted head")
    try:
        args = parser.parse_args(argv)
        data = loads(sys.stdin.buffer.read(MAX_REQUEST+1), MAX_REQUEST, BAD)
        result = run(args.action, args.queue, args.key_file, data, message_file=args.message_file, out=args.out)
    except (IEHError, files.Denied, OSError, UnicodeError, ValueError, TypeError, OverflowError, RecursionError) as e:
        reason = e.code if isinstance(e, IEHError) else "private_queue_operation_unconfirmed"
        sys.stdout.buffer.write(canonical(dict(**BOUNDARY, status="denied", granted=False, reason=reason))+b"\n")
        return 4
    sys.stdout.buffer.write(canonical(result)+b"\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
