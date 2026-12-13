"""Data-only contribution export and pure reviewer for two registered IEH Training profiles."""
from __future__ import annotations

import os
from pathlib import Path
import re
import time
from types import SimpleNamespace

import ieh_training as calendar_signer
import ieh_training_grid_holdout as grid_witness
import ieh_training_grid_intake as grid_signer
import ieh_training_history as history
import ieh_training_provenance as calendar
import ieh_training_quality as calendar_witness
from ieh_modes import State
from ieh_support import ROOT, IEHError, canonical, exact, issha, loads, read, sha

FORMAT = "ieh.training.reproducible-contribution/v1"
POLICY = "ieh.training.contribution-review-policy/v1"
REVIEW = "ieh.training.contribution-review/v1"
KINDS = ("gregorian","grid")
AUDIENCES = ("local","public")
HEX32 = re.compile(r"[a-f0-9]{32}\Z")
SIG = re.compile(r"[a-f0-9]{128}\Z")
MAX_ARTIFACT = 16384
MAX_POLICY = 32768
NO_EFFECT = {"remote_writes":0,"network_used":False,"runtime_changed":False,
             "pr_created":False,"publication_authorized":False}
JUDGE_FILES = {
    "gregorian":("server/ieh_training_provenance.py","server/ieh_training_quality.py",
                 "server/ieh_training_frontier.py","server/ieh_training_history.py"),
    "grid":("server/ieh_training_grid_profile.py","server/ieh_training_grid_holdout.py",
            "server/ieh_training_grid_intake.py","config/ieh-training-grid-holdout.json"),
}


def provenance(kind):
    if kind=="gregorian":
        return {"id":calendar.SOURCE_ID,"revision":calendar.SOURCE["upstream_version"],
                "license":calendar.SOURCE["license"],"source_sha256":calendar.SOURCE_SHA,
                "content":"normalized_numeric_facts","distribution":"review_eligible_data_only"}
    card=grid_signer.source_card()
    return {"id":card["id"],"revision":card["revision"],"license":card["license"],
            "source_sha256":grid_signer._hash_source(),"content":"first_party_synthetic_parameters",
            "distribution":"local_only"}


def _judge(kind):
    if kind not in KINDS:
        raise IEHError("contribution_unknown_profile")
    try:
        hashes={path:sha(read(ROOT/path,160000,"contribution_judge_unavailable")) for path in JUDGE_FILES[kind]}
        if kind=="grid":
            grid_signer._check_witness()
            frozen=grid_witness.FROZEN_SHA256; domain=grid_witness.DOMAIN
        else:
            frozen=sha(canonical({"calibration":calendar.CALIBRATION,"control":calendar.CONTROL,
                                  "witness":calendar_witness.HOLDOUT,"domain":history.DOMAIN}))
            domain=history.DOMAIN
    except (IEHError,OSError,ValueError,RuntimeError):
        raise IEHError("contribution_judge_unavailable") from None
    return {"id":"ieh.local-contribution."+kind+".v1","sha256":sha(canonical(hashes)),
            "domain":domain,"frozen_holdout_sha256":frozen}


def _baseline(kind):
    return calendar.BASELINE if kind=="gregorian" else grid_witness.BASE


def _candidate(kind,p):
    try:
        typed=calendar.from_catalog() if kind=="gregorian" else grid_signer.sample()
        typed["profile"]=p
        return calendar.normalize(typed) if kind=="gregorian" else grid_signer._normalized(typed)
    except (IEHError,ValueError,TypeError,KeyError):
        raise IEHError("contribution_profile_invalid") from None


def _comparison(kind,prior,next_):
    if kind=="gregorian":
        f=history.compare(prior,next_)
        okay=(f["candidate_correct"]==f["cases"] and f["gained"]>0 and f["regressed"]==0 and not f["equivalent"])
        return {"cases":f["cases"],"prior_correct":f["prior_correct"],"candidate_correct":f["candidate_correct"],
                "gained":f["gained"],"regressed":f["regressed"],"equivalent":f["equivalent"],
                "prior_behavior_sha256":f["prior_behavior_sha256"],"candidate_behavior_sha256":f["candidate_behavior_sha256"],
                "pass":okay,"detail":{}}
    r=grid_signer._measure(prior,next_)
    return {**grid_signer._compact(r["holdout"]),"equivalent":r["equivalent"],
            "prior_behavior_sha256":r["prior_behavior_sha256"],"candidate_behavior_sha256":r["candidate_behavior_sha256"],
            "pass":grid_signer._verdict(r),
            "detail":{"public_calibration":grid_signer._compact(r["calibration"]),
                      "frozen_groups":{k:grid_signer._compact(v) for k,v in r["frozen_subset"].items()}}}


