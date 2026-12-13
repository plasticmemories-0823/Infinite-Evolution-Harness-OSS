"""Continuously validate explicitly pinned training sources; isolated advisories only."""
from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager
import fcntl
import os
from pathlib import Path
import re
import signal
import sqlite3
import stat
import sys
import tempfile
import threading
import time
from types import SimpleNamespace

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import ieh_training_mode as mode
import ieh_training_local_intake as local
from ieh_support import IEHError, canonical, issha, loads, sha
from ieh_modes import ModeError, State

STATUS = "ieh.training-auto-status/v1"
EVENT = "ieh.training-auto-event/v1"
EVIDENCE = "ieh.training-auto-evidence/v1"
DB = "ieh-training-auto.sqlite3"
RUN_LOCK = "ieh-training-auto.runner.lock"
APP_ID = 0x49454841
DB_VERSION = 1
SOURCES = ("gregorian", "external-recovery", "semver")
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,95}\Z")
SAFE_CODE = re.compile(r"[a-z][a-z0-9_:-]{0,139}\Z")
FLAGS = os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
LOCAL = {"runtime_changed": False, "model_weights_changed": False, "network_used": False,
         "remote_writes": 0, "published": False, "local_advisory_only": True,
         "native_background_wake": False}
SCHEMA = (
    """CREATE TABLE control(singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        scope_id TEXT NOT NULL, version TEXT NOT NULL, volume TEXT NOT NULL,
        enabled INTEGER NOT NULL CHECK(enabled IN (0,1)), epoch INTEGER NOT NULL,
        phase TEXT NOT NULL, reason TEXT, updated_at_ms INTEGER NOT NULL,
        revision INTEGER NOT NULL, last_receipt_sha256 TEXT, catalog_identity_sha256 TEXT)""",
    """CREATE TABLE pins(pin_sha256 TEXT PRIMARY KEY, source TEXT NOT NULL,
        specification_json TEXT NOT NULL, specification_sha256 TEXT NOT NULL,
        operation_id TEXT NOT NULL UNIQUE,
        status TEXT NOT NULL, added_at_ms INTEGER NOT NULL,
        candidate_sha256 TEXT, evaluation_sha256 TEXT, behavior_sha256 TEXT,
        receipt_sha256 TEXT, isolated_revision TEXT, error TEXT,
        calendar_intake_attempted INTEGER NOT NULL DEFAULT 0
          CHECK(calendar_intake_attempted IN (0,1)))""",
    """CREATE TABLE behaviors(source TEXT NOT NULL, behavior_sha256 TEXT NOT NULL,
        pin_sha256 TEXT NOT NULL REFERENCES pins(pin_sha256), receipt_sha256 TEXT NOT NULL,
        PRIMARY KEY(source,behavior_sha256))""",
)


class AutoError(ValueError):
    pass


class SourceRejected(AutoError):
    pass


def need(ok, code):
    if not ok:
        raise AutoError(code)


def _reason(err):
    code = getattr(err, "code", str(err) if type(err) is AutoError else None)
    return code if type(code) is str and SAFE_CODE.fullmatch(code) else "automatic_training_environment_unavailable"


def _now():
    return time.time_ns() // 1_000_000


def _regular(st):
    return (stat.S_ISREG(st.st_mode) and st.st_uid == os.geteuid()
            and st.st_nlink == 1 and stat.S_IMODE(st.st_mode) == 0o600)


def _scope_directory(path):
    p = Path(path)
    with mode.directory(p):
        pass
    return p


@contextmanager
def _tx(path, *, write=False, create=False, allow_missing=False):
    path = _scope_directory(path)
    conn = None
    with mode.directory(path) as d:
        if create:
            try:
                fd = os.open(DB, os.O_WRONLY | os.O_CREAT | os.O_EXCL | FLAGS, 0o600, dir_fd=d)
            except FileExistsError:
                pass
            else:
                os.close(fd)
                os.fsync(d)
        try:
            info = os.stat(DB, dir_fd=d, follow_symlinks=False)
        except FileNotFoundError:
            need(allow_missing, "automatic_training_not_initialized")
            yield None, mode.volume(d)
            return
        need(_regular(info), "automatic_training_state_not_private")
        try:
            conn = sqlite3.connect((path/DB).as_uri() + ("?mode=rw" if write else "?mode=ro"),
                                   uri=True, isolation_level=None, timeout=8)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA trusted_schema=OFF")
            conn.execute("PRAGMA foreign_keys=ON")
            if not write:
                conn.execute("PRAGMA query_only=ON")
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            after = os.stat(DB, dir_fd=d, follow_symlinks=False)
            need((info.st_dev, info.st_ino) == (after.st_dev, after.st_ino), "automatic_training_state_replaced")
            app = conn.execute("PRAGMA application_id").fetchone()[0]
            rev = conn.execute("PRAGMA user_version").fetchone()[0]
            if create and app == rev == 0 and not conn.execute("SELECT name FROM sqlite_schema LIMIT 1").fetchone():
                for statement in SCHEMA:
                    conn.execute(statement)
                conn.execute(f"PRAGMA application_id={APP_ID}")
                conn.execute(f"PRAGMA user_version={DB_VERSION}")
            else:
                need(app == APP_ID and rev == DB_VERSION, "wrong_automatic_training_database")
            yield conn, mode.volume(d)
            conn.commit()
        except sqlite3.Error as exc:
            raise AutoError("automatic_training_database_busy_or_invalid") from exc
        finally:
            if conn is not None:
                conn.close()


def _control(t, volume):
    v = t.execute("SELECT * FROM control WHERE singleton=1").fetchone()
    if v is not None:
        need(v["volume"] == volume and issha(v["scope_id"]) and ID.fullmatch(v["version"]),
             "automatic_training_moved_or_changed")
    return v


def _active(row, epoch):
    return row is not None and row["enabled"] == 1 and row["epoch"] == epoch


def _update(tx, phase, reason=None, *, receipt=None):
    tx.execute("""UPDATE control SET phase=?,reason=?,revision=revision+1,updated_at_ms=?,
                   last_receipt_sha256=coalesce(?,last_receipt_sha256) WHERE singleton=1""",
               (phase,reason,_now(),receipt))


def _freeze_failure(tx, reason):
    tx.execute("UPDATE control SET enabled=0,epoch=epoch+1 WHERE singleton=1")
    _update(tx, "stopped_on_failure", reason)


def _subdir(path, name):
    p = path/name
    with mode.directory(path) as d:
        try:
            os.mkdir(name,0o700,dir_fd=d)
            os.fsync(d)
        except FileExistsError:
            pass
    with mode.directory(p):
        pass
    return p


