"""Owner-local Training front door. Validation only; no applying, deployment or model."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from ieh_modes import ModeError, State
from ieh_support import IEHError, ROOT, canonical, exact, issha, loads, read, sha
from ieh_training_provenance import BASELINE, SOURCE, SOURCE_ID, SOURCE_SHA, from_catalog, improved

SCHEMA = "ieh.training-mode-status/v1"
STORE = "ieh.training-mode-state/v1"
REPORT = "ieh.training-mode-review/v1"
STATE_NAME = "ieh-training-mode.json"
LOCK_NAME = "ieh-training-mode.lock"
LIMIT = 256 * 1024
SRC = ("gregorian", "external-recovery", "semver")
REVIEW_SCHEMA = "ieh.training.review-candidate/v1"
REVIEW_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,95}\Z")
PHASES = {"off", "enabled", "selected", "evaluating", "pending_review", "rejected", "reconcile_required"}
FLAGS = os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
LABEL = re.compile(r"[a-z][a-z0-9_:-]{0,139}\Z")
DATE_DIGEST = sha(canonical(from_catalog()))
CONTROL_FIELDS = {"model_weights_changed": False, "runtime_changed": False, "network_used": False,
                  "applied": False, "published": False, "git_pr_created": False, "local_only": True}


class TrainingError(ValueError):
    pass


def need(ok, reason):
    if not ok:
        raise TrainingError(reason)


def stamp():
    return time.time_ns() // 1_000_000


def count(v, minimum=0):
    return type(v) is int and minimum <= v <= (1 << 53) - 1


@contextmanager
def directory(path):
    p = Path(path)
    need(p.is_absolute() and len(p.parts) > 1 and ".." not in p.parts, "absolute_private_training_directory_required")
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY | FLAGS)
    try:
        for component in p.parts[1:]:
            nxt = os.open(component, os.O_RDONLY | os.O_DIRECTORY | FLAGS, dir_fd=fd)
            os.close(fd)
            fd = nxt
        st = os.fstat(fd)
        need(st.st_uid == os.geteuid() and stat.S_IMODE(st.st_mode) == 0o700,
             "training_directory_must_be_private_0700")
        yield fd
    finally:
        os.close(fd)


def volume(fd):
    st = os.fstat(fd)
    return sha(canonical(["ieh-training-mode-volume/v1", st.st_dev, st.st_ino]))


def _private_file(st):
    return (stat.S_ISREG(st.st_mode) and st.st_uid == os.geteuid()
            and st.st_nlink == 1 and stat.S_IMODE(st.st_mode) == 0o600)


def _read_at(fd, name, *, limit=LIMIT, optional=False):
    try:
        file = os.open(name, os.O_RDONLY | FLAGS, dir_fd=fd)
    except FileNotFoundError:
        if optional:
            return None
        raise
    with os.fdopen(file, "rb") as reader:
        before = os.fstat(reader.fileno())
        need(_private_file(before) and 0 < before.st_size <= limit, "unsafe_training_record")
        raw = reader.read(limit+1)
        after = os.fstat(reader.fileno())
    need(len(raw) == before.st_size == after.st_size and before.st_mtime_ns == after.st_mtime_ns
         and before.st_ctime_ns == after.st_ctime_ns, "training_record_changed_during_read")
    return raw


def _read_local(path, limit):
    q = Path(path)
    need(q.is_absolute() and ".." not in q.parts, "absolute_approved_training_input_required")
    with directory(q.parent) as d:
        return loads(_read_at(d,q.name,limit=limit), limit, "training_input_invalid")


def _valid_record(it, source):
    return (type(it) is dict and it.get("source") == source and issha(it.get("source_sha256"))
            and issha(it.get("candidate_sha256")) and issha(it.get("independent_evidence_sha256"))
            and it.get("decision") in ("pending_review", "rejected") and count(it.get("recorded_at_ms"), 1)
            and it.get("independently_verified") is (it["decision"] == "pending_review")
            and type(it.get("details")) is dict and issha(it.get("record_sha256"))
            and it["record_sha256"] == sha(canonical({k: v for k, v in it.items() if k != "record_sha256"})))


def _state(fd):
    raw = _read_at(fd, STATE_NAME, optional=True)
    if raw is None:
        return None
    s = loads(raw, LIMIT, "training_mode_record_invalid")
    need(exact(s, "schema", "scope_id", "volume_sha256", "revision", "enabled", "phase",
               "selected", "inflight", "records", "updated_at_ms", "reason")
         and s["schema"] == STORE and s["volume_sha256"] == volume(fd) and issha(s["scope_id"])
         and count(s["revision"], 1) and type(s["enabled"]) is bool
         and type(s["phase"]) is str and s["phase"] in PHASES
         and count(s["updated_at_ms"], 1)
         and type(s["records"]) is dict and set(s["records"]) <= set(SRC)
         and all(_valid_record(item, k) for k, item in s["records"].items())
         and (s["reason"] is None or (type(s["reason"]) is str and LABEL.fullmatch(s["reason"]))),
         "training_mode_record_invalid")
    chosen, in_flight = s["selected"], s["inflight"]
    need(chosen is None or (type(chosen) is dict and chosen.get("source") in SRC
                            and issha(chosen.get("source_sha256")) and issha(chosen.get("selection_sha256"))
                            and chosen["selection_sha256"] == sha(canonical({k: v for k, v in chosen.items()
                                                                            if k != "selection_sha256"}))),
         "invalid_frozen_training_selection")
    need((s["phase"] not in ("evaluating", "reconcile_required") and in_flight is None)
         or (s["phase"] in ("evaluating", "reconcile_required") and type(in_flight) is dict
             and chosen is not None and in_flight.get("selection_sha256") == chosen["selection_sha256"]
             and issha(in_flight.get("run_id"))), "training_inflight_scope_invalid")
    need(s["enabled"] or s["phase"] in ("off", "reconcile_required"), "training_mode_state_conflict")
    return s


def _new(fd):
    return {"schema": STORE, "scope_id": secrets.token_hex(32), "volume_sha256": volume(fd),
            "revision": 0, "enabled": True, "phase": "enabled", "selected": None,
            "inflight": None, "records": {}, "updated_at_ms": stamp(), "reason": None}


def _write(fd, s):
    s["revision"] += 1
    s["updated_at_ms"] = stamp()
    raw = canonical(s)
    need(len(raw) <= LIMIT, "training_mode_storage_bound")
    name = ".ieh-training-mode-" + secrets.token_hex(12)
    t = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | FLAGS, 0o600, dir_fd=fd)
    try:
        with os.fdopen(t, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, STATE_NAME, src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)
    finally:
        try:
            os.unlink(name, dir_fd=fd)
        except FileNotFoundError:
            pass


@contextmanager
def _writer(path):
    with directory(path) as d:
        lock = os.open(LOCK_NAME, os.O_WRONLY | os.O_CREAT | FLAGS, 0o600, dir_fd=d)
        try:
            need(_private_file(os.fstat(lock)), "unsafe_training_mode_lock")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise TrainingError("training_scope_busy") from None
            yield d, _state(d)
        finally:
            os.close(lock)


def _brief(item):
    if item is None:
        return None
    return {k: item[k] for k in ("source", "source_sha256", "candidate_sha256",
                                 "independent_evidence_sha256", "independently_verified", "decision",
                                 "recorded_at_ms")}


def _status(s):
    chosen = s.get("selected") if s else None
    source = chosen["source"] if chosen else None
    current = s["records"].get(source) if s else None
    # When a new source receipt is being evaluated, do not present a prior
    # candidate as the outcome of this running invocation.
    item = (current if s and current is not None and s["phase"] == current.get("decision")
            and current.get("selection_sha256") == chosen["selection_sha256"] else None)
    return {"schema": SCHEMA, "scope_id": s["scope_id"] if s else None,
            "revision": s["revision"] if s else 0, "enabled": s["enabled"] if s else False,
            "phase": s["phase"] if s else "off", "selected_source": source,
            "source_sha256": chosen["source_sha256"] if chosen else None,
            "candidate_sha256": item["candidate_sha256"] if item else None,
            "independent_evidence_sha256": item["independent_evidence_sha256"] if item else None,
            "independently_verified": item["independently_verified"] if item else False,
            "review_required": bool(item is not None and item["decision"] == "pending_review"),
            "read_only_live_worker_status": False, "observed_at_ms": stamp(),
            "updated_at_ms": s["updated_at_ms"] if s else None,
            "retained": [_brief(s["records"][k]) for k in SRC if k in s["records"]] if s else [],
            "reason": s["reason"] if s else None, **CONTROL_FIELDS}


def read_status(path, *, expected_scope_id=None):
    """Read exactly one local mode snapshot. No lock creation, evaluation or signers."""
    with directory(path) as d:
        s = _state(d)
    need(expected_scope_id is None or (issha(expected_scope_id) and s is not None
              and expected_scope_id == s["scope_id"]), "training_scope_mismatch")
    return _status(s)


def _calendar_source():
    return {"name": "gregorian", "source_id": SOURCE_ID, "license": SOURCE["license"],
            "source_sha256": SOURCE_SHA, "upstream_version": SOURCE["upstream_version"],
            "source_kind": "registered_local_numeric_fact_card",
            "candidate_sha256": DATE_DIGEST, "domain": "ieh.gregorian.years-1-9999.v1"}


def _external_source():
    from ieh_training_external_recovery import preview, source_card
    manifest = source_card()
    card = preview(ROOT)
    need(type(card) is dict and issha(card.get("source_sha256")) and issha(card.get("freeze_sha256"))
         and issha(card.get("candidate_sha256")) and type(manifest) is dict
         and manifest == card.get("source") and manifest.get("scope") == "owner-authorized-local-only"
         and manifest.get("external_export_allowed") is False
         and manifest.get("source_sha256") == card["source_sha256"]
         and sha(canonical({k: v for k, v in manifest.items() if k != "source_sha256"})) == card["source_sha256"]
         and sha(canonical({k: v for k, v in card.items() if k != "freeze_sha256"})) == card["freeze_sha256"],
         "external_training_source_not_frozen")
    table = card.get("candidate_table")
    need(type(table) is dict and table.get("advisory_only") is True
         and sha(canonical(table)) == card["candidate_sha256"], "external_candidate_table_not_frozen")
    return {"name": "external-recovery", "domain": "external-recovery/v1",
            "source_kind": "fixed_local_first_party_advisory_cases", "source_sha256": card["source_sha256"],
            "freeze_sha256": card["freeze_sha256"], "candidate_sha256": card["candidate_sha256"],
            "source_card": manifest, "candidate_table": table}


def _semver_source():
    from ieh_training_semver import preview_card

    card = preview_card()
    return {"name": "semver", "source_id": card["source_id"], "domain": card["domain"],
            "source_kind": "fixed_licensed_spec_facts", "license": card["license"],
            "source_sha256": card["source_sha256"], "candidate_sha256": card["candidate_sha256"],
            "holdout_sha256": card["holdout_sha256"], "upstream_sha256": card["upstream_sha256"],
            "canonical_source": card["canonical_source"], "advisory_only": True}


def preview(source=None):
    wanted = SRC if source is None else (source,)
    sources = []
    for s in wanted:
        need(s in SRC, "unregistered_training_source")
        if s == "gregorian":
            sources.append(_calendar_source())
        else:
            try:
                sources.append(_external_source() if s == "external-recovery" else _semver_source())
            except (IEHError, ImportError, ValueError, RuntimeError, OSError):
                sources.append({"name": s, "available": False, "reason": "registered_source_not_available"})
    return {"schema": "ieh.training-mode-preview/v1", "status": "read_only_preview",
            "sources": sources, **CONTROL_FIELDS}


def _legacy_binding(receiver):
    from ieh_training import _receiver

    r = Path(receiver)
    with directory(r) as d:
        binding_sha = volume(d)
        # Reuses the old public trust parser and accepts its supported history.
        anchor = _receiver(State(r, create=False), require_current=False)
    return {"receiver": str(r), "receiver_volume_sha256": binding_sha,
            "receiver_anchor_sha256": sha(canonical(anchor))}


def _heldout(path, expected):
    need(issha(expected), "exact_independent_holdout_sha256_required")
    data = _read_local(path, 96 * 1024)
    need(data.get("schema") == "ieh.training.external-recovery-holdout/v1"
         and sha(canonical(data)) == expected, "independent_holdout_hash_or_schema_mismatch")
    return data


def _selection(args):
    if args.source == "gregorian":
        need(args.receiver is not None and args.holdout is None and args.holdout_sha256 is None,
             "exact_registered_calendar_receiver_required")
        binding = _legacy_binding(args.receiver)
        selected = {**_calendar_source(), **binding, "source": "gregorian"}
    elif args.source == "semver":
        need(args.receiver is None and args.holdout is None and args.holdout_sha256 is None,
             "semver_accepts_only_packaged_fixed_source_and_holdout")
        selected = {**_semver_source(), "source": "semver"}
    else:
        need(args.receiver is None and (args.holdout is None) == (args.holdout_sha256 is None),
             "select_fixed_recovery_source_or_exact_independent_holdout")
        card = _external_source()
        if args.holdout is not None:
            _heldout(args.holdout, args.holdout_sha256)
        selected = {"source": "external-recovery", "source_sha256": card["source_sha256"],
                    "freeze_sha256": card["freeze_sha256"], "candidate_sha256": card["candidate_sha256"],
                    "holdout": str(args.holdout) if args.holdout is not None else None,
                    "holdout_sha256": args.holdout_sha256}
    return {**selected, "selection_sha256": sha(canonical(selected))}


def _calendar_candidate(selection):
    """Use the unchanged signed-history verifier; read only the fixed catalog digest."""
    from ieh_training import MAX_AGE, _receiver
    from ieh_training_history import canonical_envelope, compare
    from ieh_training_quality import verify_gregorian

    path = Path(selection["receiver"])
    with directory(path) as d:
        need(volume(d) == selection["receiver_volume_sha256"], "selected_calendar_receiver_moved")
        # _locked()/stored() can settle expiry and write. The backend's atomic
        # immutable snapshot reader is used explicitly here instead.
        data = State._read(d)
        entry = data["accepted"].get(DATE_DIGEST)
        handle = State(path, create=False)
        anchor = _receiver(handle, require_current=False)
        need(sha(canonical(anchor)) == selection["receiver_anchor_sha256"],
             "selected_calendar_public_receiver_anchor_changed")
        if entry is None:
            return None
        envelope = canonical_envelope(entry, DATE_DIGEST, anchor)
    body = envelope["body"]
    need(count(body.get("issued"), 1) and count(body.get("expires"), 1)
         and body["issued"] < body["expires"] <= body["issued"] + MAX_AGE,
         "signed_calendar_receipt_window_invalid")
    candidate = body["candidate"]
    p = candidate["profile"]
    independent = verify_gregorian(p)
    frontier = compare(BASELINE, p)
    need(independent.get("evaluated") is True and independent.get("pass_") is True
         and improved(independent) and frontier["regressed"] == 0
         and frontier["gained"] > 0 and frontier["candidate_correct"] == frontier["cases"],
         "signed_calendar_independent_recheck_failed")
    attestation = sha(canonical(envelope))
    recheck_digest = sha(canonical({"attestation_sha256": attestation, "holdout": independent,
                                  "date_domain": frontier}))
    return {"source": "gregorian", "source_sha256": SOURCE_SHA, "candidate_sha256": DATE_DIGEST,
            "independent_evidence_sha256": recheck_digest, "decision": "pending_review",
            "independently_verified": True,
            "details": {"license": SOURCE["license"], "candidate": candidate,
                        "previously_signed_local_receipt_verified": True, "signed_issued": body["issued"],
                        "signed_expires": body["expires"], "signed_receipt_sha256": attestation,
                        "signed_calibration": body["calibration"], "independent_holdout": independent,
                        "date_domain": frontier, "old_signature_is_not_new_authority": True}}


def _calendar_signer(selection, authority):
    from ieh_training import AUTH_FILE, _public, _receiver

    need(authority is not None, "calendar_run_requires_explicit_local_signer_or_existing_receipt")
    learner = State(selection["receiver"], create=False)
    registered = _receiver(learner)
    with directory(authority) as d:
        public = _public(_read_at(d, AUTH_FILE, limit=2048))
    need(public == registered["authority"], "calendar_signer_not_registered_to_selected_receiver")
    return learner


def _new_calendar(selection, authority):
    from ieh_training import learn_once

    learner = _calendar_signer(selection, authority)
    current = learner.status()["training"]
    if current["status"] != "running":
        # One bounded legacy attempt; leave existing legacy scopes in their
        # prior owner-controlled lifecycle. No authority is created/re-pinned.
        learner.start_training(1, 120)
    learn_once(learner, authority)
    verified = _calendar_candidate(selection)
    need(verified is not None, "calendar_receipt_missing_after_local_intake")
    verified["details"]["new_local_admission"] = True
    return verified


def _external_candidate(s):
    from ieh_training_external_recovery import evaluate, run_reference

    now = _external_source()
    need(all(s[k] == now[k] for k in ("source_sha256", "freeze_sha256", "candidate_sha256")),
         "selected_recovery_source_changed")
    if s["holdout"] is None:
        result = run_reference()
    else:
        data = _heldout(s["holdout"], s["holdout_sha256"])
        result = evaluate(ROOT, holdout=data, holdout_sha256=s["holdout_sha256"],
                          freeze_sha256=s["freeze_sha256"])
    need(type(result) is dict and result.get("domain") == "external-recovery/v1"
         and all(result.get(k) == s[k] for k in ("source_sha256", "freeze_sha256", "candidate_sha256"))
         and all(issha(result.get(k)) for k in ("holdout_sha256", "training_sha256", "receipt_sha256"))
         and (s["holdout_sha256"] is None or result["holdout_sha256"] == s["holdout_sha256"])
         and result.get("source_scope") == "owner-authorized-local-only"
         and result.get("does_not_execute_actions") is True and result.get("runtime_changed") is False
         and result.get("model_weights_changed") is False and result.get("public_export_allowed") is False
         and result.get("decision") in ("pending_review", "reject", "rejected")
         and type(result.get("independent")) is dict and len(canonical(result)) <= 64 * 1024
         and sha(canonical({k: v for k, v in result.items() if k != "receipt_sha256"})) == result["receipt_sha256"],
         "invalid_recovery_independent_evidence")
    decision = "pending_review" if result["decision"] == "pending_review" else "rejected"
    new, prior = result.get("candidate"), result.get("baseline")
    gate, regression = result["independent"], result.get("regression")
    if decision == "pending_review":
        need(type(new) is dict and type(prior) is dict and type(regression) is dict
             and new.get("advisory_only") is True and gate.get("coverage_ok") is True
             and gate.get("sha256") == result["holdout_sha256"]
             and count(prior.get("correct")) and count(new.get("correct")) and count(gate.get("cases"), 1)
             and new["cases"] == prior["cases"] == gate["cases"]
             and 0 <= prior["correct"] < new["correct"] <= gate["cases"]
             and gate.get("baseline_correct") == prior["correct"] and gate.get("candidate_correct") == new["correct"]
             and all(x.get(k) == [] for x in (gate, regression) for k in ("regressions", "safety_misses")),
             "recovery_candidate_did_not_pass_independent_improvement")
    return {"source": "external-recovery", "source_sha256": s["source_sha256"],
            "candidate_sha256": s["candidate_sha256"],
            "independent_evidence_sha256": result["receipt_sha256"], "decision": decision,
            "independently_verified": decision == "pending_review",
            "details": {"recovery_gate": result, "advisory_candidate": now["candidate_table"]}}


def _revalidate(selection):
    source = selection["source"]
    if source == "gregorian":
        return _calendar_candidate(selection)
    if source == "external-recovery":
        return _external_candidate(selection)
    if source == "semver":
        from ieh_training_semver import run_reference

        result = run_reference()
        need(type(result) is dict and all(selection[k] == result[k] for k in
                          ("source", "source_sha256", "candidate_sha256", "holdout_sha256")),
             "selected_semver_source_or_candidate_changed")
        return result
    raise TrainingError("unregistered_training_source")


def _finish(fd, saved, item):
    item = {**item, "recorded_at_ms": stamp()}
    item["record_sha256"] = sha(canonical(item))
    saved["records"][item["source"]] = item
    saved.update(phase=item["decision"], inflight=None, reason=None)
    _write(fd, saved)


def _run(fd, saved, args):
    s = saved["selected"]
    need(saved["enabled"] and s is not None, "explicit_training_enable_and_selection_required")
    need(s["source"] == "gregorian" or args.authority is None, "only_gregorian_may_use_local_signer")
    old = saved["records"].get(s["source"])
    if (old and old["decision"] == "pending_review" and old["source_sha256"] == s["source_sha256"]
            and old["candidate_sha256"] == s["candidate_sha256"]
            and old.get("selection_sha256") == s["selection_sha256"]):
        try:
            latest = _revalidate(s)
            need(latest is not None and latest["decision"] == "pending_review"
                 and latest["candidate_sha256"] == old["candidate_sha256"]
                 and latest["independent_evidence_sha256"] == old["independent_evidence_sha256"],
                 "saved_training_evidence_no_longer_matches_current_inputs")
        except (IEHError, ModeError, OSError, ValueError, RuntimeError, ImportError) as error:
            saved.update(phase="rejected", inflight=None, reason=_reason(error))
            _write(fd, saved)
            raise
        if saved["phase"] != "pending_review":
            saved.update(phase="pending_review", inflight=None, reason=None)
            _write(fd, saved)
        return {**_status(saved), "reused_previously_reviewable_result": True,
                "current_pinned_inputs_revalidated": True}
    prior = _calendar_candidate(s) if s["source"] == "gregorian" else None
    if s["source"] == "gregorian" and prior is None:
        if saved["phase"] in ("evaluating", "reconcile_required"):
            saved.update(phase="reconcile_required", reason="prior_signed_intake_requires_exact_receipt")
            _write(fd, saved)
            return _status(saved)
        _calendar_signer(s, args.authority)
    # The recovery lane's fixed evaluator has no side effects. On a process
    # interruption it can recompute the same evaluation, not stage it twice.
    since = saved["inflight"] or {"run_id": secrets.token_hex(32), "selection_sha256": s["selection_sha256"]}
    saved.update(phase="evaluating", inflight=since, reason=None)
    _write(fd, saved)
    try:
        item = ((prior or _new_calendar(s, args.authority)) if s["source"] == "gregorian"
                else _revalidate(s))
        item["selection_sha256"] = s["selection_sha256"]
        _finish(fd, saved, item)
    except (IEHError, ModeError, OSError, ValueError, RuntimeError, ImportError) as error:
        code = _reason(error)
        if s["source"] == "gregorian" and prior is None:
            saved.update(phase="reconcile_required", reason=code)
        else:
            saved.update(phase="rejected", reason=code, inflight=None)
        _write(fd, saved)
        raise
    return _status(saved)


def _reason(e):
    value = getattr(e, "code", str(e) if type(e) is TrainingError else None)
    return value if type(value) is str and LABEL.fullmatch(value) else "local_training_environment_unavailable"


def _write_action(args):
    with _writer(args.state) as (fd, saved):
        if args.action == "enable":
            if saved is None:
                saved = _new(fd)
            elif not saved["enabled"]:
                saved["enabled"] = True
                if saved["inflight"] is None:
                    saved["phase"] = "selected" if saved["selected"] else "enabled"
            else:
                return _status(saved)
            _write(fd, saved)
            return _status(saved)
        if args.action == "disable":
            if saved is None:
                return _status(None)
            saved["enabled"] = False
            saved["phase"] = "reconcile_required" if saved["inflight"] else "off"
            _write(fd, saved)
            return _status(saved)
        need(saved is not None and saved["enabled"], "training_mode_off")
        if args.action == "select":
            selected = _selection(args)
            if saved["selected"] == selected:
                return _status(saved)
            need(saved["inflight"] is None, "reconcile_prior_exact_training_attempt")
            saved.update(phase="selected", selected=selected, reason=None)
            _write(fd, saved)
            return _status(saved)
        return _run(fd, saved, args)


def review(path, source=None):
    with directory(path) as d:
        s = _state(d)
    need(s is not None, "training_review_not_available")
    chosen = source if source is not None else (s["selected"]["source"] if s["selected"] else None)
    item = s["records"].get(chosen)
    need(item is not None, "training_review_not_available")
    return {"schema": REPORT, "scope_id": s["scope_id"], "review_required": item["decision"] == "pending_review",
            "historical_saved_review": True, "current_inputs_revalidated_here": False,
            "record": item, **CONTROL_FIELDS}


def _date_holdout_sha256():
    from datetime import date

    witness = [(year, (date(year, 3, 1) - date(year, 2, 1)).days == 29) for year in range(1, 10000)]
    return sha(canonical(witness))


def _review_metrics(revalidated):
    source = revalidated["source"]
    details = revalidated["details"]
    if source == "gregorian":
        f = details["date_domain"]
        return ("gregorian-date-v1", "gregorian-date-rule", _date_holdout_sha256(),
                dict(baseline_correct=f["prior_correct"], candidate_correct=f["candidate_correct"],
                     cases=f["cases"], regressions=f["regressed"], safety_misses=0))
    if source == "external-recovery":
        gate = details["recovery_gate"]
        i = gate["independent"]
        return ("external-recovery-v1", "external-recovery", gate["holdout_sha256"],
                dict(baseline_correct=i["baseline_correct"], candidate_correct=i["candidate_correct"],
                     cases=i["cases"], regressions=len(i["regressions"]), safety_misses=len(i["safety_misses"])))
    i = details["evaluation"]["independent"]
    return ("semver-precedence-v1", "semver-precedence-advisory", revalidated["holdout_sha256"],
            {k: i[k] for k in ("baseline_correct", "candidate_correct", "cases", "regressions", "safety_misses")})


def review_package(path, source, *, expected_scope_id, version, baseline_revision=None):
    """Canonical data for a separate evaluator's verification, without signing."""
    need(source in SRC and issha(expected_scope_id)
         and type(version) is str and REVIEW_VERSION.fullmatch(version)
         and (baseline_revision is None or issha(baseline_revision)), "invalid_training_review_binding")
    with directory(path) as d:
        s = _state(d)
    need(s is not None and s["scope_id"] == expected_scope_id, "training_scope_mismatch")
    current = s["selected"]
    old = s["records"].get(source)
    need(s["phase"] == "pending_review" and current is not None and old is not None
         and current.get("source") == source and current["selection_sha256"] == old.get("selection_sha256"),
         "training_review_requires_exact_current_verified_candidate")
    result = _revalidate(current)
    need(type(result) is dict and result.get("decision") == "pending_review" and result.get("independently_verified") is True
         and all(result[k] == old[k] for k in ("source_sha256", "candidate_sha256", "independent_evidence_sha256")),
         "training_review_current_evidence_mismatch")
    domain, key, holdout_sha, metrics = _review_metrics(result)
    need(issha(holdout_sha) and all(count(v) for v in metrics.values())
         and metrics["baseline_correct"] < metrics["candidate_correct"] <= metrics["cases"]
         and metrics["regressions"] == metrics["safety_misses"] == 0,
         "training_review_independent_improvement_required")
    with directory(path) as d:
        after = _state(d)
    need(after is not None and after["scope_id"] == s["scope_id"] and after["revision"] == s["revision"],
         "training_review_changed_during_read")
    return {"schema": REVIEW_SCHEMA, "domain": domain, "source_sha256": result["source_sha256"],
            "source_use": "local_only", "candidate_sha256": result["candidate_sha256"],
            "evaluation_sha256": result["independent_evidence_sha256"], "holdout_sha256": holdout_sha,
            "baseline_revision": baseline_revision, "scope": s["scope_id"], "version": version,
            "evaluation": metrics, "changes": [{"key": key, "action": "ADVISE_REVIEW"}]}


