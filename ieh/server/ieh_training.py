"""Opt-in, fixed-scope local Training intake. Contains no network, interpreter or deployment path."""
from __future__ import annotations

from importlib import import_module
import os
from pathlib import Path
import re
import secrets
import stat
import time

from ieh_modes import ModeError, State
from ieh_support import IEHError, ROOT, canonical, exact, issha, loads, read, sha, small
from ieh_training_provenance import CALIBRATION, CONTROL, SOURCE, SOURCE_ID, SOURCE_SHA, from_catalog, improved, measure, normalize

HEX32 = re.compile(r"[0-9a-f]{32}\Z")
SIG = re.compile(r"[0-9a-f]{128}\Z")
MAX_AGE = 300
PUBLIC_SCHEMA = "ieh.training.local-authority/v1"
TRUST_SCHEMA = "ieh.training.receiver/v1"
PAYLOAD = "ieh.training.attestation/v1"
AUTH_FILE = "ieh-training-authority.json"
PRIV_FILE = "ieh-training-local-key"
TRUST_FILE = "ieh-training-receiver.json"
CORE = ("bin/ieh", "bin/ieh-training", "server/ieh_training.py", "server/ieh_training_cli.py",
        "server/ieh_training_provenance.py", "server/ieh_training_quality.py", "server/ieh_training_batch.py", "server/ieh_support.py",
        "server/ieh_modes.py", "server/ieh_main.py", "server/ieh_training_history.py", "server/ieh_training_frontier.py")


def build_id():
    try:
        material = {name: sha(read(ROOT/name, 131072, "training_build_unavailable")) for name in CORE}
    except IEHError:
        raise IEHError("training_build_unavailable") from None
    return sha(canonical(material))


def _crypto():
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import serialization as enc
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
        return Ed25519PrivateKey, Ed25519PublicKey, enc, InvalidSignature
    except (ImportError, OSError) as exc:
        raise IEHError("training_crypto_unavailable") from exc


def inspect_private_dir(path):
    try:
        st = os.lstat(path)
    except OSError:
        raise IEHError("training_private_directory_required") from None
    if not stat.S_ISDIR(st.st_mode) or stat.S_IMODE(st.st_mode) & 0o077 or st.st_uid != os.geteuid():
        raise IEHError("training_private_directory_required")


