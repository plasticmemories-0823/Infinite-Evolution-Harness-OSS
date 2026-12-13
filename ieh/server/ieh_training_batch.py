"""Finite, owner-selected training evidence inbox. Stores digests and dispositions, never filenames or raw text."""
from __future__ import annotations

import fcntl
import os
from pathlib import Path
import secrets
import stat
from contextlib import contextmanager
from ieh_modes import State, ModeError
from ieh_support import IEHError, canonical, exact, issha, loads, read
from ieh_training import submit

JOURNAL = "ieh-training-batch.json"
LOCK = "ieh-training-batch.lock"
LIMIT = 16
SCHEMA = "ieh.training-local-batch.v1"
FINISHED = {"staged", "already_staged", "already_known", "rejected", "cancelled"}
DISPOSITIONS = FINISHED | {"pending", "evaluating"}
REJECTIONS = {
    "training_invalid_envelope", "training_attestation_invalid", "training_attestation_expired_or_invalid",
    "training_attestation_binding_mismatch", "training_signature_invalid", "training_provenance_not_registered",
    "training_profile_invalid", "training_calibration_recheck_failed", "training_holdout_rejected",
    "training_independent_holdout_rejected", "training_no_gain_over_current",
}


@contextmanager
def _lock(root):
    fd = os.open(root/LOCK,os.O_NOFOLLOW|os.O_RDWR|os.O_CREAT|os.O_CLOEXEC,0o600)
    try:
        meta=os.fstat(fd)
        if (not stat.S_ISREG(meta.st_mode) or meta.st_uid!=os.geteuid() or meta.st_nlink!=1
                or stat.S_IMODE(meta.st_mode)&0o077):
            raise IEHError("training_batch_state_invalid")
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise IEHError("training_batch_busy") from None
        yield
    finally:
        os.close(fd)


def _load(root):
    if not os.path.lexists(root/JOURNAL):
        return None
    data=loads(read(root/JOURNAL,8192,"training_batch_state_invalid",private=True),8192,"training_batch_state_invalid")
    if (not exact(data,"schema","jobs") or data["schema"]!=SCHEMA
            or type(data["jobs"]) is not list or not 1<=len(data["jobs"])<=LIMIT):
        raise IEHError("training_batch_state_invalid")
    seen=set()
    for job in data["jobs"]:
        if (not exact(job,"candidate_sha256","disposition","epoch") or not issha(job["candidate_sha256"])
                or job["candidate_sha256"] in seen or not isinstance(job["disposition"],str)
                or job["disposition"] not in DISPOSITIONS or type(job["epoch"]) is not int or job["epoch"] <0):
            raise IEHError("training_batch_state_invalid")
        seen.add(job["candidate_sha256"])
    return data


def _write(root, record):
    temp=root/(".ieh-training-queue-"+secrets.token_hex(12))
    try:
        fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,"wb") as output:
            output.write(canonical(record)); output.flush(); os.fsync(output.fileno())
        os.replace(temp,root/JOURNAL)
        fd=os.open(root,os.O_DIRECTORY|os.O_RDONLY|os.O_NOFOLLOW)
        try:os.fsync(fd)
        finally:os.close(fd)
    finally:
        temp.unlink(missing_ok=True)


def _summary(joblist, reason=None):
    jobs=joblist["jobs"]
    done=all(j["disposition"] in FINISHED for j in jobs)
    cancelled=sum(j["disposition"]=="cancelled" for j in jobs)
    result={"status":("cancelled" if cancelled else "complete") if done else ("waiting" if reason else "ready"),
            "jobs":[{"candidate_sha256":j["candidate_sha256"],"disposition":j["disposition"]} for j in jobs],
            "staged":sum(j["disposition"]=="staged" for j in jobs),
            "already_known":sum(j["disposition"]=="already_known" for j in jobs),
            "already_staged":sum(j["disposition"]=="already_staged" for j in jobs),
            "rejected":sum(j["disposition"]=="rejected" for j in jobs),
            "pending":sum(j["disposition"] not in FINISHED for j in jobs),
            "cancelled":cancelled,"remote_writes":0}
    if reason and not done: result["reason"]=reason
    return result


def create(state, digests):
    if (not isinstance(digests,(list,tuple)) or not 1<=len(digests)<=LIMIT or
            not all(issha(s) for s in digests) or len(set(digests))!=len(digests)):
        raise IEHError("training_batch_invalid_digests")
    with _lock(state.root):
        prior=_load(state.root)
        if prior and not all(j["disposition"] in FINISHED for j in prior["jobs"]):
            raise IEHError("training_batch_unfinished")
        record={"schema":SCHEMA,"jobs":[{"candidate_sha256":s,"disposition":"pending","epoch":0} for s in digests]}
        _write(state.root,record)
        return _summary(record)


def status(state):
    with _lock(state.root):
        record=_load(state.root)
        if record is None: return {"status":"not_planned","jobs":[],"remote_writes":0}
        current=_summary(record)
        if current["pending"]:
            window=state.status()["training"]
            if window["status"]!="running":
                return _summary(record,"training_window_not_running")
            for job in record["jobs"]:
                if (job["disposition"]=="evaluating" and job["epoch"]==window["epoch"]
                    and state.stored(job["candidate_sha256"]) is None):
                    return _summary(record,"uncertain_attempt_needs_new_training_window")
        return current


def abandon(state):
    # Revocation itself is always available via the independent training-stop state lock.
    with _lock(state.root):
        rec=_load(state.root)
        if rec is None: raise IEHError("training_batch_not_planned")
        if state.status()["training"]["status"]=="running":
            raise IEHError("training_stop_before_abandon")
        for job in rec["jobs"]:
            if job["disposition"] in FINISHED:
                continue
            if state.stored(job["candidate_sha256"]) is not None:
                job["disposition"]="staged" if job["disposition"]=="evaluating" else "already_staged"
            else:
                job["disposition"]="cancelled"
        _write(state.root,rec)
        return _summary(rec)


def run(state, one=False):
    with _lock(state.root):
        rec=_load(state.root)
        if rec is None: raise IEHError("training_batch_not_planned")
        for job in rec["jobs"]:
            if job["disposition"] in FINISHED: continue
            digest=job["candidate_sha256"]
            # The atomic acceptance journal is authoritative after a process dies, not this derivative summary.
            if state.stored(digest) is not None:
                job["disposition"]="staged" if job["disposition"]=="evaluating" else "already_staged"
                _write(state.root,rec)
                if one: break
                continue
            scope=state.status()["training"]
            if scope["status"]!="running":
                return _summary(rec,"training_window_not_running")
            if job["disposition"]=="evaluating" and job["epoch"]==scope["epoch"]:
                # Outcome was not durably recorded; never resubmit in the same grant after an uncertain exit.
                return _summary(rec,"uncertain_attempt_needs_new_training_window")
            try:
                read(state.root/("ieh-training-offer-"+digest+".json"),8192,"training_offer_missing",private=True)
            except IEHError:
                return _summary(rec,"training_offer_missing_or_unsafe")
            job.update(disposition="evaluating",epoch=scope["epoch"])
            _write(state.root,rec)
            try:
                submit(state,{},digest)
                job["disposition"]="staged"
            except IEHError as err:
                if err.code == "training_equivalent_behavior_already_staged":
                    job["disposition"]="already_known"
                elif err.code in REJECTIONS:
                    job["disposition"]="rejected"
                else:
                    return _summary(rec,"admission_unconfirmed")
            except (ModeError, OSError):
                return _summary(rec,"admission_unconfirmed")
            _write(state.root,rec)
            if one: break
        return _summary(rec)
