"""Offline first-party responsive card experiment. This is not an admission or application path."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from hashlib import sha256
from itertools import product
from pathlib import Path
import sys
from typing import NamedTuple

if __name__ == "__main__":
    # The isolated shell launcher keeps the current directory and PYTHONPATH out of imports.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from ieh_support import IEHError, canonical, exact, loads, sha, small

SCHEMA = "ieh.training.card-grid/v1"
REPORT = "ieh.training.card-grid-evaluation/v1"
SOURCE = "ieh.first-party.card-grid-fixture.v1"
WIDTHS = range(200, 1281)
COUNTS = (1, 3, 6, 7, 13)
CALIBRATION = ((360, 6), (640, 6), (960, 6), (1280, 6))
DOMAIN_SIZE = 5405
CASE_HEIGHT = 48
FIELDS = ("min_card", "gutter", "padding", "max_columns")
LIMITS = ((48, 400), (0, 48), (0, 80), (1, 8))
SAMPLES = {
    "baseline": (140, 12, 20, 6),
    "improved": (168, 12, 20, 6),
    "calibration-trap": (170, 12, 20, 6),
    "needs-card-cap": (168, 12, 20, 5),
}
CHECK_NAMES = ("column_fit", "row_fill", "readable_width", "spacing", "contained_cards")


@dataclass(frozen=True)
class Profile:
    min_card: int
    gutter: int
    padding: int
    max_columns: int

    def as_data(self):
        return {"schema": SCHEMA, **{field: getattr(self, field) for field in FIELDS}}


class Layout(NamedTuple):
    cols: int
    rows: int
    track_width_numerator: int


def _profile(obj) -> Profile:
    if (not exact(obj, "schema", *FIELDS) or obj["schema"] != SCHEMA
            or not all(small(obj[k], *bounds) for k, bounds in zip(FIELDS, LIMITS, strict=True))):
        raise IEHError("grid_profile_invalid")
    return Profile(*(obj[k] for k in FIELDS))


def registry() -> dict:
    """Return a fresh, auditable descriptor. Candidates cannot select or modify it."""
    return {
        "schema": "ieh.training.experiment-registry/v1",
        "experiment_id": SOURCE,
        "profile_schema": SCHEMA,
        "provenance": "first_party_synthetic_fixture",
        "external_content_used": False,
        "baseline_profile": Profile(*SAMPLES["baseline"]).as_data(),
        "candidate_fields": {field: {"min": lo, "max": hi} for field, (lo, hi) in zip(FIELDS, LIMITS, strict=True)},
        "domain": {"width_min": WIDTHS.start, "width_max": WIDTHS.stop - 1, "card_counts": list(COUNTS),
                   "matrix_cases": DOMAIN_SIZE, "calibration_cases": [list(case) for case in CALIBRATION]},
        "target": {"minimum_readable_px": 168, "gutter_px": 12, "padding_inline_px": 20,
                   "max_columns": 6, "card_height_px": CASE_HEIGHT, "small_viewport": "one_track_may_shrink",
                   "order": "row_major", "acceptance": "strict_gain_without_regression_all_cases"},
        "independent_browser_requires_separate_evidence": True,
        "signed_admission_enabled": False,
    }


def _geometry(p: Profile, width: int, card_count: int) -> Layout:
    inner = width - 2 * p.padding
    # Renderer behavior: pack columns by stride, cap by number of *tracks*, never by number of cards.
    cols = min(card_count, p.max_columns, max(1, (inner + p.gutter) // (p.min_card + p.gutter)))
    rows = (card_count + cols - 1) // cols
    return Layout(cols, rows, inner - (cols - 1) * p.gutter)


def _cards(p: Profile, layout: Layout, card_count: int):
    # Track widths and inline coordinates use exact integer numerators over denom=column count.
    # This avoids rounding an unsafe case into the UI's pass bucket.
    cols, _, track = layout
    for index in range(card_count):
        row, col = divmod(index, cols)
        left = p.padding * cols + col * (track + p.gutter * cols)
        yield {"index": index, "row": row, "column": col, "left_numerator": left,
               "right_numerator": left + track, "top_px": row * (CASE_HEIGHT + p.gutter)}


def layout(profile, width, card_count) -> dict:
    """Inspectable non-CSS numeric result for one viewport. Neither accepts nor emits executable text."""
    p = _profile(profile)
    if not small(width, WIDTHS.start, WIDTHS.stop - 1) or not small(card_count, 1, max(COUNTS)):
        raise IEHError("grid_viewport_or_card_count_invalid")
    state = _geometry(p, width, card_count)
    return {"schema": "ieh.training.card-grid-layout/v1", "width_px": width, "card_count": card_count,
            "columns": state.cols, "rows": state.rows, "track_width_numerator": state.track_width_numerator,
            "track_width_denominator": state.cols, "card_height_px": CASE_HEIGHT,
            "cards": list(_cards(p, state, card_count))}


def _expected_columns(width, count):
    # Independent numeric witness: build ideal boxes from x=20 toward the opposite margin.
    # Do not derive targets by forwarding the reference profile through the candidate interpreter.
    next_left, seen = 20, 0
    while seen < min(6, count) and next_left + 168 <= width - 20:
        seen += 1
        next_left += 168 + 12
    return max(1, seen)


def _check(p, width, count, wanted):
    shape = _geometry(p, width, count)
    cols, rows, track = shape
    cards = list(_cards(p, shape, count))
    same_rows = tuple(tuple(range(first, min(first + wanted, count))) for first in range(0, count, wanted))
    actual_rows = tuple(tuple(c["index"] for c in cards if c["row"] == ri) for ri in range(rows))
    margins = p.padding == 20
    gaps = count == 1 or p.gutter == 12
    minimum = min(168, width - 40)
    valid_cards = (len(cards) == count and 1 <= cols <= min(count, 6) and track > 0
        and all(0 <= c["left_numerator"] < c["right_numerator"] <= width * cols for c in cards)
        and all(after["row"] != before["row"] or before["right_numerator"] <= after["left_numerator"]
                for before, after in zip(cards, cards[1:])))
    return (cols == wanted, actual_rows == same_rows, track >= minimum * cols, margins and gaps, valid_cards)


def _metrics(baseline, candidate, matrix):
    prev, now, regressed, case_count = 0, 0, 0, 0
    details = {name: {"baseline_correct": 0, "candidate_correct": 0, "regressions": 0}
               for name in CHECK_NAMES}
    first_miss = first_regression = None
    for width, count in matrix:
        case_count += 1
        cols = _expected_columns(width, count)
        a = _check(baseline, width, count, cols)
        b = _check(candidate, width, count, cols)
        old_ok, new_ok = all(a), all(b)
        prev += old_ok
        now += new_ok
        regressed += old_ok and not new_ok
        for name, was, passes in zip(CHECK_NAMES, a, b, strict=True):
            details[name]["baseline_correct"] += was
            details[name]["candidate_correct"] += passes
            details[name]["regressions"] += was and not passes
        if (not new_ok and first_miss is None) or (old_ok and not new_ok and first_regression is None):
            case = {"width_px": width, "card_count": count, "expected_columns": cols,
                    "baseline_columns": _geometry(baseline, width, count).cols,
                    "candidate_columns": _geometry(candidate, width, count).cols,
                    "failed_checks": [k for k, passes in zip(CHECK_NAMES, b, strict=True) if not passes]}
            if not new_ok and first_miss is None:
                first_miss = case
            if old_ok and not new_ok and first_regression is None:
                first_regression = case
    return {"cases": case_count, "baseline_correct": prev, "candidate_correct": now,
            "regressions": regressed, "first_miss": first_miss, "first_regression": first_regression, "per_check": details}


def _behavior(p, matrix):
    # Identify equal modeled card geometry in the registered matrix, not equal input JSON or real-browser behavior.
    result = sha256(b"ieh.training.card-grid.numeric-behavior/v1\n")
    for width, count in matrix:
        info = _geometry(p, width, count)
        row = {"width_px": width, "count": count, "columns": info.cols, "rows": info.rows,
               "card_height_px": CASE_HEIGHT, "cards": list(_cards(p, info, count))}
        result.update(canonical(row) + b"\n")
    return result.hexdigest()


def evaluate(profile) -> dict:
    """Run the frozen synthetic benchmark, never the real viewer or signed Training receiver."""
    candidate = _profile(profile)
    baseline = Profile(*SAMPLES["baseline"])
    full = tuple(product(WIDTHS, COUNTS))
    cal = tuple(CALIBRATION)
    if (len(full) != DOMAIN_SIZE or len(set(full)) != DOMAIN_SIZE or len(cal) != 4
            or len(set(cal)) != 4 or not set(cal).issubset(full)):
        raise IEHError("grid_fixed_witness_incomplete")
    calibration_set = set(cal)
    held = tuple(case for case in full if case not in calibration_set)
    rcal, rheld = _metrics(baseline, candidate, cal), _metrics(baseline, candidate, held)
    if rcal["cases"] + rheld["cases"] != DOMAIN_SIZE:
        raise IEHError("grid_fixed_witness_incomplete")
    cal_ok = rcal["candidate_correct"] == rcal["cases"] and rcal["regressions"] == 0
    held_ok = (rheld["candidate_correct"] == rheld["cases"] and rheld["regressions"] == 0
               and all(v["regressions"] == 0 for v in rheld["per_check"].values()))
    improvement = rcal["candidate_correct"] + rheld["candidate_correct"] - rcal["baseline_correct"] - rheld["baseline_correct"]
    qualified = cal_ok and held_ok and improvement > 0
    if qualified:
        reason = "fixed_numeric_matrix_passed"
    elif not cal_ok:
        reason = "grid_public_calibration_failed"
    elif not held_ok:
        reason = "grid_boundary_or_regression_failed"
    else:
        reason = "grid_no_gain"
    return {"schema": REPORT, "experiment_id": SOURCE, "registry_sha256": sha(canonical(registry())),
            "profile_sha256": sha(canonical(candidate.as_data())),
            "modeled_behavior_sha256": _behavior(candidate, full), "reason": reason, "pass_": qualified,
            "calibration": rcal, "holdout": rheld, "net_correct_case_gain": improvement,
            "independent_browser_evidence": "not_part_of_this_result", "signed_admission_enabled": False,
            "applied_to_viewer": False, "outbound_writes": 0}


def _parser():
    class Parser(argparse.ArgumentParser):
        def error(self, _reason):
            self.exit(2, "ieh-training-grid: invalid arguments; see --help\n")
    p = Parser(prog="ieh-training-grid", description=__doc__, allow_abbrev=False)
    sub = p.add_subparsers(dest="action", required=True, parser_class=Parser)
    sub.add_parser("registry", help="Show the fixed source, input schema and benchmark for this experiment")
    sample = sub.add_parser("sample", help="Print a first-party synthetic profile, not CSS")
    sample.add_argument("name", choices=tuple(SAMPLES))
    sub.add_parser("evaluate", help="Read one small profile JSON from standard input")
    r = sub.add_parser("layout", help="Read one profile and show one viewport's numeric coordinates")
    r.add_argument("--width", type=int, required=True)
    r.add_argument("--cards", type=int, required=True)
    return p


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        if args.action == "registry":
            data = registry()
        elif args.action == "sample":
            data = Profile(*SAMPLES[args.name]).as_data()
        else:
            raw = sys.stdin.buffer.read(1025)
            incoming = loads(raw, 1024, "grid_profile_invalid")
            data = evaluate(incoming) if args.action == "evaluate" else layout(incoming, args.width, args.cards)
        sys.stdout.buffer.write(canonical(data) + b"\n")
        return 4 if args.action == "evaluate" and not data["pass_"] else 0
    except (IEHError, OSError, RuntimeError, ValueError) as exc:
        code = exc.code if isinstance(exc, IEHError) else "grid_witness_unavailable"
        sys.stdout.buffer.write(canonical({"status": "rejected", "reason": code, "signed_admission_enabled": False}) + b"\n")
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