def _scope_mode(path, *, start=False):
    p = _subdir(path,"mode") if start else path/"mode"
    if start:
        c = mode._write_action(SimpleNamespace(state=p,action="enable"))
    else:
        c = mode.read_status(p)
    need(issha(c.get("scope_id")), "automatic_training_mode_scope_unavailable")
    return p,c["scope_id"]


def _guard_mode(path, expected, *, require_enabled=False):
    p = path/"mode"
    status = mode.read_status(p)
    need(status.get("scope_id") == expected, "automatic_training_mode_scope_changed")
    need(not require_enabled or status.get("enabled") is True, "automatic_training_mode_disabled")
    return p


def _catalog_identity(path):
    from ieh_training_auto_promote import DB_NAME

    try:
        with mode.directory(path/"advisory") as d:
            s=os.stat(DB_NAME,dir_fd=d,follow_symlinks=False)
            need(_regular(s),"isolated_advisory_catalog_not_private")
            return sha(canonical(["ieh-auto-advisory-db-identity/v1",s.st_dev,s.st_ino]))
    except OSError:
        raise AutoError("isolated_advisory_catalog_missing_or_replaced") from None


def _check_catalog_identity(path, control):
    need(issha(control["catalog_identity_sha256"])
         and _catalog_identity(path)==control["catalog_identity_sha256"],
         "isolated_advisory_catalog_missing_or_replaced")


def _promotion(path, *, control, initialize=False):
    from ieh_training_auto_promote import AutoLedger

    p = _subdir(path,"advisory") if initialize else path/"advisory"
    args = dict(scope=control["scope_id"],version=control["version"])
    if initialize:
        AutoLedger.init(p,sources=list(SOURCES),**args)
    return AutoLedger(p,**args)


def _attach_catalog(path, epoch):
    with _tx(path,write=True) as (t,v):
        c=_control(t,v)
        if not _active(c,epoch):
            return False
        if c["catalog_identity_sha256"] is None:
            _promotion(path,control=c,initialize=True)
            identity=_catalog_identity(path)
            t.execute("UPDATE control SET catalog_identity_sha256=? WHERE singleton=1",(identity,))
            _update(t,"catalog_attached")
        else:
            _check_catalog_identity(path,c)
            previous=_promotion(path,control=c).status()
            need(type(previous.get("active")) is dict, "isolated_advisory_reconciliation_required")
            for entry in previous["active"].values():
                need(type(entry) is dict, "isolated_advisory_reconciliation_required")
                need(entry.get("status") == "active",
                     entry.get("reason") or "isolated_advisory_reconciliation_required")
    return True


def _next_pending(tx, *, metadata_only=False):
    # Project and runner use identical priority. Status does not even select
    # the protected recipe or any possibly path-bearing specification.
    fields = "source,status,pin_sha256,operation_id" if metadata_only else "*"
    return tx.execute(f"""SELECT {fields} FROM pins WHERE status IN ('queued','evaluating','effect_pending')
        ORDER BY CASE status WHEN 'effect_pending' THEN 0 WHEN 'evaluating' THEN 1 ELSE 2 END,
                 added_at_ms,rowid LIMIT 1""").fetchone()


def _next_step(status, pending=None, problem=None):
    safe = (pending is not None and pending["source"] in SOURCES
            and issha(pending["pin_sha256"]) and issha(pending["operation_id"]))
    if pending is not None and not safe:
        problem = "automatic_training_pin_unverified"
    if status["scope_id"] is None:
        action, reason = "enable", "automatic_training_not_initialized"
    elif not status["enabled"]:
        stopped = status["phase"] == "stopped_on_failure"
        action = "resolve_blocker" if stopped else "enable"
        reason = status.get("reason")
        if type(reason) is not str or not SAFE_CODE.fullmatch(reason):
            reason = "automatic_training_reconciliation_required" if stopped else "automatic_training_off"
    elif problem:
        action, reason = "resolve_blocker", problem
    elif not status["runner_lock_held"]:
        action = "connect_runner"
        reason = ("pending_isolated_effect_receipt" if safe and pending["status"] == "effect_pending"
                  else "automatic_runner_not_connected")
    elif safe and pending["status"] == "effect_pending":
        action, reason = "reconcile_effect_receipt", "pending_isolated_effect_receipt"
    elif safe:
        action, reason = "evaluate_pinned_input", "authorized_input_ready"
    else:
        action, reason = "await_authorized_input", "no_new_authorized_pin"
    return {"action": action, "reason": reason, "source": pending["source"] if safe else None,
            "pin_sha256": pending["pin_sha256"] if safe else None,
            "operation_id": pending["operation_id"] if safe else None}