def verify_review_candidate(path, proposal, *, expected_scope_id, expected_version, expected_baseline_revision=None):
    """Independent evaluator bridge. Recompute; never accepts supplied scores or signs."""
    need(type(proposal) is dict and proposal.get("schema") == REVIEW_SCHEMA,
         "invalid_training_review_candidate")
    sources = {"gregorian-date-v1": "gregorian", "external-recovery-v1": "external-recovery",
               "semver-precedence-v1": "semver"}
    domain = proposal.get("domain")
    need(type(domain) is str and domain in sources, "unregistered_training_review_domain")
    actual = review_package(path, sources[domain], expected_scope_id=expected_scope_id,
                            version=expected_version, baseline_revision=expected_baseline_revision)
    need(canonical(actual) == canonical(proposal), "training_review_proposal_does_not_match_independent_evidence")
    return True


class Parser(argparse.ArgumentParser):
    def error(self, _reason):
        raise TrainingError("invalid_training_mode_arguments")


def _parser():
    p = Parser(prog="ieh-training-mode", allow_abbrev=False,
               description="Explicit local source training: validates and stages evidence only.")
    p.add_argument("--state", type=Path, help="existing owner-private 0700 Training mode directory")
    verbs = p.add_subparsers(dest="action", required=True)
    pv = verbs.add_parser("preview", allow_abbrev=False)
    pv.add_argument("source", nargs="?", choices=SRC)
    verbs.add_parser("manual", allow_abbrev=False)
    st = verbs.add_parser("status", allow_abbrev=False)
    st.add_argument("--scope-id", help="optional assertion of the current trained scope")
    verbs.add_parser("enable", allow_abbrev=False)
    verbs.add_parser("disable", allow_abbrev=False)
    sel = verbs.add_parser("select", allow_abbrev=False)
    sel.add_argument("source", choices=SRC)
    sel.add_argument("--receiver", type=Path, help="exact pre-registered local calendar receiver")
    sel.add_argument("--holdout", type=Path, help="optional exact approved independent recovery holdout")
    sel.add_argument("--holdout-sha256", help="digest of the canonical independent case JSON")
    run = verbs.add_parser("run", allow_abbrev=False)
    run.add_argument("--authority", type=Path, help="explicit local Gregorian signer if no signed receipt exists")
    r = verbs.add_parser("review", allow_abbrev=False)
    r.add_argument("source", nargs="?", choices=SRC)
    out = verbs.add_parser("review-package", allow_abbrev=False,
                           help="read-only compact payload for a distinct evaluator, not approval")
    out.add_argument("source", choices=SRC)
    out.add_argument("--scope-id", required=True)
    out.add_argument("--version", required=True, help="exact selected advisory catalog/release version")
    out.add_argument("--baseline-revision", help="optional exact active advisory revision")
    return p


