"""Rotate transport authority over an existing connected Goal, never its work.

This is the local *trusted controller* boundary, not a login service. The
caller locks the two connect workspaces and supplies both verified_team
records after checking actual fresh sessions and owner authorization.
A caller with unrestricted access to the same UID is not isolated by IEH.

Only the SQLite commit activates credentials. The original intent pins the
logical seat bindings forever (receipts include them); the handoff journal
records which transport principals owned those seats at each checkpoint.
A retry must match the same edge and preflight. No work is run here.
"""
from __future__ import annotations

from contextlib import ExitStack
from functools import wraps
import hmac
import os
from pathlib import Path
import secrets

from ieh_connect import identity
import ieh_connected_goal as work
from ieh_goal_user_entry import MAX_TEXT
import ieh_parent6_external as ext
from ieh_parent6_external_state import _worker_digest
from ieh_parent6_reconcile import ReconciledParent6State
from ieh_parent6_state import StateError, _authority_hash, _private_state_path
from ieh_support import IEHError, canonical, exact, issha, loads, sha

_SCHEMA = "ieh.restart-transfer/v1"
_TEAM = ("connection_id", "workspace_sha256", "parent", "roster")
_TABLE = "ieh_restart_transfers"
_CREATE = """CREATE TABLE IF NOT EXISTS ieh_restart_transfers (
    generation INTEGER PRIMARY KEY, goal_id TEXT NOT NULL REFERENCES goals(goal_id),
    source TEXT NOT NULL UNIQUE, destination TEXT NOT NULL UNIQUE,
    source_scope TEXT NOT NULL, destination_scope TEXT NOT NULL,
    checkpoint_sha256 TEXT NOT NULL, expected_sha256 TEXT NOT NULL, predecessor TEXT, record_sha256 TEXT NOT NULL
)"""


def _need(ok, why="unconfirmed"):
    if not ok:
        raise IEHError("restart_transfer_" + why)


def _public(fn):
    @wraps(fn)
    def safe(*a, **kw):
        try:
            return fn(*a, **kw)
        except IEHError as exc:
            if exc.code.startswith("restart_transfer_"):
                raise
        except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError,
                AttributeError, StateError, work.Halt):
            pass
        # Never relay file names, credential contents, or SQLite errors.
        raise IEHError("restart_transfer_unconfirmed")
    return safe


def _team(team):
    _need(exact(team, *_TEAM) and all(issha(team[k]) and team[k] != '0' * 64 for k in _TEAM[:2]), "scope")
    p, ids = team["parent"], team["roster"]
    _need(identity(p) == p and type(ids) is list and len(ids) == 5
          and all(identity(x, p) == x for x in ids) and len(set(ids)) == 5, "scope")
    return dict(team, roster=ids.copy())


def _digest(data):
    return sha(canonical(data))


class _Ledger(ReconciledParent6State):
    def _check_scope(self, route, goal):
        # Reconcile the task's own HOME, never the ambient operator HOME.
        root = self._directory.parent / "home"
        with ext.private_dir(root):
            text = ext.read_file(root / ".ieh-goal/goal.txt", MAX_TEXT)
        _need(sha(text) == goal["goal_id"] == route["goal_text_sha256"]
              and text == goal["goal_text"].encode("utf8"), "goal_changed")
        _need(_private_state_path(self._path, create=False)[1] == self._identity
              and ext._project_identity(self._directory, goal["goal_id"]) == route["project_id"], "volume")


