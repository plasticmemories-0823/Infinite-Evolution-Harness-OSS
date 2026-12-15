"""Local portable MCP stdio endpoint for Goal review, not activation or authorization."""
from __future__ import annotations
import os
import sys

from ieh_goal import evidence
from ieh_modes import ModeError, State
from ieh_parent6_chat0 import read_host_status, read_host_training_status
from ieh_plan import make_plan
from ieh_support import IEHError, TRACKS, canonical, loads
from ieh_system_prompt import system_prompt_bytes


_TOOLS = (
    {"name": "ieh_goal_status", "description": "Read goal mode and progress from the selected local IEH state.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "ieh_goal_evidence", "description": "Read persisted IEH synthetic goal checkpoints and verified results.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "ieh_host_status", "description": "Inspect local bounded host availability and wake disposition; never starts a host.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "ieh_plan_preview", "description": "Preview requested seats and goal stages; starts no work.",
     "inputSchema": {"type": "object", "properties": {"track": {"type": "string", "enum": list(TRACKS)}},
                     "required": ["track"], "additionalProperties": False}},
    {"name": "ieh_chat0_status",
     "description": "For an explicit Chat 0 progress request, read only the host-attached current Goal's "
                    "verified seat receipts from its configured read-only source (including external pull). "
                    "Does not contact or wake any seat, and never reads messages.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
)
_TRAINING_TOOL = {
    "name": "ieh_chat0_training_status",
    "description": "For an explicit Chat 0 Training progress question, read the preconfigured exact "
                   "local Training run only. Does not apply, approve, start work or read messages.",
    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
}
_PROTOCOLS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")


def handle(method, params, path, settings, *, chat0_scope=(None, None), training_scope=(None, None)):
    if method == "initialize":
        requested = params.get("protocolVersion")
        return {"protocolVersion": requested if requested in _PROTOCOLS else _PROTOCOLS[-1],
                "instructions": system_prompt_bytes().decode("utf-8"),
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "ieh", "version": "0.5.1"}}
    if method == "ping":
        return {}
    if method == "tools/list":
        tools = (*_TOOLS, _TRAINING_TOOL) if any(value is not None for value in training_scope) else _TOOLS
        return {"tools": [{**tool, "annotations": {"readOnlyHint": True}} for tool in tools]}
    if method != "tools/call":
        raise IEHError("method_not_found")
    payload = params.get("arguments", {})
    name = params.get("name")
    if type(payload) is not dict:
        raise IEHError("invalid_tool_arguments")
    if name == "ieh_plan_preview" and set(payload) == {"track"} and payload["track"] in TRACKS:
        result = make_plan(settings, payload["track"])
    elif name == "ieh_chat0_training_status" and not payload:
        result = read_host_training_status(*training_scope)
    elif name == "ieh_chat0_status" and not payload:
        result = read_host_status(*chat0_scope)
    elif name in ("ieh_goal_status", "ieh_goal_evidence", "ieh_host_status") and not payload:
        if path is None or not path.is_dir():
            result = {"status": "local_goal_state_not_configured"}
        else:
            state = State(path, create=False)
            if name == "ieh_host_status":
                result = {key: value for key, value in state.host_status(read_only=True).items() if key != "grant_id"}
                result["dot_host_connected"] = False
            else:
                result = state.status(read_only=True) if name == "ieh_goal_status" else evidence(state, read_only=True)
    else:
        raise IEHError("invalid_tool_arguments")
    return {"content": [{"type": "text", "text": canonical(result).decode("ascii")}], "isError": False}


def _send(id_, result=None, error=None):
    response = {"jsonrpc": "2.0", "id": id_, "error": error} if error else {"jsonrpc": "2.0", "id": id_, "result": result}
    sys.stdout.buffer.write(canonical(response) + b"\n")
    sys.stdout.buffer.flush()


def serve(path, settings):
    # Once per trusted host launch. Neither tools/call nor the legacy --state
    # option supplies a Chat 0 database, Goal, or authority.
    chat0_scope = (os.environ.get("IEH_CHAT0_STATUS_DB"), os.environ.get("IEH_CHAT0_GOAL_ID"),
                   os.environ.get("IEH_CHAT0_EXTERNAL_STATE"), os.environ.get("IEH_CHAT0_EXTERNAL_PROJECT_ID"))
    training_scope = (os.environ.get("IEH_CHAT0_TRAINING_STATE"), os.environ.get("IEH_CHAT0_TRAINING_SCOPE_ID"))
    while raw := sys.stdin.buffer.readline(65_537):
        if len(raw) > 65_536:
            _send(None, error={"code": -32700, "message": "Message exceeds IEH local bound"})
            return
        try:
            request = loads(raw, 65536, "invalid_request")
        except IEHError:
            _send(None, error={"code": -32700, "message": "Invalid JSON-RPC data"})
            continue
        if request.get("jsonrpc") != "2.0" or type(request.get("method")) is not str:
            _send(None, error={"code": -32600, "message": "Invalid JSON-RPC request"})
            continue
        if "id" not in request:
            continue
        id_ = request["id"]
        if not (type(id_) is int or (type(id_) is str and len(id_) <= 96)):
            _send(None, error={"code": -32600, "message": "Invalid JSON-RPC ID"})
            continue
        try:
            params = request.get("params", {})
            if type(params) is not dict:
                raise IEHError("invalid_request")
            _send(id_, handle(request["method"], params, path, settings, chat0_scope=chat0_scope,
                              training_scope=training_scope))
        except (IEHError, ModeError, RuntimeError, ValueError, OSError) as e:
            code = getattr(e, "code", "local_goal_state_unavailable")
            _send(id_, error={"code": -32601 if code == "method_not_found" else -32602, "message": code})
