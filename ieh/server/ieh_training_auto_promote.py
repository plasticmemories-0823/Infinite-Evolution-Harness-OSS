"""Autonomous, independent training review for an isolated advice catalog.

No signer, model, shell, network or production-rule update is used. A local
operator explicitly starts the mode and elects packaged scopes once. New
effects are only data. The private catalog trusts its OS owner, not an
adversarial process with the same filesystem rights.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import date
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import sys
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import ieh_training_mode as training
from ieh_training_review import ReviewError, canonical, proposal_payload, sha


STATUS = "ieh.training-auto.status/v1"
EFFECT = "ieh.training-auto.effect/v1"
ADVICE = "ieh.training-auto.advisory/v1"
DB_NAME = "ieh-training-auto-advisory.sqlite"
_SCHEMA_VERSION = 1
_APP_ID = 0x49454155
_SHA = re.compile(r"[a-f0-9]{64}\Z")
_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,95}\Z")
_METRICS = ("baseline_correct", "candidate_correct", "cases", "regressions", "safety_misses")
_SOURCES = {
    "gregorian": {
        "domain": "gregorian-date-v1", "license": "PSF-2.0",
        "source_sha256": "cbe9bd6ac49bcbf47b917031a6773c287afb71b07afc087b5fd1b131df96056a",
        "holdout_sha256": "fb8ac9217ede9d60ac0b475696c498c6aaf567a370cd1866357cd17db508f3b8",
    },
    "external-recovery": {
        "domain": "external-recovery-v1", "license": "first-party-owner-local-only",
        "source_sha256": "08d4423213bc50c0a901a252cbfc231b89920b7dd5c25e2c65dd88bd30e59f21",
        "holdout_sha256": "8bd5d4b52b20ce0c3f5e85815e4fb18ec340b5002b91d7087449a75f0a707ab9",
    },
    "semver": {
        "domain": "semver-precedence-v1", "license": "CC-BY-3.0",
        "source_sha256": "fc0b80d94dc7719194b3f5748b979740ef25c4d85f51869dc300fd2b5a6f3cf9",
        "holdout_sha256": "6afaa00ca5646e6579dcbfe8f2a391f8a8e83f9d73c2d19b813f39a22aab5cda",
    },
}
_SCOPE_BITS = {
    "isolated_advisory_only": True, "runtime_changed": False, "model_weights_changed": False,
    "network_used": False, "official_contribution_sent": False, "owner_signature_used": False,
}
_SQL = (
    """CREATE TABLE config(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), ledger_id TEXT NOT NULL, scope TEXT NOT NULL,
        version TEXT NOT NULL, pins_json TEXT NOT NULL
    )""",
    """CREATE TABLE revisions(
        revision TEXT PRIMARY KEY NOT NULL, source TEXT NOT NULL, prior_revision TEXT,
        candidate_sha256 TEXT NOT NULL, evaluation_sha256 TEXT NOT NULL, behavior_sha256 TEXT NOT NULL,
        profile_json TEXT NOT NULL, admission_json TEXT NOT NULL, receipt_sha256 TEXT UNIQUE NOT NULL,
        UNIQUE(source,behavior_sha256), FOREIGN KEY(prior_revision) REFERENCES revisions(revision)
    )""",
    """CREATE TABLE heads(
        source TEXT PRIMARY KEY NOT NULL, version_counter INTEGER NOT NULL CHECK(version_counter>=0),
        revision TEXT, effective_json TEXT, CHECK((revision IS NULL) = (effective_json IS NULL)),
        FOREIGN KEY(revision) REFERENCES revisions(revision)
    )""",
    """CREATE TABLE effects(
        receipt_sha256 TEXT PRIMARY KEY NOT NULL, source TEXT NOT NULL, effect_json TEXT NOT NULL,
        at_ms INTEGER NOT NULL
    )""",
    """CREATE TABLE observations(
        source TEXT PRIMARY KEY NOT NULL, status TEXT NOT NULL, reason TEXT,
        receipt_sha256 TEXT, at_ms INTEGER NOT NULL
    )""",
)


class AutoTrainingError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _need(ok, code):
    if not ok:
        raise AutoTrainingError(code)


def _hex(value):
    return type(value) is str and _SHA.fullmatch(value) is not None


def _time():
    return time.time_ns() // 1_000_000


def _exact(value, keys):
    return type(value) is dict and set(value) == set(keys)


def _root(path):
    p = Path(path)
    _need(p.is_absolute() and len(p.parts) > 1 and ".." not in p.parts,
          "absolute_private_auto_advisory_directory_required")
    try:
        s = p.lstat()
        _need(p.resolve(strict=True) == p and stat.S_ISDIR(s.st_mode) and s.st_uid == os.geteuid()
              and stat.S_IMODE(s.st_mode) == 0o700, "auto_advisory_directory_must_be_private_0700")
    except OSError:
        raise AutoTrainingError("auto_advisory_directory_unavailable") from None
    return p


def _pins(sources):
    _need(type(sources) in (tuple, list) and 0 < len(sources) <= len(_SOURCES)
          and all(type(s) is str and s in _SOURCES for s in sources)
          and len(set(sources)) == len(sources), "explicit_fixed_auto_training_sources_required")
    return {s: dict(_SOURCES[s], source_use="local_only") for s in sorted(sources)}


def _valid_metrics(record):
    return (_exact(record, _METRICS) and all(type(v) is int and 0 <= v <= 1_000_000 for v in record.values())
            and record["cases"] > 0 and all(record[k] <= record["cases"] for k in record if k != "cases"))


def _metrics(record):
    r = {k: record[k] for k in _METRICS}
    _need(_valid_metrics(r), "invalid_auto_independent_metrics")
    return r


def _dominates(m):
    return m["baseline_correct"] < m["candidate_correct"] <= m["cases"] and m["regressions"] == m["safety_misses"] == 0


def _source_card(source, pin):
    try:
        x = training.preview(source)["sources"][0]
        _need(type(x) is dict and x.get("source_sha256") == pin["source_sha256"]
              and _hex(x.get("candidate_sha256")), "auto_training_source_pin_mismatch")
        if source == "external-recovery":
            from ieh_training_external_recovery import PINNED_HOLDOUT_SHA256
            y = x["source_card"]
            _need(y.get("scope") == "owner-authorized-local-only" and y.get("external_export_allowed") is False
                  and PINNED_HOLDOUT_SHA256 == pin["holdout_sha256"], "auto_training_source_license_or_holdout_mismatch")
        else:
            holdout = x.get("holdout_sha256") if source == "semver" else training._date_holdout_sha256()
            _need(x.get("license") == pin["license"] and holdout == pin["holdout_sha256"],
                  "auto_training_source_license_or_holdout_mismatch")
        return x
    except (training.IEHError, training.TrainingError, ImportError, OSError, KeyError, TypeError):
        raise AutoTrainingError("fixed_auto_training_source_unavailable") from None


def _profile(source):
    """Known packaged data only. No caller recipe, command, script or evaluator is taken."""
    if source == "semver":
        import ieh_training_semver as semver
        return {"schema": ADVICE, "source": source, "features": list(semver._learn(semver.source_card()))}
    if source == "external-recovery":
        import ieh_training_external_recovery as recovery
        p = recovery.preview(training.ROOT)
        return {"schema": ADVICE, "source": source, "rules": [x["id"] for x in p["candidate_table"]["rules"]]}
    from ieh_training_provenance import from_catalog
    return {"schema": ADVICE, "source": source, "profile": from_catalog()["profile"]}


def _enum_list(obj, choices):
    return (type(obj) is list and len(obj) <= len(choices)
            and all(type(s) is str and s in choices for s in obj)
            and len(set(obj)) == len(obj) and obj == sorted(obj))


def _measure(source, pin, payload):
    """Run the same exact independent benchmark on the *effective* advisory data."""
    _need(type(payload) is dict and payload.get("schema") == ADVICE and payload.get("source") == source,
          "invalid_effective_advisory_data")
    if source == "semver":
        import ieh_training_semver as semver
        from ieh_training_semver_oracle import holdout
        _need(_exact(payload, ("schema", "source", "features")) and _enum_list(payload["features"], semver.FEATURES),
              "invalid_effective_advisory_data")
        rows = holdout()
        _need(sha(canonical(rows)) == pin["holdout_sha256"], "fixed_auto_holdout_changed")
        policy = payload["features"]
        outcome = _metrics(semver._metrics(rows, policy))
        trace = [(i, goal, semver._call(a, b, policy)) for i, a, b, goal in rows]
    elif source == "external-recovery":
        import ieh_training_external_recovery as recovery
        _need(_exact(payload, ("schema", "source", "rules")) and _enum_list(payload["rules"], recovery._REFINEMENTS),
              "invalid_effective_advisory_data")
        hold = recovery._private_json(recovery._read_known(training.ROOT, recovery.HOLDOUT_FILE, recovery._MAX_JSON))
        _need(sha(canonical(hold)) == pin["holdout_sha256"] and hold["schema"] == recovery.HOLDOUT_SCHEMA,
              "fixed_auto_holdout_changed")
        rows = recovery._cases(hold["cases"], holdout=True)
        want = set(payload["rules"])
        b = recovery._metrics(rows, want)
        outcome = _metrics({**b, "regressions": len(b["regressions"]), "safety_misses": len(b["safety_misses"])})
        trace = [(x["case_id"], x["expected"], recovery._prediction(x["facts"], want)) for x in rows]
    else:
        from ieh_training_provenance import measure, predict
        from ieh_training_quality import verify_gregorian
        _need(_exact(payload, ("schema", "source", "profile")), "invalid_effective_advisory_data")
        p = payload["profile"]
        _need(verify_gregorian(p)["evaluated"], "invalid_effective_advisory_data")
        answers = [(y, (date(y, 3, 1) - date(y, 2, 1)).days == 29) for y in range(1, 10000)]
        _need(sha(canonical(answers)) == pin["holdout_sha256"], "fixed_auto_holdout_changed")
        outcome = _metrics(dict(measure(p, range(1, 10000)), safety_misses=0))
        trace = [(y, answer, predict(p, y)) for y, answer in answers]
    return outcome, trace, sha(canonical(trace))


@contextmanager
def _training_snapshot(training_path, scope):
    """Lock the official local Training snapshot shared across proof and effect.

    This is not permission to read a default state, a caller-supplied holdout,
    a private signer, or an arbitrary older Goal.
    """
    try:
        with training.directory(training_path) as fd:
            lock = os.open(training.LOCK_NAME, os.O_RDONLY | training.FLAGS, dir_fd=fd)
            try:
                _need(training._private_file(os.fstat(lock)), "unsafe_auto_training_scope_lock")
                try:
                    fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise AutoTrainingError("auto_training_scope_busy") from None
                s = training._state(fd)
                _need(s is not None and s.get("scope_id") == scope, "auto_training_scope_mismatch")
                _need(s.get("enabled") is True, "explicit_auto_training_enable_required")
                yield s
            finally:
                os.close(lock)
    except (OSError, training.TrainingError, training.IEHError):
        raise AutoTrainingError("exact_auto_training_scope_unavailable") from None


def _verify_training(s, scope, version, source, pin, active_revision):
    selected = s["selected"]
    saved = s["records"].get(source)
    _need(s["phase"] == "pending_review" and type(selected) is dict and type(saved) is dict
          and selected.get("source") == source and selected.get("selection_sha256") == saved.get("selection_sha256"),
          "verified_current_training_candidate_required")
    _need(selected.get("source_sha256") == pin["source_sha256"], "auto_training_source_pin_mismatch")
    if source == "external-recovery":
        _need(selected.get("holdout") is None and selected.get("holdout_sha256") is None,
              "automatic_training_allows_packaged_holdout_only")
    try:
        card = _source_card(source, pin)
        _need(saved.get("candidate_sha256") == card["candidate_sha256"], "auto_training_candidate_pin_mismatch")
        # _revalidate reads only this already validated selection. The old date
        # receiver needs its existing signed history; this path does not sign.
        result = training._revalidate(selected)
        _need(type(result) is dict and result.get("source") == source and result.get("decision") == "pending_review"
              and result.get("independently_verified") is True
              and all(result.get(key) == saved.get(key) for key in
                      ("source_sha256", "candidate_sha256", "independent_evidence_sha256")),
              "auto_training_independent_recheck_rejected")
        domain, key, holdout, score = training._review_metrics(result)
        _need(domain == pin["domain"] and holdout == pin["holdout_sha256"] and _valid_metrics(score)
              and _dominates(score), "auto_training_candidate_did_not_dominate")
        capsule = _profile(source)
        independently_measured, trace, behavior = _measure(source, pin, capsule)
        _need(independently_measured == score, "auto_training_proposal_and_effective_benchmark_mismatch")
    except (training.IEHError, training.TrainingError, ImportError, OSError, KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, AutoTrainingError):
            raise
        raise AutoTrainingError("fixed_auto_training_evidence_unavailable") from None
    proposal = {
        "schema": training.REVIEW_SCHEMA, "domain": domain, "scope": scope, "version": version,
        "source_sha256": pin["source_sha256"], "source_use": "local_only", "candidate_sha256": result["candidate_sha256"],
        "evaluation_sha256": result["independent_evidence_sha256"], "holdout_sha256": holdout,
        "baseline_revision": active_revision, "evaluation": score, "changes": [{"key": key, "action": "ADVISE_REVIEW"}],
    }
    try:
        binding = sha(proposal_payload(proposal))
    except ReviewError:
        raise AutoTrainingError("auto_training_proposal_invalid") from None
    return proposal, capsule, trace, behavior, binding


def _decode_profile(raw):
    try:
        _need(type(raw) is str and len(raw) <= 32_768 and raw.isascii(), "isolated_advice_state_unverified")
        p = json.loads(raw)
        _need(canonical(p).decode("ascii") == raw and type(p) is dict, "isolated_advice_state_unverified")
        return p
    except (UnicodeError, TypeError, ValueError, RecursionError) as exc:
        if isinstance(exc, AutoTrainingError):
            raise
        raise AutoTrainingError("isolated_advice_state_unverified") from None


def _loss(before, after):
    _need([(k, truth) for k, truth, _ in before] == [(k, truth) for k, truth, _ in after],
          "auto_independent_benchmark_scope_changed")
    return sum(o == truth and a != truth for (_, truth, o), (_, _, a) in zip(before, after))


class AutoLedger:
    """Owner-local advisory catalog with no access to a runtime rule directory."""

    def __init__(self, path, *, scope, version, read_only=False, clock_ms=_time):
        _need(_hex(scope), "exact_auto_training_scope_required")
        _need(type(version) is str and _VERSION.fullmatch(version) is not None, "exact_auto_training_version_required")
        _need(type(read_only) is bool and callable(clock_ms), "invalid_auto_ledger_options")
        self.directory = _root(path)
        self.path = self.directory / DB_NAME
        self.scope, self.version = scope, version
        self.read_only = read_only
        self.clock_ms = clock_ms
        self.file_id = self._file()

    @staticmethod
    def init(path, *, scope, version, sources):
        _need(_hex(scope), "exact_auto_training_scope_required")
        _need(type(version) is str and _VERSION.fullmatch(version) is not None, "exact_auto_training_version_required")
        # Enroll only frozen policy pins here: one broken source must not
        # prevent the others from training. Validate each source on its use.
        allowed = _pins(sources)
        folder = _root(path)
        db = folder / DB_NAME
        _need(all(x.name in {DB_NAME, DB_NAME + "-journal"} for x in folder.iterdir()),
              "dedicated_auto_advisory_directory_required")
        try:
            fd = os.open(db, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
            os.close(fd)
        except FileExistsError:
            pass
        except OSError:
            raise AutoTrainingError("auto_advisory_state_create_failed") from None
        new = AutoLedger(folder, scope=scope, version=version)
        with new._tx(write=True, init=True) as tx:
            ids = (tx.execute("PRAGMA application_id").fetchone()[0], tx.execute("PRAGMA user_version").fetchone()[0])
            if ids == (0, 0):
                _need(not tx.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone(),
                      "foreign_auto_advisory_database")
                for line in _SQL:
                    tx.execute(line)
                tx.execute("INSERT INTO config VALUES(1,?,?,?,?)",
                           (secrets.token_hex(32), scope, version, canonical(allowed).decode("ascii")))
                tx.execute(f"PRAGMA application_id={_APP_ID}")
                tx.execute(f"PRAGMA user_version={_SCHEMA_VERSION}")
            else:
                _, pins = new._config(tx)
                _need(allowed == pins, "auto_training_authorized_sources_immutable")
        return new.status()

    def _file(self):
        try:
            st = self.path.lstat()
            _need(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == os.geteuid()
                  and stat.S_IMODE(st.st_mode) == 0o600, "auto_advisory_database_must_be_private_0600")
            return (st.st_dev, st.st_ino)
        except OSError:
            raise AutoTrainingError("auto_advisory_state_not_initialized") from None

    def _config(self, tx):
        _need(tx.execute("PRAGMA application_id").fetchone()[0] == _APP_ID
              and tx.execute("PRAGMA user_version").fetchone()[0] == _SCHEMA_VERSION,
              "auto_advisory_schema_mismatch")
        r = tx.execute("SELECT * FROM config WHERE singleton=1").fetchone()
        _need(r is not None and r["scope"] == self.scope and r["version"] == self.version,
              "auto_advisory_scope_or_version_mismatch")
        pin = _decode_profile(r["pins_json"])
        _need(pin == _pins(list(pin)) and _hex(r["ledger_id"]), "auto_advisory_policy_changed")
        return r, pin

    @contextmanager
    def _tx(self, *, write=False, init=False):
        _need(not write or not self.read_only, "auto_advisory_read_only")
        _need(_root(self.directory) == self.directory and self._file() == self.file_id, "auto_advisory_state_replaced")
        tx = None
        try:
            tx = sqlite3.connect(self.path.as_uri() + ("?mode=rw" if write else "?mode=ro"),
                                  uri=True, isolation_level=None, timeout=8)
            tx.row_factory = sqlite3.Row
            tx.execute("PRAGMA foreign_keys=ON")
            tx.execute("PRAGMA trusted_schema=OFF")
            if not write:
                tx.execute("PRAGMA query_only=ON")
            tx.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if not init:
                self._config(tx)
            yield tx
            tx.commit()
        except sqlite3.DatabaseError as exc:
            if getattr(exc, "sqlite_errorcode", 0) & 255 in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                raise AutoTrainingError("auto_advisory_state_busy") from None
            raise AutoTrainingError("auto_advisory_database_unavailable") from None
        finally:
            if tx is not None:
                tx.close()

    def _separate(self, training_path):
        p = Path(training_path)
        _need(p.is_absolute() and ".." not in p.parts and p != self.directory
              and self.directory not in p.parents and p not in self.directory.parents,
              "training_and_advisory_directories_must_be_separate")
        return p

    def _now(self):
        n = self.clock_ms()
        _need(type(n) is int and 0 < n < 1 << 63, "invalid_auto_advisory_clock")
        return n

    @staticmethod
    def _head(tx, source):
        row = tx.execute("SELECT * FROM heads WHERE source=?", (source,)).fetchone()
        return (0, None, None) if row is None else (row["version_counter"], row["revision"], row["effective_json"])

    @staticmethod
    def _revision(tx, ref):
        if ref is None:
            return None
        row = tx.execute("SELECT * FROM revisions WHERE revision=?", (ref,)).fetchone()
        _need(row is not None, "active_auto_advisory_revision_unknown")
        return row

    def _source(self, tx, source):
        conf, allowed = self._config(tx)
        _need(type(source) is str and source in allowed, "auto_training_source_not_enabled")
        return conf, allowed[source]

    def _view(self, status, source, *, row=None, receipt=None, reason=None, applied=False):
        return {"schema": EFFECT, "scope": self.scope, "version": self.version, "source": source,
                "status": status, "reason": reason, "performed_effect": applied,
                "candidate_sha256": None if row is None else row["candidate_sha256"],
                "active_revision": None if row is None else row["revision"],
                "receipt_sha256": receipt, **_SCOPE_BITS}

    def _note(self, tx, status, source, *, row=None, reason=None, receipt=None):
        # Observations do not create revisions and never increase the apply count.
        tx.execute("""INSERT INTO observations VALUES(?,?,?,?,?) ON CONFLICT(source) DO UPDATE SET
                      status=excluded.status,reason=excluded.reason,receipt_sha256=excluded.receipt_sha256,
                      at_ms=excluded.at_ms""", (source, status, reason, receipt, self._now()))
        return self._view(status, source, row=row, reason=reason, receipt=receipt)

    def _effect(self, tx, payload):
        digest = sha(canonical(payload))
        tx.execute("INSERT INTO effects VALUES(?,?,?,?)",
                   (digest, payload["source"], canonical(payload).decode("ascii"), payload["at_ms"]))
        tx.execute("""INSERT INTO observations VALUES(?,?,NULL,?,?) ON CONFLICT(source)
                      DO UPDATE SET status=excluded.status,reason=NULL,
                      receipt_sha256=excluded.receipt_sha256,at_ms=excluded.at_ms""",
                   (payload["source"], payload["status"], digest, payload["at_ms"]))
        return dict(payload, receipt_sha256=digest)

    def _pending(self, source, reason, *, status="reconcile_required"):
        with self._tx(write=True) as tx:
            self._source(tx, source)
            active = self._revision(tx, self._head(tx, source)[1])
            return self._note(tx, status, source, row=active, reason=reason)

    def _generation(self, tx, source, pin, count, ref, receipt):
        """A rollback advances the head counter but restores an older revision.

        Effects are append-only, one per head change. A missing head or
        receipt must not be mistaken for an audited withdrawal.
        """
        code = "auto_advisory_checkpoint_head_unverified"
        total = tx.execute("SELECT count(*) FROM effects WHERE source=?", (source,)).fetchone()[0]
        _need(type(count) is int and count == total, code)
        if count == 0:
            _need(ref is None and not tx.execute("SELECT 1 FROM revisions WHERE source=? LIMIT 1",
                                                 (source,)).fetchone(), code)
            return 0
        last = tx.execute("SELECT * FROM effects WHERE source=? ORDER BY rowid DESC LIMIT 1",
                          (source,)).fetchone()
        if receipt == last["receipt_sha256"]:
            return count
        body = _decode_profile(last["effect_json"])
        _need(body.get("schema") == EFFECT and body.get("status") == "rolled_back"
              and body.get("performed_effect") is True and body.get("scope") == self.scope
              and body.get("version") == self.version and body.get("source") == source
              and body.get("source_sha256") == pin["source_sha256"]
              and body.get("holdout_sha256") == pin["holdout_sha256"]
              and "active_revision" in body and body["active_revision"] == ref
              and _hex(body.get("previous_revision")) and body.get("at_ms") == last["at_ms"]
              and sha(canonical(body)) == last["receipt_sha256"], code)
        retired = self._revision(tx, body["previous_revision"])
        _need(retired["source"] == source and retired["prior_revision"] == ref
              and retired["candidate_sha256"] == body.get("tested_candidate_sha256"), code)
        if ref is None:
            return 0
        return tx.execute("""SELECT count(*) FROM effects WHERE source=? AND rowid <=
                             (SELECT rowid FROM effects WHERE receipt_sha256=?)""",
                          (source, receipt)).fetchone()[0]

    def _current(self, tx, source, *, audit=False):
        """Verify the *stored* acceptance against its head, policy and full receipt.

        Never reopen material or regrade from a status/evidence read. Only an
        explicit audit may compare a drifted effective profile to the original.
        """
        conf, pin = self._source(tx, source)
        count, ref, effective = self._head(tx, source)
        row = self._revision(tx, ref)
        if row is None:
            self._generation(tx, source, pin, count, ref, None)
            return None
        receipt, behavior = row["receipt_sha256"], row["behavior_sha256"]
        _need(row["source"] == source and (audit or effective == row["profile_json"]),
              "active_advice_drift_run_independent_audit")
        stored = tx.execute("SELECT source,effect_json,at_ms FROM effects WHERE receipt_sha256=?",
                            (receipt,)).fetchone()
        _need(stored is not None and stored["source"] == source, "auto_advisory_checkpoint_receipt_missing")
        generation = self._generation(tx, source, pin, count, ref, receipt)
        _need(generation > 0 and _hex(receipt) and _hex(behavior)
              and _hex(row["candidate_sha256"]) and _hex(row["evaluation_sha256"])
              and ref == sha(canonical([conf["ledger_id"], self.scope, self.version, source, generation, behavior])),
              "auto_advisory_checkpoint_head_unverified")
        body = _decode_profile(stored["effect_json"])
        profile = _decode_profile(row["profile_json"])
        metrics = _decode_profile(row["admission_json"])
        sealed = {
            **_SCOPE_BITS, "schema": EFFECT, "scope": self.scope, "version": self.version,
            "source": source, "status": "promoted", "reason": None, "performed_effect": True,
            "active_revision": ref, "previous_revision": row["prior_revision"],
            "domain": pin["domain"], "source_sha256": pin["source_sha256"],
            "holdout_sha256": pin["holdout_sha256"], "candidate_sha256": row["candidate_sha256"],
            "evaluation_sha256": row["evaluation_sha256"], "behavior_sha256": behavior,
            "profile_sha256": sha(canonical(profile)), "evaluation": metrics, "at_ms": stored["at_ms"],
            "proposal_sha256": body.get("proposal_sha256"),
        }
        _need(profile.get("schema") == ADVICE and profile.get("source") == source
              and _valid_metrics(metrics) and _dominates(metrics) and _hex(sealed["proposal_sha256"])
              and type(stored["at_ms"]) is int and stored["at_ms"] > 0
              and canonical(sealed) == canonical(body) and sha(canonical(body)) == receipt,
              "auto_advisory_checkpoint_receipt_unverified")
        return dict(sealed, status="already_active", performed_effect=False, receipt_sha256=receipt,
                    license=pin["license"], source_use=pin["source_use"])

    @contextmanager
    def read_current(self, *, source):
        """Hold the same read snapshot through a duplicate's control commit."""
        with self._tx() as tx:
            yield self._current(tx, source)

    @contextmanager
    def read_checkpoint(self, *, source, candidate_sha256, evaluation_sha256):
        """An exact active receipt or None ONLY for a never-committed candidate."""
        _need(_hex(candidate_sha256) and _hex(evaluation_sha256), "exact_auto_advisory_checkpoint_required")
        with self._tx() as tx:
            active = self._current(tx, source)
            exact = tx.execute("""
                SELECT revision FROM revisions WHERE source=? AND candidate_sha256=? AND evaluation_sha256=? LIMIT 2
            """, (source, candidate_sha256, evaluation_sha256)).fetchall()
            if not exact:
                _need(active is None or active["candidate_sha256"] != candidate_sha256,
                      "auto_advisory_checkpoint_evaluation_mismatch")
                yield None
                return
            _need(len(exact) == 1 and active is not None and active["active_revision"] == exact[0]["revision"],
                  "auto_advisory_checkpoint_no_longer_current")
            yield active

    def promote(self, training_state, *, source):
        """Independently revalidate and apply a narrowly typed better advisory once."""
        _need(not self.read_only, "auto_advisory_read_only")
        path = self._separate(training_state)
        with self._tx() as tx:
            _, pin = self._source(tx, source)
            previous_head = self._head(tx, source)
        # Scopes not attached, disabled or unauthenticated are refused without writing
        # an observation to a catalog the caller has not shown permission to use.
        with _training_snapshot(path, self.scope) as snapshot:
            try:
                prop, capsule, trace, behavior, proposal_sha = _verify_training(
                    snapshot, self.scope, self.version, source, pin, previous_head[1])
            except AutoTrainingError as e:
                reject = e.code in {
                    "verified_current_training_candidate_required", "automatic_training_allows_packaged_holdout_only",
                    "auto_training_candidate_did_not_dominate", "auto_training_independent_recheck_rejected",
                    "auto_training_source_pin_mismatch", "auto_training_source_license_or_holdout_mismatch",
                    "auto_training_candidate_pin_mismatch", "auto_training_proposal_and_effective_benchmark_mismatch",
                    "fixed_auto_holdout_changed",
                }
                return self._pending(source, e.code, status="rejected" if reject else "reconcile_required")
            raw = canonical(capsule).decode("ascii")
            with self._tx(write=True) as tx:
                conf, now_pin = self._source(tx, source)
                counter, ref, effective = self._head(tx, source)
                current = self._revision(tx, ref)
                if current is not None:
                    try:
                        checked = self._current(tx, source)
                    except AutoTrainingError as exc:
                        return self._note(tx, "reconcile_required", source, row=current, reason=exc.code)
                    if (current["candidate_sha256"] == prop["candidate_sha256"]
                            and current["behavior_sha256"] == behavior and current["profile_json"] == raw):
                        return checked
                if now_pin != pin or (counter, ref, effective) != previous_head:
                    return self._note(tx, "reconcile_required", source, row=current,
                                      reason="auto_advisory_revision_changed_before_commit")
                seen = tx.execute("SELECT 1 FROM revisions WHERE source=? AND behavior_sha256=?",
                                  (source, behavior)).fetchone()
                if seen:
                    return self._note(tx, "rejected", source, row=current, reason="auto_behavior_already_processed")
                if current is not None:
                    try:
                        baseline_score, base, base_sha = _measure(source, pin, _decode_profile(effective))
                        lost = _loss(base, trace)
                        admitted = _decode_profile(current["admission_json"])
                        _need(_valid_metrics(admitted) and admitted == baseline_score
                              and current["behavior_sha256"] == base_sha, "active_advice_drift_run_independent_audit")
                    except (AutoTrainingError, training.IEHError, training.TrainingError, ImportError, OSError, TypeError,
                            KeyError, ValueError) as exc:
                        return self._note(tx, "reconcile_required", source, row=current,
                            reason=exc.code if isinstance(exc, AutoTrainingError) else "active_benchmark_unavailable")
                    if lost or prop["evaluation"]["candidate_correct"] <= baseline_score["candidate_correct"]:
                        return self._note(tx, "rejected", source, row=current,
                                          reason="no_strict_improvement_over_active_or_regressed")
                generation = counter + 1
                _need(0 < generation < 1 << 63, "auto_advisory_storage_limit")
                rev = sha(canonical([conf["ledger_id"], self.scope, self.version, source, generation, behavior]))
                payload = dict(self._view("promoted", source, applied=True),
                    candidate_sha256=prop["candidate_sha256"], active_revision=rev,
                    previous_revision=ref, domain=prop["domain"], source_sha256=pin["source_sha256"],
                    holdout_sha256=pin["holdout_sha256"], evaluation_sha256=prop["evaluation_sha256"],
                    behavior_sha256=behavior, profile_sha256=sha(raw.encode("ascii")),
                    proposal_sha256=proposal_sha, evaluation=prop["evaluation"], at_ms=self._now())
                payload.pop("receipt_sha256")
                out = self._effect(tx, payload)
                tx.execute("INSERT INTO revisions VALUES(?,?,?,?,?,?,?,?,?)",
                           (rev, source, ref, prop["candidate_sha256"], prop["evaluation_sha256"], behavior,
                            raw, canonical(prop["evaluation"]).decode("ascii"), out["receipt_sha256"]))
                tx.execute("""INSERT INTO heads VALUES(?,?,?,?) ON CONFLICT(source) DO UPDATE
                              SET version_counter=excluded.version_counter,revision=excluded.revision,
                                  effective_json=excluded.effective_json""", (source, generation, rev, raw))
                return out

    def audit(self, training_state, *, source):
        """Check the actual isolated advice via the fixed witness; unknown is not loss."""
        _need(not self.read_only, "auto_advisory_read_only")
        path = self._separate(training_state)
        with _training_snapshot(path, self.scope):
            with self._tx(write=True) as tx:
                _, pin = self._source(tx, source)
                counter, ref, effective = self._head(tx, source)
                current = self._revision(tx, ref)
                if current is None:
                    return self._view("no_active", source)
                try:
                    self._current(tx, source, audit=True)
                    _source_card(source, pin)
                    _need(current["source"] == source, "auto_advisory_active_source_mismatch")
                    admitted = _decode_profile(current["admission_json"])
                    _need(_valid_metrics(admitted) and _dominates(admitted), "auto_advisory_admission_unknown")
                    baseline, expected_trace, expected_behavior = _measure(source, pin, _decode_profile(current["profile_json"]))
                    score, actual_trace, actual_behavior = _measure(source, pin, _decode_profile(effective))
                    _need(admitted["cases"] == score["cases"] == baseline["cases"]
                          and admitted["baseline_correct"] == score["baseline_correct"] == baseline["baseline_correct"],
                          "auto_independent_benchmark_scope_changed")
                    lost = _loss(expected_trace, actual_trace)
                    grade_declined = score["candidate_correct"] < admitted["candidate_correct"]
                    real_regression = grade_declined or lost > 0 or score["regressions"] > 0 or score["safety_misses"] > 0
                    if not real_regression:
                        if (effective != current["profile_json"] or baseline != admitted
                                or expected_behavior != current["behavior_sha256"] or actual_behavior != expected_behavior):
                            return self._note(tx, "reconcile_required", source, row=current,
                                              reason="active_advice_differs_without_independent_regression")
                        return dict(self._note(tx, "healthy", source, row=current, receipt=current["receipt_sha256"]),
                                    validation_score=score, behavior_sha256=actual_behavior)
                    prior = self._revision(tx, current["prior_revision"])
                    if prior is not None:
                        pmetric, _, pbehavior = _measure(source, pin, _decode_profile(prior["profile_json"]))
                        _need(prior["source"] == source and pmetric == _decode_profile(prior["admission_json"])
                              and _dominates(pmetric) and pbehavior == prior["behavior_sha256"],
                              "auto_rollback_target_not_independently_verified")
                except (AutoTrainingError, training.IEHError, training.TrainingError, ImportError, OSError, TypeError,
                        KeyError, ValueError, RecursionError) as exc:
                    return self._note(tx, "reconcile_required", source, row=current,
                        reason=exc.code if isinstance(exc, AutoTrainingError) else "auto_independent_audit_unavailable")
                restore = None if prior is None else prior["revision"]
                profile = None if prior is None else prior["profile_json"]
                generation = counter+1
                _need(0 < generation < 1 << 63, "auto_advisory_storage_limit")
                payload = dict(self._view("rolled_back", source, row=prior, applied=True),
                    previous_revision=ref, tested_candidate_sha256=current["candidate_sha256"],
                    tested_effective_profile_sha256=sha(effective.encode("ascii")),
                    benchmark_candidate_correct_before=admitted["candidate_correct"],
                    independent_same_benchmark=score, exact_case_regressions=lost, behavior_sha256=actual_behavior,
                    holdout_sha256=pin["holdout_sha256"], source_sha256=pin["source_sha256"], at_ms=self._now())
                payload.pop("receipt_sha256")
                out = self._effect(tx, payload)
                tx.execute("UPDATE heads SET version_counter=?,revision=?,effective_json=? WHERE source=?",
                           (generation, restore, profile, source))
                return out

    def active(self, source):
        with self._tx() as tx:
            self._source(tx, source)
            _, revision, effective = self._head(tx, source)
            r = self._revision(tx, revision)
            try:
                self._current(tx, source)
            except AutoTrainingError as exc:
                return self._view("reconcile_required", source, reason=exc.code)
            effect = self._view("active" if r else "no_active", source, row=r,
                                receipt=None if r is None else r["receipt_sha256"])
            if r is not None:
                effect["advisory"] = _decode_profile(effective)
                effect["behavior_sha256"] = r["behavior_sha256"]
            return effect

    def status(self):
        """Read exact current local evidence without opening a training state or evaluating."""
        with self._tx() as tx:
            _, allowed = self._config(tx)
            a = {}
            for source in allowed:
                try:
                    current = self._current(tx, source)
                except AutoTrainingError as exc:
                    a[source] = {"status":"reconcile_required", "reason":exc.code, "revision":None,
                                 "candidate_sha256":None, "receipt_sha256":None, "behavior_sha256":None}
                    continue
                if current is not None:
                    a[source] = {"status":"active", "revision":current["active_revision"],
                                 "candidate_sha256":current["candidate_sha256"],
                                 "receipt_sha256":current["receipt_sha256"],
                                 "behavior_sha256":current["behavior_sha256"]}
            most_recent = tx.execute("SELECT * FROM observations ORDER BY at_ms DESC,rowid DESC LIMIT 1").fetchone()
            return {"schema": STATUS, "scope": self.scope, "version": self.version, "sources": list(allowed),
                    "active_count": sum(x["status"] == "active" for x in a.values()), "active": a,
                    "last_status": None if most_recent is None else most_recent["status"],
                    "last_source": None if most_recent is None else most_recent["source"],
                    "last_receipt_sha256": None if most_recent is None else most_recent["receipt_sha256"],
                    "last_observed_at_ms": None if most_recent is None else most_recent["at_ms"], **_SCOPE_BITS}


