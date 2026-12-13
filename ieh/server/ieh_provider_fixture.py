"""Explicitly scoped, side-effect-free reference solver in its own local process."""
from __future__ import annotations

from pathlib import Path
import os
import select
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ieh_loop_reference import solve
from ieh_modes import ModeError, State
from ieh_provider_ledger import Ledger
from ieh_support import IEHError, loads

def main():
    if len(sys.argv) != 4:
        return 4
    try:
        ledger = Ledger(State(Path(sys.argv[1])))
        grant_id = sys.argv[2]
        req = loads(sys.stdin.buffer.read(220001), 220000, "invalid_fixture_request")
        # The named consumer must still hold the other end at the invocation boundary.
        # After a real invocation, finishing and filing an existing result is allowed
        # even if that consumer dies, unless the scoped grant is revoked.
        lease = int(sys.argv[3])
        if lease < 3 or not stat.S_ISFIFO(os.fstat(lease).st_mode) or select.select([lease], [], [], 0)[0]:
            return 4
        # An unrecorded request, revoked grant or post-crash replay never reaches the solver.
        ledger.record_invocation(grant_id, req)
        result = solve(req)
        # Write the existing result independently of the stdio consumer's lifecycle.
        ledger.record_result(grant_id, req, result)
        return 0
    except (OSError, ValueError, RuntimeError, IEHError, ModeError):
        return 4

if __name__ == "__main__":
    raise SystemExit(main())
