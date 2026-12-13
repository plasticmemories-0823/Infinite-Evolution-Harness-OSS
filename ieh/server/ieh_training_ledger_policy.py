"""Private, monotone, admin-signed policy for the local data-only contribution ledger."""
from __future__ import annotations

from pathlib import Path

import ieh_training as signer
import ieh_training_contribution as gate
from ieh_support import IEHError, canonical, exact, issha, loads, read, sha, small

ADMIN = "ieh.training.local-ledger-admin/v1"
POLICY = "ieh.training.local-ledger-policy/v1"
ADMIN_KEY = "ieh-ledger-admin.key"
ADMIN_PUBLIC = "ieh-ledger-admin.json"
LIMIT = 65536
MAX_VERSIONS = 256
ZERO = "0" * 64
DENIALS = ("deny_candidates", "deny_behaviors")


def _raw(value, reason):
    obj = loads(value,LIMIT,reason)
    c = canonical(obj)
    if value not in (c,c+b"\n"):
        raise IEHError(reason)
    return obj


def admin_public(raw):
    reason = "ledger_admin_record_invalid"
    obj = _raw(raw,reason)
    if not exact(obj,"schema","public_key") or obj["schema"] != ADMIN or not issha(obj["public_key"]):
        raise IEHError(reason)
    return obj["public_key"]


def _pub(key,enc):
    return key.public_key().public_bytes(enc.Encoding.Raw,enc.PublicFormat.Raw).hex()


def admin_init(directory):
    priv,_,enc,_ = signer._crypto()
    key = priv.generate()
    root = Path(directory)
    root.mkdir(mode=0o700)
    public = _pub(key,enc)
    signer._new(root/ADMIN_KEY,key.private_bytes(enc.Encoding.Raw,enc.PrivateFormat.Raw,enc.NoEncryption()))
    signer._new(root/ADMIN_PUBLIC,canonical({"schema":ADMIN,"public_key":public}))
    return {"status":"ledger_admin_created_local_only","admin_sha256":sha(bytes.fromhex(public))}


def _denials(records):
    if type(records) is not list or len(records) > 128:
        raise IEHError("ledger_policy_invalid")
    result = set()
    for item in records:
        if not exact(item,"profile","sha256") or item["profile"] not in gate.KINDS or not issha(item["sha256"]):
            raise IEHError("ledger_policy_invalid")
        binding = item["profile"],item["sha256"]
        if binding in result:
            raise IEHError("ledger_policy_invalid")
        result.add(binding)
    return result


def policy_body(obj):
    if (not exact(obj,"schema","ledger_id","version","previous_sha256","review_policy",*DENIALS)
            or obj["schema"] != POLICY or type(obj["ledger_id"]) is not str
            or not gate.HEX32.fullmatch(obj["ledger_id"]) or not small(obj["version"],1,MAX_VERSIONS)
            or not issha(obj["previous_sha256"]) or ((obj["version"] == 1) != (obj["previous_sha256"] == ZERO))):
        raise IEHError("ledger_policy_invalid")
    p = obj["review_policy"]
    # The admin may set trust and deny lists. Accepted knowledge is solely derived from the transaction.
    if type(p) is not dict or p.get("known") != []:
        raise IEHError("ledger_policy_invalid")
    gate._policy(canonical(p))
    for field in DENIALS:
        _denials(obj[field])
    return obj


def signed_wire(raw):
    w = _raw(raw,"ledger_policy_invalid")
    if not exact(w,"body","signature") or type(w["signature"]) is not str or not gate.SIG.fullmatch(w["signature"]):
        raise IEHError("ledger_policy_invalid")
    policy_body(w["body"])
    return w


def admin_sign(directory,raw):
    body = policy_body(_raw(raw,"ledger_policy_invalid"))
    root = Path(directory)
    signer.inspect_private_dir(root)
    public = admin_public(read(root/ADMIN_PUBLIC,1024,"ledger_admin_record_invalid",private=True))
    key_bytes = read(root/ADMIN_KEY,32,"ledger_admin_private_required",private=True)
    if len(key_bytes) != 32:
        raise IEHError("ledger_admin_private_required")
    priv,_,enc,_ = signer._crypto()
    key = priv.from_private_bytes(key_bytes)
    if _pub(key,enc) != public:
        raise IEHError("ledger_admin_private_required")
    return {"body":body,"signature":key.sign(canonical(body)).hex()}


def verify_wire(raw,public,ledger_id):
    w = signed_wire(raw)
    if w["body"]["ledger_id"] != ledger_id:
        raise IEHError("ledger_policy_wrong_ledger")
    try:
        gate._verify_signature(w,public)
    except IEHError as exc:
        if exc.code != "contribution_signature_invalid":
            raise
        raise IEHError("ledger_policy_signature_invalid") from None
    return w


def transition(old,new):
    old_sha = sha(canonical(old)) if old is not None else ZERO
    if new["version"] != (old["version"] if old is not None else 0)+1 or new["previous_sha256"] != old_sha:
        raise IEHError("ledger_policy_stale_or_forked")
    if old is None:
        return
    a,b = old["review_policy"],new["review_policy"]
    if a["audience"] != b["audience"]:
        raise IEHError("ledger_policy_audience_fixed")
    if not set(a["revoked_receipts"]) <= set(b["revoked_receipts"]):
        raise IEHError("ledger_policy_revocation_cannot_disappear")
    after = {(v["profile"],v["receiver_id"],v["release_sha256"]):v for v in b["anchors"]}
    for previous in a["anchors"]:
        k = previous["profile"],previous["receiver_id"],previous["release_sha256"]
        v = after.get(k)
        if v is None or any(previous[f] != v[f] for f in ("public_key","judge_sha256")) or (
                previous["status"] == "revoked" and v["status"] != "revoked"):
            raise IEHError("ledger_policy_pinned_anchor_changed")
    if any(not _denials(old[key]) <= _denials(new[key]) for key in DENIALS):
        raise IEHError("ledger_policy_revocation_cannot_disappear")


def draft(ledger_id,old=None,audience=None):
    base = {"schema":POLICY,"ledger_id":ledger_id,"version":1,"previous_sha256":ZERO,
            "review_policy":gate.policy_template(audience or "local"),"deny_candidates":[],"deny_behaviors":[]}
    if old is not None:
        inherited = loads(canonical(old),LIMIT,"ledger_policy_invalid")
        base = dict(inherited,version=inherited["version"]+1,previous_sha256=sha(canonical(old)))
        if audience is not None and audience != base["review_policy"]["audience"]:
            raise IEHError("ledger_policy_audience_fixed")
    return policy_body(base)


def check_denials(body,record):
    for field,digest in (("deny_candidates","candidate_sha256"),("deny_behaviors","behavior_sha256")):
        if (record["profile"],record[digest]) in _denials(body[field]):
            raise IEHError("ledger_content_revoked")