def _intent(task):
    _need(task.parent.name == "work" and issha(task.name) and task.is_absolute(), "layout")
    with ext.private_dir(task.parent):
        pass
    _need(work.folder(task) == {"intent.json", "ready.json", "parent", "state", "home", "workers"}
          and work.folder(task / "workers") == {str(n) for n in ext.CHILDREN}, "incomplete_goal")
    intent = work.load(task / "intent.json")
    initial = _team({k: intent[k] for k in _TEAM})
    rules = ext.read_file(task / "parent/rules.json", ext.MAX_RULES)
    _need(issha(intent["rules_sha256"]) and canonical(intent) == canonical(
        work.route(task.parent, initial, task.name, sha(rules))), "scope")
    state = task / "state"
    project = ext._project_identity(state, task.name)
    dev = _private_state_path(state / ext.DB, create=False)[1]
    owner = dict(goal_id=task.name, project_id=project, volume_sha256=_digest(list(dev)))
    _need(work.load(task / "parent/identity.json") == owner, "volume")
    _need(work.load(task / "ready.json") == dict(intent_sha256=_digest(intent), project_id=project), "scope")
    return initial, owner, rules


def _paths(task, suffix):
    return (task / "parent" / ("key" + suffix),
            [task / "workers" / str(n) / ("grant" + suffix) for n in ext.CHILDREN])


def _history(tx, initial, gid):
    current, last = initial, None
    used = {k: {current[k]} for k in _TEAM[:3]}
    if tx.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?", (_TABLE,)).fetchone():
        retired = dict(tx.execute("SELECT generation, count(*) FROM ieh_restart_retired GROUP BY generation"))
        for gen, row in enumerate(tx.execute("SELECT * FROM ieh_restart_transfers ORDER BY generation"), 1):
            record = dict(row)
            digest = record.pop("record_sha256")
            nxt = _team(loads(record["destination_scope"].encode("ascii"), 4096, "bad_team"))
            _need(record["generation"] == gen and record["goal_id"] == gid
                  and record["predecessor"] == (last and last["record_sha256"])
                  and record["source"] == current["connection_id"] and record["destination"] == nxt["connection_id"]
                  and record["source_scope"] == canonical(current).decode("ascii")
                  and all(nxt[k] not in prior for k, prior in used.items())
                  and issha(record["checkpoint_sha256"]) and issha(record["expected_sha256"])
                  and digest == _digest([_SCHEMA, record]), "history")
            for k, prior in used.items():
                prior.add(nxt[k])
            current, last = nxt, row
            _need(retired.pop(gen, None) == 6, "history")
        _need(not retired, "history")
    return current, last, used


def _credentials(task, current, initial, owner, suffix):
    kp, files = _paths(task, suffix)
    key = ext.read_file(kp, 64).decode("ascii")
    _need(issha(key), "owner")
    tokens = []
    for n, path in enumerate(files, 1):
        token = ext.valid_token(work.load(path))
        binding = _digest(["ieh.connected-goal-binding/v1", initial, task.name,
                           owner["project_id"], n, initial["roster"][n - 1]])
        _need(ext.scope(token) == dict(goal_id=task.name, project_id=owner["project_id"],
                                      seat=n, binding_id=binding, worker_id=current["roster"][n - 1]),
              "wrong_grant")
        tokens.append(token)
    _need(len({key, *(t["worker_grant"] for t in tokens)}) == 6, "wrong_grant")
    return key, tokens


def _inventory(task, current, used, initial, project, key):
    """Reject custom claim locations and extra files under the worker directories.

    Standard closed generations are never removed. Only credential files
    prepublished by a verified, interrupted transfer can be carried forward.
    """
    names = {"grant"} | {"grant." + cid for cid in used["connection_id"]}
    names.discard("grant." + initial["connection_id"])
    allowed = {base + tail for base in names for tail in ("", ".claim", ".claim.lock")}
    for n in ext.CHILDREN:
        folder = task / "workers" / str(n)
        with ext.private_dir(folder) as fd:
            for name in os.listdir(fd):
                st = os.stat(name, dir_fd=fd, follow_symlinks=False)
                _need(ext.priv_regular(st) and (st.st_size == 0 if name.endswith(".lock")
                                               else 0 < st.st_size <= ext.MAX_SECRET), "worker_inventory")
                if name in allowed:
                    continue
                cid = name.removeprefix("grant.")
                _need(name == "grant." + cid and issha(cid) and cid not in used["connection_id"],
                      "worker_inventory")
                marker = task / "parent" / ("prepare." + cid)
                try:
                    record = work.load(marker)
                except FileNotFoundError:
                    _need(False, "worker_inventory")
                nxt = _team(record["next"])
                _need(nxt["connection_id"] == cid, "worker_inventory")
                raw = canonical([_SCHEMA, task.name, project, current, nxt])
                derive = _staged(record, nxt, key, raw)
                token = ext.valid_token(work.load(folder / name))
                _need(token["seat"] == n and token["worker_id"] == nxt["roster"][n - 1]
                      and hmac.compare_digest(derive(n), token["worker_grant"]), "worker_inventory")