def _proof_fields(kind,wire):
    if (not exact(wire,"body","signature") or type(wire["signature"]) is not str or not SIG.fullmatch(wire["signature"])):
        raise IEHError("contribution_receipt_invalid")
    b=wire["body"]
    source_key="source_card_sha256" if kind=="gregorian" else "source_sha256"
    schema=calendar_signer.PAYLOAD if kind=="gregorian" else grid_signer.ATTESTATION
    if (not exact(b,"schema","candidate","candidate_sha256","receiver_id","release_sha256",source_key,
                  "calibration","issued","expires") or b["schema"]!=schema or not issha(b["candidate_sha256"])
            or not issha(b["release_sha256"]) or type(b["receiver_id"]) is not str or not HEX32.fullmatch(b["receiver_id"])
            or type(b["issued"]) is not int or type(b["expires"]) is not int
            or not (0<b["issued"]<=int(time.time()) and b["issued"]<b["expires"]<=b["issued"]+300)):
        raise IEHError("contribution_receipt_invalid")
    if b[source_key]!=provenance(kind)["source_sha256"]:
        raise IEHError("contribution_source_or_license_unregistered")
    c=b["candidate"]
    if type(c) is not dict or "profile" not in c:
        raise IEHError("contribution_profile_invalid")
    typed=_candidate(kind,c["profile"])
    if canonical(c)!=canonical(typed):
        raise IEHError("contribution_source_or_license_unregistered")
    if sha(canonical(typed))!=b["candidate_sha256"]:
        raise IEHError("contribution_receipt_digest_mismatch")
    return b


def _verify_signature(wire,public):
    _,verify,_,invalid=calendar_signer._crypto()
    try:
        verify.from_public_bytes(bytes.fromhex(public)).verify(bytes.fromhex(wire["signature"]),canonical(wire["body"]))
    except (invalid,ValueError,TypeError):
        raise IEHError("contribution_signature_invalid") from None


def _body(kind,wire,public_key_sha256):
    b=_proof_fields(kind,wire)
    p=b["candidate"]["profile"]
    old=_baseline(kind)
    measured=_comparison(kind,old,p)
    if not measured["pass"]:
        if measured["equivalent"]:
            raise IEHError("contribution_no_meaningful_change")
        raise IEHError("contribution_independent_gate_failed")
    if kind=="gregorian":
        cal=calendar.measure(p,calendar.CALIBRATION)
        hold=calendar.measure(p,calendar.CONTROL)
        second=calendar_witness.verify_gregorian(p)
        if not calendar.improved(cal) or not calendar.improved(hold) or second["pass_"] is not True:
            raise IEHError("contribution_independent_gate_failed")
        rest={k:second[k] for k in ("cases","baseline_correct","candidate_correct","regressions")}
        auxiliary={"fixed_holdout":hold,"independent_year_groups":rest}
    else:
        cal=grid_signer._cal(p)
        auxiliary=measured["detail"]
    if canonical(cal)!=canonical(b["calibration"]):
        raise IEHError("contribution_receipt_calibration_mismatch")
    cm={k:measured[k] for k in ("cases","prior_correct","candidate_correct","gained","regressed")}
    return {"profile":kind,"provenance":provenance(kind),"judge":_judge(kind),
            "baseline":{"parameters":old,"behavior_sha256":measured["prior_behavior_sha256"]},
            "receipt":wire,"receipt_sha256":sha(canonical(wire)),"attestor_sha256":public_key_sha256,
            "evidence":{"public_calibration":cal,"domain_comparison":cm,"independent_detail":auxiliary},
            "meaningful_change":{"candidate_sha256":b["candidate_sha256"],
                                 "behavior_sha256":measured["candidate_behavior_sha256"],
                                 "fields":sorted(k for k in p if k!="schema" and p[k]!=old[k]),
                                 "decision":"strict_gain_zero_regressions"}}


