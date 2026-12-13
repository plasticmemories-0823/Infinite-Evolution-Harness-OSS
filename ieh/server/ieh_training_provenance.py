"""Data-only source catalog and frozen, independently checkable calendar witnesses."""
from __future__ import annotations

from datetime import date
from ieh_support import IEHError, canonical, exact, sha, small

SOURCE_ID = "cpython.calendar.v3.13.5"
SOURCE = {
    "id": SOURCE_ID,
    "license": "PSF-2.0",
    "upstream": "https://github.com/python/cpython/blob/v3.13.5/Lib/calendar.py",
    "license_url": "https://docs.python.org/3.13/license.html",
    "symbol": "calendar.isleap",
    "upstream_version": "v3.13.5",
    # Our normalized numerical fact card, not a copy of Python source or a hash of the upstream file.
    "fact": {"period": 4, "skip_multiple": 100, "restore_multiple": 400},
}
SOURCE_SHA = sha(canonical(SOURCE))
PROFILE = "ieh.training.gregorian/v1"
BUNDLE = "ieh.training.contribution/v1"
CALIBRATION = (1896, 1900, 1904, 1996, 2000, 2001, 2004, 2096, 2100, 2104)
CONTROL = tuple(range(1600, 1800)) + tuple(range(2200, 2300))
BASELINE = {"schema": PROFILE, "every": 4, "except": 0, "restore": 0}


def normalize(obj):
    if (not exact(obj, "schema", "source", "profile") or obj["schema"] != BUNDLE or
            not exact(obj["source"], "id", "license", "fact_card_sha256") or
            obj["source"] != {"id": SOURCE_ID, "license": SOURCE["license"], "fact_card_sha256": SOURCE_SHA}):
        raise IEHError("training_provenance_not_registered")
    p = obj["profile"]
    if (not exact(p, "schema", "every", "except", "restore") or p["schema"] != PROFILE
        or not small(p["every"], 1, 9999) or not small(p["except"], 0, 9999)
        or not small(p["restore"], 0, 9999)):
        raise IEHError("training_profile_invalid")
    return obj


def from_catalog():
    # A registry record supplies mathematical facts only; no script, prompt, URL or instruction is interpreted.
    info = SOURCE["fact"]
    return normalize({"schema": BUNDLE, "source": {"id": SOURCE_ID, "license": SOURCE["license"],
        "fact_card_sha256": SOURCE_SHA}, "profile": {"schema": PROFILE, "every": info["period"],
        "except": info["skip_multiple"], "restore": info["restore_multiple"]}})


def predict(p, year):
    return bool(year % p["every"] == 0 and (not p["except"] or year % p["except"] != 0 or
                                              (p["restore"] and year % p["restore"] == 0)))


def measure(p, years):
    before = after = lost = 0
    for year in years:
        # Ground truth from the standard date type, never supplied as an answer by the learner.
        try:
            date(year, 2, 29)
            expected = True
        except ValueError:
            expected = False
        old, new = predict(BASELINE, year) == expected, predict(p, year) == expected
        before += old
        after += new
        lost += old and not new
    return {"cases": len(years), "baseline_correct": before, "candidate_correct": after, "regressions": lost}


def improved(result):
    return (result["cases"] == result["candidate_correct"] > result["baseline_correct"]
            and not result["regressions"])