def _pending_ticket(path, token, op):
    # A local PREPARED marker may predate a database claim. Never assume the
    # action is replayable just because a SQL row says UNCLAIMED.
    try:
        raw = ext.read_file(Path(str(path) + ".claim"), ext.MAX_SECRET)
    except FileNotFoundError:
        return False
    ticket = ext.valid_ticket(loads(raw, ext.MAX_SECRET, "bad_ticket"), token)
    return not (ticket["phase"] == "claimed" and ticket["round"] < op["round"]
                and ticket["goal_epoch"] <= op["goal_epoch"] and ticket["operation_id"] != op["operation_id"])


def _worker(st, tx, goal, policy, token, path, report):
    n, gid = token["seat"], goal["goal_id"]
    gr = st._grant(tx, gid, n)
    w = st._base._worker(tx, gid, n)
    op = st._base._latest(tx, w)
    _need(gr and op and gr["grant_status"] == "ACTIVE" and gr["worker_id"] == token["worker_id"]
          and hmac.compare_digest(gr["token_hash"], _worker_digest(token["worker_grant"]))
          and gr["continuation_rule_sha256"] == policy
          and gr["binding_id"] == w["binding_id"] == op["binding_id"] == token["binding_id"], "wrong_grant")
    oid = op["operation_id"]
    offer = st._offer(tx, oid)
    _need(offer and offer["seat"] == n and offer["goal_id"] == gid
          and offer["generation"] == gr["generation"] and offer["continuation_rule_sha256"] == policy
          and ext.isop(oid) and oid == report["operation_id"] and n == report["seat"]
          and ext.positive(op["round"]) and op["round"] == report["round"], "wrong_operation")
    request = tx.execute("SELECT * FROM requests WHERE goal_id=? AND request_id=?",
                         (gid, op["request_id"])).fetchone()
    _need(request and request["operation_id"] == oid and ext.ident(op["request_id"])
          and request["request_hash"] == _digest(
              [gid, n, token["binding_id"], op["round"], op["goal_epoch"], op["after_operation_id"]])
          and 0 < w["bound_at_ms"] <= gr["issued_at_ms"] <= op["authorized_at_ms"] <= st._base._now(),
          "wrong_operation")
    if op["round"] == 1:
        _need(op["after_operation_id"] is None, "wrong_operation")
    else:
        prev = st._row(tx, op["after_operation_id"])
        _need(prev and prev["goal_id"] == gid and prev["seat"] == n and prev["round"] + 1 == op["round"]
              and prev["terminal_at_ms"] <= op["authorized_at_ms"]
              and not st._base._needs_reconciliation(tx, prev), "wrong_operation")
    view = st._op_view(tx, st._route(tx, gid, token["project_id"]), op)
    state = report["state"]
    if state == "unclaimed":
        if (op["authorization"] != "GRANTED" or offer["claim_ticket_hash"] is not None
                or any(op[k] is not None for k in ("dispatch_request_id", "dispatch_attempted_at_ms",
                                                  "terminal_kind", "terminal_at_ms"))
                or st._base._last_receipt(tx, oid) or st._result(tx, oid) or st._base._fenced(tx, oid)
                or _pending_ticket(path, token, op)):
            state = "reconcile_only"
    elif state == "working":
        state = "started"  # no live-heartbeat claim; never replay an attempted operation
    clean_cancel = (goal["status"] == "CANCELLED" and not view["needs_reconciliation"]
                    and ((op["status"] in {"INTERRUPTED", "CANCELLED"} and op["authorization"] == "REVOKED")
                         or state == "historical_met_only"))
    return dict(seat=n, agent=token["worker_id"], binding_id=token["binding_id"], state=state,
                clean_cancel=clean_cancel, work=view.get("work"), **ext.brief(view),
                verdict_evidence_sha256=view.get("verdict_evidence_sha256"))