def _private_snapshot(folder,digest):
    # This takes a read of one atomically replaced file, not the mutating mode lock/settle path.
    flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC
    fd=os.open(folder,flags)
    try:
        meta=os.fstat(fd)
        if meta.st_uid!=os.geteuid() or meta.st_mode&0o077:
            raise IEHError("contribution_private_state_required")
        data=State._read(fd)
        saved=data["accepted"].get(digest)
        if type(saved) is not dict:
            raise IEHError("contribution_not_locally_staged")
        return saved
    finally:
        os.close(fd)


def _from_state(kind,path,digest):
    if kind not in KINDS or not issha(digest):
        raise IEHError("contribution_unknown_profile_or_receipt")
    p=Path(path).absolute()
    if kind=="gregorian":
        known=calendar_signer._receiver(SimpleNamespace(root=p),require_current=False)
        row=_private_snapshot(p,digest)
        wire=history.canonical_envelope(row,digest,known)
        auth=next((a for a in [known["authority"],*known.get("previous_authorities",[])]
                   if a["build_sha256"]==wire["body"]["release_sha256"] and
                   sha(bytes.fromhex(a["public_key"]))==row["authority_key_sha256"]),None)
        if auth is None:
            raise IEHError("contribution_receipt_anchor_missing")
    else:
        p=grid_signer._root(p)
        known=grid_signer._trust(p,current=False)
        row=_private_snapshot(p/grid_signer.STATE_DIR,digest)
        wire=grid_signer._reconstruct(row,digest,known)
        auth=known["authority"]
    _proof_fields(kind,wire)
    _verify_signature(wire,auth["public_key"])
    return wire,auth["public_key"]


def anchor(kind,path,digest):
    wire,key=_from_state(kind,path,digest)
    b=wire["body"]
    return {"profile":kind,"receiver_id":b["receiver_id"],"release_sha256":b["release_sha256"],
            "public_key":key,"judge_sha256":_judge(kind)["sha256"],"status":"active"}


def export(kind,path,digest):
    wire,key=_from_state(kind,path,digest)
    body=_body(kind,wire,sha(bytes.fromhex(key)))
    return {"schema":FORMAT,"body":body,"contribution_sha256":sha(canonical(body))}


def policy_template(audience):
    if audience not in AUDIENCES:
        raise IEHError("contribution_policy_invalid")
    return {"schema":POLICY,"audience":audience,"anchors":[],"revoked_receipts":[],"known":[]}


def _policy(raw):
    d=loads(raw,MAX_POLICY,"contribution_policy_invalid")
    if (not exact(d,"schema","audience","anchors","revoked_receipts","known")
            or d["schema"]!=POLICY or d["audience"] not in AUDIENCES
            or any(type(d[k]) is not list or len(d[k])>32 for k in ("anchors","revoked_receipts","known"))):
        raise IEHError("contribution_policy_invalid")
    selections=set()
    for a in d["anchors"]:
        if (not exact(a,"profile","receiver_id","release_sha256","public_key","judge_sha256","status")
                or a["profile"] not in KINDS or a["status"] not in ("active","revoked")
                or type(a["receiver_id"]) is not str or not HEX32.fullmatch(a["receiver_id"])
                or not all(issha(a[k]) for k in ("release_sha256","public_key","judge_sha256"))):
            raise IEHError("contribution_policy_invalid")
        key=(a["profile"],a["receiver_id"],a["release_sha256"])
        if key in selections:
            raise IEHError("contribution_policy_ambiguous_anchor")
        selections.add(key)
    revoked=d["revoked_receipts"]
    if not all(issha(h) for h in revoked) or len(set(revoked))!=len(revoked):
        raise IEHError("contribution_policy_invalid")
    seen=set()
    for k in d["known"]:
        if (not exact(k,"profile","candidate_sha256","behavior_sha256","judge_sha256","parameters")
                or k["profile"] not in KINDS or not all(issha(k[f]) for f in ("candidate_sha256","behavior_sha256","judge_sha256"))):
            raise IEHError("contribution_policy_invalid")
        kind=k["profile"]
        judged=_comparison(kind,_baseline(kind),k["parameters"])
        if (not judged["pass"] or k["behavior_sha256"]!=judged["candidate_behavior_sha256"]
                or k["judge_sha256"]!=_judge(kind)["sha256"] or
                k["candidate_sha256"]!=sha(canonical(_candidate(kind,k["parameters"])))):
            raise IEHError("contribution_policy_known_invalid")
        binding=(kind,k["candidate_sha256"])
        if binding in seen:
            raise IEHError("contribution_policy_known_invalid")
        seen.add(binding)
    return d


