"""Read only candidate MCP interface metadata; never start or inspect a worker."""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys


SCHEMA = "ieh.parent6-source-diagnostic/v1"
_METHODS = (
    ("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                    "clientInfo": {"name": "ieh-chat0-source-metadata", "version": "1.0.0"}}),
    ("tools/list", {}),
    ("resources/list", {}),
    ("resources/templates/list", {}),
)
_TOOL = re.compile(r"[A-Za-z0-9_.-]{1,100}")


def _result(message):
    value = message.get("result")
    return value if type(value) is dict else {}


def _resource_list(message):
    error = message.get("error")
    if type(error) is dict and error.get("code") == -32601:
        return "method_not_found"
    return "advertised" if "result" in message else "unconfirmed"


def probe():
    result = {
        "schema": SCHEMA, "scope": "candidate_mcp_metadata_only", "metadata_read": False,
        "official_source_verified": False, "workstation_status": "无法确认",
    }
    server = Path(__file__).resolve().with_name("ieh_main.py")
    wire = "".join(
        json.dumps({"jsonrpc": "2.0", "id": i, "method": name, "params": params}) + "\n"
        for i, (name, params) in enumerate(_METHODS, 1)
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-B", str(server), "mcp-stdio"],
            cwd=server.parent, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
            input=wire, capture_output=True, text=True, timeout=6, check=True,
        )
        if len(proc.stdout) > 65_536:
            return result
        messages = [json.loads(line) for line in proc.stdout.splitlines()]
        if len(messages) != 4 or any(
            type(x) is not dict or x.get("jsonrpc") != "2.0" or type(x.get("id")) is not int
            for x in messages
        ):
            return result
        by_id = {x["id"]: x for x in messages}
        if set(by_id) != {1, 2, 3, 4}:
            return result
        cap = _result(by_id[1]).get("capabilities")
        items = _result(by_id[2]).get("tools")
        if type(cap) is not dict or type(items) is not list:
            return result
        tools = [
            x["name"] for x in items
            if type(x) is dict and type(x.get("name")) is str and _TOOL.fullmatch(x["name"])
        ]
        resource_cap = cap.get("resources")
        return {
            **result, "metadata_read": True, "candidate_tools": tools,
            "resources_subscribe_advertised": type(resource_cap) is dict and resource_cap.get("subscribe") is True,
            "resources_list": _resource_list(by_id[3]),
            "resource_templates_list": _resource_list(by_id[4]),
        }
    except (OSError, ValueError, subprocess.SubprocessError):
        return result


if __name__ == "__main__":
    print(json.dumps(probe(), ensure_ascii=False, separators=(",", ":")))