def _read(task, st, tx):
    initial, owner, rules = _intent(task)
    current, head, used = _history(tx, initial, task.name)
    suffix = "." + current["connection_id"] if head else ""
    key, tokens = _credentials(task, current, initial, owner, suffix)
    route, goal = st._owner(tx, task.name, owner["project_id"], key)
    _need(sha(rules) == route["rules_sha256"] and canonical(st._rules_view(route)) == rules, "rules")
    ext.rule_spec(st._rules_view(route), goal["goal_text"])
    _inventory(task, current, used, initial, owner["project_id"], key)
    audit = st._inspect(tx, route, goal)
    workers = [_worker(st, tx, goal, route["rules_sha256"], token, path, report)
               for token, path, report in zip(tokens, _paths(task, suffix)[1], audit["workers"])]
    _need(len(workers) == len({row["operation_id"] for row in workers}) == 5, "incomplete_goal")
    extra = tx.execute("""SELECT 1 FROM operations AS o JOIN workers AS w USING (goal_id, seat)
                        WHERE o.goal_id=? AND (o.round>w.last_round OR
                        (o.round<w.last_round AND o.status IN ('AUTHORIZED','STARTED'))) LIMIT 1""",
                       (task.name,)).fetchone()
    _need(not extra, "other_operation")
    pending = [r["seat"] for r in workers if r["state"] != "verified_met" and not r["clean_cancel"]]
    blocked = [r["seat"] for r in workers if r["seat"] in pending and r["state"] != "unclaimed"]
    met = [r["seat"] for r in workers if r["state"] == "verified_met"]
    ready = goal["status"] == "ACTIVE" and not blocked
    settled = not pending and (audit["accepted_evidence_verified"] is True or goal["status"] == "CANCELLED")
    out = dict(schema=_SCHEMA, scope=current, **owner, goal_status=goal["status"], goal_epoch=goal["goal_epoch"],
               rules_sha256=route["rules_sha256"], reconciliation_sha256=audit["reconciliation_sha256"],
               accepted_evidence_verified=audit["accepted_evidence_verified"], closed_verified=settled,
               generation=head["generation"] if head else 0, transferable=ready, workers=workers,
               resume_seats=pending if ready else [], preserve_seats=met, pending_seats=pending, blocked_seats=blocked,
               redispatch_authorized=False, automatic_dispatch=False)
    out["checkpoint_sha256"] = _digest([out, head and head["record_sha256"], goal["parent_authority_hash"].hex(),
                                       [_worker_digest(t["worker_grant"]).hex() for t in tokens]])
    return out, head, used, key, tokens


@_public
def snapshot(task: Path) -> dict:
    """Read an existing, fully enrolled Goal only. No mkdir, lock-file or bootstrap."""
    _intent(task)
    st = _Ledger(task / "state" / ext.DB, evaluate=ext.evaluate, read_only=True)
    with st._base._tx() as tx:
        return _read(task, st, tx)[0]


