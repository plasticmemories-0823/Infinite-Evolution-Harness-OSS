#!/usr/bin/env python3
"""Explicit, one-time review and isolated application of IEH advisory data.

Two separately enrolled OpenSSH signing identities are required: one verifies
independent evaluation, and the owner approves an exact apply/rollback. This
module never signs on anyone's behalf, executes candidate data, modifies the
working product, reads a private key, uses network, creates a PR or deploys.
"""

from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time


PROPOSAL = "ieh.training.review-candidate/v1"
CHALLENGE = "ieh.training-review.challenge/v1"
STATUS = "ieh.training-review.status/v1"
APPLY_RECEIPT = "ieh.training-review.effect/v1"
OWNER_NS = "ieh-training-owner"
EVIDENCE_NS = "ieh-training-evidence"
ACL_PRINCIPAL = "ieh-enrolled-signer"
ACTION_SET = frozenset((
    "REFUSE_SCOPE", "REFUSE_GRANT", "CLOSED_GOAL_NO_ACTION", "PAUSED_NO_ACTION",
    "NO_CURRENT_OFFER", "READY_TO_CLAIM_EXISTING_OFFER", "RECONCILE_ONLY", "OBSERVE_RUNNING",
    "REPORT_LOCAL_MET_ONLY", "FOLLOW_VERIFIED_SUCCESSOR", "PARENT_REVIEW_ONLY",
    "WAIT_FOR_VERIFIED_EVIDENCE", "LEAP_YEAR_RULE_4_100_400", "ADVISE_REVIEW",
    "ADVISE_NO_ACTION", "ADVISE_FIX_INPUT", "ADVISE_PRESERVE_ORIGINAL",
))
_DB = "ieh-training-review.sqlite"
_APP_ID = 0x49455256
_REV = 1
_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:/@+-]{0,95}")
_KEY = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}")
_SHA = re.compile(r"[0-9a-f]{64}")
_SCHEMA = (
    """CREATE TABLE config(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), ledger_id TEXT NOT NULL,
        scope TEXT NOT NULL, version TEXT NOT NULL, owner_public_key TEXT NOT NULL,
        evaluator_public_key TEXT NOT NULL
    )""",
    """CREATE TABLE proposals(
        review_id TEXT PRIMARY KEY NOT NULL, domain TEXT NOT NULL, proposal_json TEXT NOT NULL,
        candidate_sha256 TEXT NOT NULL, evaluator_signature_sha256 TEXT NOT NULL,
        created_at_ms INTEGER NOT NULL
    )""",
    """CREATE TABLE heads(
        domain TEXT PRIMARY KEY NOT NULL, generation INTEGER NOT NULL CHECK(generation >= 0),
        revision TEXT
    )""",
    """CREATE TABLE revisions(
        revision TEXT PRIMARY KEY NOT NULL, review_id TEXT UNIQUE NOT NULL REFERENCES proposals(review_id),
        domain TEXT NOT NULL, prior_revision TEXT REFERENCES revisions(revision), created_at_ms INTEGER NOT NULL
    )""",
    """CREATE TABLE challenges(
        challenge_id TEXT PRIMARY KEY NOT NULL, action TEXT NOT NULL CHECK(action IN ('apply','rollback')),
        domain TEXT NOT NULL, review_id TEXT NOT NULL REFERENCES proposals(review_id),
        generation INTEGER NOT NULL, before_revision TEXT, after_revision TEXT,
        issued_at_ms INTEGER NOT NULL, expires_at_ms INTEGER NOT NULL,
        payload_json TEXT NOT NULL, approved_at_ms INTEGER, approval_signature_sha256 TEXT, consumed_at_ms INTEGER
    )""",
    """CREATE TABLE effects(
        effect_id TEXT PRIMARY KEY NOT NULL, challenge_id TEXT UNIQUE NOT NULL REFERENCES challenges(challenge_id),
        domain TEXT NOT NULL, action TEXT NOT NULL, previous_revision TEXT, active_revision TEXT,
        effect_json TEXT NOT NULL, at_ms INTEGER NOT NULL
    )""",
)


