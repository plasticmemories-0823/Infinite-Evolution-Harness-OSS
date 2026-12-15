"""Local external-P6 receipt viewer. No model, host, session or message access.

Child registers stage an exact receipt-bound draft for Parent 6 only.
Only Parent 6 can inspect a draft and explicitly release its reviewed bytes.
Audit/status/image readers see released material only. Sidecars never
change the goal/worker protocol or permit a work dispatch.

Trust boundary: as in the external ledger itself, protect this private
volume from other users. This is not protection against a hostile same-UID
administrator who can read or rewrite the underlying authority database.
"""
from __future__ import annotations

import argparse
import base64
import fcntl
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import sqlite3
import struct
import sys
import time
import unicodedata
import zlib

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from ieh_goal_user_entry import show_goal
import ieh_parent6_external as ext
import ieh_parent6_external_status as view
from ieh_parent6_reconcile import _chain
from ieh_parent6_state import RECEIPT_SCHEMA, _wire_hash
from ieh_parent6_successor import Parent6SuccessorState

SCHEMA = "ieh.watch0/v1"
MAGIC = b"IEH.WATCH0\x01"
MAX_PNG = 16 * 1024 * 1024
MAX_METADATA = 8192
MAX_INPUT = MAX_PNG * 4 // 3 + MAX_METADATA
MAX_PIXELS = 16777216
SEATS = view.SEATS


def require(ok):
    if not ok:
        raise ValueError("unverified")


def _now():
    return time.time_ns() // 1_000_000


def _digest(*values):
    return ext.sha(ext.canonical([SCHEMA, *values]))


def _summary(value):
    # This is an allowlisted plain-text channel. It is not a PII detector:
    # the producer must still inspect the exact words and the visible pixels.
    require(type(value) is str and 1 <= len(value) <= 320 and value == value.strip())
    require(not any(unicodedata.category(c)[0] == "C" or c in "\u2028\u2029" for c in value))
    text = unicodedata.normalize("NFKC", value)
    require(not re.search(
        r"[/\\@<>]|(?:https?|file|data|javascript|blob|mailto):|www\.|"
        r"[a-z0-9_.%+-]{24,}|[a-z0-9-]+\.[a-z]{2,}\b|"
        r"(?:token|password|passwd|secret|api[ _-]?key|authorization|cookie|bearer|"
        r"private[ _-]?key|credential|密钥|口令|密码|令牌|验证码)", text, re.I | re.ASCII))
    return value


def _png(raw):
    """Validate strict 8-bit, non-interlaced, metadata-free PNG; retain bytes."""
    require(45 <= len(raw) <= MAX_PNG and raw[:8] == b"\x89PNG\r\n\x1a\n")
    pos, pieces = 8, []
    while True:
        require(pos + 12 <= len(raw))
        n, kind = struct.unpack_from(">I4s", raw, pos)
        end = pos + n + 8
        require(end + 4 <= len(raw))
        require(zlib.crc32(raw[pos + 4:end]) == struct.unpack_from(">I", raw, end)[0])
        data = raw[pos + 8:end]
        if pos == 8:
            require(kind == b"IHDR" and n == 13)
            w, h, depth, color, comp, filt, interlace = struct.unpack(">IIBBBBB", data)
            require(0 < w <= 8192 and 0 < h <= 8192 and w*h <= MAX_PIXELS)
            require((depth, comp, filt, interlace) == (8, 0, 0, 0) and color in (2, 6))
        elif kind == b"IDAT":
            require(len(pieces) < 4096)
            pieces.append(data)
        else:
            require(kind == b"IEND" and n == 0 and pieces and end + 4 == len(raw))
            break
        pos = end + 4
    stride = 1 + w * (4 if color == 6 else 3)
    decoder = zlib.decompressobj()
    scan = decoder.decompress(b"".join(pieces), stride*h + 1)
    require(len(scan) == stride*h and decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail)
    for i in range(0, len(scan), stride):
        mode = scan[i]
        require(mode <= 4)
        if color == 6:
            # Only alpha residuals need checking. Each prior alpha byte is
            # known to be 255; the filter's missing neighbours are zero.
            top = i == 0
            first = (255, 255, 255 if top else 0, 255 if top else 128, 255 if top else 0)[mode]
            rest = (255, 0, 255 if top else 0, 128 if top else 0, 0)[mode]
            require(scan[i + 4] == first and scan[i + 8:i + stride:4] == bytes([rest]) * (w - 1))
    return dict(sha256=ext.sha(raw), bytes=len(raw), width=w, height=h, mime="image/png")