def _status(path, *, expected_scope_id=None):
    with _tx(path,allow_missing=True) as (t,v):
        c = _control(t,v) if t is not None else None
        if c is None:
            need(expected_scope_id is None,"training_auto_scope_mismatch")
            off = {"schema": STATUS,"scope_id":None,"version":None,"enabled":False,"epoch":0,
                   "phase":"off","revision":0,"observed_at_ms":_now(),"updated_at_ms":None,
                   "runner_lock_held":False,"active_work_confirmed":False,"queued_pins":0,"pending_pins":0,
                   "completed_pins":0,"rejected_pins":0,"distinct_behaviors":0,"last_receipt_sha256":None,
                   "isolated_active_count":None,"isolated_catalog_confirmed":False,**LOCAL}
            return dict(off, next_step=_next_step(off),
                        contribution_status="external_permission_not_verified_by_local_training")
        need(expected_scope_id is None or expected_scope_id == c["scope_id"],"training_auto_scope_mismatch")
        counts = {r["status"]:r["count"] for r in t.execute(
                  "SELECT status,count(*) AS count FROM pins GROUP BY status")}
        distinct = t.execute("SELECT count(*) FROM behaviors").fetchone()[0]
        pending = _next_pending(t, metadata_only=True)
        out = {"schema":STATUS,"scope_id":c["scope_id"],"version":c["version"],"enabled":bool(c["enabled"]),
               "epoch":c["epoch"],"phase":c["phase"],"reason":c["reason"],"revision":c["revision"],
               "observed_at_ms":_now(),"updated_at_ms":c["updated_at_ms"],
               "active_work_confirmed":False,"queued_pins":counts.get("queued",0),
               "pending_pins":sum(counts.get(k,0) for k in ("queued","evaluating","effect_pending")),
               "completed_pins":sum(counts.get(k,0) for k in ("complete","duplicate_behavior","verified_reference_only")),
               "rejected_pins":counts.get("rejected",0),"distinct_behaviors":distinct,
               "last_receipt_sha256":c["last_receipt_sha256"],**LOCAL}
    with mode.directory(path) as d:
        try:
            f=os.open(RUN_LOCK,os.O_RDONLY|FLAGS,dir_fd=d)
        except FileNotFoundError:
            out["runner_lock_held"]=False
        else:
            try:
                need(_regular(os.fstat(f)),"automatic_runner_lock_not_private")
                try:
                    fcntl.flock(f,fcntl.LOCK_SH|fcntl.LOCK_NB)
                    out["runner_lock_held"]=False
                except BlockingIOError:
                    out["runner_lock_held"]=True
            finally:
                os.close(f)
    # A lock isn't a proof of active work; it can be held during a normal wait.
    out["isolated_active_count"] = None
    out["isolated_catalog_confirmed"] = False
    try:
        from ieh_training_auto_promote import read_status as isolated_status

        _check_catalog_identity(path,c)
        a=isolated_status(path/"advisory",scope=out["scope_id"],version=out["version"])
        if (type(a) is dict and a.get("scope")==out["scope_id"] and a.get("version")==out["version"]
                and type(a.get("active_count")) is int and a["active_count"]>=0
                and type(a.get("active")) is dict
                and all(type(x) is dict and x.get("status")=="active" for x in a["active"].values())):
            out["isolated_active_count"]=a["active_count"]
            out["isolated_catalog_confirmed"]=True
            out["isolated_last_receipt_sha256"]=(a.get("last_receipt_sha256")
                if issha(a.get("last_receipt_sha256")) else None)
    except (IEHError, OSError, ValueError, RuntimeError, ImportError):
        pass
    problem = None
    if out["enabled"]:
        try:
            _guard_mode(path, c["scope_id"], require_enabled=True)
        except (IEHError, ModeError, OSError, ValueError, RuntimeError) as exc:
            reason = _reason(exc)
            problem = (reason if reason in ("automatic_training_mode_scope_changed", "automatic_training_mode_disabled")
                       else "automatic_training_mode_scope_unverified")
        if problem is None and c["catalog_identity_sha256"] is not None and not out["isolated_catalog_confirmed"]:
            problem = "isolated_advisory_reconciliation_required"
    out["next_step"] = _next_step(out, pending, problem)
    out["contribution_status"] = "external_permission_not_verified_by_local_training"
    return out


def read_status(path, *, expected_scope_id=None):
    """Redacted read-only projection. No creation, scan, evaluation or signing."""
    return _status(path,expected_scope_id=expected_scope_id)


def _bound_pin(t, c, current):
    """Join a verified catalog receipt to the original completed runner pin.

    Runner hashes describe projected rules; catalog hashes describe actual
    benchmark decisions. The shared receipt binds these different hashes.
    """
    row = t.execute("""SELECT p.* FROM behaviors b JOIN pins p ON p.pin_sha256=b.pin_sha256
        WHERE b.source=? AND b.receipt_sha256=? AND p.source=b.source AND p.receipt_sha256=b.receipt_sha256
        AND p.behavior_sha256=b.behavior_sha256 AND p.status='complete'""",
        (current["source"], current["receipt_sha256"])).fetchone()
    need(row is not None and row["isolated_revision"] == current["active_revision"]
         and row["candidate_sha256"] == current["candidate_sha256"]
         and row["evaluation_sha256"] == current["evaluation_sha256"] and issha(row["behavior_sha256"])
         and row["operation_id"] == sha(canonical(["ieh-training-auto-operation/v1", c["scope_id"],
                                                   c["version"], row["pin_sha256"]])),
         "automatic_advisory_control_receipt_unverified")
    spec = _pinned(row)
    need("local_intake" not in spec and spec["sealed_source_sha256"] == current["source_sha256"]
         and spec["sealed_candidate_sha256"] == current["candidate_sha256"],
         "automatic_advisory_control_receipt_unverified")
    return row


def evidence(path, *, scope_id, version, source):
    """Read both ledgers in order. Receipt verification is not a new evaluation."""
    need(source in SOURCES, "automatic_source_specification_unregistered")
    with _tx(path) as (t, v):
        c = _control(t, v)
        need(c is not None and c["scope_id"] == scope_id and c["version"] == version,
             "automatic_evidence_scope_or_version_mismatch")
        _check_catalog_identity(path, c)
        base = {"schema": EVIDENCE, "scope_id": scope_id, "version": version, "source": source,
                "recomputed": False, "performed_effect": False, "official_contribution_sent": False, **LOCAL}
        with _promotion(path, control=c).read_current(source=source) as current:
            if current is None:
                return dict(base, status="no_active", receipt_sha256=None)
            row = _bound_pin(t, c, current)
            fields = ("domain", "source_sha256", "license", "source_use", "candidate_sha256", "holdout_sha256",
                      "evaluation_sha256", "evaluation", "behavior_sha256", "proposal_sha256", "active_revision",
                      "receipt_sha256", "at_ms")
            return dict(base, status="verified_active", pin_sha256=row["pin_sha256"], operation_id=row["operation_id"],
                        **{key: current[key] for key in fields})


def _specification(source, *, receiver=None, holdout=None, holdout_sha256=None):
    need(source in SOURCES,"automatic_source_specification_unregistered")
    if source == "gregorian" and receiver is None:
        need(holdout is None and holdout_sha256 is None,"gregorian_uses_its_fixed_date_witness")
        c=mode._calendar_source()
        return {"source":source,"sealed_source_sha256":c["source_sha256"],
                "sealed_candidate_sha256":c["candidate_sha256"],"selection":None,
                "evidence_input_sha256":sha(canonical(["program-local-signed-calendar",c["source_sha256"]])),
                "program_generated_scope_attestation":True}
    frozen=mode._selection(SimpleNamespace(source=source,receiver=receiver,holdout=holdout,
                                          holdout_sha256=holdout_sha256))
    if source=="external-recovery":
        from ieh_training_external_recovery import PINNED_HOLDOUT_SHA256

        sealed=frozen["holdout_sha256"] or PINNED_HOLDOUT_SHA256
        need(issha(sealed),"recovery_holdout_must_be_independently_pinned")
    elif source=="semver":
        sealed=frozen["holdout_sha256"]
    else:
        verified=mode._calendar_candidate(frozen)
        need(verified is not None,"verified_gregorian_receipt_required_for_manual_pin")
        # Public signer/receiver provenance is meaningful; its path is not.
        sealed=verified["details"]["signed_receipt_sha256"]
    return {"source":source,"sealed_source_sha256":frozen["source_sha256"],
            "sealed_candidate_sha256":frozen["candidate_sha256"],"selection":frozen,
            "evidence_input_sha256":sealed,"program_generated_scope_attestation":False}


