"""Seat 6 independent numerical grid witness (QA 20caa2f), promoted unchanged in scoring.
The only runtime input file is the same SHA-pinned fixture, now packaged under IEH config.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
import json
from math import gcd
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "ieh.training.card-grid/v1"
DOMAIN = "ieh.card-grid.width-200-1280.count-1-3-6-7-13.v1"
FROZEN_SHA256 = "06527612af95602e6de5656afc423a3bb8239ecd940f3e736883276955d6b448"
COUNTS = (1, 3, 6, 7, 13)
CALIBRATION = frozenset(((360, 6), (640, 6), (960, 6), (1280, 6)))
FIRST, LAST = 200, 1280
RULES = {"min_card": (48, 400), "gutter": (0, 48), "padding": (0, 80), "max_columns": (1, 8)}
BASE = {"schema": SCHEMA, "min_card": 140, "gutter": 12, "padding": 20, "max_columns": 6}
REFERENCE = {**BASE, "min_card": 168}


@dataclass(frozen=True, slots=True)
class Shape:
    columns: int
    rows: int
    padding: int
    col_gap: int
    row_gap: int
    track_n: int
    track_d: int

    def observable(self):
        return (self.columns, self.rows, self.padding, self.col_gap, self.row_gap,
                self.track_n, self.track_d)

    def within(self, total):
        # Check the track width is positive and can really fit with both margins.
        occupied_n = (self.padding*2 + (self.columns-1)*self.col_gap)*self.track_d + self.columns*self.track_n
        return self.track_n > 0 and occupied_n == total*self.track_d


def _pairs(items):
    out = {}
    for k, v in items:
        if k in out:
            raise ValueError("duplicate")
        out[k] = v
    return out


def _int(s):
    if len(s) > 5:
        raise ValueError("integer length")
    return int(s)


def _deny(_):
    raise ValueError("not integer")


def parse(data, limit=1024):
    if not 1 <= len(data) <= limit:
        raise ValueError("size")
    return json.loads(data.decode("utf-8"),object_pairs_hook=_pairs,parse_int=_int,
                      parse_float=_deny,parse_constant=_deny)


def values(profile):
    if type(profile) is not dict or set(profile) != set(RULES) | {"schema"} or profile["schema"] != SCHEMA:
        raise ValueError("schema")
    for k, (lower, upper) in RULES.items():
        if type(profile[k]) is not int or not lower <= profile[k] <= upper:
            raise ValueError("numeric values")
    return tuple(profile[k] for k in RULES)


def _layout(values, width, count):
    min_card, gutter, pad, max_cols = values
    # Independent fit via successive right edges, not division by a single
    # stride. A sole card still exists even when prescribed min won't fit.
    cols = 0
    right = pad + min_card
    stop = width - pad
    while cols < max_cols and cols < count and right <= stop:
        cols += 1
        right += min_card + gutter
    cols = max(cols, 1)
    full, rest = divmod(count, cols)
    rows = full + bool(rest)
    available = width - 2*pad - (cols-1)*gutter
    factor = gcd(available, cols)
    return Shape(cols, rows, pad, gutter if cols > 1 else 0, gutter if rows > 1 else 0,
                 available // factor, cols // factor)


def shape(profile, width, count):
    if type(width) is not int or not FIRST <= width <= 1920 or type(count) is not int or not 1 <= count <= 13:
        raise ValueError("dimensions")
    return _layout(values(profile), width, count)


def tuples():
    for w in range(FIRST, LAST+1):
        for n in COUNTS:
            yield w,n


@lru_cache(maxsize=1)
def expectations():
    """Separate policy oracle: only the fixed card requirement is an input."""
    wanted = {}
    for w,n in tuples():
        cols = 1
        # Each independent known threshold is the minimum width at which all
        # fixed margins, N cards and N-1 gutters are simultaneously possible.
        for i, threshold in enumerate((388, 568, 748, 928, 1108), 2):
            if w >= threshold and n >= i:
                cols = i
        span = w - 40 - 12*(cols-1)
        d = gcd(span,cols)
        rows = len(range(0,n,cols))
        wanted[w,n] = Shape(cols,rows,20,12 if cols>1 else 0,12 if rows>1 else 0,span//d,cols//d)
    return wanted


def frozen(widths_path=ROOT/"config"/"ieh-training-grid-holdout.json"):
    raw = widths_path.read_bytes()
    if sha256(raw).hexdigest() != FROZEN_SHA256:
        raise ValueError("frozen test bytes changed")
    record = parse(raw,2048)
    if record["schema"] != "ieh.qa.card-grid-frozen-widths/v1" or record["domain_id"] != DOMAIN:
        raise ValueError("frozen test domain mismatch")
    groups = {}
    for name in ("mobile","tablet","desktop","out_of_domain_diagnostic"):
        widths=record[name]
        if type(widths) is not list or sorted(set(widths)) != widths or any(type(w) is not int for w in widths):
            raise ValueError("frozen widths invalid")
        groups[name] = [(w,n) for w in widths for n in COUNTS if (w,n) not in CALIBRATION]
    batches = [pair for g in groups.values() for pair in g]
    if len(set(batches)) != len(batches) or set(batches)&CALIBRATION:
        raise ValueError("frozen calibration overlap")
    if tuple(record["counts"]) != COUNTS or frozenset(map(tuple,record["calibration"])) != CALIBRATION:
        raise ValueError("frozen calibration changed")
    return groups


def _metrics(old, new, subset, oracle):
    correct_before=correct_after=fixed=lost=mismatched_columns=invalid=0
    for key in subset:
        a, b, ref = old[key], new[key], oracle[key]
        before, after = a==ref and a.within(key[0]), b==ref and b.within(key[0])
        correct_before += before
        correct_after += after
        fixed += after and not before
        lost += before and not after
        mismatched_columns += b.columns != ref.columns
        invalid += not b.within(key[0])
    return {"cases":len(subset),"prior_correct":correct_before,"candidate_correct":correct_after,
            "gained":fixed,"regressed":lost,"wrong_columns":mismatched_columns,"invalid_geometry":invalid}


def _fingerprint(projections):
    data = sha256(DOMAIN.encode("ascii")+b"\x00")
    for key in tuples():
        data.update(json.dumps(projections[key].observable(),separators=(",",":")).encode("ascii")+b"\n")
    return data.hexdigest()


def verify(prior, candidate):
    old_p, new_p=values(prior),values(candidate)
    oracle=expectations()
    old={key:_layout(old_p,*key) for key in tuples()}
    new={key:_layout(new_p,*key) for key in tuples()}
    subset=tuple(key for key in oracle if key not in CALIBRATION)
    h=_metrics(old,new,subset,oracle)
    c=_metrics(old,new,tuple(sorted(CALIBRATION)),oracle)
    before, after = _fingerprint(old), _fingerprint(new)
    equivalent = old==new
    if equivalent != (before==after):
        raise RuntimeError("behavior fingerprint disagreement")
    verdict = ("equivalent" if equivalent else
               "invalid_geometry" if h["invalid_geometry"] or c["invalid_geometry"] else
               "regression" if h["regressed"] or c["regressed"] else
               "no_strict_gain" if not h["gained"] else
               "incomplete" if h["candidate_correct"]!=h["cases"] or c["candidate_correct"]!=c["cases"] else "pass")
    return {"schema":"ieh.qa.grid-quality-evidence/v1","domain":DOMAIN,"frozen_sha256":FROZEN_SHA256,
            "calibration":c,"holdout":h,"frozen_subset":{k:_metrics(old,new,v,oracle) for k,v in frozen().items()
                                                        if k!="out_of_domain_diagnostic"},
            "prior_behavior_sha256":before,"candidate_behavior_sha256":after,"equivalent":equivalent,
            "verdict":verdict,"pass_":verdict=="pass","only_quality_evidence":True}
