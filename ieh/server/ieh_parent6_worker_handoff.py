"""Pull exact successor work from inside an already authorized live worker.

No native Dot session discovery, background service, subprocess execution or
scheduler is installed here. Registered worker code supplies its own handler.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from pathlib import Path
import os
import re
import secrets
import sys
import threading
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import ieh_parent6_external as external
from ieh_support import IEHError, canonical, exact, issha, loads, sha, small

REF = "ieh.parent6-worker-work-reference/v1"
REPORT = "ieh.parent6-worker-handoff-status/v1"
ATTEST = "ieh.parent6-worker-work-started/v1"
WORK_ID = re.compile(r"[a-z][a-z0-9._-]{0,95}\Z", re.ASCII)
FRESH_MS = 15_000
REF_FIELDS = ("goal_id", "project_id", "goal_epoch", "seat", "round", "operation_id",
              "binding_sha256", "work_id", "work_sha256", "acceptance_sha256")
WORK_FIELDS = ("work_id", "work_sha256", "acceptance_sha256")
SOURCE = external.SOURCE


def need(ok, reason):
    if not ok:
        raise IEHError(reason)


def work_id(v):
    return type(v) is str and WORK_ID.fullmatch(v) is not None


def valid_ref(value):
    return (exact(value, "schema", *REF_FIELDS) and value["schema"] == REF
            and all(issha(value[k]) for k in ("goal_id", "project_id", "binding_sha256",
                                             "work_sha256", "acceptance_sha256"))
            and small(value["seat"], 1, 5) and work_id(value["work_id"])
            and external.isop(value["operation_id"])
            and all(external.positive(value[k]) for k in ("goal_epoch", "round")))


def _start_ref(ref):
    digest = sha(canonical({"schema": ATTEST, "kind": "STARTED", "work": ref}))
    return "external-work-handler-" + digest, digest


def _checkpoint_id(ref, check_id):
    return "external-work-check-" + sha(canonical([REF, ref, check_id]))


def _report(phase, *, ref=None, began=False, receipt_sha256=None, observed_at_ms=None,
            active=False, handler_invoked_now=False):
    return {"schema": REPORT, "phase": phase, "work": ref, "start_observed": began,
            "started_evidence_sha256": receipt_sha256, "last_observed_at_ms": observed_at_ms,
            "active_work_confirmed": active, "handler_invoked_now": handler_invoked_now,
            "native_host_connected": False, "background_wake": False, "remote_send": False,
            "replay_previous_operation": False}


def _ticket_conflicts(old, ref):
    # Even on a copied-back older ledger, never roll back a newer local ticket.
    return old is not None and (old["phase"] != "claimed" or old["operation_id"] == ref["operation_id"]
                                or old["round"] >= ref["round"] or old["goal_epoch"] > ref["goal_epoch"])


def _safe_absolute(p):
    p = Path(p)
    need(p.is_absolute() and ".." not in p.parts and p.resolve() == p,
         "worker_handoff_absolute_private_path_required")
    return p


class Invocation:
    """Given only to the existing worker's trusted code after its actual claim."""
    def __init__(self, ref, request, started, checkpoint):
        self.reference = deepcopy(ref)
        self.request = deepcopy(request)
        self._record_started = started
        self._record_checkpoint = checkpoint
        self._pid = os.getpid()
        self._thread = threading.get_ident()
        self._open = True
        self._start_entered = False
        self._started = False
        self._checked = set()

    def _live(self):
        need(self._open and self._pid == os.getpid() and self._thread == threading.get_ident(),
             "worker_handoff_original_handler_no_longer_running")

    def started(self):
        """The handler calls this only after it has actually entered for this work."""
        self._live()
        need(not self._start_entered, "worker_handoff_start_already_attempted_reconcile_only")
        self._start_entered = True
        proof = self._record_started()
        self._started = True
        return proof

    def checkpoint(self, check_id, artifacts):
        """Report a newly passed frozen check on actual outputs, not a heartbeat."""
        self._live()
        need(self._started and type(check_id) is str and check_id not in self._checked,
             "worker_handoff_new_post_start_check_required")
        proof = self._record_checkpoint(check_id, artifacts)
        self._checked.add(check_id)
        return proof

    def _close(self):
        self._open = False


