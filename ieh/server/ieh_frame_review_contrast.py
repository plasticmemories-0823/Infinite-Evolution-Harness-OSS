"""Blinded frame-inspection comparison for synthetic, single-point contact clips.

A reproducible local witness, never actor control, runtime training, or approval.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from ieh_parent6_continue import canonical, digest, sha
from ieh_parent6_external import read_file
from ieh_support import loads

MANIFEST = "ieh.frame-contrast-manifest/v1"
TRUTH = "ieh.frame-contrast-labels/v1"
FREEZE = "ieh.frame-contrast-freeze/v1"
PREDICTION = "ieh.frame-contrast-predictions/v1"
REPORT = "ieh.frame-contrast-report/v1"
SEED = 613409
WIDTH = 24
HEADER = b"P5\n24 24\n3\n"
TIMES = ("before", "event", "after")
LIMIT = 262144
MAX_CLIPS = 96
ID = re.compile(r"[a-f0-9]{16}\Z")
FAMILY = re.compile(r"[a-z][a-z0-9-]{1,47}\Z")
CLASS = ("old", "fixed")
POLICY = {
    "baseline": "event-exclusive-exact-contact",
    "context": "one-contact-and-consistent-approach-or-release",
    "auditor": "separate-pixel-scan-and-explicit-inequalities",
    "shape": "p5-24x24-dot-target-v1",
    "order": "sha256-of-fixed-seed-and-opaque-id",
    "seed": SEED,
}
LOCAL = {"synthetic_only": True, "runtime_changed": False, "model_weights_changed": False,
         "source_material_exported": False, "remote_writes": 0, "promotion_allowed": False,
         "requires_independent_owner_review": True}


class Refusal(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def need(ok, reason):
    if not ok:
        raise Refusal(reason)


def exact(obj, *keys):
    return type(obj) is dict and set(obj) == set(keys)


def matches(pattern, s):
    return type(s) is str and pattern.fullmatch(s) is not None


def file_data(path, expected, schema_error, limit=LIMIT):
    need(digest(expected), "explicit_exact_file_digest_required")
    raw = read_file(path, limit)
    need(sha(raw) == expected, schema_error)
    return raw


def record(path, expected, error):
    data = file_data(path, expected, error)
    return loads(data, LIMIT, error)


def build_sha():
    return sha(Path(__file__).read_bytes())


def inventory(root, expected, split):
    root = Path(root)
    need(root.is_absolute() and ".." not in root.parts, "absolute_private_dataset_required")
    obj = record(root / "manifest.json", expected, "frame_manifest_digest_mismatch")
    need(exact(obj, "schema", "split", "clips") and obj["schema"] == MANIFEST and obj["split"] == split
         and type(obj["clips"]) is list and 4 <= len(obj["clips"]) <= MAX_CLIPS,
         "invalid_blind_frame_manifest")
    by_id, unique_content, families, frames = {}, set(), set(), set()
    for row in obj["clips"]:
        need(exact(row, "clip_id", "family", "frames") and matches(ID, row["clip_id"])
             and matches(FAMILY, row["family"]) and exact(row["frames"], *TIMES)
             and all(digest(row["frames"][t]) for t in TIMES), "invalid_blind_frame_fields")
        ident = row["clip_id"]
        sequence = tuple(row["frames"][t] for t in TIMES)
        need(ident not in by_id and sequence not in unique_content, "duplicate_blind_clip")
        by_id[ident] = row
        unique_content.add(sequence)
        families.add(row["family"])
        frames.update(sequence)
    return root, by_id, (sorted(families), sorted(by_id), sorted(frames))


def labels(path, digest_value, manifest_sha, clips):
    obj = record(path, digest_value, "frame_label_digest_mismatch")
    need(exact(obj, "schema", "manifest_sha256", "labels") and obj["schema"] == TRUTH
         and obj["manifest_sha256"] == manifest_sha and type(obj["labels"]) is list
         and len(obj["labels"]) == len(clips), "labels_not_bound_to_blind_manifest")
    known, pairs = {}, {}
    for row in obj["labels"]:
        need(exact(row, "clip_id", "pair_id", "variant", "defect") and matches(ID, row["clip_id"])
             and matches(ID, row["pair_id"]) and row["clip_id"] in clips and row["clip_id"] not in known
             and row["variant"] in CLASS and type(row["defect"]) is bool,
             "invalid_blind_label")
        prior = pairs.setdefault(row["pair_id"], {})
        need(row["variant"] not in prior, "duplicate_pair_variant")
        prior[row["variant"]] = clips[row["clip_id"]]["family"]
        known[row["clip_id"]] = row
    need(set(known) == set(clips) and all(set(p) == set(CLASS) and p["old"] == p["fixed"] for p in pairs.values())
         and any(row["defect"] for row in known.values()) and any(not row["defect"] for row in known.values()),
         "incomplete_or_degenerate_paired_labels")
    return known


class FrameReads:
    def __init__(self, root):
        self.root = root
        self.count = 0

    def read(self, ident):
        value = file_data(self.root / "frames" / (ident + ".pgm"), ident,
                          "pinned_frame_digest_mismatch", len(HEADER) + WIDTH * WIDTH)
        need(value.startswith(HEADER) and len(value) == len(HEADER) + WIDTH * WIDTH,
             "invalid_synthetic_frame")
        self.count += 1
        return value[len(HEADER):]


def _candidate_position(tile):
    both = tile.find(b"\x03")
    if both >= 0:
        need(tile.count(3) == 1 and not tile.count(1) and not tile.count(2)
             and not any(x > 3 for x in tile), "invalid_synthetic_dot_positions")
        return both, both
    need(tile.count(1) == tile.count(2) == 1 and not any(x > 3 for x in tile),
         "invalid_synthetic_dot_positions")
    return tile.index(1), tile.index(2)


def _candidate_gap(pair):
    actor, target = pair
    ay, ax = divmod(actor, WIDTH)
    ty, tx = divmod(target, WIDTH)
    return (ax-tx)**2 + (ay-ty)**2


def _candidate_context(points):
    need(len({p[1] for p in points}) == 1, "synthetic_target_moved")
    changes = [_candidate_gap(p) for p in points]
    if changes.count(0) != 1:
        return True
    k = changes.index(0)
    toward = changes[: k + 1]
    away = changes[k:]
    return not (all(x > y for x, y in zip(toward, toward[1:]))
                and all(x < y for x, y in zip(away, away[1:])))


def _candidate_order(clips):
    return sorted(clips, key=lambda ident: (sha(canonical(["frame-contrast-order/v1", SEED, ident])), ident))


def _candidate_rows(root, clips):
    a, b = FrameReads(root), FrameReads(root)
    result = []
    for ident in _candidate_order(clips):
        still = clips[ident]["frames"]
        isolated = _candidate_gap(_candidate_position(a.read(still["event"]))) != 0
        context = _candidate_context([_candidate_position(b.read(still[t])) for t in TIMES])
        result.append({"clip_id": ident, "event_defect": isolated, "context_defect": context})
    return result, a.count, b.count


def _reference_scan(raw):
    # Independent scanner: the marker values are bit masks with one of
    # each marker per frame. The candidate does not use this code path.
    actors, fixtures = [], []
    for y in range(WIDTH):
        for x in range(WIDTH):
            pixel = raw[y * WIDTH + x]
            need(pixel in (0, 1, 2, 3), "invalid_synthetic_dot_positions")
            if pixel & 1:
                actors.append((x, y))
            if pixel & 2:
                fixtures.append((x, y))
    need(len(actors) == len(fixtures) == 1, "invalid_synthetic_dot_positions")
    (x, y), (u, v) = actors[0], fixtures[0]
    dx, dy = x - u, y - v
    return (u, v), dx*dx + dy*dy


def _reference_rows(root, clips):
    # Reconstruct rather than trusting claimed model outputs or counters.
    opened = FrameReads(root)
    answer = {}
    for ident, row in clips.items():
        refs = row["frames"]
        left, middle, right = [_reference_scan(opened.read(refs[t])) for t in TIMES]
        need(left[0] == middle[0] == right[0], "synthetic_target_moved")
        x, y, z = left[1], middle[1], right[1]
        legitimate = ((x > 0 and y == 0 and z > 0)
                      or (x == 0 and 0 < y < z)
                      or (z == 0 and 0 < y < x))
        answer[ident] = {"clip_id": ident, "event_defect": y != 0, "context_defect": not legitimate}
    # Compute the same order with an independent scan and rank array.
    keyed = []
    for ident in clips:
        wire = ('["frame-contrast-order/v1",%d,"%s"]' % (SEED, ident)).encode("ascii")
        keyed.append((sha(wire), ident))
    keyed.sort()
    return [answer[i] for _, i in keyed], opened.count


def _stats(rows, truth, reads):
    def counts(selected, tag, per_clip):
        miss = wrong = 0
        for row in selected:
            case = truth[row["clip_id"]]["defect"]
            found = row[tag]
            miss += int(case and not found)
            wrong += int(found and not case)
        return {"clips": len(selected), "missed_defects": miss, "false_alarms": wrong,
                "frame_tool_reads": per_clip * len(selected)}

    need(reads == (len(rows), 3 * len(rows)), "frame_tool_count_unverified")
    event = counts(rows, "event_defect", 1)
    context = counts(rows, "context_defect", 3)
    by_variant = {}
    for group in CLASS:
        selected = [row for row in rows if truth[row["clip_id"]]["variant"] == group]
        by_variant[group] = {"event": counts(selected, "event_defect", 1),
                             "context": counts(selected, "context_defect", 3)}
    regressions = sum(row["event_defect"] is truth[row["clip_id"]]["defect"] and
                      row["context_defect"] is not truth[row["clip_id"]]["defect"] for row in rows)
    reductions = {k: event[k] - context[k] for k in ("missed_defects", "false_alarms")}
    improved = not regressions and all(x >= 0 for x in reductions.values()) and any(x > 0 for x in reductions.values())
    return {"event": event, "context": context, "paired_variants": by_variant,
            "case_regressions": regressions, "reduction": reductions,
            "extra_frame_tool_reads": reads[1] - reads[0], "improved_without_regressions": improved}


def freeze(dataset, manifest_sha, label_file, label_sha):
    root, clips, inventory_key = inventory(dataset, manifest_sha, "development")
    guessed, a, b = _candidate_rows(root, clips)
    truth = labels(label_file, label_sha, manifest_sha, clips)
    return {"schema": FREEZE, "implementation_sha256": build_sha(), "policy_sha256": sha(canonical(POLICY)),
            "seed": SEED, "development_manifest_sha256": manifest_sha, "development_label_sha256": label_sha,
            "development_families": inventory_key[0], "development_clip_ids": inventory_key[1],
            "development_frame_sha256": inventory_key[2], "development_metrics": _stats(guessed, truth, (a, b)),
            **LOCAL}


def holdout(dataset, manifest_sha, dev, freeze_file, freeze_sha):
    prior = record(freeze_file, freeze_sha, "frame_freeze_digest_mismatch")
    need(exact(prior, "schema", "implementation_sha256", "policy_sha256", "seed", "development_manifest_sha256",
               "development_label_sha256", "development_families", "development_clip_ids",
               "development_frame_sha256", "development_metrics", *LOCAL)
         and prior["schema"] == FREEZE and prior["implementation_sha256"] == build_sha()
         and prior["policy_sha256"] == sha(canonical(POLICY)) and prior["seed"] == SEED
         and digest(prior["development_label_sha256"])
         and {k:prior[k] for k in LOCAL} == LOCAL,
         "frame_policy_or_development_freeze_unverified")
    _, _, sealed = inventory(dev, prior["development_manifest_sha256"], "development")
    need(sealed == (prior["development_families"], prior["development_clip_ids"], prior["development_frame_sha256"]),
         "frame_development_inventory_changed")
    root, cases, witness = inventory(dataset, manifest_sha, "holdout")
    for name, earlier, later in zip(("action_family", "clip_id", "frame_sha256"), sealed, witness):
        need(not (set(earlier) & set(later)), "frame_holdout_leakage_" + name)
    return root, cases, prior


def predict(dataset, manifest_sha, dev, freeze_file, freeze_sha):
    root, cases, _ = holdout(dataset, manifest_sha, dev, freeze_file, freeze_sha)
    guessed, a, b = _candidate_rows(root, cases)
    return {"schema": PREDICTION, "manifest_sha256": manifest_sha, "freeze_sha256": freeze_sha,
            "seed": SEED, "rows": guessed, "event_frame_tool_reads": a, "context_frame_tool_reads": b,
            "labels_read": False, **LOCAL}


def verify(dataset, manifest_sha, dev, freeze_file, freeze_sha, pred_file, pred_sha, label_file, label_sha):
    root, cases, prior = holdout(dataset, manifest_sha, dev, freeze_file, freeze_sha)
    pred = record(pred_file, pred_sha, "blind_predictions_digest_mismatch")
    need(exact(pred, "schema", "manifest_sha256", "freeze_sha256", "seed", "rows",
               "event_frame_tool_reads", "context_frame_tool_reads", "labels_read", *LOCAL)
         and pred["schema"] == PREDICTION and pred["manifest_sha256"] == manifest_sha
         and pred["freeze_sha256"] == freeze_sha and pred["seed"] == SEED and pred["labels_read"] is False
         and {k:pred[k] for k in LOCAL} == LOCAL and type(pred["rows"]) is list
         and len(pred["rows"]) == len(cases)
         and all(exact(row, "clip_id", "event_defect", "context_defect") and matches(ID, row["clip_id"])
                 and type(row["event_defect"]) is bool and type(row["context_defect"]) is bool for row in pred["rows"]),
         "invalid_blind_predictions")
    # Predictions and cohort checks precede truth access.
    independent, audited_reads = _reference_rows(root, cases)
    need([r["clip_id"] for r in pred["rows"]] == [r["clip_id"] for r in independent],
         "blind_order_pollution_detected")
    reads = (pred["event_frame_tool_reads"], pred["context_frame_tool_reads"])
    need(all(type(v) is int for v in reads) and pred["rows"] == independent and
         reads == (len(cases), audited_reads), "blind_predictions_or_tool_counts_not_reproducible")
    known = labels(label_file, label_sha, manifest_sha, cases)
    measured = _stats(independent, known, reads)
    ordered_variants = [known[row["clip_id"]]["variant"] for row in independent]
    transitions = sum(a != b for a, b in zip(ordered_variants, ordered_variants[1:]))
    body = {"schema": REPORT, "phase": ("pending_review" if measured["improved_without_regressions"]
                                         else "rejected_no_safe_improvement"),
            "freeze_sha256": freeze_sha, "manifest_sha256": manifest_sha, "predictions_sha256": pred_sha,
            "labels_sha256": label_sha, "policy_sha256": prior["policy_sha256"], "seed": SEED,
            "development": prior["development_metrics"], "holdout": measured,
            "independent_frame_tool_reads": audited_reads, "blind_variant_transitions": transitions,
            "raw_cases_or_labels_exported": False, "frame_tool_definition": "actual_local_pgm_opens",
            "independent_label_authority_verified": False, **LOCAL}
    return {**body, "report_sha256": sha(canonical(body))}


def cli(argv=None):
    p = argparse.ArgumentParser(prog="ieh-frame-review-contrast", allow_abbrev=False,
                                description="Blinded local synthetic QA. Never trains weights or promotes.")
    sub = p.add_subparsers(dest="action", required=True)
    for action in ("freeze", "predict", "verify"):
        cmd = sub.add_parser(action, allow_abbrev=False)
        cmd.add_argument("--dataset", type=Path, required=True)
        cmd.add_argument("--manifest-sha256", required=True)
        if action != "predict":
            cmd.add_argument("--labels", type=Path, required=True)
            cmd.add_argument("--labels-sha256", required=True)
        if action != "freeze":
            cmd.add_argument("--development", type=Path, required=True)
            cmd.add_argument("--freeze", type=Path, required=True)
            cmd.add_argument("--freeze-sha256", required=True)
        if action == "verify":
            cmd.add_argument("--predictions", type=Path, required=True)
            cmd.add_argument("--predictions-sha256", required=True)
    args = p.parse_args(argv)
    try:
        if args.action == "freeze":
            output = freeze(args.dataset, args.manifest_sha256, args.labels, args.labels_sha256)
        else:
            common = (args.dataset, args.manifest_sha256, args.development, args.freeze, args.freeze_sha256)
            output = (predict(*common) if args.action == "predict" else
                      verify(*common, args.predictions, args.predictions_sha256, args.labels, args.labels_sha256))
        rc = 0 if output.get("phase") != "rejected_no_safe_improvement" else 4
    except (OSError, ValueError, LookupError, RuntimeError, TypeError) as error:
        code = getattr(error, "code", None)
        output = {"schema": REPORT, "phase": "denied",
                  "reason": code if matches(re.compile("[a-z][a-z0-9_-]{0,95}"), code) else "local_frame_evidence_unavailable",
                  **LOCAL}
        rc = 4
    sys.stdout.buffer.write(canonical(output) + b"\n")
    return rc


if __name__ == "__main__":
    raise SystemExit(cli())

