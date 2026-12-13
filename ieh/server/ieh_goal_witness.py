"""Trusted child. Inputs are fixed turn names; no network, model, paths or user code."""
import argparse
import hashlib
import json
from pathlib import Path
import sys


def compact(v):
    return json.dumps(v, sort_keys=True, separators=(",", ":")).encode("ascii")


def rounded(t, period, method):
    quotient, remainder = divmod(t, period)
    return quotient if method == "floor" else quotient + (remainder > 0)


def observe(phase, method):
    if phase == "diagnose":
        rows = ((0, 3, 0), (3, 3, 1), (7, 3, 3), (8, 3, 3), (10, 3, 4))
        checks = [rounded(t, p, method) == answer for t, p, answer in rows]
        source = "baseline-boundary-oracles"
    elif phase == "repair":
        rows = [(t, p) for t in range(0, 128) for p in range(1, 25)]
        checks = []
        for t, p in rows:
            fired = rounded(t, p, method)
            checks.append(fired * p >= t and (fired == 0 or (fired - 1) * p < t))
        source = "independent-integer-interval-invariants"
    else:
        holdout = Path(__file__).resolve().parents[1] / "config" / "ieh-goal-holdout.json"
        doc = json.loads(holdout.read_bytes())
        if doc["schema"] != "ieh.goal-holdout/v1":
            raise ValueError
        checks = [rounded(t, p, method) == answer for t, p, answer in doc["rows"]]
        source = "frozen-exact-answer-holdout"
    observed = {"phase": phase, "method": method, "source": source,
                "status": "pass" if all(checks) else "reject", "tested": len(checks),
                "failures": sum(not c for c in checks)}
    return {**observed, "observation_sha256": hashlib.sha256(compact(observed)).hexdigest()}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("phase", choices=("diagnose", "repair", "holdout"))
    p.add_argument("method", choices=("floor", "ceil"))
    a = p.parse_args()
    sys.stdout.buffer.write(compact(observe(a.phase, a.method)) + b"\n")


if __name__ == "__main__":
    main()
