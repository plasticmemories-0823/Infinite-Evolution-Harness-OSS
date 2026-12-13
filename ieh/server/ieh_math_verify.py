"""Independent arithmetic verifier. The executor supplies results, not answers."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys


def compact(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")


def unique(items):
    out = {}
    for k, v in items:
        if k in out:
            raise ValueError
        out[k] = v
    return out


def verify(phase, method, raw):
    names = {"diagnose": "baseline-boundary-oracles", "repair": "independent-integer-interval-invariants",
             "holdout": "frozen-exact-answer-holdout"}
    if phase == "diagnose":
        known = (0, 1, 3, 3, 4)
        count = len(known)
    elif phase == "repair":
        count = 3072
    else:
        source = Path(__file__).resolve().parents[1] / "config" / "ieh-goal-holdout.json"
        doc = json.loads(source.read_bytes(), object_pairs_hook=unique)
        if doc["schema"] != "ieh.goal-holdout/v1":
            raise ValueError
        known = [row[2] for row in doc["rows"]]
        count = len(known)
    failures = count
    try:
        if not 0 < len(raw) <= 65536:
            raise ValueError
        obj = json.loads(raw, object_pairs_hook=unique)
        if (type(obj) is not dict or set(obj) != {"schema", "phase", "method", "ticks"}
                or obj["schema"] != "ieh.math-execution/v1" or obj["phase"] != phase or obj["method"] != method):
            raise ValueError
        seen = obj["ticks"]
        if type(seen) is not list or len(seen) != count or any(type(x) is not int or not 0 <= x <= 1 << 63 for x in seen):
            raise ValueError
        if phase == "repair":
            failures = 0
            for index, fired in enumerate(seen):
                t = index // 24
                p = index % 24 + 1
                if not (fired * p >= t and (fired == 0 or (fired - 1) * p < t)):
                    failures += 1
        else:
            failures = sum(observed != expected for observed, expected in zip(seen, known))
    except (ValueError, UnicodeError, RecursionError):
        pass
    observed = {"phase": phase, "method": method, "source": names[phase], "status": "reject" if failures else "pass",
                "tested": count, "failures": failures}
    return {**observed, "observation_sha256": sha256(compact(observed)).hexdigest()}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("phase", choices=("diagnose", "repair", "holdout"))
    p.add_argument("method", choices=("floor", "ceil"))
    a = p.parse_args()
    sys.stdout.buffer.write(compact(verify(a.phase, a.method, sys.stdin.buffer.read(65537))) + b"\n")


if __name__ == "__main__":
    main()