def _content_sha(spec):
    return sha(canonical(["ieh-training-auto-content-pin/v1", spec["source"], spec["sealed_source_sha256"],
                          spec["sealed_candidate_sha256"], spec["evidence_input_sha256"]]))


def _insert(tx, control, spec):
    raw=canonical(spec)
    seed=_content_sha(spec)
    op=sha(canonical(["ieh-training-auto-operation/v1",control["scope_id"],control["version"],seed]))
    result=tx.execute("""INSERT INTO pins(pin_sha256,source,specification_json,specification_sha256,operation_id,status,added_at_ms)
        VALUES(?,?,?,?,?,'queued',?) ON CONFLICT(pin_sha256) DO NOTHING""",
        (seed,spec["source"],raw.decode("ascii"),sha(raw),op,_now()))
    return seed,result.rowcount == 1


def enable(path, version):
    need(type(version) is str and ID.fullmatch(version),"exact_authorized_training_release_version_required")
    path=_scope_directory(path)
    with _tx(path,write=True,create=True) as (t,v):
        c=_control(t,v)
        if c:
            need(c["version"]==version,"automatic_training_release_mismatch")
            _guard_mode(path,c["scope_id"])
            if c["enabled"]==0:
                t.execute("UPDATE control SET enabled=1,epoch=epoch+1 WHERE singleton=1")
                _update(t,"enabled")
        else:
            need(not os.path.lexists(path/"mode") and not os.path.lexists(path/"advisory"),
                 "automatic_training_requires_new_dedicated_scope")
            _,scope=_scope_mode(path,start=True)
            t.execute("INSERT INTO control VALUES(1,?,?,?,1,1,'enabled',NULL,?,1,NULL,NULL)",(scope,version,v,_now()))
            c=_control(t,v)
            for source in SOURCES:
                try:
                    spec=_specification(source)
                except (IEHError, ModeError, OSError, ValueError, RuntimeError, ImportError) as e:
                    error=_reason(e)
                    bad=sha(canonical(["ieh-initial-source-refused",source,version,error]))
                    spec={"source":source,"sealed_source_sha256":bad,"sealed_candidate_sha256":bad,
                          "evidence_input_sha256":bad,"selection":None,
                          "program_generated_scope_attestation":False}
                    key,_=_insert(t,c,spec)
                    t.execute("UPDATE pins SET status='rejected',error=? WHERE pin_sha256=?",(error,key))
                else:
                    _insert(t,c,spec)
    return read_status(path)


def pin(path, source, *, receiver=None, holdout=None, holdout_sha256=None, source_sha256=None):
    with _tx(path) as (t, v):
        initial = _control(t, v)
        need(initial is not None and initial["enabled"] == 1, "automatic_training_off")
        _guard_mode(path, initial["scope_id"], require_enabled=True)
    spec=_specification(source,receiver=receiver,holdout=holdout,holdout_sha256=holdout_sha256)
    need(source_sha256 is None or source_sha256==spec["sealed_source_sha256"],
         "authorized_source_pin_mismatch")
    with _tx(path,write=True) as (t,v):
        c=_control(t,v)
        need(_active(c, initial["epoch"]) and c["scope_id"] == initial["scope_id"],
             "automatic_training_authorization_changed_during_pin")
        _guard_mode(path, c["scope_id"], require_enabled=True)
        key,new=_insert(t,c,spec)
        if new:
            _update(t,"new_pin_queued")
    return {**read_status(path),"pin_sha256":key,"new_pin":new}



def _local_control(t, v, scope_id, version, *, enabled=False):
    c = _control(t, v)
    need(c is not None and issha(scope_id) and c["scope_id"] == scope_id and c["version"] == version,
         "local_witness_training_scope_or_version_mismatch")
    need(not enabled or c["enabled"] == 1, "automatic_training_off")
    return c


def _local_link(c, q):
    input_receipt = q.get("local_intake")
    selected = q.get("selection")
    need(q["source"] == "semver" and type(input_receipt) is dict and type(selected) is dict
         and selected.get("source") == "semver" and selected.get("holdout") is None,
         "invalid_local_witness_pin")
    local.validate(input_receipt, scope_id=c["scope_id"], version=c["version"],
                   source_sha256=q["sealed_source_sha256"])
    need(input_receipt["authorized_epoch"] <= c["epoch"]
         and q["evidence_input_sha256"] == local.pin_witness_digest(input_receipt),
         "local_witness_epoch_or_pin_mismatch")
    return input_receipt


def local_intake_status(path, *, scope_id, version, pin_sha256):
    need(issha(pin_sha256), "exact_local_witness_pin_required")
    with _tx(path) as (t, v):
        c = _local_control(t, v, scope_id, version)
        row = t.execute("SELECT * FROM pins WHERE pin_sha256=?", (pin_sha256,)).fetchone()
        need(row is not None, "local_witness_pin_not_found")
        q = _pinned(row)
        intake = _local_link(c, q)
        proof, proof_sha = local.stored_review(t, pin_sha256)
        need(proof is None or proof.get("admission_sha256") == intake["admission_sha256"],
             "local_witness_evaluation_scope_mismatch")
        receipt_state = "none"
        if row["receipt_sha256"] is not None:
            try:
                _check_catalog_identity(path, c)
                with _promotion(path, control=c).read_current(source="semver") as current:
                    if current is None or current["receipt_sha256"] != row["receipt_sha256"]:
                        receipt_state = "historical"
                    else:
                        original = _bound_pin(t, c, current)
                        need(original["behavior_sha256"] == row["behavior_sha256"],
                             "local_witness_advisory_behavior_mismatch")
                        receipt_state = "active"
            except (IEHError, OSError, ValueError, RuntimeError, ImportError):
                receipt_state = "unverified"
        return {"schema": local.STATUS, "status": row["status"], "source": "semver",
                "scope_id": scope_id, "version": version, "authorized_epoch": intake["authorized_epoch"],
                "authorization_enabled": bool(c["enabled"]), "current_epoch": c["epoch"],
                "authorization_current": bool(c["enabled"]) and c["epoch"] == intake["authorized_epoch"],
                "pin_sha256": pin_sha256,
                "origin": local.ORIGIN, "permission": local.PERMISSION, "owner_attested_not_public_license": True,
                "source_sha256": intake["source_sha256"], "material_sha256": intake["material_sha256"],
                "batch_identity_sha256": local.batch_identity(intake, q["sealed_candidate_sha256"]),
                "raw_material_sha256": intake["raw_material_sha256"], "admission_sha256": intake["admission_sha256"],
                "evaluation": proof, "evaluation_sha256": proof_sha,
                "reference_evaluation_sha256": row["evaluation_sha256"],
                "isolated_advisory_receipt_sha256": row["receipt_sha256"],
                "receipt_state": receipt_state,
                "reason": row["error"], **LOCAL}