def _new(path, data):
    """Create once, fully written, in a trusted private directory; never overwrite a trust anchor."""
    inspect_private_dir(path.parent)
    stamp = path.parent/(".ieh-training-"+secrets.token_hex(16))
    fd = os.open(stamp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data); f.flush(); os.fsync(f.fileno())
        os.link(stamp, path, follow_symlinks=False)
    finally:
        stamp.unlink(missing_ok=True)
    dd = os.open(path.parent, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try: os.fsync(dd)
    finally: os.close(dd)


def create_authority(path):
    # Operator creates one brand-new, local signing material. Never accept a token or external private key.
    code_hash = build_id()
    priv, _, enc, _ = _crypto()
    key = priv.generate()
    path = Path(path)
    path.mkdir(mode=0o700, parents=False, exist_ok=False)
    pk = key.public_key().public_bytes(enc.Encoding.Raw, enc.PublicFormat.Raw).hex()
    public = {"schema": PUBLIC_SCHEMA, "build_sha256": code_hash, "public_key": pk}
    _new(path/PRIV_FILE, key.private_bytes(enc.Encoding.Raw, enc.PrivateFormat.Raw, enc.NoEncryption()))
    _new(path/AUTH_FILE, canonical(public))
    return {"authority": "created_local_only", "public_key_sha256": sha(bytes.fromhex(pk))}


def _public(raw,require_current=True):
    obj = loads(raw, 2048, "training_authority_invalid")
    if (not exact(obj, "schema", "build_sha256", "public_key") or obj["schema"] != PUBLIC_SCHEMA
            or not issha(obj["public_key"]) or not issha(obj["build_sha256"])):
        raise IEHError("training_authority_invalid")
    if require_current and obj["build_sha256"] != build_id():
        raise IEHError("training_release_mismatch")
    return obj


def _receiver(state,require_current=True):
    obj=loads(read(state.root/TRUST_FILE,8192,"training_receiver_not_pinned",private=True),8192,"training_receiver_not_pinned")
    v1=exact(obj,"schema","receiver_id","authority") and obj.get("schema")==TRUST_SCHEMA
    v2=exact(obj,"schema","receiver_id","authority","previous_authorities") and obj.get("schema")=="ieh.training.receiver/v2"
    if not (v1 or v2) or type(obj["receiver_id"]) is not str or not HEX32.fullmatch(obj["receiver_id"]):
        raise IEHError("training_receiver_not_pinned")
    _public(canonical(obj["authority"]),require_current)
    if v2:
        history=obj["previous_authorities"]
        if type(history) is not list or not 1<=len(history)<=8:
            raise IEHError("training_receiver_not_pinned")
        anchors=[_public(canonical(x),False) for x in history]+[obj["authority"]]
        if any(len({v[k] for v in anchors})!=len(anchors) for k in ("build_sha256","public_key")):
            raise IEHError("training_receiver_not_pinned")
    return obj


def trust(state, public_path):
    public = _public(read(public_path, 2048, "training_authority_invalid"))
    obj = {"schema": TRUST_SCHEMA, "receiver_id": secrets.token_hex(16), "authority": public}
    try:
        _new(state.root/TRUST_FILE, canonical(obj))
    except FileExistsError:
        obj = _receiver(state)
        if obj["authority"] != public:
            raise IEHError("training_trust_already_pinned")
    return {"receiver_id": obj["receiver_id"], "public_key_sha256": sha(bytes.fromhex(public["public_key"])),
            "scope": "local_only"}


def sign(authority_dir, receiver_id, obj):
    obj = normalize(obj)
    # Reject calibration failures before opening any protected local key.
    score = measure(obj["profile"], CALIBRATION)
    if not improved(score):
        raise IEHError("training_no_calibration_gain")
    if type(receiver_id) is not str or not HEX32.fullmatch(receiver_id):
        raise IEHError("training_receiver_invalid")
    home = Path(authority_dir)
    inspect_private_dir(home)
    pub = _public(read(home/AUTH_FILE, 2048, "training_authority_invalid", private=True))
    raw_key = read(home/PRIV_FILE, 32, "training_local_signer_unavailable", private=True)
    if len(raw_key) != 32:
        raise IEHError("training_local_signer_unavailable")
    priv, _, enc, _ = _crypto()
    key = priv.from_private_bytes(raw_key)
    if key.public_key().public_bytes(enc.Encoding.Raw, enc.PublicFormat.Raw).hex() != pub["public_key"]:
        raise IEHError("training_local_signer_unavailable")
    now = int(time.time())
    body = {"schema": PAYLOAD, "receiver_id": receiver_id, "release_sha256": pub["build_sha256"],
            "source_card_sha256": SOURCE_SHA, "candidate": obj, "candidate_sha256": sha(canonical(obj)),
            "calibration": score, "issued": now, "expires": now + MAX_AGE}
    return {"body": body, "signature": key.sign(canonical(body)).hex()}


def _valid_window(body):
    now = int(time.time())
    return (type(body.get("issued")) is int and type(body.get("expires")) is int
            and 0 < body["issued"] <= now < body["expires"] <= body["issued"] + MAX_AGE)


def _bound(digest, receipt, state):
    if not exact(receipt, "body", "signature") or type(receipt["signature"]) is not str or not SIG.fullmatch(receipt["signature"]):
        raise IEHError("training_attestation_invalid")
    b = receipt["body"]
    if (not exact(b, "schema", "receiver_id", "release_sha256", "source_card_sha256", "candidate",
                  "candidate_sha256", "calibration", "issued", "expires") or b["schema"] != PAYLOAD
            or not _valid_window(b)):
        raise IEHError("training_attestation_expired_or_invalid")
    reg = _receiver(state); pub = reg["authority"]
    if (b["candidate_sha256"] != digest or b["source_card_sha256"] != SOURCE_SHA
            or b["release_sha256"] != pub["build_sha256"] or b["receiver_id"] != reg["receiver_id"]):
        raise IEHError("training_attestation_binding_mismatch")
    _private, verify, _enc, bad_signature = _crypto()
    try:
        verify.from_public_bytes(bytes.fromhex(pub["public_key"])).verify(bytes.fromhex(receipt["signature"]),canonical(b))
    except (bad_signature, ValueError):
        raise IEHError("training_signature_invalid") from None
    obj = normalize(b["candidate"])
    if sha(canonical(obj)) != digest:
        raise IEHError("training_attestation_binding_mismatch")
    return b,reg,pub,obj


def _gate(ticket,receipt,state,frontier):
    b,reg,pub,obj=_bound(ticket.candidate_sha256,receipt,state)
    expected = measure(obj["profile"], CALIBRATION)
    if canonical(expected) != canonical(b["calibration"]) or not improved(expected):
        raise IEHError("training_calibration_recheck_failed")
    fixed = measure(obj["profile"], CONTROL)
    if not improved(fixed):
        raise IEHError("training_holdout_rejected")
    try:
        ext = import_module("ieh_training_quality").verify_gregorian(obj["profile"])
    except (ImportError, AttributeError, ValueError):
        raise IEHError("training_independent_gate_unavailable") from None
    names = ("cases", "baseline_correct", "candidate_correct", "regressions")
    if (not isinstance(ext, dict) or not all(small(ext.get(n), 0, 10000) for n in names) or ext.get("pass_") is not True
            or not improved(ext)):
        raise IEHError("training_independent_holdout_rejected")
    if ext.get("evaluated") is not True or type(ext.get("holdout")) is not str:
        raise IEHError("training_independent_holdout_rejected")
    if not frontier["strict_improvement"]:
        raise IEHError("training_no_gain_over_current")
    independent = {field: ext[field] for field in names}
    independent["witness_sha256"] = sha(ext["holdout"].encode("utf-8"))
    signature = receipt["signature"]
    # State.finish stores only bounded typed values (no raw input text or unbounded JSON).
    out = {"verdict": "local_staged", "scope": "data_only", "candidate_sha256": ticket.candidate_sha256,
           "profile": {k: obj["profile"][k] for k in ("every","except","restore")}, "source_id": SOURCE_ID,
           "source_license": SOURCE["license"], "source_card_sha256": SOURCE_SHA, "build_sha256": b["release_sha256"],
           "receiver_id": reg["receiver_id"], "authority_key_sha256": sha(bytes.fromhex(pub["public_key"])),
           "issued": b["issued"], "expires": b["expires"], "attested_sha256": sha(canonical(b)),
           "signature_parts": [signature[:64],signature[64:]], "calibration": expected, "holdout": fixed,
           "independent_holdout": independent, "behavior_frontier": frontier, "git_pr_created": False, "runtime_changed": False}
    state.check(ticket)
    if not _valid_window(b) or build_id() != b["release_sha256"]:
        raise IEHError("training_authority_expired_or_changed")
    return state.finish(ticket, out)


def ensure_enabled(state):
    if state.status()["training"]["status"] != "running":
        raise IEHError("training_disabled_or_expired")


def _reservation(state,digest):
    try:
        return state.reserve(digest)
    except ModeError:
        raise IEHError("training_not_available_or_already_staged") from None


def _abort(state,ticket):
    try: state.abort(ticket,"evidence_rejected")
    except ModeError: pass  # Revocation/expiry wins.


def _attempt(state,digest,get_raw):
    from ieh_training_history import admission_lock, assess
    with admission_lock(state):
        ensure_enabled(state)
        if state.stored(digest) is not None:
            raise IEHError("training_not_available_or_already_staged")
        try:
            rec=loads(get_raw(),8192,"training_invalid_envelope")
            _body,reg,_pub,obj=_bound(digest,rec,state)
        except (IEHError,ModeError,OSError,ValueError,TypeError,KeyError,RuntimeError):
            # A malformed or forged submission consumes a bounded attempt, never a frontier receipt.
            _abort(state,_reservation(state,digest))
            raise
        # Only an authenticated, schema-checked input may be classified as already known for zero attempts.
        # Serialize its comparison with final admission; two different hashes cannot both advance one behavior.
        frontier=assess(state,reg,obj["profile"])
        ticket=_reservation(state,digest)
        try:
            return _gate(ticket,rec,state,frontier)
        except (IEHError,ModeError,OSError,ValueError,TypeError,KeyError,RuntimeError):
            _abort(state,ticket)
            raise


def submit(state, _cfg, digest):
    # Existing IEH application entrance. Looks up only an exact hash in this explicitly selected private root.
    ensure_enabled(state)
    if not issha(digest):
        raise IEHError("training_candidate_digest_invalid")
    return _attempt(state, digest, lambda: read(state.root/("ieh-training-offer-"+digest+".json"),8192,
                                               "training_offer_missing", private=True))


def receive(state, path):
    ensure_enabled(state)
    raw = read(path, 8192, "training_invalid_envelope")
    digest = sha(raw)
    try:
        value = loads(raw, 8192, "training_invalid_envelope")
        candidate = value["body"]["candidate"]
        digest = sha(canonical(normalize(candidate)))
    except (IEHError, KeyError, TypeError):
        pass  # Malformed bounded inputs also consume one attempt on the rejection path.
    return _attempt(state, digest, lambda: raw)


def learn_once(state, authority_dir):
    """Convenience path for an explicitly opted-in local operator, not a shared signing service."""
    ensure_enabled(state)
    reg = _receiver(state)
    obj = from_catalog()
    digest = sha(canonical(obj))
    # Reserve before touching the signer or running evaluations; a replay never signs again.
    return _attempt(state, digest, lambda: canonical(sign(authority_dir,reg["receiver_id"],obj)))


def export_staged(state, digest):
    """Reconstruct the exact locally signed data envelope from accepted, bounded values.
    Does not re-admit, bypass the expiry, publish, or change runtime parameters.
    """
    if not issha(digest):
        raise IEHError("training_candidate_digest_invalid")
    entry = state.stored(digest)
    if not entry or entry.get("verdict") != "local_staged":
        raise IEHError("training_not_staged")
    from ieh_training_history import canonical_envelope
    # The locally pinned historical authority certifies the old receipt, not a new admission.
    return canonical_envelope(entry,digest,_receiver(state,require_current=False))