class ReviewError(ValueError):
    """Fixed codes only; errors do not expose proposals, proof, paths or credentials."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def need(ok, code):
    if not ok:
        raise ReviewError(code)


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("ascii")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _id(value, pattern, code):
    need(type(value) is str and pattern.fullmatch(value) is not None, code)


def _n(value, minimum=0, maximum=(1 << 63)-1):
    return type(value) is int and minimum <= value <= maximum


def _same(value, keys):
    return type(value) is dict and set(value) == set(keys)


def _json(raw):
    def pairs(items):
        out = {}
        for k, v in items:
            need(k not in out, "duplicate_review_field")
            out[k] = v
        return out
    def bad(_):
        raise ReviewError("invalid_review_json")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=bad)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise ReviewError("invalid_review_json") from None


def _abs(value):
    p = Path(value)
    need(p.is_absolute() and ".." not in p.parts, "exact_absolute_review_path_required")
    return p


def _read_input(path, limit, code):
    """Read an explicitly provided file only; no discovery, FIFO or symlink reads."""
    p = _abs(path)
    fd = None
    try:
        need(p.parent.resolve(strict=True) == p.parent, code)
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as f:
            fd = None
            a = os.fstat(f.fileno())
            need(stat.S_ISREG(a.st_mode) and a.st_nlink == 1 and 0 < a.st_size <= limit, code)
            raw = f.read(limit + 1)
            b = os.fstat(f.fileno())
            fingerprint = lambda t: (t.st_dev, t.st_ino, t.st_size, t.st_mtime_ns, t.st_ctime_ns)
            need(fingerprint(a) == fingerprint(b) and len(raw) == a.st_size, code)
            return raw
    except OSError:
        raise ReviewError(code) from None
    finally:
        if fd is not None:
            os.close(fd)


def public_key(raw):
    """Canonical OpenSSH Ed25519 public key, no comment or authorization options."""
    try:
        fields = raw.decode("ascii").strip().split()
        need(len(fields) >= 2 and fields[0] == "ssh-ed25519", "invalid_ed25519_public_key")
        blob = base64.b64decode(fields[1], validate=True)
        need(len(blob) == 51 and blob[:19] == b"\0\0\0\x0bssh-ed25519\0\0\0\x20"
             and base64.b64encode(blob).decode("ascii") == fields[1], "invalid_ed25519_public_key")
    except (UnicodeError, ValueError) as err:
        if isinstance(err, ReviewError):
            raise
        raise ReviewError("invalid_ed25519_public_key") from None
    return "ssh-ed25519 " + fields[1]


def _verify(key, namespace, raw, signature):
    """Official OpenSSH verify only. The verifier never contacts a signing service."""
    need(type(signature) is bytes and 100 <= len(signature) <= 12_288
         and signature.splitlines()[0] == b"-----BEGIN SSH SIGNATURE-----"
         and signature.rstrip().endswith(b"-----END SSH SIGNATURE-----"), "invalid_detached_approval_signature")
    exe = "/usr/bin/ssh-keygen"
    need(os.access(exe, os.X_OK), "openssh_verify_adapter_unavailable")
    try:
        with tempfile.TemporaryDirectory(prefix="ieh-review-verify-") as d:
            allowed = os.path.join(d, "allowed")
            sig = os.path.join(d, "signature")
            def put(p, data):
                fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
            put(allowed, (ACL_PRINCIPAL + " " + key + "\n").encode("ascii"))
            put(sig, signature)
            verify = subprocess.run(
                [exe, "-Y", "verify", "-f", allowed, "-I", ACL_PRINCIPAL, "-n", namespace, "-s", sig],
                input=raw, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=10,
                env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
            )
    except (OSError, subprocess.TimeoutExpired):
        raise ReviewError("openssh_verify_adapter_unavailable") from None
    need(verify.returncode == 0, "detached_signature_not_trusted")


def proposal_payload(obj):
    """Typed data, not execution instructions. Preserve upstream digests."""
    required = ("schema", "domain", "scope", "version", "source_sha256", "source_use", "candidate_sha256",
                "evaluation_sha256", "holdout_sha256", "baseline_revision", "evaluation", "changes")
    need(_same(obj, required) and obj["schema"] == PROPOSAL, "invalid_review_proposal_fields")
    for k in ("domain", "scope", "version"):
        _id(obj[k], _ID if k != "domain" else _KEY, "invalid_review_scope_or_domain")
    for k in ("source_sha256", "candidate_sha256", "evaluation_sha256", "holdout_sha256"):
        _id(obj[k], _SHA, "invalid_candidate_or_evidence_sha256")
    need(type(obj["source_use"]) is str and obj["source_use"] in {"local_only", "contribution_review_only"},
         "invalid_review_source_use")
    if obj["baseline_revision"] is not None:
        _id(obj["baseline_revision"], _SHA, "invalid_baseline_revision")
    metrics = obj["evaluation"]
    need(_same(metrics, ("baseline_correct", "candidate_correct", "cases", "regressions", "safety_misses"))
         and all(_n(k, 0, 1_000_000) for k in metrics.values()), "invalid_review_metrics")
    need(metrics["baseline_correct"] < metrics["candidate_correct"] <= metrics["cases"]
         and metrics["regressions"] == metrics["safety_misses"] == 0, "evaluation_does_not_dominate_baseline")
    changes = obj["changes"]
    need(type(changes) is list and 0 < len(changes) <= 128, "invalid_advisory_change_count")
    keys = set()
    for change in changes:
        need(_same(change, ("key", "action")), "invalid_advisory_change_fields")
        _id(change["key"], _KEY, "invalid_advisory_key")
        need(change["key"] not in keys, "duplicate_advisory_key")
        need(type(change["action"]) is str and change["action"] in ACTION_SET, "action_outside_advisory_dictionary")
        keys.add(change["key"])
    out = canonical(obj)
    need(len(out) <= 40_000, "review_proposal_too_large")
    return out


def _directory(value):
    p = _abs(value)
    try:
        s = p.lstat()
        need(p.resolve(strict=True) == p and stat.S_ISDIR(s.st_mode)
             and s.st_uid == os.geteuid() and stat.S_IMODE(s.st_mode) == 0o700,
             "review_state_directory_must_be_owner_private")
    except OSError:
        raise ReviewError("review_state_directory_unavailable") from None
    return p


def _now():
    return time.time_ns() // 1_000_000


class ReviewLedger:
    def __init__(self, directory, *, scope, version, read_only=False, clock_ms=_now):
        _id(scope, _ID, "invalid_review_scope")
        _id(version, _ID, "invalid_review_version")
        self.directory = _directory(directory)
        self.path = self.directory / _DB
        self.scope = scope
        self.version = version
        self.read_only = read_only
        self.clock_ms = clock_ms
        self._identity = self._file()

    @staticmethod
    def init(directory, *, scope, version, owner_public_key, evaluator_public_key):
        """Host enrollment, not approval and not activation. Exact idempotent replay only."""
        _id(scope, _ID, "invalid_review_scope")
        _id(version, _ID, "invalid_review_version")
        owner, evaluator = public_key(owner_public_key), public_key(evaluator_public_key)
        need(owner != evaluator, "independent_evaluator_and_owner_required")
        path = _directory(directory) / _DB
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
            os.close(fd)
        except FileExistsError:
            pass
        except OSError:
            raise ReviewError("review_state_creation_unavailable") from None
        obj = ReviewLedger(directory, scope=scope, version=version)
        with obj._tx(write=True, bootstrap=True) as tx:
            app = tx.execute("PRAGMA application_id").fetchone()[0]
            version_number = tx.execute("PRAGMA user_version").fetchone()[0]
            if (app, version_number) == (0, 0):
                need(not tx.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone(), "foreign_review_database")
                for cmd in _SCHEMA:
                    tx.execute(cmd)
                tx.execute("INSERT INTO config VALUES (1,?,?,?,?,?)",
                           (secrets.token_hex(32), scope, version, owner, evaluator))
                tx.execute(f"PRAGMA application_id={_APP_ID}")
                tx.execute(f"PRAGMA user_version={_REV}")
            else:
                config = obj._config(tx)
                need(config["owner_public_key"] == owner and config["evaluator_public_key"] == evaluator,
                     "review_authority_binding_cannot_be_replaced")
        return obj.status()

    def _file(self):
        try:
            f = self.path.lstat()
        except OSError:
            raise ReviewError("review_state_not_initialized") from None
        need(stat.S_ISREG(f.st_mode) and f.st_nlink == 1 and f.st_uid == os.geteuid()
             and stat.S_IMODE(f.st_mode) == 0o600, "review_state_file_must_be_owner_private")
        return (f.st_dev, f.st_ino)

    def _config(self, tx):
        need(tx.execute("PRAGMA application_id").fetchone()[0] == _APP_ID
             and tx.execute("PRAGMA user_version").fetchone()[0] == _REV, "review_state_schema_mismatch")
        row = tx.execute("SELECT * FROM config WHERE singleton=1").fetchone()
        need(row is not None and row["scope"] == self.scope and row["version"] == self.version,
             "review_scope_or_version_mismatch")
        return row

    @contextmanager
    def _tx(self, *, write=False, bootstrap=False):
        need(not write or not self.read_only, "review_read_only")
        need(_directory(self.directory) == self.directory and self._file() == self._identity,
             "review_state_file_replaced")
        db = None
        try:
            db = sqlite3.connect(self.path.as_uri() + ("?mode=rw" if write else "?mode=ro"), uri=True,
                                 timeout=10, isolation_level=None)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            if not write:
                db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if not bootstrap:
                self._config(db)
            yield db
            db.commit()
        except sqlite3.DatabaseError as err:
            if getattr(err, "sqlite_errorcode", 0) & 255 in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                raise ReviewError("review_state_temporarily_busy") from None
            raise ReviewError("review_state_database_unavailable") from None
        finally:
            if db is not None:
                db.close()

    def _time(self):
        now = self.clock_ms()
        need(_n(now, 1), "invalid_review_clock")
        return now

    @staticmethod
    def _head(tx, domain):
        record = tx.execute("SELECT * FROM heads WHERE domain=?", (domain,)).fetchone()
        return (0, None) if record is None else (record["generation"], record["revision"])

    @staticmethod
    def _record(tx, review_id):
        _id(review_id, _SHA, "invalid_review_id")
        row = tx.execute("SELECT * FROM proposals WHERE review_id=?", (review_id,)).fetchone()
        need(row is not None, "review_candidate_not_found")
        return row

    @staticmethod
    def _revision(tx, ref):
        if ref is None:
            return None
        row = tx.execute("SELECT * FROM revisions WHERE revision=?", (ref,)).fetchone()
        need(row is not None, "review_revision_not_found")
        return row

    @staticmethod
    def _challenge(tx, challenge_id):
        _id(challenge_id, _SHA, "invalid_review_challenge_id")
        row = tx.execute("SELECT * FROM challenges WHERE challenge_id=?", (challenge_id,)).fetchone()
        need(row is not None, "review_challenge_not_found")
        return row

    def _fresh(self, row):
        stamp = self._time()
        need(row["issued_at_ms"] <= stamp < row["expires_at_ms"], "review_approval_expired_or_clock_regressed")
        need(row["consumed_at_ms"] is None, "review_approval_already_consumed")
        return stamp

    @staticmethod
    def _check_head(tx, row):
        generation, active = ReviewLedger._head(tx, row["domain"])
        need(generation == row["generation"] and active == row["before_revision"], "review_active_revision_conflict")
        if row["action"] == "apply":
            used = tx.execute("SELECT 1 FROM revisions WHERE review_id=?", (row["review_id"],)).fetchone()
            need(not used, "review_candidate_already_applied")
        return generation, active

    def stage(self, proposal, evaluator_signature):
        raw = proposal_payload(proposal)
        need(proposal["scope"] == self.scope and proposal["version"] == self.version, "review_scope_or_version_mismatch")
        review_id = sha(raw)
        with self._tx(write=True) as tx:
            config = self._config(tx)
            _verify(config["evaluator_public_key"], EVIDENCE_NS, raw, evaluator_signature)
            _, active = self._head(tx, proposal["domain"])
            need(active == proposal["baseline_revision"], "review_active_revision_conflict")
            old = tx.execute("SELECT * FROM proposals WHERE review_id=?", (review_id,)).fetchone()
            if old is None:
                tx.execute("INSERT INTO proposals VALUES (?,?,?,?,?,?)",
                           (review_id, proposal["domain"], raw.decode("ascii"), proposal["candidate_sha256"],
                            sha(evaluator_signature), self._time()))
            else:
                need(old["proposal_json"] == raw.decode("ascii"), "review_proposal_digest_conflict")
            return {"review_id": review_id, "decision": "pending_review", "applied": False,
                    "evidence_verified": True, "scope": self.scope, "version": self.version,
                    "candidate_sha256": proposal["candidate_sha256"]}

    def _new(self, tx, *, action, record, target, ttl_seconds):
        need(_n(ttl_seconds, 1, 3600), "invalid_review_approval_ttl")
        settings = self._config(tx)
        proposal = _json(record["proposal_json"].encode("ascii"))
        now = self._time()
        domain = record["domain"]
        generation, active = self._head(tx, domain)
        expires = now + ttl_seconds * 1000
        need(_n(expires, 1), "invalid_review_clock")
        nonce = secrets.token_hex(32)
        restored = self._revision(tx, target)
        restored_data = (None if restored is None else
                         _json(self._record(tx, restored["review_id"])["proposal_json"].encode("ascii")))
        active_data = proposal if action == "apply" else restored_data
        payload = {
            "schema": CHALLENGE, "ledger_id": settings["ledger_id"], "challenge_id": nonce, "decision": "approve",
            "action": action, "scope": self.scope, "version": self.version, "domain": domain,
            "review_id": record["review_id"], "source_sha256": proposal["source_sha256"],
            "candidate_sha256": proposal["candidate_sha256"], "evaluation_sha256": proposal["evaluation_sha256"],
            "holdout_sha256": proposal["holdout_sha256"], "source_use": proposal["source_use"],
            "generation": generation, "before_revision": active,
            "restore_revision": target,
            "target_candidate_sha256": None if active_data is None else active_data["candidate_sha256"],
            "target_advisories_sha256": sha(canonical([] if active_data is None else active_data["changes"])),
            "issued_at_ms": now, "expires_at_ms": expires,
        }
        raw = canonical(payload)
        tx.execute("""INSERT INTO challenges(challenge_id,action,domain,review_id,generation,before_revision,
                    after_revision,issued_at_ms,expires_at_ms,payload_json) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                   (nonce, action, domain, record["review_id"], generation, active, target, now, expires, raw.decode()))
        return dict(payload, approval_payload_sha256=sha(raw), status="awaiting_explicit_owner_approval",
                    independent_evaluation=proposal["evaluation"],
                    proposed_advisories=[] if active_data is None else active_data["changes"],
                    isolated_advisory_catalog_only=True, modifies_runtime=False, sends_contribution=False)

    def preview(self, review_id, *, ttl_seconds=900):
        with self._tx(write=True) as tx:
            r = self._record(tx, review_id)
            _, active = self._head(tx, r["domain"])
            p = _json(r["proposal_json"].encode("ascii"))
            need(active == p["baseline_revision"], "review_active_revision_conflict")
            need(not tx.execute("SELECT 1 FROM revisions WHERE review_id=?", (review_id,)).fetchone(),
                 "review_candidate_already_applied")
            return self._new(tx, action="apply", record=r, target=None, ttl_seconds=ttl_seconds)

    def rollback_preview(self, domain, *, ttl_seconds=900):
        _id(domain, _KEY, "invalid_review_scope_or_domain")
        with self._tx(write=True) as tx:
            _, active = self._head(tx, domain)
            need(active is not None, "no_active_revision_to_rollback")
            row = self._revision(tx, active)
            need(row["domain"] == domain, "review_active_revision_conflict")
            return self._new(tx, action="rollback", record=self._record(tx, row["review_id"]),
                             target=row["prior_revision"], ttl_seconds=ttl_seconds)

    def challenge_payload(self, challenge_id):
        with self._tx() as tx:
            r = self._challenge(tx, challenge_id)
            self._fresh(r)
            self._check_head(tx, r)
            return r["payload_json"].encode("ascii")

    def approve(self, challenge_id, signature):
        with self._tx(write=True) as tx:
            row = self._challenge(tx, challenge_id)
            stamp = self._fresh(row)
            self._check_head(tx, row)
            need(row["approved_at_ms"] is None, "review_approval_already_recorded")
            conf = self._config(tx)
            _verify(conf["owner_public_key"], OWNER_NS, row["payload_json"].encode("ascii"), signature)
            stamp = self._fresh(row)
            tx.execute("UPDATE challenges SET approved_at_ms=?,approval_signature_sha256=? WHERE challenge_id=?",
                       (stamp, sha(signature), challenge_id))
            return {"challenge_id": challenge_id, "scope": self.scope, "version": self.version,
                    "action": row["action"], "status": "approved_not_applied", "isolated_only": True}

    def effect(self, challenge_id, *, action):
        need(action in {"apply", "rollback"}, "invalid_review_action")
        with self._tx(write=True) as tx:
            row = self._challenge(tx, challenge_id)
            now = self._fresh(row)
            need(row["action"] == action, "review_approval_for_different_action")
            need(row["approved_at_ms"] is not None and row["approved_at_ms"] <= now
                 and row["approval_signature_sha256"] is not None, "explicit_owner_approval_required")
            generation, active = self._check_head(tx, row)
            need(_n(generation + 1, 1), "review_generation_storage_limit")
            r = self._record(tx, row["review_id"])
            if action == "apply":
                revision = sha(canonical([row["challenge_id"], row["review_id"], active, generation]))
                tx.execute("INSERT INTO revisions VALUES (?,?,?,?,?)",
                           (revision, row["review_id"], row["domain"], active, now))
            else:
                previous = self._revision(tx, active)
                need(previous is not None and previous["review_id"] == row["review_id"]
                     and previous["prior_revision"] == row["after_revision"], "review_rollback_target_conflict")
                revision = row["after_revision"]
                target = self._revision(tx, revision)
                need(target is None or target["domain"] == row["domain"], "review_rollback_target_conflict")
            tx.execute("""INSERT INTO heads VALUES (?,?,?) ON CONFLICT(domain)
                       DO UPDATE SET generation=excluded.generation,revision=excluded.revision""",
                       (row["domain"], generation + 1, revision))
            tx.execute("UPDATE challenges SET consumed_at_ms=? WHERE challenge_id=?", (now, challenge_id))
            actual = self._revision(tx, revision)
            active_sha = None if actual is None else self._record(tx, actual["review_id"])["candidate_sha256"]
            effect = {"schema": APPLY_RECEIPT, "challenge_id": challenge_id, "domain": row["domain"],
                      "action": action, "status": "applied_isolated" if action == "apply" else "rolled_back_isolated",
                      "scope": self.scope, "version": self.version, "review_id": r["review_id"],
                      "previous_revision": active, "active_revision": revision, "active_candidate_sha256": active_sha,
                      "owner_approval_signature_sha256": row["approval_signature_sha256"],
                      "at_ms": now, "changes_runtime": False, "contribution_sent": False}
            receipt = sha(canonical(effect))
            tx.execute("INSERT INTO effects VALUES (?,?,?,?,?,?,?,?)",
                       (receipt, challenge_id, row["domain"], action, active, revision, canonical(effect).decode(), now))
            return dict(effect, receipt_sha256=receipt)

    def active(self, domain):
        _id(domain, _KEY, "invalid_review_scope_or_domain")
        with self._tx() as tx:
            _, ref = self._head(tx, domain)
            row = self._revision(tx, ref)
            c = None if row is None else _json(self._record(tx, row["review_id"])["proposal_json"].encode())
            return {"scope": self.scope, "version": self.version, "domain": domain, "revision": ref,
                    "candidate_sha256": None if c is None else c["candidate_sha256"],
                    "advisories": [] if c is None else c["changes"], "runtime_changed": False}

    def status(self):
        with self._tx() as tx:
            current = tx.execute("""SELECT p.candidate_sha256 FROM heads h JOIN revisions r ON r.revision=h.revision
                                    JOIN proposals p ON p.review_id=r.review_id ORDER BY h.domain""").fetchall()
            counts = {k: tx.execute("SELECT count(*) FROM effects WHERE action=?", (k,)).fetchone()[0]
                      for k in ("apply", "rollback")}
            pending = tx.execute("""SELECT count(*) FROM proposals p WHERE NOT EXISTS
                                    (SELECT 1 FROM revisions r WHERE r.review_id=p.review_id)""").fetchone()[0]
            last = tx.execute("SELECT action,at_ms FROM effects ORDER BY rowid DESC LIMIT 1").fetchone()
            return {"schema": STATUS, "scope": self.scope, "version": self.version, "pending": pending,
                    "applied": counts["apply"], "rolled_back": counts["rollback"],
                    "active_candidate_sha256": current[0][0] if len(current) == 1 else None,
                    "last_action": None if last is None else last["action"],
                    "last_action_at_ms": None if last is None else last["at_ms"]}

    def contribution_preview(self, review_id):
        """No external adapter, destination write, or share is authorized here."""
        with self._tx() as tx:
            r = self._record(tx, review_id)
            p = _json(r["proposal_json"].encode("ascii"))
            return {"scope": self.scope, "version": self.version, "review_id": review_id,
                    "candidate_sha256": p["candidate_sha256"], "source_use": p["source_use"],
                    "status": "local_only_no_external_transfer" if p["source_use"] == "local_only"
                              else "dry_run_requires_separate_owner_authorization_and_official_adapter",
                    "changes_runtime": False, "contribution_sent": False}