def _input(stream):
    request = ext.loads(stream.read(MAX_INPUT + 1), MAX_INPUT, "invalid_stage")
    require(type(request) is dict and set(request) in ({"summary"}, {"summary", "png_base64"}))
    summary = _summary(request["summary"])
    if "png_base64" not in request:
        return summary, b"", None
    encoded = request["png_base64"]
    require(type(encoded) is str and bool(encoded))
    raw = base64.b64decode(encoded, validate=True)
    require(base64.b64encode(raw).decode("ascii") == encoded)
    return summary, raw, _png(raw)


def _identity(st):
    return st.st_dev, st.st_ino


def _fingerprint(st):
    require(ext.priv_regular(st))
    return (*_identity(st), st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _stat(fd, name):
    return os.stat(name, dir_fd=fd, follow_symlinks=False)


def _file(fd, name):
    try:
        return _fingerprint(_stat(fd, name))
    except FileNotFoundError:
        return None


def _ledger_id(a, fd):
    """Reject replacement, a foreign mount, hot journals and WAL side effects."""
    require(show_goal().get("goal_text_sha256") == a.goal_id)
    require(_identity(os.fstat(fd)) == _identity(a.state.lstat()))
    require(view._project_for(a.state, a.goal_id) == a.project_id)
    for suffix in ("-journal", "-wal", "-shm"):
        require(_file(fd, ext.DB + suffix) is None)
    token = _file(fd, ext.DB)
    if token is None:
        raise FileNotFoundError()
    file = os.open(ext.DB, os.O_RDONLY | ext.FLAGS, dir_fd=fd)
    try:
        require(_fingerprint(os.fstat(file)) == token)
        require(os.read(file, 20)[18:20] == b"\x01\x01")
    finally:
        os.close(file)
    return token


def _check_failure(tx, op, now):
    # Parent reconciliation intentionally only accepts successful chains.
    # A registered failure may be reported, but must never count as MET.
    require(op["request_id"] == op["dispatch_request_id"])
    stamp = op["dispatch_attempted_at_ms"]
    rows = tx.execute("""SELECT r.*, e.operation_id AS registered FROM receipts AS r
                       LEFT JOIN ieh_external_receipts AS e USING (goal_id,receipt_id)
                       WHERE r.operation_id=? ORDER BY r.sequence""", (op["operation_id"],))
    for seq, row in enumerate(rows, 1):
        wire = dict(schema=RECEIPT_SCHEMA, seat=op["seat"], binding_id=op["binding_id"], round=op["round"])
        wire.update({k: row[k] for k in ("goal_id", "operation_id", "receipt_id", "sequence", "kind",
                                         "source", "evidence_sha256", "observed_at_ms")})
        expected = op["status"] if seq == op["last_sequence"] else ("STARTED" if seq == 1 else "PROGRESS")
        require(row["registered"] == op["operation_id"] and row["goal_id"] == op["goal_id"]
                and row["sequence"] == seq and row["source"] == "manual_relay" and row["kind"] == expected
                and ext.digest(row["evidence_sha256"]) and ext.ident(row["receipt_id"])
                and stamp <= row["observed_at_ms"] <= row["received_at_ms"] <= now
                and row["frame_sha256"] == _wire_hash(wire))
        stamp = row["observed_at_ms"]
    require(stamp == op["terminal_at_ms"])


def _check_terminal(tx, ledger, op, last):
    record = ledger._result(tx, op["operation_id"])
    if op["status"] == "STARTED":
        require(record is None)
        return None
    body = last["evidence_sha256"]
    receipt = "external-result-" + ext.sha((op["operation_id"] + "/" + body).encode("ascii"))
    require(record is not None and record["goal_id"] == op["goal_id"] and record["seat"] == op["seat"]
            and record["submission_sha256"] == body and record["rule_sha256"] == op["continuation_rule_sha256"]
            and record["terminal_receipt_id"] == last["receipt_id"] == receipt
            and record["verdict"] in ("MET", "UNMET", "UNEVALUATED"))
    if op.get("work"):
        linked = ledger._linked(tx, op["operation_id"])
        ledger._work_verdict(tx, op["operation_id"], linked, record)
    # Deliberately no artifact or result spool reads: this is a ledger
    # statement, not a re-evaluation, final acceptance or delivery claim.
    return record["verdict"]


def _worker(tx, ledger, snap, row, item, now):
    op, seat = row["operation"], row["seat"]
    if op is None or item["reason"] not in ("started", "settled", "expired",
                                            "awaiting_start", "awaiting_reconciliation"):
        return None
    grant = ledger._grant(tx, snap["goal_id"], seat)
    offer = ledger._offer(tx, op["operation_id"])
    require(grant["binding_id"] == row["binding_id"] and grant["issued_at_ms"] <= op["authorized_at_ms"] <= now
            and grant["continuation_rule_sha256"] == snap["rules_sha256"]
            and offer["goal_id"] == snap["goal_id"] and offer["seat"] == seat)
    item.update(operation_id=op["operation_id"], round=op["round"],
                work_sha256=(op.get("work") or {}).get("work_sha256"))
    if item["reason"] not in ("started", "settled", "expired"):
        return None
    require(type(offer["claim_ticket_hash"]) is bytes and len(offer["claim_ticket_hash"]) == 32)
    if op["status"] in ("FAILED", "RETRYABLE_FAILED"):
        _check_failure(tx, op, now)
        require(ledger._result(tx, op["operation_id"]) is None)
        item["operation_status"] = op["status"]
        return None
    last = _chain(tx, op, now)
    item.update(operation_status=op["status"], verdict=_check_terminal(tx, ledger, op, last))
    return grant["token_hash"]


def _blank(n, reason):
    return dict(view._unknown(n, reason), operation_id=None, round=None, version=None, summary=None,
                registered_at_ms=None, image=None, sharing="unavailable", verdict=None, work_sha256=None,
                operation_status=None, historical=None, model_observed=False)


def _historical(item, epoch):
    receipt = item["receipt"] or item["historical"]
    item["historical"] = dict(kind=receipt["kind"], round=receipt["round"], at_ms=receipt["at_ms"],
                              source="external_pull", goal_epoch=epoch)
    item.update(view._unknown(item["seat"], "expired"))


def _inactive(tx, ledger, snap, result, now):
    # A parent stop increments the epoch. Preserve only a verified terminal
    # record of its immediate predecessor, never content or a live receipt.
    epoch = snap["goal_epoch"] - 1
    rows = {row["seat"]: row for row in snap["workers"]}
    for item in result["seats"]:
        item["reason"] = "goal_inactive"
        row = rows[item["seat"]]
        op = row["operation"] or {}
        if (item["seat"] == 6 or op.get("goal_epoch") != epoch or op.get("status") not in view._TERMINAL):
            continue
        old = view._worker(row, seat=item["seat"], project_id=snap["project_id"], goal_id=snap["goal_id"],
                           rules_digest=snap["rules_sha256"], epoch=epoch, now=now,
                           frame_until=result["valid_until_ms"], trusted_history=True)
        if old["reason"] in ("settled", "expired"):
            item.update(old)
            _worker(tx, ledger, snap, row, item, now)
            _historical(item, epoch)
            item["reason"] = "goal_inactive"


def _base(a, now, status, reason):
    return dict(schema=SCHEMA, status=status, source="external_pull", read_only=True,
                background_wake=False, native_host_connected=False, observed_at_ms=now,
                valid_until_ms=now + view.FRAME_TTL_MS, goal_id=a.goal_id, project_id=a.project_id,
                goal_epoch=None, goal_status=None, seats=[_blank(n, reason) for n in SEATS])


def _snapshot(a, fd, credential=None):
    """Use the real read-only external ledger and its receipt-chain verifier."""
    db = _ledger_id(a, fd)
    ledger = Parent6SuccessorState(a.state / ext.DB, read_only=True)
    now = _now()
    result = _base(a, now, "observed", "missing")
    access = {}
    with ledger._base._tx() as tx:
        route = ledger._route(tx, a.goal_id, a.project_id)
        require(tx.execute("SELECT goal_text_sha256 FROM goals WHERE goal_id=?", (a.goal_id,)).fetchone()[0]
                == a.goal_id == route["goal_text_sha256"])
        if route["rules_json"] is not None:
            require(ext.sha(route["rules_json"].encode("ascii")) == route["rules_sha256"])
        if type(credential) is dict:
            require(credential["seat"] == a.seat and a.seat in ext.CHILDREN)
            ledger._worker_scope(tx, **ext.args_for(credential))
        elif credential is not None:
            ledger._owner(tx, a.goal_id, a.project_id, credential)
        parent_key = tx.execute("SELECT parent_authority_hash FROM goals WHERE goal_id=?",
                                (a.goal_id,)).fetchone()[0]
        require(type(parent_key) is bytes and len(parent_key) == 32)
        snap = ledger._view(tx, route, admin=False)
        projected = view._project_snapshot(snap, a.goal_id, project_id=a.project_id, now=now,
                                           owner_mount_verified=True)
        require(projected["external_context"]["availability"] == "available")
        result.update(goal_status=snap["status"], goal_epoch=snap["goal_epoch"])
        if snap["status"] == "ACTIVE" and ext.digest(snap["rules_sha256"]):
            rows = {r["seat"]: r for r in snap["workers"]}
            # Parent has no worker operation. Bind its bulletin to the entire
            # child roster: rolling even one child invalidates the old image.
            roster = []
            for n in SEATS:
                row, op = rows[n], rows[n]["operation"] or {}
                roster.append([n, row["binding_id"], row["grant_status"], row["worker_generation"],
                               row["last_round"], op.get("operation_id"), (op.get("work") or {}).get("work_sha256")])
            for item, obs in zip(result["seats"], projected["seats"]):
                n = item["seat"]
                require(obs["seat"] == n)
                item.update(obs)
                if n == 6:
                    item.update(status="unknown", reason="coordinator",
                                parent_start_evidence=ext.digest(route["parent_start_evidence_sha256"]))
                    key = parent_key
                    binding = [route["parent_start_evidence_sha256"], roster]
                else:
                    key = _worker(tx, ledger, snap, rows[n], item, now)
                    binding = roster[SEATS.index(n)]
                if key is not None:
                    require(type(key) is bytes and len(key) == 32)
                    scope = _digest("scope", "parent6-review/v1", a.project_id, a.goal_id,
                                    snap["rules_sha256"], snap["goal_epoch"], db[:2], binding,
                                    hmac.digest(key, b"watch0:authority-generation", "sha256").hex())
                    access[n] = (scope,
                                 hmac.digest(parent_key, ("watch0:release:" + scope).encode("ascii"), "sha256"),
                                 hmac.digest(key, ("watch0:draft:" + scope).encode("ascii"), "sha256"))
        elif ext.digest(snap["rules_sha256"]):
            _inactive(tx, ledger, snap, result, now)
        else:
            for item in result["seats"]:
                item["reason"] = "no_rules"
    require(db == _ledger_id(a, fd))
    return result, access, db


def _name(seat):
    return f".ieh-watch0-{seat}.stage"


def _draft_name(seat):
    return f".ieh-watch0-{seat}.parent6-draft"


def _version(scope, stamp):
    return _digest("version", scope, stamp)


def _stage(fd, item, access, now, *, image=False, draft=False):
    """Read one exact sidecar, never selecting a path from message data."""
    scope, parent_key, worker_key = access
    seat = item["seat"]
    name = _draft_name(seat) if draft else _name(seat)
    key = worker_key if draft else parent_key
    stamp = _file(fd, name)
    blank = dict(sharing="none", version=_version(scope, stamp))
    if stamp is None:
        return blank, None, None
    require(len(MAGIC) + 4 < stamp[2] <= len(MAGIC) + 4 + MAX_METADATA + MAX_PNG)
    with os.fdopen(os.open(name, os.O_RDONLY | ext.FLAGS, dir_fd=fd), "rb", buffering=0) as stream:
        require(_fingerprint(os.fstat(stream.fileno())) == stamp)
        require(stream.read(len(MAGIC)) == MAGIC)
        n = int.from_bytes(stream.read(4), "big")
        require(0 < n <= MAX_METADATA)
        raw = stream.read(n)
        meta = ext.loads(raw, MAX_METADATA, "invalid_metadata")
        require(ext.canonical(meta) == raw and
                meta.get("schema") == SCHEMA and meta.get("seat") == seat
                and meta.get("inode") == list(stamp[:2]) and ext.digest(meta.get("scope")))
        if meta["scope"] != scope:
            # Historical worker-signed bulletins and other epochs remain on
            # disk but are never interpreted as Parent 6 releases.
            return blank, None, stamp
        require(set(meta) == {"schema", "scope", "seat", "inode", "revision", "registered_at_ms",
                              "summary", "image", "tag", "prior_version", "parent6_review_sha256"})
        require(ext.digest(meta["prior_version"]) and
                (ext.digest(meta["parent6_review_sha256"]) if not draft and seat in ext.CHILDREN
                 else meta["parent6_review_sha256"] is None))
        tag = meta.pop("tag")
        require(ext.digest(tag) and hmac.compare_digest(tag, hmac.digest(
            key, ext.canonical(meta), "sha256").hex()))
        require(ext.digest(meta["revision"]) and ext.positive(meta["registered_at_ms"])
                and meta["registered_at_ms"] <= now)
        info, data = meta["image"], None
        summary = _summary(meta["summary"])
        if info is not None:
            size = stamp[2] - stream.tell()
            require(type(info) is dict and set(info) == {"width", "height", "bytes", "sha256", "mime"}
                    and info["bytes"] == size and 0 < size <= MAX_PNG and ext.digest(info["sha256"])
                    and info["mime"] == "image/png" and ext.positive(info["width"]) and ext.positive(info["height"]))
            if image:
                data = stream.read(size)
                require(ext.sha(data) == info["sha256"] and _png(data) == info)
            else:
                sha = hashlib.sha256()
                while size:
                    chunk = stream.read(min(size, 65536))
                    require(chunk)
                    sha.update(chunk)
                    size -= len(chunk)
                require(sha.hexdigest() == info["sha256"])
        require(not stream.read(1) and stamp == _fingerprint(os.fstat(stream.fileno())))
    require(stamp == _file(fd, name))
    fields = dict(sharing="registered", summary=summary, image=info,
                  registered_at_ms=meta["registered_at_ms"], version=_version(scope, stamp))
    if draft:
        fields["prior_version"] = meta["prior_version"]
    else:
        fields["parent6_review_sha256"] = meta["parent6_review_sha256"]
    return fields, data, stamp


def _check_snapshot(a, fd, db, stamps, result):
    require(db == _ledger_id(a, fd))
    require(all(_file(fd, _name(seat)) == stamp for seat, stamp in stamps.items()))
    require(result["observed_at_ms"] <= _now() < result["valid_until_ms"])


def _request(state, goal_id, project_id):
    path = Path(state)
    require(path.is_absolute() and ".." not in path.parts and ext.digest(goal_id) and ext.digest(project_id))
    return argparse.Namespace(state=path, goal_id=goal_id, project_id=project_id)


def read_status(state, goal_id, project_id, *, include_stage=True):
    """Pass back only validated, owner-facing fields; do not hydrate any presets."""
    a = _request(state, goal_id, project_id)
    try:
        with ext.private_dir(a.state) as fd:
            result, access, db = _snapshot(a, fd)
            stamps = {}
            for item in result["seats"]:
                n = item["seat"]
                if include_stage and n in access:
                    try:
                        data, _, stamps[n] = _stage(fd, item, access[n], result["observed_at_ms"])
                        item.update(data)
                    except (ValueError, OSError, ext.IEHError, TypeError, OverflowError):
                        item["sharing"] = "unverified"
            _check_snapshot(a, fd, db, stamps, result)
            finished = _now()
            for item in result["seats"]:
                if item["reason"] == "expired" or (item["receipt"] and finished >= item["valid_until_ms"]):
                    _historical(item, result["goal_epoch"])
            return result
    except (FileNotFoundError, PermissionError, sqlite3.Error):
        return _base(a, _now(), "unavailable", "offline")
    except (OSError, ValueError, RuntimeError, LookupError, ext.IEHError, TypeError, OverflowError):
        return _base(a, _now(), "unverified", "scope_mismatch")


def _selection(a, fd, *, credential=None, image=False):
    require(type(a.seat) is int and a.seat in SEATS and ext.digest(a.version))
    result, access, db = _snapshot(a, fd, credential)
    item = result["seats"][SEATS.index(a.seat)]
    require(a.seat in access and a.operation == ("parent" if a.seat == 6 else item["operation_id"]))
    scope = access[a.seat]
    require(_version(scope[0], _file(fd, _name(a.seat))) == a.version)
    fields, raw, stamp = _stage(fd, item, scope, result["observed_at_ms"], image=image)
    require(fields["version"] == a.version)
    _check_snapshot(a, fd, db, {a.seat: stamp}, result)
    return scope, result, raw, stamp, db


def read_image(state, goal_id, project_id, *, seat, operation, version, sha256):
    """Return immutable PNG bytes or raise, never a path to reopen later."""
    a = _request(state, goal_id, project_id)
    a.seat, a.operation, a.version = seat, operation, version
    require(ext.digest(sha256))
    with ext.private_dir(a.state) as fd:
        _, result, raw, stamp, db = _selection(a, fd, image=True)
        require(raw is not None and hmac.compare_digest(ext.sha(raw), sha256))
        _check_snapshot(a, fd, db, {seat: stamp}, result)
        return raw


def _review_digest(a, data):
    return _digest("parent6-review", a.goal_id, a.project_id, a.seat, a.operation, a.version, data)


def _draft(a, fd, access, result, db, old):
    require(a.seat in ext.CHILDREN)
    item = result["seats"][SEATS.index(a.seat)]
    data, raw, stamp = _stage(fd, item, access, result["observed_at_ms"], image=True, draft=True)
    require(data["sharing"] == "registered" and data["prior_version"] == a.version)
    _check_snapshot(a, fd, db, {a.seat: old}, result)
    require(_file(fd, _draft_name(a.seat)) == stamp)
    body = dict(summary=data["summary"], image=data["image"], draft_version=data["version"])
    return body, raw, _review_digest(a, body)


def _publish(a, fd, entry, credential, *, release=False):
    # The same flock covers one producer's staging and Parent 6 release. It
    # never extends across a user review or serializes Goal/worker transitions.
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    access, result, _, old, db = _selection(a, fd, credential=credential)
    scope, parent_key, worker_key = access
    is_draft = type(credential) is dict
    review = None
    if release:
        require(not is_draft and ext.digest(a.review_sha256))
        data, raw, review = _draft(a, fd, access, result, db, old)
        require(hmac.compare_digest(review, a.review_sha256))
        entry = data["summary"], raw or b"", data["image"]
    if is_draft:
        item = result["seats"][SEATS.index(a.seat)]
        draft, _, _ = _stage(fd, item, access, result["observed_at_ms"], draft=True)
        match = draft.get("prior_version") == a.version
        prior = a.replace_draft_sha256
        if match:
            body = dict(summary=draft["summary"], image=draft["image"], draft_version=draft["version"])
            require(ext.digest(prior) and hmac.compare_digest(prior, _review_digest(a, body)))
        else:
            require(prior is None)
    else:
        require(getattr(a, "replace_draft_sha256", None) is None)
    summary, png, image = entry
    name = _draft_name(a.seat) if is_draft else _name(a.seat)
    key = worker_key if is_draft else parent_key
    temp = ".w0-" + secrets.token_hex(16)
    descriptor = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | ext.FLAGS, 0o600, dir_fd=fd)
    inode = None
    try:
        with os.fdopen(descriptor, "wb") as stream:
            inode = _identity(os.fstat(stream.fileno()))
            meta = dict(schema=SCHEMA, scope=scope, seat=a.seat, inode=list(inode),
                        revision=secrets.token_hex(32), registered_at_ms=_now(), summary=summary, image=image,
                        prior_version=a.version, parent6_review_sha256=review)
            meta["tag"] = hmac.digest(key, ext.canonical(meta), "sha256").hex()
            raw = ext.canonical(meta)
            require(0 < len(raw) <= MAX_METADATA)
            stream.write(MAGIC + len(raw).to_bytes(4, "big") + raw)
            stream.write(png)
            stream.flush()
            os.fsync(stream.fileno())
            stamp = _fingerprint(os.fstat(stream.fileno()))
        _check_snapshot(a, fd, db, {a.seat: old}, result)
        require(_file(fd, temp) == stamp)
        os.replace(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
        temp = None
        os.fsync(fd)
        published = _file(fd, name)
        require(published[:4] == stamp[:4])
        _check_snapshot(a, fd, db, {a.seat: old if is_draft else published}, result)
        event = dict(schema=SCHEMA, seat=a.seat, operation_id=a.operation,
                     goal_id=a.goal_id, project_id=a.project_id, read_only=False, background_wake=False)
        if is_draft:
            data = dict(summary=summary, image=image, draft_version=_version(scope, published))
            return dict(event, status="staged_for_parent6_review", version=a.version,
                        draft_sha256=_review_digest(a, data), visible_to_audit=False)
        return dict(event, status="registered", version=_version(scope, published),
                    registered_at_ms=meta["registered_at_ms"], image=image, parent6_review_sha256=review)
    finally:
        if temp is not None:
            try:
                if _identity(_stat(fd, temp)) == inode:
                    os.unlink(temp, dir_fd=fd)
            except FileNotFoundError:
                pass


def register(a, stream):
    _request(a.state, a.goal_id, a.project_id)
    require(a.safe_for_owner and a.state.parts[-2:] != ("probe", "state"))
    a.token_fd = a.parent_key_fd = None
    if a.seat == 6:
        require(a.parent_key_file and not a.token_file)
        credential = ext.parent_secret(a)
    else:
        require(a.token_file and not a.parent_key_file)
        credential = ext.get_token(a)
        require((credential["goal_id"], credential["project_id"], credential["seat"]) ==
                (a.goal_id, a.project_id, a.seat))
    entry = _input(stream)
    with ext.private_dir(a.state) as fd:
        return _publish(a, fd, entry, credential)


def _parent_review(a):
    _request(a.state, a.goal_id, a.project_id)
    require(a.seat in ext.CHILDREN)
    a.parent_key_fd = None
    authority = ext.parent_secret(a)
    with ext.private_dir(a.state) as fd:
        if a.action == "release":
            require(a.safe_for_owner)
            return _publish(a, fd, None, authority, release=True)
        access, result, _, old, db = _selection(a, fd, credential=authority)
        body, png, review = _draft(a, fd, access, result, db, old)
        return dict(schema=SCHEMA, status="parent6_review", goal_id=a.goal_id, project_id=a.project_id,
                    seat=a.seat, operation_id=a.operation, version=a.version, draft_sha256=review,
                    summary=body["summary"], image=body["image"],
                    png_base64=base64.b64encode(png).decode("ascii") if png is not None else None,
                    read_only=True, visible_to_audit=False, background_wake=False)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("invalid_arguments")


def _parser():
    parser = _Parser(allow_abbrev=False)
    actions = parser.add_subparsers(dest="action", required=True)
    for verb in ("status", "image", "register", "review", "release"):
        sub = actions.add_parser(verb, allow_abbrev=False)
        sub.add_argument("--state", required=True, type=Path)
        sub.add_argument("--project-id", required=True)
        sub.add_argument("--goal-id", required=True)
        if verb == "status":
            continue
        sub.add_argument("--seat", required=True, type=int, choices=SEATS)
        sub.add_argument("--operation", required=True)
        sub.add_argument("--version", required=True)
        if verb == "image":
            sub.add_argument("--sha256", required=True)
        elif verb == "register":
            cap = sub.add_mutually_exclusive_group(required=True)
            cap.add_argument("--token-file")
            cap.add_argument("--parent-key-file")
            sub.add_argument("--replace-draft-sha256", help="exact previously staged receipt for an intentional amendment")
            sub.add_argument("--safe-for-owner", action="store_true", required=True)
        else:
            sub.add_argument("--parent-key-file", required=True)
            if verb == "release":
                sub.add_argument("--review-sha256", required=True)
                sub.add_argument("--safe-for-owner", action="store_true", required=True)
    return parser


def main(argv=None):
    try:
        args = list(sys.argv[1:] if argv is None else argv)
        flags = [arg.partition("=")[0] for arg in args if arg.startswith("--")]
        require(len(flags) == len(set(flags)))
        a = _parser().parse_args(args)
        if a.action == "image":
            raw = read_image(a.state, a.goal_id, a.project_id, seat=a.seat, operation=a.operation,
                             version=a.version, sha256=a.sha256)
        else:
            if a.action == "status":
                data = read_status(a.state, a.goal_id, a.project_id)
            elif a.action == "register":
                data = register(a, sys.stdin.buffer)
            else:
                data = _parent_review(a)
            raw = ext.canonical(data) + b"\n"
        sys.stdout.buffer.write(raw)
        return 0
    except Exception:
        # Never echo a producer's arguments, private paths or rejected bytes.
        sys.stderr.write("ieh-watch0: request refused; check current status\n")
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