def _artifact(raw):
    v=loads(raw,MAX_ARTIFACT,"contribution_artifact_invalid")
    if (not exact(v,"schema","body","contribution_sha256") or v["schema"]!=FORMAT
            or not issha(v["contribution_sha256"]) or v["contribution_sha256"]!=sha(canonical(v["body"]))
            or raw not in (canonical(v),canonical(v)+b"\n")):
        raise IEHError("contribution_artifact_not_canonical")
    b=v["body"]
    if (not exact(b,"profile","provenance","judge","baseline","receipt","receipt_sha256","attestor_sha256",
                  "evidence","meaningful_change") or b["profile"] not in KINDS or not issha(b["receipt_sha256"])
            or b["receipt_sha256"]!=sha(canonical(b["receipt"])) or not issha(b["attestor_sha256"])):
        raise IEHError("contribution_artifact_invalid")
    return v,b


def review(artifact_path, policy_path):
    policy=_policy(read(policy_path,MAX_POLICY,"contribution_private_policy_required",private=True))
    return _review_using_policy(read(artifact_path,MAX_ARTIFACT,"contribution_artifact_invalid"),policy)


def review_bytes(artifact_bytes, policy_bytes):
    return _review_using_policy(artifact_bytes,_policy(policy_bytes))


def _review_using_policy(artifact_bytes,policy):
    v,inside=_artifact(artifact_bytes)
    kind=inside["profile"]
    if canonical(inside["provenance"])!=canonical(provenance(kind)):
        raise IEHError("contribution_source_or_license_unregistered")
    if policy["audience"]=="public" and (kind!="gregorian" or inside["provenance"]["license"]!="PSF-2.0"):
        raise IEHError("contribution_license_local_only")
    judge=_judge(kind)
    if canonical(inside["judge"])!=canonical(judge):
        raise IEHError("contribution_unknown_judge")
    wire=inside["receipt"]
    b=_proof_fields(kind,wire)
    a=next((a for a in policy["anchors"] if (kind,b["receiver_id"],b["release_sha256"])==
                        (a["profile"],a["receiver_id"],a["release_sha256"])),None)
    if a is None:
        raise IEHError("contribution_anchor_not_trusted")
    if a["status"]=="revoked" or inside["receipt_sha256"] in policy["revoked_receipts"]:
        raise IEHError("contribution_trust_revoked")
    if a["judge_sha256"]!=judge["sha256"]:
        raise IEHError("contribution_unknown_judge")
    digest=sha(bytes.fromhex(a["public_key"]))
    if digest!=inside["attestor_sha256"]:
        raise IEHError("contribution_attestor_mismatch")
    _verify_signature(wire,a["public_key"])
    fresh=_body(kind,wire,digest)
    if canonical(fresh)!=canonical(inside):
        raise IEHError("contribution_evidence_mismatch")
    fingerprint=fresh["meaningful_change"]["behavior_sha256"]
    p=b["candidate"]["profile"]
    known=[x for x in policy["known"] if x["profile"]==kind]
    if any(x["candidate_sha256"]==b["candidate_sha256"] for x in known):
        raise IEHError("contribution_duplicate_candidate")
    if any(x["behavior_sha256"]==fingerprint for x in known):
        raise IEHError("contribution_equivalent_behavior")
    if any(not _comparison(kind,k["parameters"],p)["pass"] for k in known):
        raise IEHError("contribution_no_gain_over_accepted")
    keep={"profile":kind,"candidate_sha256":b["candidate_sha256"],"behavior_sha256":fingerprint,
          "judge_sha256":judge["sha256"],"parameters":p}
    return {"schema":REVIEW,"verdict":"eligible_data_only","audience":policy["audience"],
            "contribution_sha256":v["contribution_sha256"],"receipt_sha256":inside["receipt_sha256"],
            "known_record":keep,"compared_existing_records":len(known),**NO_EFFECT}
