"""Read bounded executor evidence and independently verify the fixed format goal."""

import argparse
import hashlib
import json
from pathlib import Path
import sys


_LIMIT = 4096
_SOURCE = "local_format_fixture"
_GOLDEN = Path(__file__).resolve().parents[1] / "config" / "ieh-format-holdout.json"


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def _reject_constant(_):
    raise ValueError("non-finite JSON number")


def _parse(source):
    return json.loads(source, object_pairs_hook=_pairs, parse_constant=_reject_constant)


def _type_value_equal(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_type_value_equal(a[key], b[key]) for key in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_type_value_equal(x, y) for x, y in zip(a, b))
    return a == b


def _matching(sample, fixed):
    if type(sample) is not dict or set(sample) != {"id", "text", "utf8_bytes"} or sample["id"] != fixed["id"]:
        return False
    body, size = sample["text"], sample["utf8_bytes"]
    if type(body) is not str or type(size) is not int or not 1 <= size <= 1024:
        return False
    try:
        return (len(body.encode("utf-8")) == size and body == fixed["canonical_text"]
                and _type_value_equal(_parse(body), _parse(fixed["source_json"])))
    except (UnicodeError, ValueError, RecursionError):
        return False


def verify(phase, method, raw):
    with _GOLDEN.open(encoding="utf-8") as f:
        fixture = _parse(f.read(16385))
    if fixture["schema"] != "ieh.format-oracle/v1":
        raise ValueError("invalid fixed oracle")
    cases = fixture["holdout" if phase == "holdout" else "calibration"]
    tested = len(cases)
    failures = tested
    if len(raw) <= _LIMIT:
        try:
            record = _parse(raw.decode("utf-8"))
            if (type(record) is dict and set(record) == {"schema", "phase", "method", "sample_count", "samples"}
                    and record["schema"] == "ieh.format-exec/v1" and record["phase"] == phase and record["method"] == method
                    and type(record["sample_count"]) is int and record["sample_count"] == tested
                    and type(record["samples"]) is list and len(record["samples"]) == tested):
                failures = sum(not _matching(sample, fixed) for sample, fixed in zip(record["samples"], cases))
                if method != "canonical" and failures == 0:
                    failures = tested  # Numerically valid golden bytes cannot be an insertion result.
        except (ValueError, UnicodeError, RecursionError):
            pass
    result = {"phase": phase, "method": method, "source": _SOURCE, "status": "pass" if failures == 0 else "reject",
              "tested": tested, "failures": failures}
    encoded = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {**result, "observation_sha256": hashlib.sha256(encoded).hexdigest()}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase", choices=("diagnose", "repair", "holdout"))
    p.add_argument("method", choices=("insertion", "canonical"))
    args = p.parse_args()
    result = verify(args.phase, args.method, sys.stdin.buffer.read(_LIMIT + 1))
    sys.stdout.write(json.dumps(result, ensure_ascii=True, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
