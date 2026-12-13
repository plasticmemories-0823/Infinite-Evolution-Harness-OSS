"""Signed first-party numeric card-grid contributions, staged locally only."""
from __future__ import annotations

import os
from pathlib import Path
import re
import secrets
import time

import ieh_training_grid_holdout as witness
import ieh_training_grid_profile as profile
from ieh_modes import ModeError, State, Ticket
from ieh_support import ROOT, IEHError, canonical, exact, issha, loads, read, sha
from ieh_training import _crypto, _new, inspect_private_dir
from ieh_training_history import admission_lock

CONTRIBUTION = "ieh.training.card-grid-contribution/v1"
AUTHORITY = "ieh.training.card-grid-authority/v1"
RECEIVER = "ieh.training.card-grid-receiver/v1"
ATTESTATION = "ieh.training.card-grid-attestation/v1"
AUTH_FILE = "ieh-grid-authority.json"
KEY_FILE = "ieh-grid-local-key"
TRUST_FILE = "ieh-grid-receiver.json"
STATE_DIR = "ieh-grid-intake-state-v1"
LOCAL_LICENSE = "LicenseRef-IEH-FirstParty-Local-Only"
MAX_AGE = 300
HEX32 = re.compile(r"[0-9a-f]{32}\Z")
SIG = re.compile(r"[0-9a-f]{128}\Z")
FIELDS = ("min_card", "gutter", "padding", "max_columns")
CORE = ("bin/ieh-training-grid-intake", "server/ieh_training_grid_intake.py",
        "server/ieh_training_grid_intake_cli.py", "server/ieh_training_grid_profile.py",
        "server/ieh_training_grid_holdout.py", "config/ieh-training-grid-holdout.json",
        "server/ieh_training.py", "server/ieh_training_history.py", "server/ieh_modes.py",
        "server/ieh_support.py")


def source_card():
    return {"id": profile.SOURCE, "revision": "first-party-v1", "license": LOCAL_LICENSE,
            "registry_sha256": sha(canonical(profile.registry())), "frozen_holdout_sha256": witness.FROZEN_SHA256,
            "data_origin": "first_party_synthetic_parameters", "publication_authorized": False}


def _hash_source():
    return sha(canonical(source_card()))


def _check_witness():
    try:
        groups = witness.frozen()
        if {k: len(v) for k,v in groups.items()} != {"mobile":139,"tablet":159,"desktop":173,
                                                      "out_of_domain_diagnostic":25}:
            raise ValueError
    except (OSError, ValueError, TypeError, KeyError):
        raise IEHError("grid_frozen_holdout_unavailable") from None


def _build():
    _check_witness()
    return sha(canonical({path: sha(read(ROOT / path, 150_000, "grid_release_unavailable"))
                           for path in CORE}))


def sample():
    return {"schema": CONTRIBUTION, "source": source_card(), "profile": profile.Profile(*profile.SAMPLES["improved"]).as_data()}


def _normalized(obj):
    if (not exact(obj,"schema","source","profile") or obj["schema"]!=CONTRIBUTION
            or canonical(obj["source"])!=canonical(source_card())):
        raise IEHError("grid_source_not_registered")
    try:
        p=profile._profile(obj["profile"])
        witness.values(obj["profile"])
    except (IEHError,ValueError):
        raise IEHError("grid_profile_invalid") from None
    return {"schema":CONTRIBUTION,"source":source_card(),"profile":p.as_data()}


def _cal(p):
    old=profile.Profile(*profile.SAMPLES["baseline"])
    after=profile._profile(p)
    m=profile._metrics(old,after,profile.CALIBRATION)
    return {k:m[k] for k in ("cases","baseline_correct","candidate_correct","regressions")}


def _root(path, create=False):
    path=Path(path).absolute()
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    inspect_private_dir(path)
    # Explicitly reject a feature directory already used by Gregorian or a Goal.
    # Learn about only these literal filenames; do not read other profiles' state.
    if any(os.path.lexists(path/name) for name in ("ieh-training-receiver.json","ieh-modes.json",
                                                   "ieh-training-local-key","ieh-grid-local-key")):
        raise IEHError("grid_dedicated_state_required")
    return path


def _scope(path):
    root=_root(path)
    child=root/STATE_DIR
    inspect_private_dir(child)
    return root,State(child)


def _public(raw,current=True):
    r=loads(raw,2048,"grid_authority_invalid")
    if (not exact(r,"schema","build_sha256","public_key") or r["schema"]!=AUTHORITY
            or not issha(r["build_sha256"]) or not issha(r["public_key"])):
        raise IEHError("grid_authority_invalid")
    if current and r["build_sha256"]!=_build():
        raise IEHError("grid_release_pin_mismatch")
    return r


