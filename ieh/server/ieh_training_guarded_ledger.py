"""Guarded local ledger with a deliberately simulated, separately stored offline witness."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import secrets
import stat
import time

import ieh_training as signer
import ieh_training_contribution as gate
import ieh_training_contribution_ledger as base
import ieh_training_ledger_policy as policy
from ieh_support import IEHError, canonical, exact, loads, read, sha, small

DB = "ieh-guarded-contribution-ledger.sqlite3"
VERSION = 2
LOCK = "ieh-guarded-witness.lock"
BINDING = "ieh-guarded-witness-binding.json"
HISTORY = "ieh-guarded-witness-head.json"
MARK = "ieh-guarded-witness-watermark.json"
BINDING_SCHEMA = "ieh.training.witness.binding/v1"
HISTORY_SCHEMA = "ieh.training.witness.head/v1"
MARK_SCHEMA = "ieh.training.witness.watermark/v1"
PROVIDER = "offline_separate_authority_simulation"
MAX_HEADS = 32
MAX_HEAD_BYTES = MAX_HEADS*policy.LIMIT+8192


def _paths(directory,witness):
    s,w = Path(directory).absolute(),Path(witness).absolute()
    real_s,real_w = s.resolve(),w.resolve()
    if real_s == real_w or real_s in real_w.parents or real_w in real_s.parents:
        raise IEHError("witness_storage_not_separate")
    return s,w


@contextmanager
def _lock(w,exclusive):
    signer.inspect_private_dir(w)
    fd = os.open(w/LOCK,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode&0o077 or st.st_nlink != 1:
            raise IEHError("witness_private_storage_required")
        op = (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)|fcntl.LOCK_NB
        limit = time.monotonic()+12
        while True:
            try:
                fcntl.flock(fd,op)
                break
            except BlockingIOError:
                if time.monotonic() > limit:
                    raise IEHError("witness_lock_timeout") from None
                time.sleep(0.025)
        yield
    finally:
        os.close(fd)


def _replace(w,name,obj):
    raw = canonical(obj)
    cap = {HISTORY:MAX_HEAD_BYTES,MARK:2048}[name]
    if len(raw)>cap:
        raise IEHError("witness_storage_limit")
    tmp = w/(".ieh-witness-"+secrets.token_hex(16))
    fd = os.open(tmp,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp,w/name)
        base._fsync_directory(w)
    finally:
        tmp.unlink(missing_ok=True)


def _read_json(w,name,limit,reason):
    raw = read(w/name,limit,reason,private=True)
    obj = loads(raw,limit,reason)
    if raw != canonical(obj):
        raise IEHError(reason)
    return obj


def _stamp(w):
    meta = w.lstat()
    return "%d:%d"%(meta.st_dev,meta.st_ino)


def _binding_body(s,w,ledger_id,witness_id,key):
    return {"schema":BINDING_SCHEMA,"provider":PROVIDER,"ledger_id":ledger_id,"witness_id":witness_id,
            "state_path_sha256":sha(os.fsencode(s.resolve())),
            "witness_directory":_stamp(w),"admin_key_sha256":sha(bytes.fromhex(key))}


def _admin_key(authority):
    root = Path(authority)
    signer.inspect_private_dir(root)
    pub = policy.admin_public(read(root/policy.ADMIN_PUBLIC,1024,"ledger_admin_record_invalid",private=True))
    raw = read(root/policy.ADMIN_KEY,32,"ledger_admin_private_required",private=True)
    priv,_,enc,_ = signer._crypto()
    if len(raw) != 32:
        raise IEHError("ledger_admin_private_required")
    key = priv.from_private_bytes(raw)
    if policy._pub(key,enc) != pub:
        raise IEHError("ledger_admin_private_required")
    return pub,key


def _binding(s,w,m):
    failed = "witness_binding_invalid"
    signed = _read_json(w,BINDING,2048,failed)
    if not exact(signed,"body","signature") or type(signed["signature"]) is not str or not gate.SIG.fullmatch(signed["signature"]):
        raise IEHError(failed)
    b = signed["body"]
    if (type(b) is not dict or type(b.get("witness_id")) is not str or not gate.HEX32.fullmatch(b["witness_id"])
            or canonical(b) != canonical(_binding_body(s,w,m["ledger_id"],b["witness_id"],m["admin_key"]))
            or m["extra"] != sha(canonical(signed)).encode("ascii")):
        raise IEHError(failed)
    try:
        gate._verify_signature(signed,m["admin_key"])
    except IEHError:
        raise IEHError(failed) from None
    return sha(canonical(signed))


def _history_record(marker,chain):
    return {"schema":HISTORY_SCHEMA,"binding_sha256":marker,"signed_policies":chain}


def _chain(record,marker,m):
    chain = record.get("signed_policies")
    if (not exact(record,"schema","binding_sha256","signed_policies") or record["schema"] != HISTORY_SCHEMA
            or record["binding_sha256"] != marker or type(chain) is not list or len(chain)>MAX_HEADS):
        raise IEHError("witness_head_invalid")
    old = None
    for wire in chain:
        cur = policy.verify_wire(canonical(wire),m["admin_key"],m["ledger_id"])["body"]
        policy.transition(old,cur)
        old = cur
    return chain


def _prefix(local,other):
    if len(local)>len(other) or canonical(local)!=canonical(other[:len(local)]):
        raise IEHError("witness_policy_diverged")
    return len(local)==len(other)


def _watermark(marker,entries):
    ids = sorted(row["receipt_id"] for row in entries.values())
    return {"schema":MARK_SCHEMA,"binding_sha256":marker,"count":len(ids),"inventory_sha256":sha(canonical(ids))}


def _check_mark(actual,marker,entries):
    if (not small(actual.get("count"),0,base.MAX_RECORDS)
            or canonical(actual)!=canonical(_watermark(marker,entries))):
        raise IEHError("witness_receipt_inventory_mismatch")


def init(directory,witness,authority,*,simulate=False):
    if simulate is not True:
        raise IEHError("no_protected_witness_provider_simulation_must_be_explicit")
    s,w = _paths(directory,witness)
    if os.path.lexists(s) or os.path.lexists(w):
        raise IEHError("witness_initialization_requires_new_directories")
    public,key = _admin_key(authority)
    w.mkdir(mode=0o700)
    signer._new(w/LOCK,b"")
    with _lock(w,True):
        body = _binding_body(s,w,secrets.token_hex(16),secrets.token_hex(16),public)
        bind = {"body":body,"signature":key.sign(canonical(body)).hex()}
        marker = sha(canonical(bind))
        base._create(s,public,bind["body"]["ledger_id"],name=DB,version=VERSION,extra=marker.encode("ascii"))
        signer._new(w/BINDING,canonical(bind))
        _replace(w,HISTORY,_history_record(marker,[]))
        _replace(w,MARK,_watermark(marker,{}))
        base._fsync_directory(w.parent)
    return {"status":"guarded_ledger_initialized","authority_boundary":PROVIDER,**gate.NO_EFFECT}


@contextmanager
def _session(directory,witness,*,write_db=False,write_witness=False):
    s,w = _paths(directory,witness)
    # Every reader and writer takes W first. A receipt transaction retains this lock even during COMMIT.
    with _lock(w,write_witness),base._open(s,write_db,name=DB,version=VERSION) as c:
        m = base._meta(c)
        marker = _binding(s,w,m)
        other = _chain(_read_json(w,HISTORY,MAX_HEAD_BYTES,"witness_head_unavailable"),marker,m)
        local = base._history(c,m)
        aligned = _prefix(local,other)
        entries = base._receipts(c,m)
        _check_mark(_read_json(w,MARK,2048,"witness_receipt_watermark_unavailable"),marker,entries)
        head = other[-1]["body"] if other else None
        yield c,m,w,marker,other,head,aligned,entries


def _require_aligned(aligned):
    if not aligned:
        raise IEHError("witness_policy_sync_required")


def policy_draft(directory,witness,audience=None):
    with _session(directory,witness) as (_,m,_,_,_,head,aligned,_):
        _require_aligned(aligned)
        return policy.draft(m["ledger_id"],head,audience)


def advance(directory,witness,raw):
    with _session(directory,witness,write_witness=True) as (_,m,w,marker,chain,head,aligned,_):
        sig = policy.verify_wire(raw,m["admin_key"],m["ledger_id"])
        new = sig["body"]
        if new == head:
            return {"status":"witness_head_unchanged","version":head["version"],"sync_required":not aligned,**gate.NO_EFFECT}
        _require_aligned(aligned)
        policy.transition(head,new)
        if len(chain)>=MAX_HEADS:
            raise IEHError("witness_policy_limit")
        _replace(w,HISTORY,_history_record(marker,[*chain,sig]))
        return {"status":"witness_head_advanced_sync_required","version":new["version"],**gate.NO_EFFECT}


def sync(directory,witness):
    with _session(directory,witness,write_db=True) as (c,m,_,_,chain,head,_,_):
        n = c.execute("SELECT count(*) FROM policies").fetchone()[0]
        for item in chain[n:]:
            base._install(c,m,canonical(item))
        return {"status":"guarded_ledger_aligned","installed":len(chain)-n,"version":head["version"] if head else 0,
                **gate.NO_EFFECT}


def consume(directory,witness,artifact_bytes):
    with _session(directory,witness,write_db=True,write_witness=True) as (c,m,w,marker,_,head,aligned,entries):
        _require_aligned(aligned)
        result = base._consume(c,m,head,artifact_bytes)
        if result["status"] == "recorded_data_only":
            revised = base._receipts(c,m)
            if len(revised) != len(entries)+1:
                raise IEHError("witness_receipt_transition_invalid")
            _replace(w,MARK,_watermark(marker,revised))
            # If this process dies now, a higher W plus older SQLite deliberately blocks admission and sync.
        return {**result,"authority_boundary":PROVIDER}


def status(directory,witness):
    with _session(directory,witness) as (_,m,_,_,_,head,aligned,entries):
        return {"status":"guarded_ledger_aligned" if aligned else "witness_policy_sync_required",
                "ledger_id":m["ledger_id"],"witness_policy_version":head["version"] if head else 0,
                "receipts_preserved":len(entries),"authority_boundary":PROVIDER,**gate.NO_EFFECT}
