"""Shared snapshot decoder and fixed public-data invariants; never imports contribution code."""
from __future__ import annotations
import base64
from ieh_edge import LIMIT, policy
from ieh_support import IEHError, sha, exact


def unpack(job, task, raw):
    from ieh_support import loads
    kind, _ = policy(task)
    value = loads(raw, LIMIT, "edge_snapshot_invalid")
    if not exact(value, "schema", "task", "commit", "files") or value["schema"] != "ieh.edge-snapshot/v1":
        raise IEHError("edge_snapshot_invalid")
    if value["task"] != task or type(value["files"]) is not dict or set(value["files"]) != set(kind["files"]):
        raise IEHError("edge_snapshot_invalid")
    result = {}
    for path in kind["files"]:
        entry = value["files"][path]
        if entry is None:
            result[path] = None
            continue
        if not exact(entry, "blob", "sha256", "b64"):
            raise IEHError("edge_snapshot_invalid")
        try:
            data = base64.b64decode(entry["b64"], validate=True)
            if sha(data) != entry["sha256"] or len(data) > 65536:
                raise ValueError
            result[path] = data.decode("utf-8", "strict")
        except (ValueError, TypeError, UnicodeError):
            raise IEHError("edge_snapshot_invalid") from None
    return value["commit"], kind["kind"], result