def authority_init(path):
    pinned=_build()
    private,_,enc,_=_crypto()
    path=Path(path).absolute()
    path.mkdir(mode=0o700,parents=False,exist_ok=False)
    k=private.generate()
    p={"schema":AUTHORITY,"build_sha256":pinned,
       "public_key":k.public_key().public_bytes(enc.Encoding.Raw,enc.PublicFormat.Raw).hex()}
    _new(path/KEY_FILE,k.private_bytes(enc.Encoding.Raw,enc.PrivateFormat.Raw,enc.NoEncryption()))
    _new(path/AUTH_FILE,canonical(p))
    return {"status":"local_grid_authority_created","build_sha256":pinned,
            "public_key_sha256":sha(bytes.fromhex(p["public_key"])),"network_used":False}


def _trust(root,current=True):
    r=loads(read(root/TRUST_FILE,4096,"grid_receiver_not_pinned",private=True),4096,"grid_receiver_not_pinned")
    if (not exact(r,"schema","receiver_id","authority") or r["schema"]!=RECEIVER
            or type(r["receiver_id"]) is not str or not HEX32.fullmatch(r["receiver_id"])):
        raise IEHError("grid_receiver_not_pinned")
    _public(canonical(r["authority"]),current)
    return r


def trust_local(path,public_record):
    authority=_public(read(public_record,2048,"grid_authority_invalid"))
    base=_root(path,create=True)
    if not os.path.lexists(base/TRUST_FILE) and set(os.listdir(base))-{STATE_DIR}:
        raise IEHError("grid_dedicated_state_required")
    # Creation/pin are both explicit. Existing same trust is idempotent and never signs.
    state=State(base/STATE_DIR)
    with admission_lock(state):
        obj={"schema":RECEIVER,"receiver_id":secrets.token_hex(16),"authority":authority}
        try:
            _new(base/TRUST_FILE,canonical(obj))
        except FileExistsError:
            obj=_trust(base)
            if obj["authority"]!=authority:
                raise IEHError("grid_authority_already_pinned")
    return {"receiver_id":obj["receiver_id"],"build_sha256":authority["build_sha256"],
            "scope":"grid_local_only","training_started":False,"network_used":False}


def start(path,attempts,seconds):
    root,state=_scope(path)
    _trust(root)
    return {**state.start_training(attempts,seconds),"scope":"grid_local_only","network_used":False}


def stop(path):
    root,state=_scope(path)
    _trust(root,current=False)
    return {**state.stop_training(),"scope":"grid_local_only","network_used":False}


def status(path):
    if not os.path.lexists(Path(path)/TRUST_FILE):
        return {"status":"off","attempts":0,"staged":0,"scope":"grid_local_only","network_used":False}
    root,state=_scope(path)
    trust=_trust(root,current=False)
    info=state.status()["training"]
    with state._locked() as (db,_):
        count=len(db["accepted"])
    try:
        build_current=_build()==trust["authority"]["build_sha256"]
    except IEHError:
        build_current=False
    return {**info,"scope":"grid_local_only","staged":count,"current_release_pinned":build_current,
            "network_used":False}


def sign(authority_path,receiver_id,candidate):
    obj=_normalized(candidate)
    score=_cal(obj["profile"])
    if score["candidate_correct"]!=4 or score["regressions"]!=0 or score["candidate_correct"]<=score["baseline_correct"]:
        raise IEHError("grid_public_calibration_failed")
    if type(receiver_id) is not str or not HEX32.fullmatch(receiver_id):
        raise IEHError("grid_receiver_invalid")
    home=Path(authority_path).absolute()
    inspect_private_dir(home)
    public=_public(read(home/AUTH_FILE,2048,"grid_authority_invalid",private=True))
    priv,_,enc,_=_crypto()
    raw=read(home/KEY_FILE,32,"grid_signing_key_unavailable",private=True)
    if len(raw)!=32:
        raise IEHError("grid_signing_key_unavailable")
    signer=priv.from_private_bytes(raw)
    if signer.public_key().public_bytes(enc.Encoding.Raw,enc.PublicFormat.Raw).hex()!=public["public_key"]:
        raise IEHError("grid_signing_key_unavailable")
    now=int(time.time())
    body={"schema":ATTESTATION,"candidate":obj,"candidate_sha256":sha(canonical(obj)),
          "receiver_id":receiver_id,"release_sha256":public["build_sha256"],
          "source_sha256":_hash_source(),"calibration":score,"issued":now,"expires":now+MAX_AGE}
    return {"body":body,"signature":signer.sign(canonical(body)).hex()}