def _local_batch(t, c, spec):
    """Build a v1-compatible equivalence index once, under the intake writer lock."""
    if t.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='local_semver_batches'").fetchone() is None:
        t.execute("""CREATE TABLE local_semver_batches(
            identity TEXT PRIMARY KEY, pin_sha256 TEXT UNIQUE NOT NULL REFERENCES pins(pin_sha256))""")
        # Preserve every historical receipt, including earlier mirrored
        # admissions. Only the earliest matching authorization is reusable.
        for row in t.execute("SELECT * FROM pins WHERE source='semver' ORDER BY rowid"):
            old = _pinned(row)
            if "local_intake" in old:
                digest = local.batch_identity(_local_link(c, old), old["sealed_candidate_sha256"])
                t.execute("INSERT INTO local_semver_batches VALUES(?,?) ON CONFLICT(identity) DO NOTHING",
                          (digest, row["pin_sha256"]))
    identity = local.batch_identity(spec["local_intake"], spec["sealed_candidate_sha256"])
    previous = t.execute("SELECT pin_sha256 FROM local_semver_batches WHERE identity=?", (identity,)).fetchone()
    if previous is None:
        key, new = _insert(t, c, spec)
        need(new, "local_witness_batch_index_mismatch")
        t.execute("INSERT INTO local_semver_batches VALUES(?,?)", (identity, key))
        return key, True
    key = previous["pin_sha256"]
    row = t.execute("SELECT * FROM pins WHERE pin_sha256=?", (key,)).fetchone()
    need(row is not None, "local_witness_batch_index_mismatch")
    old = _pinned(row)
    need(local.batch_identity(_local_link(c, old), old["sealed_candidate_sha256"]) == identity,
         "local_witness_batch_index_mismatch")
    return key, False


def admit_local(path, *, scope_id, version, material, material_sha256, allow_local_use=False):
    need(allow_local_use is True, "explicit_local_witness_permission_required")
    need(issha(material_sha256), "exact_local_witness_input_sha256_required")
    with _tx(path) as (t, v):
        epoch = _local_control(t, v, scope_id, version, enabled=True)["epoch"]
    _guard_mode(path, scope_id, require_enabled=True)
    recipe = _specification("semver")  # Still the fixed upstream source and fixed packaged independent holdout.
    approved = local.admit_payload(material, material_sha256, scope_id=scope_id, version=version, epoch=epoch,
                                   source_sha256=recipe["sealed_source_sha256"])
    spec = dict(recipe, local_intake=approved, evidence_input_sha256=local.pin_witness_digest(approved))
    need(len(canonical(spec)) <= 32768, "local_witness_pin_too_large")
    with _tx(path, write=True) as (t, v):
        c = _local_control(t, v, scope_id, version, enabled=True)
        need(c["epoch"] == epoch, "local_witness_authorization_changed_during_intake")
        _guard_mode(path, scope_id, require_enabled=True)
        key, new = _local_batch(t, c, spec)
        if new:
            t.execute(local.CREATE)
            _update(t, "new_local_witness_queued")
    result = local_intake_status(path, scope_id=scope_id, version=version, pin_sha256=key)
    return {**result, "new_pin": new, "submitted_raw_material_sha256": material_sha256}


def _measure_local(c, q):
    intake = _local_link(c, q)
    need(intake["authorized_epoch"] == c["epoch"], "local_witness_authorization_epoch_expired")
    return local.evaluate(intake, scope_id=c["scope_id"], version=c["version"],
                          source_sha256=q["sealed_source_sha256"], candidate_sha256=q["sealed_candidate_sha256"])


def _save_local_evaluation(path, c, p, proof):
    with _tx(path, write=True) as (t, v):
        current = _control(t, v)
        if not _active(current, c["epoch"]):
            return None
        live = t.execute("SELECT * FROM pins WHERE pin_sha256=?", (p["pin_sha256"],)).fetchone()
        need(live is not None and live["status"] == "evaluating"
             and live["specification_sha256"] == p["specification_sha256"], "local_witness_evaluation_not_current")
        return local.record_review(t, p["pin_sha256"], proof)


def stop(path):
    with _tx(path,write=True,allow_missing=True) as (t,v):
        c=_control(t,v) if t is not None else None
        if c is not None and c["enabled"]==1:
            t.execute("UPDATE control SET enabled=0,epoch=epoch+1 WHERE singleton=1")
            _update(t,"stopped","operator_stop")
    return read_status(path)


@contextmanager
def _runner(path):
    with mode.directory(path) as d:
        f=os.open(RUN_LOCK,os.O_WRONLY|os.O_CREAT|FLAGS,0o600,dir_fd=d)
        try:
            need(_regular(os.fstat(f)),"automatic_runner_lock_not_private")
            try:
                fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                raise AutoError("automatic_runner_already_connected") from None
            yield
        finally:
            os.close(f)


def _program_calendar(path):
    """Only this new locally authorized scope; no user/approval keys read."""
    from ieh_training import AUTH_FILE, TRUST_FILE, create_authority, trust

    receiver=_subdir(path,"calendar-receiver")
    signer=path/"calendar-signer"
    if not signer.exists():
        # A process exit during key creation never publishes a partial signer.
        with tempfile.TemporaryDirectory(prefix=".calendar-stage-",dir=path) as d:
            stage=Path(d)/"local"
            create_authority(stage)
            os.rename(stage,signer)
            with mode.directory(path) as fd:
                os.fsync(fd)
    with mode.directory(signer):
        pass
    if not (receiver/TRUST_FILE).exists():
        trust(State(receiver,create=False),signer/AUTH_FILE)
    return receiver,signer


def _job_snapshot(path, epoch):
    # The idle path only performs one short read. Do not contend for a write
    # reservation or make periodic updates when there is no authorized input.
    with _tx(path) as (r,v):
        c=_control(r,v)
        if not _active(c,epoch):
            return None,None
        _check_catalog_identity(path,c)
        _guard_mode(path,c["scope_id"],require_enabled=True)
        if c["phase"]=="waiting_no_new_source" and _next_pending(r) is None:
            return dict(c),None
    with _tx(path,write=True) as (t,v):
        c=_control(t,v)
        if not _active(c,epoch):
            return None,None
        p=_next_pending(t)
        if p is None:
            if c["phase"]!="waiting_no_new_source":
                _update(t,"waiting_no_new_source")
            return dict(c),None
        if p["status"]=="queued":
            t.execute("UPDATE pins SET status='evaluating' WHERE pin_sha256=?",(p["pin_sha256"],))
            _update(t,"evaluating")
        return dict(c),dict(p)