def main(argv=None):
    old = os.umask(0o077)
    try:
        args = _parser().parse_args(argv)
        if args.action == "manual":
            manual = ROOT / "docs/ieh-training-mode.zh-CN.md"
            need(manual.parent.resolve(strict=True) == manual.parent, "packaged_training_manual_unavailable")
            body = read(manual, LIMIT, "packaged_training_manual_unavailable")
            sys.stdout.buffer.write(body)
            return 0
        if args.action == "preview":
            result = preview(args.source)
        else:
            need(args.state is not None, "explicit_private_training_state_required")
            if args.action == "status":
                result = read_status(args.state, expected_scope_id=args.scope_id)
            elif args.action == "review":
                result = review(args.state, args.source)
            elif args.action == "review-package":
                payload = review_package(args.state, args.source, expected_scope_id=args.scope_id,
                                         version=args.version, baseline_revision=args.baseline_revision)
                sys.stdout.buffer.write(canonical(payload))
                return 0
            else:
                result = _write_action(args)
        rc = 4 if result.get("phase") in {"rejected", "reconcile_required"} and args.action == "run" else 0
    except (IEHError, ModeError, OSError, ValueError, RuntimeError, ImportError) as e:
        result = {"schema": SCHEMA, "status": "denied", "reason": _reason(e), **CONTROL_FIELDS}
        rc = 4
    finally:
        os.umask(old)
    sys.stdout.buffer.write(canonical(result)+b"\n")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