class ExistingWorker:
    def __init__(self, *, state, token_file, claim_file=None):
        self.volume = _safe_absolute(state)
        self.grant_file = external.outside(_safe_absolute(token_file), self.volume)
        self.claim_file = external.outside(
            _safe_absolute(claim_file) if claim_file is not None else self.grant_file.with_name(self.grant_file.name + ".claim"),
            self.volume)
        need(self.claim_file not in (self.grant_file, Path(str(self.grant_file) + ".lock")),
             "worker_handoff_separate_exact_claim_record_required")
        self._token = external.valid_token(loads(external.read_file(self.grant_file, external.MAX_SECRET),
                                                 external.MAX_SECRET, "worker_handoff_invalid_scoped_grant"))
        self._args = external.args_for(self._token)
        self._pin_saved()
        self._id = self._database_identity()

    def _pin_saved(self):
        need(external.saved_goal()[0] == self._token["goal_id"], "worker_handoff_current_saved_goal_changed")
        need(external._project_identity(self.volume, self._token["goal_id"]) == self._token["project_id"],
             "worker_handoff_external_volume_changed")

    def _database_identity(self):
        with external.private_dir(self.volume) as fd:
            st = os.stat(external.DB, dir_fd=fd, follow_symlinks=False)
        need(external.priv_regular(st), "worker_handoff_private_goal_ledger_required")
        return st.st_dev, st.st_ino

    def _state(self, *, readonly):
        # This is the successor-aware API: old writers must never bypass the
        # work-link fence. No fallback to the earlier external ledger class.
        from ieh_parent6_successor import Parent6SuccessorState

        self._pin_saved()
        need(self._database_identity() == self._id, "worker_handoff_exact_ledger_replaced")
        grant = external.valid_token(loads(external.read_file(self.grant_file, external.MAX_SECRET),
                                           external.MAX_SECRET, "worker_handoff_invalid_scoped_grant"))
        need(grant == self._token, "worker_handoff_scoped_grant_changed")
        actual = Parent6SuccessorState(self.volume / external.DB, read_only=readonly)
        need(actual._base._identity == self._id, "worker_handoff_exact_ledger_replaced")
        return actual

    def _snapshot(self):
        state = self._state(readonly=True)
        data = state.poll(**self._args)
        self._pin_saved()
        need(all(data.get(k) == self._token[k] for k in external.KEYS), "worker_handoff_original_worker_scope_mismatch")
        op = data.get("operation")
        if data["status"] != "ACTIVE":
            return data, None, "goal_not_active"
        if op is None:
            return data, None, "no_current_operation"
        if op.get("goal_epoch") != data["goal_epoch"]:
            return data, None, "current_goal_epoch_changed"
        work = op.get("work")
        if work is None:
            return data, None, "verified_work_binding_unavailable"
        if not exact(work, *WORK_FIELDS):
            raise IEHError("worker_handoff_invalid_work_binding")
        ref = {"schema": REF, "goal_id": data["goal_id"], "project_id": data["project_id"], "seat": data["seat"],
               "goal_epoch": data["goal_epoch"], "round": op["round"], "operation_id": op["operation_id"],
               "binding_sha256": sha(canonical([data["binding_id"], data["worker_id"], data["worker_generation"]])),
               **work}
        need(valid_ref(ref) and op["origin"] == SOURCE and op["worker_generation"] == data["worker_generation"]
             and op["binding_id"] == data["binding_id"] and exact(data.get("work"), *WORK_FIELDS, "text")
             and {k: data["work"][k] for k in WORK_FIELDS} == work
             and data["rules_sha256"] == ref["acceptance_sha256"]
             and sha(canonical(data["rules"])) == ref["acceptance_sha256"], "worker_handoff_invalid_work_binding")
        return data, ref, None

    @staticmethod
    def _phase(data, ref):
        op = data["operation"]
        if data["can_claim"]:
            return _report("ready_for_exact_pull", ref=ref)
        wanted, expected = _start_ref(ref)
        began = (op["started_source"] == SOURCE and op["started_sequence"] == 1
                 and op["started_receipt_id"] == wanted and op["started_evidence_sha256"] == expected)
        if not began:
            return _report("reconcile_only" if op["dispatch_state"] == "ATTEMPTED" or op["needs_reconciliation"]
                           else "not_eligible", ref=ref)
        last = op["last_observed_at_ms"]
        now = external.now_ms()
        own_recent_kind = ((op["last_kind"] == "STARTED" and op["last_receipt_id"] == wanted) or
                           (op["last_kind"] == "PROGRESS" and any(op["last_receipt_id"] == _checkpoint_id(ref, row["id"])
                                                                 for row in data["rules"]["checks"])))
        active = (op["status"] == "STARTED" and op["authorization"] == "GRANTED" and not op["needs_reconciliation"]
                  and own_recent_kind and op["last_source"] == SOURCE
                  and issha(op["last_evidence_sha256"]) and small(last, max(1, now - FRESH_MS), now)
                  and small(op["started_at_ms"], 1, last))
        terminal = (op["authorization"] == "CLOSED" and op["terminal_source"] == SOURCE
                    and op["terminal_kind"] in ("SUCCEEDED", "FAILED", "RETRYABLE_FAILED")
                    and issha(op["terminal_evidence_sha256"]))
        return _report("start_observed" if active else "terminal_observed" if terminal else "reconcile_only",
                       ref=ref, began=True, receipt_sha256=expected,
                       observed_at_ms=last if type(last) is int else None, active=active)

    def status(self, *, expected=None):
        data, found, absent = self._snapshot()
        if absent is not None:
            return _report(absent)
        if expected is not None and (not valid_ref(expected) or found != expected):
            return _report("reference_changed")
        if data.get("can_claim"):
            try:
                if _ticket_conflicts(self._saved_ticket(), found):
                    return _report("reconcile_only", ref=found)
            except (IEHError, OSError, ValueError):
                return _report("reconcile_only", ref=found)
        return self._phase(data, found)

    def _saved_ticket(self):
        try:
            return external.valid_ticket(loads(external.read_file(self.claim_file, external.MAX_SECRET),
                                               external.MAX_SECRET, "worker_handoff_invalid_prior_ticket"), self._token)
        except FileNotFoundError:
            return None

    def _ticket(self, data, ref):
        return external.valid_ticket({"schema": external.TICKET, "scope": external.scope(self._token),
            "operation_id": ref["operation_id"], "round": ref["round"], "goal_epoch": ref["goal_epoch"],
            "request_id": data["operation"]["request_id"],
            "claim_ticket": secrets.token_hex(32), "phase": "prepared"}, self._token)

    def _begin(self, ref, ticket):
        with external._ticket_lock(self.claim_file):
            need(external.get_ticket(self.claim_file, self._token, ref["operation_id"]) == ticket,
                 "worker_handoff_original_claim_changed")
            data, live, _ = self._snapshot()
            op = data.get("operation")
            need(live == ref and type(op) is dict and op["status"] == "AUTHORIZED"
                 and op["dispatch_state"] == "ATTEMPTED" and op["authorization"] == "GRANTED"
                 and op["request_id"] == ticket["request_id"], "worker_handoff_unverified_current_claim")
            receipt, evidence = _start_ref(ref)
            result = self._state(readonly=False).record_worker_receipt(
                **self._args, round=ref["round"], operation_id=ref["operation_id"], expected_epoch=ref["goal_epoch"],
                claim_ticket=ticket["claim_ticket"], receipt_id=receipt, sequence=1, kind="STARTED",
                evidence_sha256=evidence, observed_at_ms=external.now_ms())
            need(result["disposition"] == "applied" and result["started_source"] == SOURCE
                 and result["started_evidence_sha256"] == evidence
                 and result["started_receipt_id"] == receipt, "worker_handoff_no_new_verified_start")
        verified = self.status(expected=ref)
        need(verified["start_observed"], "worker_handoff_start_not_durable")
        return verified

    def _checkpoint(self, ref, ticket, check_id, artifacts):
        with external._ticket_lock(self.claim_file):
            need(external.get_ticket(self.claim_file, self._token, ref["operation_id"]) == ticket,
                 "worker_handoff_original_claim_changed")
            data, live, _ = self._snapshot()
            op = data.get("operation")
            start_id, start_sha = _start_ref(ref)
            need(live == ref and type(op) is dict and op["status"] == "STARTED" and op["authorization"] == "GRANTED"
                 and op["dispatch_state"] == "ATTEMPTED" and op["request_id"] == ticket["request_id"]
                 and op["started_source"] == SOURCE and op["started_sequence"] == 1
                 and op["started_receipt_id"] == start_id and op["started_evidence_sha256"] == start_sha
                 and not op["needs_reconciliation"], "worker_handoff_current_verified_start_required")
            spec = external.rule_spec(data["rules"], data["work"]["text"])
            selected = next((c for c in spec["checks"] if c["id"] == check_id), None)
            need(selected is not None, "worker_handoff_unknown_frozen_check")
            external.validated_submission({"reply":"Independent in-scope artifact checkpoint", "artifacts": artifacts}, spec)
            need(type(artifacts) is dict and set(artifacts) == {selected["artifact"]},
                 "worker_handoff_only_the_checked_artifact_required")
            outcome = external.observe(spec, artifacts)
            need(check_id not in outcome["failed"], "worker_handoff_checkpoint_check_not_passed")
            receipt = _checkpoint_id(ref, check_id)
            evidence = sha(canonical({"schema": "ieh.parent6-worker-frozen-checkpoint/v1", "work": ref,
                                     "check_id": check_id, "artifact_sha256": sha(canonical(artifacts)),
                                     "start_sha256": start_sha}))
            result = self._state(readonly=False).record_worker_receipt(
                **self._args, round=ref["round"], operation_id=ref["operation_id"], expected_epoch=ref["goal_epoch"],
                claim_ticket=ticket["claim_ticket"], receipt_id=receipt, sequence=op["last_sequence"]+1,
                kind="PROGRESS", evidence_sha256=evidence, observed_at_ms=external.now_ms())
            need(result["disposition"] == "applied" and result["last_source"] == SOURCE
                 and result["last_evidence_sha256"] == evidence and result["last_receipt_id"] == receipt,
                 "worker_handoff_new_checkpoint_not_verified")
        return {"progress_observed": True, "work_id": ref["work_id"], "operation_id": ref["operation_id"],
                "check_id": check_id, "evidence_sha256": evidence, "observed_at_ms": result["last_observed_at_ms"]}

    def _settled(self, operation_id, number, epoch, *, started_ref=None):
        """Read the exact result even if another worker has already taken a later round."""
        from ieh_parent6_continuity import _published, _settled_submission

        out = self._state(readonly=True).result(**self._args, operation_id=operation_id, round=number)
        op, verdict = out["operation"], out["verdict"]
        need(verdict in ("MET", "UNMET") and _settled_submission(op, external.now_ms(), verdict=verdict)
             and op["operation_id"] == operation_id and op["goal_epoch"] == epoch and op["round"] == number
             and op["terminal_evidence_sha256"] == out["submission_sha256"]
             and op["verdict_evidence_sha256"] == out["verdict_evidence_sha256"]
             and _published(self.volume, op), "worker_predecessor_unconfirmed")
        if started_ref is not None:
            need((op["started_receipt_id"], op["started_evidence_sha256"]) == _start_ref(started_ref)
                 and op.get("work") == {k: started_ref[k] for k in WORK_FIELDS}, "worker_start_unconfirmed")
        return out

    def wait_next(self, *, after_operation, after_round, expected_epoch, work_sha256,
                  poll_seconds=1, timeout_seconds=None, stop=None):
        """Read only. Wait for one *direct* authorized successor, not any job on the seat."""
        need(external.isop(after_operation) and external.positive(after_round)
             and external.positive(expected_epoch) and issha(work_sha256)
             and type(poll_seconds) in (int, float) and 0.1 <= poll_seconds <= 120
             and (timeout_seconds is None or (type(timeout_seconds) in (int, float)
                  and 0 <= timeout_seconds <= threading.TIMEOUT_MAX)), "invalid_worker_wait_scope")
        stop = threading.Event() if stop is None else stop
        deadline = None if timeout_seconds is None else time.monotonic() + timeout_seconds
        prior = None
        try:
            while not stop.is_set():
                data, ref, absent = self._snapshot()
                op = data.get("operation")
                if data["status"] != "ACTIVE":
                    return _report("goal_not_active")
                if data["goal_epoch"] != expected_epoch:
                    return _report("current_goal_epoch_changed")
                if not op or op.get("goal_epoch") != expected_epoch:
                    return _report("reference_changed")
                old = self._saved_ticket()
                if old is not None and old["phase"] == "prepared":
                    return _report("reconcile_only")
                # Avoid re-reading an unchanged artifact during an idle wait;
                # verify it again as soon as a new operation becomes visible.
                if prior is None or op["operation_id"] != after_operation:
                    prior = self._settled(after_operation, after_round, expected_epoch)
                if prior["needs_parent_review"]:
                    return _report("needs_parent_review")
                if op["operation_id"] != after_operation:
                    if (absent is not None or op.get("after_operation_id") != after_operation
                            or ref["round"] != after_round + 1 or ref["work_sha256"] != work_sha256):
                        return _report("reference_changed")
                    if prior["verdict"] == "UNMET":
                        retry = prior.get("next_operation")
                        if (not retry or retry["operation_id"] != ref["operation_id"]
                                or prior["operation"].get("work") != op["work"]):
                            return _report("reconcile_only")
                    if (not data["can_claim"] or op["needs_reconciliation"]
                            or _ticket_conflicts(old, ref)):
                        return _report("reconcile_only", ref=ref)
                    return _report("ready_for_exact_pull", ref=ref)
                if prior["verdict"] != "MET":
                    return _report("reconcile_only")
                if ref and ref["work_sha256"] == work_sha256:
                    return _report("reference_changed")
                remaining = poll_seconds if deadline is None else min(poll_seconds, deadline - time.monotonic())
                if remaining <= 0:
                    return _report("waiting_for_successor")
                stop.wait(remaining)
            return _report("wait_stopped")
        except (IEHError, ImportError, OSError, ValueError, LookupError):
            return _report("reconcile_only")

    def follow(self, handler, *, after_operation, after_round, expected_epoch, approved_sha256,
               poll_seconds=1, timeout_seconds=None, stop=None):
        """Follow an exact sequence in this process. Only a verified result advances it.

        No daemon, host transport, arbitrary command, automatic start or synthetic
        submission. A trusted handler enters, records STARTED and submits itself.
        """
        need(type(approved_sha256) in (list, tuple) and approved_sha256 and all(map(issha, approved_sha256))
             and len(set(approved_sha256)) == len(approved_sha256), "explicit_distinct_worker_work_required")
        if not callable(handler):
            return _report("existing_handler_unavailable")
        stop = threading.Event() if stop is None else stop
        approved = tuple(approved_sha256)
        completed = attempts = 0
        settled = None

        def finish(phase):
            return {**_report(phase, handler_invoked_now=bool(attempts)), "completed_items": completed,
                    "handler_calls": attempts, "last_settled_work": settled}

        while completed < len(approved):
            observed = self.wait_next(after_operation=after_operation, after_round=after_round,
                                      expected_epoch=expected_epoch, work_sha256=approved[completed],
                                      poll_seconds=poll_seconds, timeout_seconds=timeout_seconds, stop=stop)
            if observed["phase"] != "ready_for_exact_pull":
                return finish(observed["phase"])
            if stop.is_set():
                return finish("wait_stopped")
            ref = observed["work"]
            try:
                result = self.run_exact(ref, handler)
                if not result["handler_invoked_now"]:
                    return finish("reconcile_only")
                attempts += 1
                # A valid UNMET automatically advances the ledger; a fast parent
                # can also advance after MET before run_exact reads it back.
                if result["phase"] not in {"terminal_observed", "reference_changed"}:
                    return finish("reconcile_only")
                receipt = self._settled(ref["operation_id"], ref["round"], expected_epoch, started_ref=ref)
            except (IEHError, ImportError, OSError, ValueError, LookupError):
                return finish("reconcile_only")
            settled = ref
            after_operation, after_round = ref["operation_id"], ref["round"]
            if receipt["needs_parent_review"]:
                return finish("needs_parent_review")
            if receipt["verdict"] == "MET":
                completed += 1
            elif not receipt["next_operation"]:
                return finish("needs_parent_review")
        return finish("approved_work_exhausted")

    def run_exact(self, expected, handler):
        """One exact pull and at most one existing-handler call. No scheduler."""
        need(valid_ref(expected), "worker_handoff_exact_work_reference_required")
        if not callable(handler):
            return _report("existing_handler_unavailable")
        check = self.status(expected=expected)
        if check["phase"] != "ready_for_exact_pull":
            return check
        try:
            with external._ticket_lock(self.claim_file):
                data, ref, absent = self._snapshot()
                if absent is not None:
                    return _report(absent)
                if ref != expected:
                    return _report("reference_changed")
                if not data["can_claim"]:
                    return self._phase(data, ref)
                ticket = self._ticket(data, ref)
                old = self._saved_ticket()
                if _ticket_conflicts(old, ref):
                    return _report("reconcile_only", ref=ref)
                # The record is persisted before the mutually exclusive v2 claim.
                # If either commit is unknown, no attempt to replay it or invoke work.
                external._atomic(self.claim_file, canonical(ticket), replace=True)
                try:
                    applied = self._state(readonly=False).claim(
                        **self._args, operation_id=ref["operation_id"], round=ref["round"],
                        request_id=ticket["request_id"], expected_epoch=ref["goal_epoch"],
                        claim_ticket=ticket["claim_ticket"])
                    need(applied["disposition"] == "claimed" and applied["claim_ticket"] == ticket["claim_ticket"]
                         and applied["operation_id"] == ref["operation_id"]
                         and applied["work"] == {k: ref[k] for k in WORK_FIELDS},
                         "worker_handoff_exact_claim_unconfirmed")
                    ticket = {**ticket, "phase": "claimed"}
                    external._atomic(self.claim_file, canonical(ticket), replace=True)
                except (IEHError, OSError, ValueError):
                    return _report("reconcile_only", ref=ref)
                # Keep accepted work data inside the authorized existing worker only.
                request = {"work": data["work"], "rules": data["rules"], "goal_text_sha256": data["goal_text_sha256"]}
        except (IEHError, OSError, ValueError):
            # Busy, crash or uncertain local ticket write is always observe-only.
            return _report("reconcile_only", ref=expected)
        try:
            check, current, _ = self._snapshot()
            op = check.get("operation")
            if (current != ref or op["status"] != "AUTHORIZED" or op["dispatch_state"] != "ATTEMPTED"
                    or op["authorization"] != "GRANTED"):
                return _report("reconcile_only", ref=ref)
        except (IEHError, OSError, ValueError):
            return _report("reconcile_only", ref=ref)
        invocation = Invocation(ref, request, lambda: self._begin(ref, ticket),
                                lambda check_id, artifacts: self._checkpoint(ref, ticket, check_id, artifacts))
        try:
            handler(invocation)
        except Exception:
            # Do not leak arbitrary handler messages or try another transport.
            # Authentic already-recorded start can still be reconciled; it no
            # longer says this failed invocation is physically still running.
            try:
                known = self.status(expected=ref)
            except (IEHError, OSError, ValueError):
                known = _report("reconcile_only", ref=ref)
            return {**known, "phase": "reconcile_only", "active_work_confirmed": False, "handler_invoked_now": True}
        finally:
            invocation._close()
        try:
            return {**self.status(expected=ref), "handler_invoked_now": True}
        except (IEHError, OSError, ValueError):
            return _report("reconcile_only", ref=ref, handler_invoked_now=True)