def _pinned(p):
    raw=p["specification_json"].encode("ascii")
    need(sha(raw)==p["specification_sha256"],"automatic_training_pin_corrupt")
    q=loads(raw,32768,"invalid_automatic_training_pin")
    need(q.get("source")==p["source"] and p["source"] in SOURCES
         and type(q.get("program_generated_scope_attestation")) is bool
         and all(issha(q.get(k)) for k in ("sealed_source_sha256","sealed_candidate_sha256","evidence_input_sha256"))
         and _content_sha(q)==p["pin_sha256"],"invalid_automatic_training_pin")
    return q


def _reserve_calendar_once(path, epoch, pin_sha):
    with _tx(path,write=True) as (t,v):
        c=_control(t,v)
        need(_active(c,epoch),"automatic_training_revoked_before_calendar_intake")
        row=t.execute("SELECT calendar_intake_attempted,status FROM pins WHERE pin_sha256=?",
                      (pin_sha,)).fetchone()
        need(row is not None and row["status"]=="evaluating","automatic_calendar_pin_not_current")
        if row["calendar_intake_attempted"]:
            raise SourceRejected("calendar_prior_attempt_has_no_verified_receipt")
        t.execute("UPDATE pins SET calendar_intake_attempted=1 WHERE pin_sha256=?",(pin_sha,))


def _prepare_source(path, pinned):
    source=pinned["source"]
    selected=pinned["selection"]
    signer=None
    if pinned["program_generated_scope_attestation"]:
        need(source=="gregorian" and selected is None,"invalid_calendar_auto_source_pin")
        receiver,signer=_program_calendar(path)
        hold=None; hsha=None
    else:
        need(type(selected) is dict,"invalid_automatic_training_pin")
        receiver=Path(selected["receiver"]) if source=="gregorian" else None
        hold=Path(selected["holdout"]) if selected.get("holdout") is not None else None
        hsha=selected.get("holdout_sha256") if source=="external-recovery" else None
    args=SimpleNamespace(source=source,receiver=receiver,holdout=hold,holdout_sha256=hsha)
    current=mode._selection(args)
    need(current["source_sha256"]==pinned["sealed_source_sha256"]
         and current["candidate_sha256"]==pinned["sealed_candidate_sha256"]
         and (selected is None or current==selected),"authorized_source_changed_after_pin")
    return args,signer,current


def _evaluate(path, c, p):
    pinned=_pinned(p)  # A corrupt control DB is not a private source rejection.
    child=_guard_mode(path,c["scope_id"],require_enabled=True)
    try:
        if "local_intake" in pinned:
            witness = _measure_local(c, pinned)
            extra_sha = _save_local_evaluation(path, c, p, witness)
            if extra_sha is None:
                raise AutoError("local_witness_authorization_ended")
            _emit("local_witness_evaluated", scope_id=c["scope_id"], pin_sha256=p["pin_sha256"],
                  evaluation_sha256=extra_sha, passed=witness["passed"])
            need(witness["passed"], "local_witness_independent_evaluation_rejected")
        selected,signer,frozen=_prepare_source(path,pinned)
        if p["source"]=="gregorian":
            prior=mode._calendar_candidate(frozen)
            if prior is None:
                need(signer is not None,"verified_gregorian_receipt_required")
                _reserve_calendar_once(path,c["epoch"],p["pin_sha256"])
                # Signed local admission belongs to the individual source,
                # not the shared mode scope. A stale pending attempt must
                # never block independent sources or sign the same item twice.
                mode._new_calendar(frozen,signer)
        selected.state=child;selected.action="select"
        mode._write_action(selected)
        view=mode._write_action(SimpleNamespace(state=child,action="run",authority=None))
        need(view["phase"]=="pending_review" and view["independently_verified"] is True
             and view["candidate_sha256"]==pinned["sealed_candidate_sha256"]
             and issha(view["independent_evidence_sha256"]),"automatic_evaluation_not_verified")
    except (IEHError, ModeError, OSError, ValueError, RuntimeError) as e:
        # If the common mode can no longer be read, this is not just one input.
        _guard_mode(path,c["scope_id"],require_enabled=True)
        code=_reason(e)
        if code in ("training_scope_busy", "reconcile_prior_exact_training_attempt",
                    "automatic_training_database_busy_or_invalid","automatic_training_moved_or_changed"):
            raise AutoError(code) from None
        raise SourceRejected(code) from None
    checked=mode.review(child,p["source"])["record"]
    need(checked["candidate_sha256"]==view["candidate_sha256"]
         and checked["independent_evidence_sha256"]==view["independent_evidence_sha256"],
         "automatic_evaluation_record_changed")
    details=checked["details"]
    if p["source"]=="gregorian":
        behavior=details["date_domain"]["candidate_behavior_sha256"]
    elif p["source"]=="external-recovery":
        advisory=details["advisory_candidate"]
        behavior=sha(canonical(["recovery-advisory-behavior/v1",
                                sorted((a["id"],a["advisory"]) for a in advisory["rules"])]))
    else:
        advisory=details["candidate"]
        behavior=sha(canonical(["semver-advisory-behavior/v1",sorted(advisory["features"]),
                                advisory["max_input_ascii_characters"]]))
    need(issha(behavior),"automatic_behavior_fingerprint_invalid")
    return view["candidate_sha256"],view["independent_evidence_sha256"],behavior


