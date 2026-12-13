"""Explicit offline acceptance ledger for reviewable data contributions, not a publisher."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import sqlite3
import stat

import ieh_training as signer
import ieh_training_contribution as gate
import ieh_training_ledger_policy as policy
from ieh_support import IEHError, canonical, exact, issha, loads, read, sha, small

DB = "ieh-contribution-ledger.sqlite3"
VERSION = 1
MAX_RECORDS = 32
RECEIPT = "ieh.training.local-ledger-receipt/v1"
SCHEMA = """
CREATE TABLE meta (id INTEGER PRIMARY KEY CHECK(id=1), ledger_id TEXT NOT NULL,
                   admin_key TEXT NOT NULL, extra BLOB);
CREATE TABLE policies (version INTEGER PRIMARY KEY, body_sha TEXT NOT NULL UNIQUE, wire BLOB NOT NULL);
CREATE TABLE accepted (
    contribution_sha TEXT PRIMARY KEY, profile TEXT NOT NULL, candidate_sha TEXT NOT NULL,
    behavior_sha TEXT NOT NULL, record_sha TEXT NOT NULL UNIQUE,
    policy_version INTEGER NOT NULL REFERENCES policies(version), receipt BLOB NOT NULL, artifact BLOB NOT NULL,
    UNIQUE (profile,candidate_sha), UNIQUE (profile,behavior_sha)
);
"""


def _fsync_directory(root):
    fd = os.open(root,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY|os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _connect(filename,write):
    c = sqlite3.connect(filename.as_uri()+("?mode=rw" if write else "?mode=ro"),
                        uri=True,timeout=10,isolation_level=None)
    c.row_factory = sqlite3.Row
    try:
        c.execute("PRAGMA trusted_schema=OFF")
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA synchronous=FULL")
        if c.execute("PRAGMA journal_mode").fetchone()[0].lower() != "delete":
            raise IEHError("ledger_storage_mode_invalid")
    except BaseException:
        c.close()
        raise
    return c


def _create(directory,admin_key,ledger_id=None,*,name=DB,version=VERSION,extra=None):
    root = Path(directory).absolute()
    root.mkdir(mode=0o700)
    signer.inspect_private_dir(root)
    path = root/name
    fd = os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
    os.close(fd)
    ledger_id = ledger_id or secrets.token_hex(16)
    c = _connect(path,True)
    try:
        c.executescript("BEGIN IMMEDIATE;\n"+SCHEMA)
        c.execute("INSERT INTO meta VALUES (1,?,?,?)",(ledger_id,admin_key,extra))
        if version == VERSION:
            c.execute("PRAGMA user_version=1")
        elif version == 2:
            c.execute("PRAGMA user_version=2")
        else:
            raise IEHError("ledger_storage_version_invalid")
        c.commit()
    finally:
        c.close()
    _fsync_directory(root)
    _fsync_directory(root.parent)
    return ledger_id


def init(directory,public_file):
    key = policy.admin_public(read(public_file,1024,"ledger_admin_record_invalid"))
    return {"status":"ledger_initialized_local_only","ledger_id":_create(directory,key)}


@contextmanager
def _open(directory,write=False,*,name=DB,version=VERSION):
    root = Path(directory).absolute()
    signer.inspect_private_dir(root)
    path = root/name
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode&0o077 or st.st_nlink != 1:
        raise IEHError("ledger_private_storage_required")
    c = _connect(path,write)
    try:
        if c.execute("PRAGMA user_version").fetchone()[0] != version:
            raise IEHError("ledger_storage_version_invalid")
        c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield c
        c.commit()
    finally:
        # SQLite close rolls back on every error and restores process-crash recovery on next open.
        c.close()


def _meta(c):
    row = c.execute("SELECT ledger_id,admin_key,extra FROM meta WHERE id=1").fetchone()
    if (row is None or type(row["ledger_id"]) is not str or not gate.HEX32.fullmatch(row["ledger_id"])
            or not issha(row["admin_key"])):
        raise IEHError("ledger_metadata_invalid")
    return row


def _history(c,m):
    prior = None
    history = []
    for row in c.execute("SELECT version,body_sha,wire FROM policies ORDER BY version LIMIT ?",
                         (policy.MAX_VERSIONS+1,)):
        wire = policy.verify_wire(row["wire"],m["admin_key"],m["ledger_id"])
        current = wire["body"]
        if row["body_sha"] != sha(canonical(current)) or row["version"] != current["version"]:
            raise IEHError("ledger_policy_metadata_invalid")
        policy.transition(prior,current)
        prior = current
        history.append(wire)
    return history


def _head(c,m):
    sequence = _history(c,m)
    return sequence[-1]["body"] if sequence else None


def _install(c,m,raw):
    wire = policy.verify_wire(raw,m["admin_key"],m["ledger_id"])
    new = wire["body"]
    head = _head(c,m)
    if head == new:
        return {"status":"ledger_policy_unchanged","version":head["version"],"policy_sha256":sha(canonical(head))}
    policy.transition(head,new)
    marker = sha(canonical(new))
    c.execute("INSERT INTO policies VALUES (?,?,?)",(new["version"],marker,canonical(wire)))
    return {"status":"ledger_policy_applied","version":new["version"],"policy_sha256":marker}


def policy_draft(directory,audience=None):
    with _open(directory) as c:
        m = _meta(c)
        return policy.draft(m["ledger_id"],_head(c,m),audience)


def policy_apply(directory,raw):
    with _open(directory,True) as c:
        return _install(c,_meta(c),raw)


def _receipts(c,m):
    by_package = {}
    for row in c.execute("SELECT * FROM accepted ORDER BY contribution_sha LIMIT ?",(MAX_RECORDS+1,)):
        if len(by_package) >= MAX_RECORDS:
            raise IEHError("ledger_storage_limit")
        saved = loads(row["receipt"],4096,"ledger_receipt_metadata_invalid")
        artifact,inside = gate._artifact(row["artifact"])
        if not exact(saved,"schema","ledger_id","receipt_id","known","contribution_sha256","evidence_sha256",
                     "policy_version","policy_sha256") or saved["schema"] != RECEIPT or saved["ledger_id"] != m["ledger_id"]:
            raise IEHError("ledger_receipt_metadata_invalid")
        known = saved["known"]
        meaning = inside["meaningful_change"]
        p = c.execute("SELECT body_sha FROM policies WHERE version=?",(row["policy_version"],)).fetchone()
        if (not exact(known,"profile","parameters","candidate_sha256","behavior_sha256","judge_sha256")
                or (known["profile"],known["candidate_sha256"],known["behavior_sha256"]) !=
                    (row["profile"],row["candidate_sha"],row["behavior_sha"])
                or (inside["profile"],meaning["candidate_sha256"],meaning["behavior_sha256"]) !=
                    (row["profile"],row["candidate_sha"],row["behavior_sha"])
                or known["judge_sha256"] != inside["judge"]["sha256"]
                or canonical(known["parameters"]) != canonical(inside["receipt"]["body"]["candidate"]["profile"])
                or saved["evidence_sha256"] != inside["receipt_sha256"]
                or saved["receipt_id"] != row["record_sha"]
                or saved["receipt_id"] != sha(canonical({k:v for k,v in saved.items() if k != "receipt_id"}))
                or saved["contribution_sha256"] != artifact["contribution_sha256"]
                or row["contribution_sha"] != artifact["contribution_sha256"]
                or not small(saved["policy_version"],1,policy.MAX_VERSIONS)
                or saved["policy_version"] != row["policy_version"] or p is None or saved["policy_sha256"] != p["body_sha"]):
            raise IEHError("ledger_receipt_metadata_invalid")
        by_package[row["contribution_sha"]] = saved
    return by_package


def _consume(c,m,head,artifact_bytes):
    if head is None:
        raise IEHError("ledger_no_admin_policy")
    options = head["review_policy"]
    report = gate._review_using_policy(artifact_bytes,options)
    known = report["known_record"]
    policy.check_denials(head,known)
    package_sha = report["contribution_sha256"]
    accepted = _receipts(c,m)
    if package_sha in accepted:
        saved = accepted[package_sha]
        if canonical(saved["known"]) != canonical(known):
            raise IEHError("ledger_receipt_metadata_invalid")
        return {"status":"already_recorded","receipt":saved,**gate.NO_EFFECT}
    # Use the committed frontier, never the submitter's candidate or the administrator's judgment of the past.
    effective = dict(options,known=[entry["known"] for entry in accepted.values()])
    if accepted:
        gate._review_using_policy(artifact_bytes,effective)
    if len(accepted) >= MAX_RECORDS:
        raise IEHError("ledger_storage_limit")
    receipt = {"schema":RECEIPT,"ledger_id":m["ledger_id"],"contribution_sha256":package_sha,
               "evidence_sha256":report["receipt_sha256"],"policy_version":head["version"],
               "policy_sha256":sha(canonical(head)),"known":known}
    receipt["receipt_id"] = sha(canonical(receipt))
    c.execute("INSERT INTO accepted VALUES (?,?,?,?,?,?,?,?)",
              (package_sha,known["profile"],known["candidate_sha256"],known["behavior_sha256"],receipt["receipt_id"],
               head["version"],canonical(receipt),canonical(gate._artifact(artifact_bytes)[0])))
    return {"status":"recorded_data_only","receipt":receipt,**gate.NO_EFFECT}


def consume(directory,artifact_bytes):
    with _open(directory,True) as c:
        m = _meta(c)
        return _consume(c,m,_head(c,m),artifact_bytes)


def status(directory):
    with _open(directory) as c:
        m = _meta(c)
        head = _head(c,m)
        items = _receipts(c,m)
        return {"status":"ledger_local_only","ledger_id":m["ledger_id"],
                "policy_version":head["version"] if head else 0,
                "policy_sha256":sha(canonical(head)) if head else policy.ZERO,
                "receipts_preserved":len(items),**gate.NO_EFFECT}