def _window(body, active):
    issued,expires=body["issued"],body["expires"]
    return (type(issued) is int and type(expires) is int and 0<issued<expires<=issued+MAX_AGE
            and (not active or issued<=int(time.time())<expires))


def _authenticate(envelope,trust,active=True):
    if (not exact(envelope,"body","signature") or type(envelope["signature"]) is not str
            or not SIG.fullmatch(envelope["signature"])):
        raise IEHError("grid_attestation_invalid")
    body=envelope["body"]
    if (not exact(body,"schema","candidate","candidate_sha256","receiver_id","release_sha256",
                  "source_sha256","calibration","issued","expires") or body["schema"]!=ATTESTATION
            or not _window(body,active)):
        raise IEHError("grid_attestation_expired_or_invalid")
    expected=trust["authority"]
    if (body["receiver_id"]!=trust["receiver_id"] or body["release_sha256"]!=expected["build_sha256"]
            or body["source_sha256"]!=_hash_source()):
        raise IEHError("grid_attestation_scope_mismatch")
    _,verifier,_,invalid=_crypto()
    try:
        verifier.from_public_bytes(bytes.fromhex(expected["public_key"])).verify(
            bytes.fromhex(envelope["signature"]),canonical(body))
    except (invalid,ValueError):
        raise IEHError("grid_signature_invalid") from None
    candidate=_normalized(body["candidate"])
    if body["candidate_sha256"]!=sha(canonical(candidate)):
        raise IEHError("grid_attestation_candidate_mismatch")
    cal=_cal(candidate["profile"])
    if (canonical(body["calibration"])!=canonical(cal) or cal["candidate_correct"]!=4
            or cal["regressions"]!=0 or cal["candidate_correct"]<=cal["baseline_correct"]):
        raise IEHError("grid_public_calibration_failed")
    return body


def _compact(w):
    fields=("cases","prior_correct","candidate_correct","gained","regressed","invalid_geometry")
    return {n:w[n] for n in fields}


def _measure(old,proposed):
    try:
        r=witness.verify(old,proposed)
    except (ValueError,OSError,TypeError,RuntimeError,KeyError):
        raise IEHError("grid_frozen_holdout_unavailable") from None
    if (r["domain"]!=witness.DOMAIN or r["frozen_sha256"]!=witness.FROZEN_SHA256
            or r["holdout"]["cases"]!=5401 or r["calibration"]["cases"]!=4
            or not issha(r["candidate_behavior_sha256"]) or not issha(r["prior_behavior_sha256"])
            or {k:m["cases"] for k,m in r["frozen_subset"].items()}!={"mobile":139,"tablet":159,"desktop":173}):
        raise IEHError("grid_frozen_holdout_unavailable")
    return r


def _verdict(w):
    return (w["pass_"] is True and not w["equivalent"] and w["verdict"]=="pass"
            and all(m["candidate_correct"]==m["cases"] and not m["regressed"] and not m["invalid_geometry"]
                    for m in [w["holdout"],w["calibration"],*w["frozen_subset"].values()])
            and w["holdout"]["gained"]>0)


def _reconstruct(entry,digest,anchor):
    try:
        if (entry["verdict"]!="grid_staged" or entry["candidate_sha256"]!=digest
                or entry["source_sha256"]!=_hash_source() or not exact(entry["profile"],*FIELDS)):
            raise ValueError
        obj=sample()
        obj["profile"].update(entry["profile"])
        body={"schema":ATTESTATION,"candidate":obj,"candidate_sha256":digest,"receiver_id":entry["receiver_id"],
              "release_sha256":entry["build_sha256"],"source_sha256":entry["source_sha256"],
              "calibration":entry["public_calibration"],"issued":entry["issued"],"expires":entry["expires"]}
        if entry["attested_sha256"]!=sha(canonical(body)):
            raise ValueError
        proof={"body":body,"signature":"".join(entry["signature_parts"])}
        _authenticate(proof,anchor,active=False)
        return proof
    except (IEHError, ValueError, KeyError, TypeError):
        raise IEHError("grid_prior_receipt_unverifiable") from None


