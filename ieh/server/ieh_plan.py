"""Read-only IEH preview, public model metadata, and optional pinned KB references."""
from __future__ import annotations
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import time

from ieh_support import ROOT, EDGE_IDS, IEHError, SEAT_DUTIES, SEAT_ROLES, loads, read, sha


_EXAMPLE_ROLES = ("coordinator", "production", "reference", "verification", "integration")
_CATALOG = ROOT / "config" / "ieh-knowledge-pins.json"
_META_URL = "https://learn.chatgpt.com/docs/models"


def references(cfg):
    pins = loads(read(_CATALOG, 4096, "knowledge_unavailable"), 4096, "knowledge_unavailable")
    result = {"status": "not_configured", "snapshot_commit": pins["distribution_commit"], "references": []}
    home = cfg.get("knowledge_snapshot")
    if home is None:
        return result
    try:
        data = read(home / "catalog.json", 131072, "knowledge_unavailable")
        if sha(data) != pins["catalog_sha256"]:
            raise IEHError("knowledge_unverified")
        modules = pins["modules"]
        for name in ("live-frontend", "job-backend"):
            row = modules[name]
            blob = read(home / "modules" / name / "module.json", 16384, "knowledge_unavailable")
            parsed = loads(blob, 16384, "knowledge_unverified")
            if sha(blob) != row["sha256"] or parsed.get("id") != name:
                raise IEHError("knowledge_unverified")
            result["references"].append({"module": name, "public_upstream": row["public_upstream"],
                                         "mode": "metadata_only_no_execution"})
        result["status"] = "verified_local_snapshot"
        return result
    except (IEHError, OSError):
        return {**result, "status": "unavailable_or_mismatched", "references": []}


def make_plan(cfg, track):
    # The six-seat preview follows the same parent as init. A smaller example
    # has no implied seat 6: keep its original role order.
    full = cfg["seats"] == 6
    return {
        "mode": "plan", "status": "awaiting_operator_start", "track": track,
        "goal_runtime_supported": (track in ("math", "format") or track in EDGE_IDS),
        "work_or_codex_tasks_started": False, "model_effective_verified": False,
        "model_metadata_reference": _META_URL,
        "requested_seats": [
            {"seat": seat, "role": SEAT_ROLES[seat] if full else _EXAMPLE_ROLES[seat - 1],
             **({"parent": "root" if seat == 6 else 6, "duty": SEAT_DUTIES[seat]} if full else {}),
             "model_requested": cfg["requested_model"], "effort_requested": cfg["requested_effort"],
             "availability": "unverified"}
            for seat in range(1, cfg["seats"] + 1)],
        "checkpoints": (["diagnose_baseline", "different_repair", "independent_holdout"]
                        if (track in ("math", "format") or track in EDGE_IDS) else []),
        "knowledge": references(cfg),
        "owner_contract": track in EDGE_IDS,
        "may_wait_for_candidate_or_independent_holdout": track in EDGE_IDS,
    }


def probe(cfg):
    candidate = cfg.get("codex_binary")
    data = {"local_synthetic_math": (17 + 12 - 1) // 12 == 2, "host_cli": "not_configured",
            "host_identity": "unverified", "entitlement": "unverified", "attempts": 0,
            "model_called": False, "work_or_codex_tasks_started": False}
    if candidate is None:
        return data
    if not any(candidate == Path(name) for name in ("/opt/codex/bin/codex", "/usr/bin/codex")):
        return {**data, "host_cli": "not_in_trusted_host_locations"}
    # An operator-provisioned local executable may be probed for version only;
    # the caller environment, account files, and tokens are not sent to it.
    with TemporaryDirectory(prefix="ieh-host-probe-") as tmp:
        env = {"PATH": "/usr/bin:/bin", "HOME": tmp, "XDG_CONFIG_HOME": tmp, "CODEX_HOME": tmp, "LC_ALL": "C"}
        data["host_cli"] = "unavailable"
        for attempt in range(1, 4):
            data["attempts"] = attempt
            try:
                result = subprocess.run(["/usr/bin/unshare", "--user", "--map-root-user", "--net",
                                         str(candidate), "--version"], cwd=tmp, env=env, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=2, check=True)
                seen = re.fullmatch(rb"codex-cli ([0-9][a-z0-9.-]{0,31})\n", result.stdout)
                if seen:
                    data.update(host_cli="local_version_observed", cli_version=seen[1].decode("ascii"))
                    break
            except (OSError, subprocess.SubprocessError):
                pass
            if attempt < 3:
                time.sleep(0.12 * 2 ** (attempt - 1))
    return data
