"""Host-facing first-install handoff. No network client, agent or model.

The authenticated root owns the original conversation, Library and tool receipts.
deliver(prefix, host) is for an in-process host adapter. For a tool-driven Dot,
the equivalent next/observe commands take redacted projections on stdin; trust
still ends at the host. A digest does not authenticate an account or a tool.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import ieh_onboard as core
from ieh_support import IEHError, canonical, exact, issha, loads, read, sha

SCHEMA = "ieh.onboarding-dot/v1"
NAME = "ieh-user-guide.zh-CN.md"
GUIDE = "docs/" + NAME
FOLLOWUP = "补上《IEH 完整使用说明书》。这份文件已在你的资料库核对过。"
ITEMS = ("manual", "message", "attachment")
LIMIT = 16384
BOUNDARY = {"schema": SCHEMA, "native_host_connected": False, "automatic_dispatch": False,
            "task_authorized": False, "evidence_source": "operator_reported"}


def require(ok, code="invalid_host_projection"):
    if not ok:
        raise IEHError(code)


def digest(v):
    return issha(v) and v != "0" * 64


def tag(domain, *values):
    return sha(canonical([SCHEMA, domain, *values]))


def _binding(s, request):
    require(s["installation_id"] == request["installation_id"]
            and digest(request["target_sha256"])
            and s["target_sha256"] in (None, request["target_sha256"]),
            "original_installation_and_chat_required")


def _text(s, item):
    if item == "attachment":
        return FOLLOWUP
    return s["message"]["text"] if item in ("combined", "message") else ""


def _slot(item):
    return "message" if item == "combined" else item


def _reply(s, action, item=None, granted=False):
    # Positive authority is returned only to the original winner of begin.
    # Neither status nor an observation can project a stale grant.
    return {**BOUNDARY, "installation": s["installation"], "installation_id": s["installation_id"],
            "status": s["status"], "connection_status": s["connection_status"],
            "external_verified_count": s["external_verified_count"],
            "accepted_evidence_verified": s["accepted_evidence_verified"],
            "action": action, "item": item, "granted": granted,
            "attempt_id": s[_slot(item)]["attempt_id"] if item else None,
            "body": _text(s, item), **{k: s[k] for k in ITEMS}}


def _evidence(s, item, obj, file_ref=None):
    return tag("observed", s["installation_id"], s["target_sha256"], item,
               s[item]["attempt_id"], s[item]["content_sha256"], obj, file_ref)


def _file_matches(s, ref):
    require(digest(ref) and s["manual"]["status"] == "verified"
            and _evidence(s, "manual", ref) == s["manual"]["evidence_sha256"],
            "verified_library_copy_required")


def _combined(s):
    a, m = s["attachment"], s["message"]
    return digest(m["attempt_id"]) and a["attempt_id"] == m["attempt_id"]


def _next(prefix, s, r):
    require(exact(r, "installation_id", "target_sha256", "owner_private", "original_chat",
                  "dot_root", "library", "messages", "file_sha256")
            and r["owner_private"] is True and r["original_chat"] is True and r["dot_root"] is True
            and type(r["library"]) is bool and type(r["messages"]) is bool
            and (r["file_sha256"] is None or digest(r["file_sha256"])), "private_dot_context_required")
    _binding(s, r)
    if s["status"] == "delivered":
        return _reply(s, "already_delivered")
    m, c, a = (s[k]["status"] for k in ITEMS)
    if r["file_sha256"] is not None:
        _file_matches(s, r["file_sha256"])
    if "sending" in (c, a):
        item = "combined" if _combined(s) else ("message" if c == "sending" else "attachment")
        if not r["messages"]:
            return _reply(s, "await_messages")
        return _reply(s, "reconcile_" + item, item)
    if r["library"] and m == "sending":
        return _reply(s, "reconcile_manual", "manual")
    if r["library"] and m == "pending":
        item = "manual"
    elif not r["messages"]:
        return _reply(s, "await_messages")
    elif m == "verified" and a == "pending" and (r["library"] or r["file_sha256"]):
        # Reuse the exact verified version; a similarly named file is not it.
        if not r["file_sha256"]:
            return _reply(s, "recover_manual", "manual")
        item = "combined" if c == "pending" else "attachment"
    elif c == "pending":
        item = "message"
    else:
        return _reply(s, "await_library")

    result = core.run("begin", prefix, {"item": item, "installation_id": s["installation_id"],
                                        "target_sha256": r["target_sha256"]})
    if result["granted"] is not True:
        return _reply(result, "recheck")
    row = result[_slot(item)]
    require(result["target_sha256"] == r["target_sha256"] and digest(row["attempt_id"])
            and row["status"] == "sending"
            and (item != "combined" or (_combined(result) and result["attachment"]["status"] == "sending")),
            "begin_unconfirmed")
    return _reply(result, "upload_manual" if item == "manual" else "send_" + item, item, True)


def _observe(prefix, s, r):
    require(exact(r, "installation_id", "target_sha256", "item", "attempt_id", "receipt", "readback"))
    _binding(s, r)
    item, attempt, target = r["item"], r["attempt_id"], r["target_sha256"]
    ack, check = r["receipt"], r["readback"]
    require(item in ITEMS + ("combined",) and digest(attempt) and target == s["target_sha256"]
            and s[_slot(item)]["attempt_id"] == attempt
            and (item == "manual" or _combined(s) == (item == "combined")),
            "attempt_mismatch")
    require(exact(ack, "accepted", "target_sha256", "attempt_id", "object_sha256")
            and ack["accepted"] is True and ack["target_sha256"] == target
            and ack["attempt_id"] == attempt and digest(ack["object_sha256"]), "unconfirmed_receipt")
    obj = ack["object_sha256"]
    require(exact(check, "target_sha256", "object_sha256", "private", "dot_authored",
                  "content_sha256", "bytes", "files")
            and check["private"] is True and check["dot_authored"] is True
            and check["target_sha256"] == target and check["object_sha256"] == obj
            and type(check["bytes"]) is int and type(check["files"]) is list, "unconfirmed_readback")
    body = _text(s, item).encode("utf-8")
    expected = s["manual"]["content_sha256"] if item == "manual" else sha(body)
    size = s["manual"]["bytes"] if item == "manual" else len(body)
    require(check["content_sha256"] == expected and check["bytes"] == size
            and obj not in (target, attempt, expected, s["installation_id"],
                            s["manual"]["content_sha256"], s["message"]["content_sha256"]),
            "content_or_object_mismatch")
    files = check["files"]
    if item in ("manual", "message"):
        require(not files, "unexpected_attachment")
    elif files:
        require(len(files) == 1 and files[0] != obj, "unexpected_attachment")
        _file_matches(s, files[0])
    elif item == "attachment":
        raise IEHError("attachment_not_confirmed")

    def found(k):
        evidence = _evidence(s, k, obj, files[0] if k == "attachment" else None)
        # Preserve idempotence across a crash between a combined message and
        # its attachment receipt. Both observations must refer to that message.
        if s[k]["status"] == "verified":
            require(s[k]["evidence_sha256"] == evidence, "different_returned_object")
            return s
        require(s[k]["status"] == "sending", "readback_requires_begin")
        return core.run("reconcile", prefix, {
            "installation_id": s["installation_id"], "target_sha256": target,
            "item": k, "attempt_id": attempt, "content_sha256": s[k]["content_sha256"],
            "result": "found", "evidence_sha256": evidence})

    s = found(_slot(item))
    if item == "combined":
        if not files:
            require(s["attachment"]["status"] == "sending", "attachment_not_confirmed")
            return _reply(s, "reconcile_combined", item)
        s = found("attachment")
    return _reply(s, "observed", item)


def step(prefix, action="status", request=None):
    """Advance at most one host-side effect. The operator performs the effect."""
    require(action in ("status", "next", "observe"), "invalid_arguments")
    s = core.run("status", Path(prefix))
    require(s["schema"] == "ieh.onboarding/v1" and s["installation"] == "current_verified"
            and s["manual"]["path"] == GUIDE and digest(s["manual"]["content_sha256"])
            and s["message"]["content_sha256"] == sha(s["message"]["text"].encode("utf-8"))
            and s["attachment"]["content_sha256"] == s["manual"]["content_sha256"],
            "verified_installation_required")
    if action == "status":
        require(request is None, "invalid_arguments")
        return _reply(s, "inspect")
    return (_next if action == "next" else _observe)(Path(prefix), s, request)


def _ref(v):
    require(type(v) is str and 0 < len(v) <= 512 and all(32 < ord(c) < 127 for c in v)
            and "://" not in v, "opaque_host_reference_required")
    return v


def _context(raw, iid):
    require(exact(raw, "owner", "room", "original_owner", "original_room", "installation_id",
                  "owner_private", "original_chat", "dot_root", "library", "messages")
            and raw["owner"] == raw["original_owner"] and raw["room"] == raw["original_room"]
            and raw["installation_id"] == iid and digest(iid) and raw["owner_private"] is True
            and type(raw["library"]) is bool and type(raw["messages"]) is bool
            and raw["original_chat"] is True and raw["dot_root"] is True,
            "private_dot_context_required")
    return tag("target", iid, _ref(raw["owner"]), _ref(raw["room"]))


def _object(item, target, ack):
    oid = _ref(ack["object_id"])
    if item == "manual":
        return tag("library", target, oid, _ref(ack["version_id"]))
    require(ack["version_id"] is None)
    return tag("message", target, oid)


def project_next(context, manual=None):
    """Redacted stdin for next. A file locator alone never proves its contents."""
    target = _context(context, context["installation_id"])
    req = {k: context[k] for k in (
        "installation_id", "owner_private", "original_chat", "dot_root", "library", "messages")}
    req["target_sha256"] = target
    req["file_sha256"] = _object("manual", target, manual) if manual is not None else None
    return req


def project(context, plan, ack, readback, manual=None):
    """Convert a host create/send receipt and independent byte readback in RAM.

    Only these projections, never raw host envelopes, may be sent to stdin.
    owner/room in a Library receipt refer to the authenticated initiating scope,
    not a public share. The adapter must use the original owner and private room.
    """
    iid, item, attempt = plan["installation_id"], plan["item"], plan["attempt_id"]
    target = _context(context, iid)
    require(exact(ack, "owner", "room", "attempt_id", "accepted", "object_id", "version_id")
            and ack["attempt_id"] == attempt and ack["accepted"] is True
            and ack["owner"] == context["owner"] and ack["room"] == context["room"],
            "unconfirmed_receipt")
    obj = _object(item, target, ack)
    rb = readback
    require(exact(rb, "owner", "room", "object_id", "version_id", "private", "dot_authored", "data", "files")
            and all(rb[k] == ack[k] for k in ("owner", "room", "object_id", "version_id"))
            and rb["private"] is True and rb["dot_authored"] is True and type(rb["files"]) is list
            and type(rb["data"]) is bytes and 0 < len(rb["data"]) <= (16 << 20),
            "unconfirmed_readback")
    files = []
    if rb["files"]:
        require(manual is not None and rb["files"] == [manual["object_id"]], "wrong_library_attachment")
        files.append(_object("manual", target, manual))
    return {"installation_id": iid, "target_sha256": target, "item": item, "attempt_id": attempt,
            "receipt": {"accepted": True, "target_sha256": target,
                        "attempt_id": attempt, "object_sha256": obj},
            "readback": {"target_sha256": target, "object_sha256": obj, "private": True,
                         "dot_authored": True, "content_sha256": sha(rb["data"]),
                         "bytes": len(rb["data"]), "files": files}}


def _same_context(host, ctx, iid):
    current = host.context()
    require(_context(current, iid) == _context(ctx, iid), "original_installation_and_chat_required")
    return current


def _accepted(host, ctx, plan, ack, manual=None):
    """Reject a foreign locator *before* invoking the host's read-only lookup."""
    require(exact(ack, "owner", "room", "attempt_id", "accepted", "object_id", "version_id")
            and ack["owner"] == ctx["owner"] and ack["room"] == ctx["room"]
            and ack["attempt_id"] == plan["attempt_id"] and ack["accepted"] is True,
            "unconfirmed_receipt")
    _object(plan["item"], _context(ctx, plan["installation_id"]), ack)
    _same_context(host, ctx, plan["installation_id"])
    rb = host.readback(plan["item"], dict(ack))
    _same_context(host, ctx, plan["installation_id"])
    if rb is None and plan["item"] == "manual":
        raise TimeoutError
    result = project(ctx, plan, ack, rb, manual)
    if result["readback"]["files"]:
        # An attachment ID alone may name a mutable Library entry. The host
        # must resolve that attachment to the exact version just observed.
        m = dict(plan, item="manual", attempt_id=plan["manual"]["attempt_id"])
        mirror = _accepted(host, ctx, m, manual)
        require(mirror["readback"]["content_sha256"] == m["manual"]["content_sha256"]
                and mirror["readback"]["bytes"] == m["manual"]["bytes"], "manual_changed")
    return result


