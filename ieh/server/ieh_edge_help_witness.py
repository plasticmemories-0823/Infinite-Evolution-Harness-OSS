"""Owner-independent help check inside the fixed disposable work root."""
import base64
from pathlib import Path
from tempfile import TemporaryDirectory

from ieh_edge_isolation import evaluate_snapshot, IsolationError
from ieh_support import ROOT, IEHError, canonical, loads, read

APPROVED_HELP_SHA = "eb4441cef30b0e23236e809a88393ffc9f324c22"


def help_holdout(commit, data):
    if commit != APPROVED_HELP_SHA:
        raise IEHError("edge_help_candidate_not_approved_for_guest")
    with TemporaryDirectory(prefix="ieh-help-fixture-") as staging:
        snapshot = Path(staging)
        (snapshot / "evaluate.py").write_bytes(read(ROOT / "server" / "ieh_edge_help_guest.py", 65536, "help_witness_missing"))
        (snapshot / "schema.json").write_bytes(data["ieh/server/ieh_help.py"].encode("utf-8"))
        (snapshot / "policy.json").write_bytes(read(ROOT / "server" / "ieh_support.py", 65536, "help_witness_missing"))
        (snapshot / "holdout.json").write_bytes(canonical({
            "config": base64.b64encode(read(ROOT / "config" / "ieh-default.json", 8192, "help_witness_missing")).decode("ascii"),
            "manual": base64.b64encode(data["ieh/docs/ieh-help.zh-CN.md"].encode("utf-8")).decode("ascii"),
        }))
        try:
            output = evaluate_snapshot(snapshot, b"")
        except IsolationError:
            raise IEHError("independent_help_sandbox_unavailable") from None
    checks = loads(output, 1024, "independent_help_witness_invalid")
    if set(checks) != {"checks"} or not isinstance(checks["checks"], list) or len(checks["checks"]) != 8 or not all(
        type(x) is bool for x in checks["checks"]
    ):
        raise IEHError("independent_help_witness_invalid")
    return checks["checks"]