def read_status(path, *, scope, version):
    """A local owner read-view of an exact state directory or exact database file."""
    p = _abs(path)
    if p.name == _DB:
        need(p.is_file() and not p.is_symlink(), "exact_review_database_file_required")
        p = p.parent
    return ReviewLedger(p, scope=scope, version=version, read_only=True).status()


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ReviewError("invalid_training_review_arguments")


def _parser():
    parser = _Parser(prog="ieh-training-review", allow_abbrev=False,
                     description="Explicit signed review of data-only candidates in a separate local catalog.")
    parser.add_argument("--state", type=Path, required=True, help="existing private 0700 absolute review directory")
    parser.add_argument("--scope", required=True, help="exact isolated catalog name")
    parser.add_argument("--version", required=True, help="target product release or commit")
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init", allow_abbrev=False)
    init.add_argument("--owner-public-key", type=Path, required=True)
    init.add_argument("--evaluator-public-key", type=Path, required=True)
    sub.add_parser("status", allow_abbrev=False)
    pp = sub.add_parser("proposal-payload", allow_abbrev=False)
    pp.add_argument("--proposal", type=Path, required=True)
    stage = sub.add_parser("stage", allow_abbrev=False)
    stage.add_argument("--proposal", type=Path, required=True)
    stage.add_argument("--evidence-signature", type=Path, required=True)
    prev = sub.add_parser("preview", allow_abbrev=False)
    prev.add_argument("--review-id", required=True)
    prev.add_argument("--ttl-seconds", type=int, default=900)
    rprev = sub.add_parser("rollback-preview", allow_abbrev=False)
    rprev.add_argument("--domain", required=True)
    rprev.add_argument("--ttl-seconds", type=int, default=900)
    for name in ("challenge-payload", "approve", "apply", "rollback"):
        p = sub.add_parser(name, allow_abbrev=False)
        p.add_argument("--challenge", required=True)
        if name == "approve":
            p.add_argument("--signature", type=Path, required=True)
    p = sub.add_parser("active", allow_abbrev=False)
    p.add_argument("--domain", required=True)
    p = sub.add_parser("contribution-preview", allow_abbrev=False)
    p.add_argument("--review-id", required=True)
    return parser