def _staged(staged, current, key, context):
    _need(exact(staged, "nonce", "mac", "next") and staged["next"] == current and issha(staged["nonce"]) and issha(staged["mac"])
          and hmac.compare_digest(staged["mac"], hmac.digest(
              key.encode(), context + staged["nonce"].encode(), "sha256").hex()), "preparation")
    nonce = bytes.fromhex(staged["nonce"])

    def derive(seat):
        return hmac.digest(nonce, context + bytes([seat]), "sha256").hex()

    return derive


def _stage(task, previous, current, key, tokens):
    """Prepublish inert files. Interrupted attempts resume only their own seed.

    A prior owner credential alone does not predict any replacement. HMAC
    authenticates crash leftovers; derivation domain-separates all six files.
    No existing credential path is overwritten or retargeted.
    """
    suffix = "." + current["connection_id"]
    parent, paths = _paths(task, suffix)
    context = canonical([_SCHEMA, task.name, tokens[0]["project_id"], previous, current])
    seed_file = parent.with_name("prepare" + suffix)
    try:
        staged = work.load(seed_file)
    except FileNotFoundError:
        nonce = secrets.token_hex(32)
        mac = hmac.digest(key.encode(), context + nonce.encode(), "sha256").hex()
        staged = dict(nonce=nonce, mac=mac, next=current)
        ext._atomic(seed_file, canonical(staged))
    derive = _staged(staged, current, key, context)
    work.pin(parent, derive(6).encode("ascii"), True)
    for token, path in zip(tokens, paths):
        n = token["seat"]
        value = dict(token, worker_id=current["roster"][n - 1], worker_grant=derive(n))
        work.pin(path, canonical(value), True)
        with ext.private_dir(path.parent) as fd:
            _need(path.name + ".claim" not in os.listdir(fd), "prepared_claim")


def _commit(tx, task, previous, current, expected, head, key, tokens):
    initial, owner, _ = _intent(task)
    new_key, new_tokens = _credentials(task, current, initial, owner, "." + current["connection_id"])
    old = {key, *(t["worker_grant"] for t in tokens)}
    _need(not old.intersection({new_key, *(t["worker_grant"] for t in new_tokens)}), "capability_reused")
    tx.execute(_CREATE)
    # The ordinary external assignment API permanently disallows reusing
    # retired worker bearers. Keep that invariant during in-place rotation,
    # too, even if a subsequent owner revokes and explicitly reassigns a seat.
    tx.execute("""CREATE TABLE IF NOT EXISTS ieh_restart_retired (
               token_hash BLOB PRIMARY KEY NOT NULL, generation INTEGER NOT NULL
               REFERENCES ieh_restart_transfers(generation))""")
    tx.execute("""CREATE TRIGGER IF NOT EXISTS ieh_restart_no_reuse BEFORE INSERT ON ieh_external_grants
               WHEN EXISTS(SELECT 1 FROM ieh_restart_retired WHERE token_hash=NEW.token_hash)
               BEGIN SELECT RAISE(ABORT, 'worker_grant_previously_used'); END""")
    for secret in (new_key, *(t["worker_grant"] for t in new_tokens)):
        _need(not tx.execute("SELECT 1 FROM ieh_restart_retired WHERE token_hash=?",
                             (_worker_digest(secret),)).fetchone(), "capability_reused")
    record = dict(generation=head["generation"] + 1 if head else 1, goal_id=task.name,
                  source=previous["connection_id"], destination=current["connection_id"],
                  source_scope=canonical(previous).decode("ascii"), destination_scope=canonical(current).decode("ascii"),
                  checkpoint_sha256=expected["checkpoint_sha256"], expected_sha256=_digest(expected),
                  predecessor=head and head["record_sha256"])
    tx.execute("""INSERT INTO ieh_restart_transfers VALUES (:generation,:goal_id,:source,:destination,
                :source_scope,:destination_scope,:checkpoint_sha256,:expected_sha256,:predecessor,:record_sha256)""",
               dict(record, record_sha256=_digest([_SCHEMA, record])))
    tx.executemany("INSERT INTO ieh_restart_retired VALUES (?,?)",
                   [(_worker_digest(secret), record["generation"]) for secret in old])
    count = tx.execute("""UPDATE goals SET parent_authority_hash=? WHERE goal_id=? AND status='ACTIVE'
                          AND parent_authority_hash=?""",
                       (_authority_hash(task.name, new_key), task.name, _authority_hash(task.name, key))).rowcount
    _need(count == 1, "owner")
    # Do not reassign a ledger seat or edit operations, grants' generation,
    # timestamps, offers, receipts, artifacts, rules or Goal epoch.
    for old_token, new in zip(tokens, new_tokens):
        count = tx.execute("""UPDATE ieh_external_grants SET worker_id=?, token_hash=?
                              WHERE goal_id=? AND seat=? AND binding_id=? AND grant_status='ACTIVE'
                              AND worker_id=? AND token_hash=?""",
                           (new["worker_id"], _worker_digest(new["worker_grant"]), task.name, new["seat"],
                            new["binding_id"], old_token["worker_id"], _worker_digest(old_token["worker_grant"]))).rowcount
        _need(count == 1, "wrong_grant")


