"""Approved rounding executor: emit observations, never a pass or fail decision."""
import argparse
import json
from pathlib import Path
import sys


def main():
    p = argparse.ArgumentParser()
    p.add_argument("phase", choices=("diagnose", "repair", "holdout"))
    p.add_argument("method", choices=("floor", "ceil"))
    a = p.parse_args()
    if a.phase == "diagnose":
        pairs = ((0, 3), (3, 3), (7, 3), (8, 3), (10, 3))
    elif a.phase == "repair":
        pairs = ((t, p) for t in range(128) for p in range(1, 25))
    else:
        frozen = Path(__file__).resolve().parents[1] / "config" / "ieh-goal-holdout.json"
        body = json.loads(frozen.read_bytes())
        if body["schema"] != "ieh.goal-holdout/v1":
            raise ValueError
        pairs = (row[:2] for row in body["rows"])
    outputs = []
    for moment, period in pairs:
        quotient, remainder = divmod(moment, period)
        outputs.append(quotient if a.method == "floor" else quotient + (remainder != 0))
    body = {"schema": "ieh.math-execution/v1", "phase": a.phase, "method": a.method, "ticks": outputs}
    sys.stdout.write(json.dumps(body, sort_keys=True, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