def main():
    p = argparse.ArgumentParser(prog="ieh-parent6-worker-handoff", description=__doc__, allow_abbrev=False)
    p.add_argument("--state", type=Path, required=True)
    p.add_argument("--token-file", type=Path, required=True)
    p.add_argument("--claim-file", type=Path)
    cmds = p.add_subparsers(dest="action", required=True)
    s = cmds.add_parser("status", allow_abbrev=False)
    s.add_argument("--expect-operation")
    s.add_argument("--expect-work-id")
    wait = cmds.add_parser("wait-next", allow_abbrev=False,
                           help="read only: wait for a direct, digest-pinned successor on this grant")
    wait.add_argument("--after", required=True)
    wait.add_argument("--round", type=int, required=True)
    wait.add_argument("--expected-epoch", type=int, required=True)
    wait.add_argument("--work-sha256", required=True)
    wait.add_argument("--poll-seconds", type=float, default=1)
    wait.add_argument("--timeout-seconds", type=float)
    a = p.parse_args()
    try:
        worker = ExistingWorker(state=a.state, token_file=a.token_file, claim_file=a.claim_file)
        if a.action == "wait-next":
            view = worker.wait_next(after_operation=a.after, after_round=a.round, expected_epoch=a.expected_epoch,
                                    work_sha256=a.work_sha256, poll_seconds=a.poll_seconds,
                                    timeout_seconds=a.timeout_seconds)
        else:
            need((a.expect_operation is None and a.expect_work_id is None) or
                 (external.isop(a.expect_operation) and work_id(a.expect_work_id)),
                 "worker_handoff_exact_operation_and_work_required")
            view = worker.status()
            if a.expect_operation is not None and view["work"] is not None:
                w = view["work"]
                if (w["operation_id"], w["work_id"]) != (a.expect_operation, a.expect_work_id):
                    view = _report("reference_changed")
        rc = 0
    except KeyboardInterrupt:
        view, rc = _report("wait_stopped"), 130
    except (IEHError, ImportError, OSError, ValueError):
        view, rc = _report("trusted_worker_source_unavailable"), 4
    print(canonical(view).decode("ascii"))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