def _note_evaluation(path, epoch, p, result):
    candidate,evaluation,behavior=result
    with ExitStack() as snapshot, _tx(path,write=True) as (t,v):
        c=_control(t,v)
        if not _active(c,epoch):
            return None
        witness_pin = "local_intake" in _pinned(p)
        previous=t.execute("SELECT receipt_sha256 FROM behaviors WHERE source=? AND behavior_sha256=?",
                           (p["source"],behavior)).fetchone()
        if previous:
            # A historical behavior prevents a repeat effect, not proof that
            # its old receipt is still active. Keep this snapshot until COMMIT.
            _check_catalog_identity(path, c)
            current = snapshot.enter_context(_promotion(path, control=c).read_current(source=p["source"]))
            receipt = None
            if current is not None:
                original = _bound_pin(t, c, current)
                if original["behavior_sha256"] == behavior:
                    need(current["receipt_sha256"] == previous["receipt_sha256"],
                         "automatic_advisory_control_receipt_unverified")
                    receipt = current["receipt_sha256"]
            status = "duplicate_behavior" if receipt else "verified_reference_only"
        elif witness_pin:
            # Supplemental local evidence never authorizes a revision. The
            # original packaged pin alone can write the isolated advisory.
            status="verified_reference_only"
            receipt=None
        else:
            status="effect_pending"
            receipt=None
        t.execute("""UPDATE pins SET status=?,candidate_sha256=?,evaluation_sha256=?,behavior_sha256=?,
                   receipt_sha256=? WHERE pin_sha256=? AND status='evaluating'""",
                  (status,candidate,evaluation,behavior,receipt,p["pin_sha256"]))
        _update(t,status,receipt=receipt)
        return {"status":status,"source":p["source"],"candidate_sha256":candidate,
                "evaluation_sha256":evaluation,"receipt_sha256":receipt}


def _effect(path, epoch, p):
    # Serialize authority/stop with an exact, durable checkpoint. If the
    # independent catalog already committed, its read snapshot stays open
    # until the control transaction commits; do not reassess old input.
    with ExitStack() as prior_effect, _tx(path,write=True) as (t,v):
        c=_control(t,v)
        if not _active(c,epoch):
            return None
        q=t.execute("SELECT * FROM pins WHERE pin_sha256=?",(p["pin_sha256"],)).fetchone()
        need(q is not None and q["status"]=="effect_pending","automatic_effect_binding_not_current")
        need("local_intake" not in _pinned(q), "local_witness_has_no_promotion_authority")
        child=_guard_mode(path,c["scope_id"],require_enabled=True)
        _check_catalog_identity(path,c)
        ledger=_promotion(path,control=c)
        effect=prior_effect.enter_context(ledger.read_checkpoint(source=q["source"],
            candidate_sha256=q["candidate_sha256"],evaluation_sha256=q["evaluation_sha256"]))
        reconciled=effect is not None
        if not reconciled:
            prior_effect.close()
            snap=mode.read_status(child,expected_scope_id=c["scope_id"])
            need(snap["enabled"] is True and snap["phase"]=="pending_review" and snap["independently_verified"] is True
                 and snap["selected_source"]==q["source"] and snap["candidate_sha256"]==q["candidate_sha256"]
                 and snap["independent_evidence_sha256"]==q["evaluation_sha256"],
                 "automatic_effect_does_not_match_frozen_evidence")
            effect=ledger.promote(child,source=q["source"])
        which=effect.get("status") if type(effect) is dict else None
        if which=="rejected":
            reason=effect.get("reason")
            if type(reason) is not str or not SAFE_CODE.fullmatch(reason):
                reason="independent_automatic_review_rejected"
            t.execute("UPDATE pins SET status='rejected',error=? WHERE pin_sha256=?",(reason,q["pin_sha256"]))
            _update(t,"source_rejected",reason)
            return {"status":"source_rejected","source":q["source"],"review_status":which,"reason":reason}
        if which not in ("promoted","already_active"):
            reason=effect.get("reason") if type(effect) is dict else None
            if type(reason) is not str or not SAFE_CODE.fullmatch(reason):
                reason="automatic_effect_reconcile_required"
            t.execute("UPDATE pins SET error=? WHERE pin_sha256=?",(reason,q["pin_sha256"]))
            _freeze_failure(t,reason)
            return {"status":"stopped_on_failure","source":q["source"],"review_status":which,"reason":reason}
        receipt,active=effect.get("receipt_sha256"),effect.get("active_revision")
        need(effect.get("source")==q["source"] and effect.get("scope")==c["scope_id"]
             and effect.get("version")==c["version"]
             and effect.get("candidate_sha256")==q["candidate_sha256"]
             and effect.get("evaluation_sha256")==q["evaluation_sha256"]
             and issha(receipt) and issha(active),"automatic_advisory_receipt_scope_mismatch")
        t.execute("""INSERT INTO behaviors(source,behavior_sha256,pin_sha256,receipt_sha256)
                     VALUES(?,?,?,?)""",(q["source"],q["behavior_sha256"],q["pin_sha256"],receipt))
        t.execute("UPDATE pins SET status='complete',receipt_sha256=?,isolated_revision=?,error=NULL WHERE pin_sha256=?",
                  (receipt,active,q["pin_sha256"]))
        _update(t,"advisory_verified_in_isolation",receipt=receipt)
        return {"status":"advisory_verified_in_isolation","review_status":which,"source":q["source"],
                "candidate_sha256":q["candidate_sha256"],"receipt_sha256":receipt,"isolated_revision":active,
                "operation_id":q["operation_id"],"pin_sha256":q["pin_sha256"],
                "reconciled_from_receipt":reconciled,"performed_effect":effect.get("performed_effect") is True}


def _reject_source(path, epoch, p, code):
    with _tx(path,write=True) as (t,v):
        if not _active(_control(t,v),epoch):
            return False
        updated=t.execute("UPDATE pins SET status='rejected',error=? WHERE pin_sha256=? AND status='evaluating'",
                          (code,p["pin_sha256"]))
        need(updated.rowcount==1,"automatic_training_source_rejection_raced")
        _update(t,"source_rejected",code)
        return True


def _failed(path, epoch, p, code):
    with _tx(path,write=True) as (t,v):
        c=_control(t,v)
        if not _active(c,epoch):
            return
        if p is not None:
            # Do not erase an effect whose independent ledger may have committed.
            t.execute("""UPDATE pins SET status=CASE WHEN status='effect_pending'
                 THEN status ELSE 'rejected' END,error=? WHERE pin_sha256=?""",(code,p["pin_sha256"]))
        _freeze_failure(t,code)


def _emit(event, **data):
    sys.stdout.buffer.write(canonical({"schema":EVENT,"event":event,"observed_at_ms":_now(),**LOCAL,**data})+b"\n")
    sys.stdout.buffer.flush()