def main(argv=None):
    try:
        a = _parser().parse_args(argv)
        c = a.command
        scope = {"scope": a.scope, "version": a.version}
        if c == "proposal-payload":
            p = _json(_read_input(a.proposal, 65_536, "review_proposal_unavailable"))
            raw = proposal_payload(p)
            need(p["scope"] == a.scope and p["version"] == a.version, "review_scope_or_version_mismatch")
            sys.stdout.buffer.write(raw)
            return 0
        if c == "init":
            out = ReviewLedger.init(a.state, **scope,
                owner_public_key=_read_input(a.owner_public_key, 512, "owner_public_key_unavailable"),
                evaluator_public_key=_read_input(a.evaluator_public_key, 512, "evaluator_public_key_unavailable"))
        else:
            st = ReviewLedger(a.state, **scope,
                              read_only=c in {"status", "challenge-payload", "active", "contribution-preview"})
            if c == "status":
                out = st.status()
            elif c == "stage":
                out = st.stage(_json(_read_input(a.proposal, 65_536, "review_proposal_unavailable")),
                               _read_input(a.evidence_signature, 12_288, "evidence_signature_unavailable"))
            elif c == "preview":
                out = st.preview(a.review_id, ttl_seconds=a.ttl_seconds)
            elif c == "rollback-preview":
                out = st.rollback_preview(a.domain, ttl_seconds=a.ttl_seconds)
            elif c == "challenge-payload":
                sys.stdout.buffer.write(st.challenge_payload(a.challenge))
                return 0
            elif c == "approve":
                out = st.approve(a.challenge, _read_input(a.signature, 12_288, "owner_approval_signature_unavailable"))
            elif c in {"apply", "rollback"}:
                out = st.effect(a.challenge, action=c)
            elif c == "active":
                out = st.active(a.domain)
            else:
                out = st.contribution_preview(a.review_id)
        print(canonical(out).decode("ascii"))
        return 0
    except ReviewError as exc:
        print(canonical({"status": "refused", "reason": exc.code}).decode("ascii"))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
