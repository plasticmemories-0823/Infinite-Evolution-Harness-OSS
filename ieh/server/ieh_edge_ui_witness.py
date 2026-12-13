"""Compare approved UI blobs to a separately observed, pinned browser run."""
from ieh_support import ROOT, IEHError, exact, issha, loads, read, sha

_PATH = ROOT / "config" / "ieh-edge-ui-witness.json"
_FIELDS = ("six_seats", "verbatim_conversation", "goal_strip", "live_clock", "paused_clock",
           "disconnect_clear", "withdraw_clear", "viewer_revoke", "narrow_no_overflow",
           "late_unknown", "stale_unknown")


def witness():
    return loads(read(_PATH, 16384, "edge_ui_witness_unavailable"), 16384, "edge_ui_witness_unavailable")


def ui_holdout(commit, files):
    seen = witness()
    if (not exact(seen,"schema","status","ui_commit","data_commit","help_commit","observed_utc_ms",
                  "browser_report_sha256","tested_file_sha256","observations")
            or seen["schema"] != "ieh.edge-ui-witness/v1" or seen["status"] != "observed"
            or seen["ui_commit"] != commit or not issha(seen["browser_report_sha256"])):
        raise IEHError("edge_ui_witness_unavailable")
    if set(seen["tested_file_sha256"]) != set(files) or set(seen["observations"]) != set(_FIELDS):
        raise IEHError("edge_ui_witness_incomplete")
    if any(not text or sha(text.encode("utf-8")) != seen["tested_file_sha256"][name] for name,text in files.items()):
        raise IEHError("edge_ui_witness_revision_mismatch")
    return [seen["observations"][tag] is True for tag in _FIELDS]