def run(path, *, idle_seconds=3, expected_scope_id=None, quit_event=None):
    need(type(idle_seconds) is int and 1<=idle_seconds<=120,"invalid_idle_poll_interval")
    event=quit_event if quit_event is not None else threading.Event()
    path=_scope_directory(path)
    with _runner(path):
        begin=read_status(path,expected_scope_id=expected_scope_id)
        need(begin["enabled"],"automatic_training_off")
        scope,epoch=begin["scope_id"],begin["epoch"]
        try:
            _guard_mode(path,scope,require_enabled=True)
            if not _attach_catalog(path,epoch):
                _emit("runner_stopped",scope_id=scope,reason="owner_stop_or_epoch_changed")
                return 0
        except (AutoError,IEHError,ModeError,OSError,ValueError,RuntimeError,ImportError) as e:
            _failed(path,epoch,None,_reason(e))
            _emit("runner_stopped",scope_id=scope,reason=_reason(e))
            return 4
        _emit("runner_connected",scope_id=scope,epoch=epoch,restored_behaviors=begin["distinct_behaviors"])
        idle=False
        while not event.is_set():
            p=None
            try:
                c,p=_job_snapshot(path,epoch)
                if c is None:
                    _emit("runner_stopped",scope_id=scope,reason="owner_stop_or_epoch_changed")
                    return 0
                if p is None:
                    if not idle:
                        _emit("waiting_no_new_source",scope_id=scope,epoch=epoch)
                        idle=True
                    event.wait(idle_seconds)
                    continue
                idle=False
                if p["status"]!="effect_pending":
                    _emit("evaluating_pinned_source",scope_id=scope,source=p["source"],operation_id=p["operation_id"])
                    try:
                        measured=_evaluate(path,c,p)
                    except SourceRejected as er:
                        code=_reason(AutoError(str(er)))
                        if _reject_source(path,epoch,p,code):
                            _emit("source_rejected",scope_id=scope,source=p["source"],reason=code)
                        continue
                    result=_note_evaluation(path,epoch,p,measured)
                    if result is None:
                        continue
                    if result["status"] in ("duplicate_behavior","verified_reference_only"):
                        _emit("checkpoint_verified",scope_id=scope,**result)
                        continue
                if event.is_set():
                    break
                outcome=_effect(path,epoch,p)
                if outcome is not None:
                    out_event={"stopped_on_failure":"runner_stopped","source_rejected":"source_rejected"}.get(
                        outcome["status"],"checkpoint_reconciled" if outcome.get("reconciled_from_receipt") else "checkpoint_verified")
                    _emit(out_event,scope_id=scope,**outcome)
                    if outcome["status"]=="stopped_on_failure":
                        return 4
            except (AutoError, IEHError, ModeError, OSError, ValueError, RuntimeError, ImportError) as exc:
                code=_reason(exc)
                _failed(path,epoch,p,code)
                _emit("runner_stopped",scope_id=scope,reason=code)
                return 4
        _emit("runner_disconnected",scope_id=scope,reason="process_exit_durable_permission_unchanged")
    return 0


class Parser(argparse.ArgumentParser):
    def error(self,_reason):
        raise AutoError("invalid_automatic_training_arguments")


def cli(argv=None):
    p=Parser(prog="ieh-training-auto",allow_abbrev=False,
             description="Explicit, durable local-only Training runner. Does not launch models or install a scheduler.")
    p.add_argument("--state",type=Path,required=True,help="existing dedicated 0700 directory")
    s=p.add_subparsers(dest="action",required=True)
    e=s.add_parser("enable",allow_abbrev=False)
    e.add_argument("--version",required=True,help="exact locally authorized release/catalog version")
    b=s.add_parser("pin",allow_abbrev=False)
    b.add_argument("source",choices=SOURCES)
    b.add_argument("--source-sha256",help="assert the already allowed source fingerprint")
    b.add_argument("--receiver",type=Path,help="optional existing exact signed Gregorian receiver")
    b.add_argument("--holdout",type=Path,help="optional authorized bounded External Recovery facts")
    b.add_argument("--holdout-sha256",help="canonical SHA for the exact optional holdout")
    admit=s.add_parser("admit-local",allow_abbrev=False,
                       help="admit a local owner-authored numeric SemVer witness (not executable code)")
    lookup=s.add_parser("local-intake",allow_abbrev=False,
                        help="read an exact local witness admission and evaluation; never enroll or promote")
    for action in (admit,lookup):
        action.add_argument("--scope-id",required=True)
        action.add_argument("--version",required=True)
    admit.add_argument("--material",type=Path,required=True)
    admit.add_argument("--material-sha256",required=True,help="exact raw file sha256sum")
    admit.add_argument("--allow-local-use",action="store_true",
                       help="authorize only this owned synthetic material for this local Training scope")
    lookup.add_argument("--pin-sha256",required=True)
    run_cmd=s.add_parser("run",allow_abbrev=False)
    run_cmd.add_argument("--idle-seconds",type=int,default=3)
    run_cmd.add_argument("--scope-id")
    status=s.add_parser("status",allow_abbrev=False)
    status.add_argument("--scope-id")
    proof=s.add_parser("evidence", allow_abbrev=False,
                       help="verify a current isolated receipt and its original runner pin; no new evaluation")
    proof.add_argument("--scope-id", required=True)
    proof.add_argument("--version", required=True)
    proof.add_argument("--source", required=True, choices=SOURCES)
    s.add_parser("stop",allow_abbrev=False)
    old=os.umask(0o077)
    try:
        a=p.parse_args(argv)
        path=_scope_directory(a.state)
        if a.action=="run":
            event=threading.Event()
            def quit_now(*_):
                event.set()
            prev=[(sig,signal.signal(sig,quit_now)) for sig in (signal.SIGTERM,signal.SIGINT)]
            try:
                return run(path,idle_seconds=a.idle_seconds,expected_scope_id=a.scope_id,quit_event=event)
            finally:
                for sig,fn in prev:signal.signal(sig,fn)
        if a.action=="status":
            result=read_status(path,expected_scope_id=a.scope_id)
        elif a.action=="evidence":
            result=evidence(path,scope_id=a.scope_id,version=a.version,source=a.source)
        elif a.action=="enable":
            result=enable(path,a.version)
        elif a.action=="pin":
            result=pin(path,a.source,receiver=a.receiver,holdout=a.holdout,
                       holdout_sha256=a.holdout_sha256,source_sha256=a.source_sha256)
        elif a.action=="admit-local":
            result=admit_local(path,scope_id=a.scope_id,version=a.version,material=a.material,
                               material_sha256=a.material_sha256,allow_local_use=a.allow_local_use)
        elif a.action=="local-intake":
            result=local_intake_status(path,scope_id=a.scope_id,version=a.version,pin_sha256=a.pin_sha256)
        else:
            result=stop(path)
        code=0
    except (AutoError, IEHError, ModeError, OSError, ValueError, RuntimeError, ImportError) as exc:
        result={"schema":STATUS,"status":"denied","reason":_reason(exc),**LOCAL}
        code=4
    finally:
        os.umask(old)
    sys.stdout.buffer.write(canonical(result)+b"\n")
    return code


if __name__=="__main__":
    raise SystemExit(cli())
