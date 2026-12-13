"""Finite Gregorian behavior frontier. Existing receipt bytes are never rewritten by audit or migration."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import os
import secrets
import stat
import time

from ieh_support import IEHError, canonical, exact, issha, sha
from ieh_training_provenance import BASELINE, SOURCE, SOURCE_ID, SOURCE_SHA, from_catalog, normalize

DOMAIN = "ieh.gregorian.years-1-9999.v1"


@contextmanager
def admission_lock(state):
    fd=os.open(state.root/"ieh-training-admission.lock",os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
    try:
        info=os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_nlink!=1
                or stat.S_IMODE(info.st_mode)&0o077):
            raise IEHError("training_private_lock_invalid")
        deadline=time.monotonic()+2.0
        while True:
            try:
                fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic()>=deadline:
                    raise IEHError("training_admission_busy") from None
                time.sleep(0.015)
        yield
    finally: os.close(fd)


def canonical_envelope(entry, digest, reg):
    from ieh_training import PAYLOAD, SIG, _crypto
    try:
        if (entry.get("verdict")!="local_staged" or entry["scope"]!="data_only" or entry["candidate_sha256"]!=digest
                or entry["source_id"]!=SOURCE_ID or entry["source_license"]!=SOURCE["license"]
                or entry["source_card_sha256"]!=SOURCE_SHA or entry["receiver_id"]!=reg["receiver_id"]
                or not exact(entry["profile"],"every","except","restore")):
            raise ValueError
        author=next((a for a in [reg["authority"],*reg.get("previous_authorities",[])]
                     if a["build_sha256"]==entry["build_sha256"]
                     and sha(bytes.fromhex(a["public_key"]))==entry["authority_key_sha256"]),None)
        if author is None:
            raise ValueError
        obj=from_catalog()
        obj["profile"].update(entry["profile"])
        normalize(obj)
        b={"schema":PAYLOAD,"receiver_id":reg["receiver_id"],"release_sha256":entry["build_sha256"],
           "source_card_sha256":SOURCE_SHA,"candidate":obj,"candidate_sha256":digest,
           "calibration":entry["calibration"],"issued":entry["issued"],"expires":entry["expires"]}
        if sha(canonical(obj))!=digest or sha(canonical(b))!=entry["attested_sha256"]:
            raise ValueError
        sig="".join(entry["signature_parts"])
        if not SIG.fullmatch(sig): raise ValueError
        _, verify, _, invalid=_crypto()
        try: verify.from_public_bytes(bytes.fromhex(author["public_key"])).verify(bytes.fromhex(sig),canonical(b))
        except invalid: raise ValueError from None
    except (KeyError, TypeError, ValueError, IEHError):
        raise IEHError("training_history_unverifiable") from None
    # Historical issuance may have expired; past admission is never permission to submit now.
    return {"body":b,"signature":sig}


def accepted_legacy_and_new(state, reg):
    # Shared mode store owns transactions. This read uses its normal private lock; no lower-level file parsing.
    with state._locked() as (db,_):
        rows=list(db["accepted"].items())
    if len(rows)>128: raise IEHError("training_history_unverifiable")
    known=[]
    for digest,entry in rows:
        if not isinstance(entry,dict): raise IEHError("training_history_unverifiable")
        if entry.get("verdict")!="local_staged" and entry.get("source_id")!=SOURCE_ID:
            continue  # Existing, unrelated non-Training Goal receipts are out of scope.
        envelope=canonical_envelope(entry,digest,reg)
        known.append(envelope["body"]["candidate"]["profile"])
    return known


def compare(old, candidate):
    try:
        from ieh_training_frontier import compare_profiles
        out=compare_profiles(old,candidate)
    except (ImportError, ValueError, TypeError):
        raise IEHError("training_behavior_gate_unavailable") from None
    names=("prior_correct","candidate_correct","gained","regressed")
    if (not isinstance(out,dict) or out.get("cases")!=9999 or out.get("domain")!=DOMAIN
            or type(out.get("equivalent")) is not bool or
            not all(type(out.get(n)) is int and 0<=out[n]<=9999 for n in names)
            or not issha(out.get("candidate_behavior_sha256")) or not issha(out.get("prior_behavior_sha256"))
            or out["equivalent"]!=(out["prior_behavior_sha256"]==out["candidate_behavior_sha256"])
            or out["equivalent"]!=(out["gained"]==out["regressed"]==0)
            or out["candidate_correct"]-out["prior_correct"]!=out["gained"]-out["regressed"]):
        raise IEHError("training_behavior_gate_unavailable")
    return out


def assess(state, reg, candidate):
    return score_against(accepted_legacy_and_new(state, reg), candidate)


def score_against(known, candidate):
    """Policy calculation only. The admission entry supplies verified, locally retained profiles only."""
    base=compare(BASELINE,candidate)
    outcomes=[compare(old,candidate) for old in known]
    if any(r["equivalent"] for r in outcomes):
        raise IEHError("training_equivalent_behavior_already_staged")
    if known and any(r["regressed"] or not r["gained"] for r in [base,*outcomes]):
        raise IEHError("training_no_gain_over_current")
    best=max([base,*outcomes],key=lambda r:r["prior_correct"])
    return {"domain":DOMAIN,"cases":9999,"prior_receipts":len(known),
            "prior_unique_behaviors":len({r["prior_behavior_sha256"] for r in outcomes}),
            "prior_best_correct":best["prior_correct"],"candidate_correct":best["candidate_correct"],
            "gained_vs_best":best["gained"],"regressed_vs_best":best["regressed"],
            "behavior_sha256":best["candidate_behavior_sha256"],
            "strict_improvement":all(r["gained"]>0 and r["regressed"]==0 for r in [base,*outcomes])}


def audit(state):
    from ieh_training import _receiver, build_id
    with admission_lock(state):
        reg=_receiver(state,require_current=False)
        known=accepted_legacy_and_new(state,reg)
        approx=[compare(BASELINE,x) for x in known]
        base=compare(BASELINE,BASELINE)["prior_correct"]
        return {"domain":DOMAIN,"cases":9999,"retained_receipts":len(known),
                "unique_behaviors":len({x["candidate_behavior_sha256"] for x in approx}),
                "baseline_correct":base,"best_correct":max([base,*[r["candidate_correct"] for r in approx]]),
                "pinned_release":reg["authority"]["build_sha256"],
                "current_release_approved":reg["authority"]["build_sha256"]==build_id(),
                "previous_authorities":len(reg.get("previous_authorities",[]))}


def migrate(state, old_sha, public_path):
    from ieh_training import TRUST_FILE, _public, _receiver, build_id
    from ieh_training_batch import status as batch_status
    from ieh_support import read
    if not issha(old_sha): raise IEHError("training_previous_release_required")
    with admission_lock(state):
        reg=_receiver(state,require_current=False)
        if reg["authority"]["build_sha256"]!=old_sha or old_sha==build_id():
            raise IEHError("training_previous_release_mismatch")
        if batch_status(state).get("pending",0):
            raise IEHError("training_retire_old_batch_before_migration")
        new=_public(read(public_path,2048,"training_authority_invalid"))
        history=[*reg.get("previous_authorities",[]),reg["authority"]]
        if len(history)>8 or any(p["build_sha256"]==new["build_sha256"] or p["public_key"]==new["public_key"] for p in history):
            raise IEHError("training_migration_anchor_conflict_or_limit")
        known=accepted_legacy_and_new(state,reg)  # all original evidence must verify under its own retained anchor.
        changed={"schema":"ieh.training.receiver/v2","receiver_id":reg["receiver_id"],
                 "authority":new,"previous_authorities":history}
        tmp=state.root/(".ieh-training-repin-"+secrets.token_hex(16))
        # Hold the same authoritative state lock across final stopped check and atomic trust transition.
        with state._locked() as (db,_):
            if db["training"]["status"]=="running" or db["training"]["pending"]:
                raise IEHError("training_stop_before_release_migration")
            try:
                fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
                with os.fdopen(fd,"wb") as stream:
                    stream.write(canonical(changed));stream.flush();os.fsync(stream.fileno())
                os.replace(tmp,state.root/TRUST_FILE)
                fd=os.open(state.root,os.O_DIRECTORY|os.O_RDONLY|os.O_NOFOLLOW)
                try: os.fsync(fd)
                finally: os.close(fd)
            finally: tmp.unlink(missing_ok=True)
        return {"status":"pinned_new_local_release","receiver_id":reg["receiver_id"],"retained_receipts":len(known),
                "new_release":new["build_sha256"],"old_release":old_sha,"training_restarted":False,"remote_writes":0}
