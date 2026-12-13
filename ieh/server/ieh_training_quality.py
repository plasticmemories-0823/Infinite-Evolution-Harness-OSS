"""Independent, offline Gregorian quality gate for a data-only IEH candidate.

The interpreter accepts only three small integer divisors. The oracle observes
February by subtracting real date objects; it does not call the interpreter
or calendar.isleap. This public, reproducible stress set is not a secret test,
a proof of provenance, or a sole admission decision.
"""
from datetime import date

SCHEMA = "ieh.training.gregorian/v1"
HOLDOUT = "ieh.quality.gregorian.date-february.7200-9999/v1"
_FIRST, _LAST = 7200, 9999
_FIELDS = frozenset(("schema", "every", "except", "restore"))


def _valid(p):
    return (type(p) is dict and p.keys() == _FIELDS
            and type(p["schema"]) is str and p["schema"] == SCHEMA
            and all(type(p[k]) is int for k in ("every", "except", "restore"))
            and 1 <= p["every"] <= 9999
            and 0 <= p["except"] <= 9999 and 0 <= p["restore"] <= 9999)


def _classify(year, every, skip, restore):
    if year % every:
        return False
    if skip and year % skip == 0:
        return bool(restore and year % restore == 0)
    return True


def verify_gregorian(profile):
    """Return bounded evidence only; malformed input is not echoed or run."""
    result = {"pass_": False, "evaluated": False, "holdout": HOLDOUT, "cases": 0,
              "baseline_correct": 0, "candidate_correct": 0, "regressions": 0}
    if not _valid(profile):
        return result
    every, skip, restore = (profile[k] for k in ("every", "except", "restore"))
    before = after = lost = 0
    for year in range(_FIRST, _LAST + 1):
        expected = (date(year, 3, 1) - date(year, 2, 1)).days == 29
        old_ok = (year % 4 == 0) == expected
        new_ok = _classify(year, every, skip, restore) == expected
        before += old_ok
        after += new_ok
        lost += old_ok and not new_ok
    total = _LAST - _FIRST + 1
    return {**result, "evaluated": True, "cases": total, "baseline_correct": before,
            "candidate_correct": after, "regressions": lost,
            "pass_": after == total and after > before and lost == 0}
