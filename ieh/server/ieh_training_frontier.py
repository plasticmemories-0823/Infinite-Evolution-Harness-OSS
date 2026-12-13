"""Compare two bounded Gregorian parameter profiles by *behavior*, not source bytes.

Domain: positive proleptic Gregorian years 1..9999 inclusive. The mask uses
year minus 1 as its zero-based bit position, least-significant bit first. The
domain/version prefix prevents reuse as a fingerprint for a different policy.
No network, files, credentials, user code or model execution.
"""
from datetime import date
from functools import lru_cache
from hashlib import sha256
from math import lcm

from ieh_training_quality import _valid

DOMAIN = "ieh.gregorian.years-1-9999.v1"
LAST = 9999


def _leaps(p):
    if not _valid(p):
        raise ValueError("invalid Gregorian profile")
    e, x, r = p["every"], p["except"], p["restore"]
    values = set(range(e, LAST + 1, e))
    if x:
        step = lcm(e, x)
        values.difference_update(range(step, LAST + 1, step))
        if r:
            step = lcm(step, r)
            values.update(range(step, LAST + 1, step))
    return values


@lru_cache(maxsize=1)
def _reference():
    return frozenset(y for y in range(1, LAST+1)
                     if (date(y, 3, 1) - date(y, 2, 1)).days == 29)


def _fingerprint(values):
    data = bytearray((LAST + 7) // 8)
    for y in values:
        index = y - 1
        data[index // 8] |= 1 << (index % 8)
    return sha256(DOMAIN.encode("ascii") + b"\x00" + data).hexdigest()


def compare_profiles(previous, candidate):
    """Require strict new coverage with no regressions to count as progress."""
    old, new = _leaps(previous), _leaps(candidate)
    truth = _reference()
    old_errors, new_errors = old ^ truth, new ^ truth
    return {"domain": DOMAIN, "cases": LAST, "prior_correct": LAST-len(old_errors),
            "candidate_correct": LAST-len(new_errors), "gained": len(old_errors-new_errors),
            "regressed": len(new_errors-old_errors), "equivalent": old==new,
            "prior_behavior_sha256": _fingerprint(old), "candidate_behavior_sha256": _fingerprint(new)}