def _history(state,trust):
    with state._locked() as (db,_):
        rows=list(db["accepted"].items())
    result=[]
    for digest,row in rows:
        proof=_reconstruct(row,digest,trust)
        old=proof["body"]["candidate"]["profile"]
        # The signature covers public calibration, not the old receiver's evaluation. Recompute before setting a baseline.
        measured=_measure(witness.BASE,old)
        if (not _verdict(measured) or row.get("behavior_sha256")!=measured["candidate_behavior_sha256"]
                or row.get("frozen_holdout_sha256")!=witness.FROZEN_SHA256):
            raise IEHError("grid_prior_receipt_unverifiable")
        result.append((digest,old))
    return result


def _claim(state,digest,epoch):
    # Fence a Stop followed by Start even if it happened before an evaluated contribution got a ticket.
    # The checked grant and allocation use the same atomic mode-state lock; a new grant is not charged.
    with state._locked() as (db,_):
        t=db["training"]
        if t["epoch"]!=epoch or t["status"]!="running":
            raise IEHError("grid_training_window_changed")
        if (t["attempts"]>=t["max_attempts"] or digest in db["accepted"] or digest in t["pending"].values()
                or len(db["accepted"])>=128):
            raise IEHError("grid_training_unavailable")
        nonce=secrets.token_hex(16)
        t["attempts"]+=1
        t["pending"][nonce]=digest
        return Ticket(epoch,nonce,digest)


def _abort(state,ticket):
    try:
        state.abort(ticket,"evidence_rejected")
    except ModeError:
        pass  # Revocation or expiry wins.


def receive(path,envelope_path):
    root,state=_scope(path)
    with admission_lock(state):
        anchor=_trust(root)
        running=state.status()["training"]
        if running["status"]!="running":
            raise IEHError("grid_training_disabled_or_exhausted")
        epoch=running["epoch"]
        raw=read(envelope_path,8192,"grid_attestation_invalid")
        try:
            wire=loads(raw,8192,"grid_attestation_invalid")
            body=_authenticate(wire,anchor)
        except (IEHError,TypeError,KeyError,ValueError):
            _abort(state,_claim(state,sha(raw),epoch))
            raise
        exact_id=body["candidate_sha256"]
        if state.stored(exact_id) is not None:
            raise IEHError("grid_candidate_already_staged")
        new=body["candidate"]["profile"]
        history=_history(state,anchor)
        choices=[]
        for digest,previous in [(None,witness.BASE),*history]:
            last=_measure(previous,new)
            if last["equivalent"]:
                reason="grid_behavior_already_staged" if digest else "grid_no_gain_over_baseline"
                raise IEHError(reason)
            choices.append((digest,last))
        before_digest,best=max(choices,key=lambda p:p[1]["holdout"]["prior_correct"])
        ticket=_claim(state,exact_id,epoch)
        try:
            if any(r["holdout"]["regressed"] or r["calibration"]["regressed"] for _,r in choices):
                raise IEHError("grid_holdout_regression")
            if not all(_verdict(r) for _,r in choices):
                raise IEHError("grid_no_strict_independent_gain")
            sig=wire["signature"]
            learned={"verdict":"grid_staged","scope":"grid_local_only","candidate_sha256":exact_id,
                "profile":{k:new[k] for k in FIELDS},"receiver_id":body["receiver_id"],
                "source_sha256":body["source_sha256"],"source_id":profile.SOURCE,"source_license":LOCAL_LICENSE,
                "build_sha256":body["release_sha256"],"frozen_holdout_sha256":witness.FROZEN_SHA256,
                "domain":witness.DOMAIN,"behavior_sha256":best["candidate_behavior_sha256"],
                "incumbent_sha256":before_digest,"prior_behavior_sha256":best["prior_behavior_sha256"],
                "public_calibration":body["calibration"],"holdout":_compact(best["holdout"]),
                "frozen_groups":{k:_compact(m) for k,m in best["frozen_subset"].items()},
                "issued":body["issued"],"expires":body["expires"],"attested_sha256":sha(canonical(body)),
                "signature_parts":[sig[:64],sig[64:]],"network_used":False,"runtime_changed":False,"git_pr_created":False}
            state.check(ticket)
            if not _window(body,True) or _build()!=body["release_sha256"]:
                raise IEHError("grid_attestation_expired_or_changed")
            return state.finish(ticket,learned)
        except (IEHError,ModeError,ValueError,OSError,RuntimeError):
            _abort(state,ticket)
            raise


def read_staged(path,digest,should_export=False):
    if not issha(digest):
        raise IEHError("grid_candidate_sha_invalid")
    root,state=_scope(path)
    anchor=_trust(root,current=False)
    entry=state.stored(digest)
    if entry is None:
        raise IEHError("grid_candidate_not_staged")
    proof=_reconstruct(entry,digest,anchor)
    return proof if should_export else entry