def _host_run(prefix, host):
    view = step(prefix)
    if view["status"] == "delivered":
        return _reply(view, "already_delivered")
    if host is None or not callable(getattr(host, "context", None)):
        return _reply(view, "host_unavailable")
    iid = view["installation_id"]
    ctx = dict(host.context())
    _context(ctx, iid)
    manual = None
    library_unavailable = False
    # One pass: at most one Library creation and one message. Reconciliation
    # never replays a side effect. After a lost ack, only lookup may resolve it.
    for _ in range(4):
        current = _same_context(host, ctx, iid)
        req = project_next(current, manual)
        if library_unavailable:
            req["library"] = False
        if (req["messages"] or req["library"]) and not callable(getattr(host, "readback", None)):
            return _reply(view, "host_unavailable")
        for key, method in (("messages", "send_message"), ("library", "put_manual")):
            if req[key] and not callable(getattr(host, method, None)):
                req[key] = False
        plan = step(prefix, "next", req)
        item, attempt = plan["item"], plan["attempt_id"]
        if not item:
            return plan
        if item in ("combined", "attachment") and manual is None:
            # This session may have lost all in-memory receipts. Recover the
            # verified upload by the original attempt, then re-read its bytes.
            require(plan["granted"] is False, "unconfirmed_receipt")
            if not req["library"]:
                return _reply(plan, "await_library")
            m = dict(plan, item="manual", attempt_id=plan["manual"]["attempt_id"])
            manual = host.lookup("manual", m["attempt_id"])
            if manual is None:
                return _reply(plan, "recover_manual", "manual")
            proof = _accepted(host, ctx, m, manual)
            step(prefix, "observe", proof)
            continue
        if plan["granted"]:
            current = _same_context(host, ctx, iid)
            require(current["library" if item == "manual" else "messages"], "host_permission_unavailable")
        if item == "manual" and plan["granted"]:
            # Only the pinned standalone manual, never a checkout or a state directory.
            guide = read(Path(__file__).resolve().parents[1] / GUIDE, 1 << 20,
                         "manual_unavailable", private=True)
            require(sha(guide) == plan["manual"]["content_sha256"]
                    and len(guide) == plan["manual"]["bytes"], "manual_changed")
        try:
            if not plan["granted"]:
                lookup = getattr(host, "lookup", None)
                ack = lookup(item, attempt) if callable(lookup) else None
            elif item == "manual":
                ack = host.put_manual(ctx["owner"], attempt, NAME, guide)
            else:
                attachment = manual["object_id"] if item in ("combined", "attachment") else None
                ack = host.send_message(ctx["room"], attempt, plan["body"], attachment)
            if ack is None:
                if item != "manual":
                    return _reply(plan, "reconcile_" + item, item)
                raise TimeoutError
            proof = _accepted(host, ctx, plan, ack, manual)
        except OSError:
            # Missing Library receipt, temporary outage or denied tool. Keep
            # the exact attempt; text is an independent action, never a retry.
            # Bad receipts, changed content or a foreign scope must NOT fall back.
            if item != "manual":
                raise
            if plan["message"]["status"] == "pending" and req["messages"]:
                library_unavailable = True
                continue
            action = "recover_manual" if plan["manual"]["status"] == "verified" else "reconcile_manual"
            return _reply(plan, action, "manual")
        after = step(prefix, "observe", proof)
        if item == "manual":
            manual = dict(ack)
        else:
            return after
    raise IEHError("recheck_previous_attempt")


def _blocked(reason):
    return {**BOUNDARY, "status": "blocked", "action": "recheck", "reason": reason, "granted": False}


def deliver(prefix, host):
    """Authenticated host boundary. No fallback to a worker, shell, or public URL."""
    try:
        return _host_run(Path(prefix), host)
    except (core.OnboardError, IEHError):
        # Caller-provided exceptions or private identifiers never pass through.
        return _blocked("verify_installation_and_original_receipts")
    except Exception:
        return _blocked("host_outcome_unconfirmed")


def main(argv):
    os.umask(0o077)
    try:
        require(len(argv) == 3 and argv[1] == "--prefix"
                and argv[0] in ("status", "next", "observe"), "invalid_arguments")
        req = None if argv[0] == "status" else loads(sys.stdin.buffer.read(LIMIT + 1), LIMIT, "invalid_projection")
        out = step(Path(argv[2]), argv[0], req)
        rc = 0
    except (core.OnboardError, IEHError) as exc:
        out, rc = _blocked(exc.code), 4
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, OverflowError):
        out, rc = _blocked("host_handoff_unconfirmed"), 4
    print(canonical(out).decode("ascii"))
    return rc


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