def _retry(before, head, previous, current, expected):
    if before["scope"] != current:
        return False
    _need(head and head["source_scope"] == canonical(previous).decode("ascii")
          and head["checkpoint_sha256"] == expected["checkpoint_sha256"] and head["expected_sha256"] == _digest(expected), "conflict")
    return True


@_public
def transfer(task: Path, previous: dict, current: dict, expected: dict) -> dict:
    """Locked, controller-only handoff. Return a fresh view, never a work ticket."""
    previous, current = _team(previous), _team(current)
    _need(type(expected) is dict and expected["scope"] == previous and expected["transferable"] is True
          and expected["goal_id"] == task.name and previous != current, "not_transferable")
    # Pin the entire preflight (including booleans and integer types), not
    # merely an operator-provided list of seats or a reconciliation hash.
    checkpoint = expected["checkpoint_sha256"]
    _need(issha(checkpoint), "checkpoint")
    _intent(task)
    db = task / "state" / ext.DB
    read = _Ledger(db, evaluate=ext.evaluate, read_only=True)
    with read._base._tx() as tx:
        before, head, used, _, _ = _read(task, read, tx)
        if _retry(before, head, previous, current, expected):
            return dict(before, disposition="existing")
        _need(canonical(before) == canonical(expected), "checkpoint")
        _need(all(current[k] not in prior for k, prior in used.items()), "reused_scope")
    st = _Ledger(db, evaluate=ext.evaluate)
    _need(st._identity == read._identity, "volume")
    with ExitStack() as stack, st._base._tx(write=True) as tx:
        before, head, used, key, tokens = _read(task, st, tx)
        if _retry(before, head, previous, current, expected):
            return dict(before, disposition="existing")
        _need(canonical(before) == canonical(expected), "checkpoint")
        _need(all(current[k] not in prior for k, prior in used.items()), "reused_scope")
        suffix = "." + previous["connection_id"] if head else ""
        for path in _paths(task, suffix)[1]:
            stack.enter_context(ext._ticket_lock(Path(str(path) + ".claim")))
        _need(canonical(_read(task, st, tx)[0]) == canonical(expected), "checkpoint")
        _stage(task, previous, current, key, tokens)
        _commit(tx, task, previous, current, expected, head, key, tokens)
        after = _read(task, st, tx)[0]
        _need(after["transferable"] and after["scope"] == current
              and after["generation"] == before["generation"] + 1
              and after["workers"] == [dict(r, agent=current["roster"][i]) for i, r in enumerate(before["workers"])]
              and all(after[k] == before[k] for k in ("goal_id", "project_id", "rules_sha256", "goal_epoch",
                                                        "reconciliation_sha256", "resume_seats", "preserve_seats")),
              "postcheck")
    return dict(after, disposition="transferred")