def read_status(path, *, scope, version):
    return AutoLedger(path, scope=scope, version=version, read_only=True).status()


class _Parser(argparse.ArgumentParser):
    def error(self, _message):
        raise AutoTrainingError("invalid_auto_promote_arguments")


def main(argv=None):
    try:
        p = _Parser(prog="ieh_training_auto_promote", allow_abbrev=False,
                    description="The isolated, independent Training advisory release boundary (no production effects).")
        p.add_argument("--state", type=Path, required=True)
        p.add_argument("--scope", required=True)
        p.add_argument("--version", required=True)
        d = p.add_subparsers(dest="action", required=True)
        init = d.add_parser("init", allow_abbrev=False)
        init.add_argument("--source", action="append", required=True)
        d.add_parser("status", allow_abbrev=False)
        active = d.add_parser("active", allow_abbrev=False)
        active.add_argument("--source", required=True)
        for n in ("promote", "audit"):
            v = d.add_parser(n, allow_abbrev=False)
            v.add_argument("--source", required=True)
            v.add_argument("--training-state", type=Path, required=True)
        args = p.parse_args(argv)
        meta = dict(scope=args.scope, version=args.version)
        if args.action == "init":
            result = AutoLedger.init(args.state, sources=args.source, **meta)
        else:
            st = AutoLedger(args.state, read_only=args.action in {"status", "active"}, **meta)
            if args.action == "status":
                result = st.status()
            elif args.action == "active":
                result = st.active(args.source)
            else:
                result = getattr(st, args.action)(args.training_state, source=args.source)
        print(canonical(result).decode("ascii"))
        return 0
    except AutoTrainingError as error:
        print(canonical({"status": "refused", "reason": error.code, **_SCOPE_BITS}).decode("ascii"))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
