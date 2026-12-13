"""Approved data-store fixture verifies the module directly, not its own report."""
from pathlib import Path
from tempfile import TemporaryDirectory

from ieh_edge_isolation import evaluate_snapshot, IsolationError
from ieh_support import ROOT, IEHError, loads, read

APPROVED_DATA_SHA = "7ac3b91445193b04e52fe3fc0f69bf97fb4f4381"


def data_holdout(commit, data):
    if commit != APPROVED_DATA_SHA:
        raise IEHError("edge_data_candidate_not_approved_for_guest")
    with TemporaryDirectory(prefix="ieh-projection-fixture-") as staging:
        snapshot = Path(staging)
        (snapshot / "evaluate.py").write_bytes(read(ROOT / "server" / "ieh_edge_data_guest.py", 65536, "data_witness_missing"))
        (snapshot / "schema.json").write_bytes(data["ieh/server/ieh_seat_feed.py"].encode("utf-8"))
        (snapshot / "policy.json").write_bytes(b'{"fixture":"deterministic-cross-read-v1"}')
        (snapshot / "holdout.json").write_bytes(b'{"network":false}')
        try:
            output = evaluate_snapshot(snapshot, b"")
        except IsolationError:
            raise IEHError("independent_data_sandbox_unavailable") from None
    checks = loads(output, 1024, "independent_data_witness_invalid")
    if set(checks) != {"checks"} or not isinstance(checks["checks"], list) or len(checks["checks"]) != 10 or not all(
        type(x) is bool for x in checks["checks"]
    ):
        raise IEHError("independent_data_witness_invalid")
    return checks["checks"]
