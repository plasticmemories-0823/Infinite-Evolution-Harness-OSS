"""Opt-in local IEH Goal projection; neither dispatches work nor consumes a host session."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time

# The CLI uses Python's isolated mode and loads only its own installed sibling modules.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ieh_goal_loop import budget, lock as goal_lock, lookup_receipt, read_state
from ieh_modes import ModeError, State
from ieh_seat_bridge import APPROVED, MAX_LINE, BridgeError, SeatBridge, _parse, _private_dir, _stamp
from ieh_seat_feed import DB_VERSION, FeedError, PUBLIC_GOAL, PUBLIC_REPLY, WORK_STATE, SeatFeed
from ieh_support import IEHError, canonical, issha, sha

AUDIENCE = "local-owner"
SCHEMA = "ieh.goal-view-link/v1"
GOAL_ID = re.compile(r"[0-9a-f]{24}")
OP_ID = re.compile(r"[0-9a-f]{32}")
ACTIVE = {"work-started", "work-observed", "work-resumed"}
LIFECYCLE = ACTIVE | {"work-paused", "evidence-lost"}
STAGES = {"executing", "verifying"}
LINK = "ieh_goal_view_link"
RELEASE = "ieh_goal_view_release"
RESULT_RECEIPT_LIMIT = 1000   # goal-loop's hard maximum; one record per explicit release


class ConnectorError(ValueError):
    """Error text is a fixed code, never a raw value, grant, internal ID or reply."""


def _need(condition, code):
    if not condition:
        raise ConnectorError(code)


def _id(regex, value):
    return type(value) is str and regex.fullmatch(value) is not None


def _key(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _fixed_fields(frame, fields):
    return type(frame) is dict and set(frame) == fields


class _Batch(SeatFeed):
    """Reuse SeatFeed.emit validation and cursor logic inside one owned write transaction.

    A connector object is synchronous and local to the call. Do not share it between
    threads. Others, including separate processes, use normal SQLite locking.
    """
    _transaction = None

    @contextmanager
    def make_batch(self):
        _need(self._transaction is None, "nested_connector_batch")
        with super()._tx(write=True) as tx:
            self._transaction = tx
            try:
                yield tx
            finally:
                self._transaction = None

    @contextmanager
    def _tx(self, *, write=False, check=True):
        if self._transaction is not None:
            _need(write and check, "unexpected_nested_connector_operation")
            yield self._transaction
        else:
            with super()._tx(write=write, check=check) as tx:
                yield tx


def _tables(tx):
    _need(tx.execute("PRAGMA user_version").fetchone()[0] == DB_VERSION, "new_v3_view_required")
    tx.execute(f"""CREATE TABLE IF NOT EXISTS {LINK} (
        seat INTEGER PRIMARY KEY CHECK(seat BETWEEN 1 AND 6),
        scope TEXT NOT NULL, project TEXT NOT NULL, binding TEXT NOT NULL,
        permit_hash TEXT NOT NULL, viewer_hash TEXT NOT NULL,
        root TEXT NOT NULL, root_dev INTEGER NOT NULL, root_ino INTEGER NOT NULL,
        goal_id TEXT NOT NULL, worker TEXT NOT NULL, provider TEXT NOT NULL,
        spec_hash TEXT NOT NULL, show_goal INTEGER NOT NULL, show_replies INTEGER NOT NULL,
        may_anchor INTEGER NOT NULL, cursor INTEGER NOT NULL DEFAULT 0,
        last_fact_ms INTEGER, last_fact_hash TEXT, last_op TEXT, view_revoked INTEGER NOT NULL DEFAULT 0,
        UNIQUE(root_dev,root_ino,goal_id)
    )""")
    tx.execute(f"""CREATE TABLE IF NOT EXISTS {RELEASE} (
        seat INTEGER NOT NULL REFERENCES {LINK}(seat),
        operation TEXT NOT NULL, round INTEGER NOT NULL, text_hash TEXT NOT NULL,
        PRIMARY KEY(seat,operation), UNIQUE(seat,round)
    )""")


@contextmanager
def _source(root, goal_id, *, identity=None):
    # Require the exact pre-existing private Goal directory. Never initialize, discover
    # arbitrary directories, or create a Goal; take its native short read lock.
    p = Path(root).absolute()
    st = _private_dir(p)
    real = p.resolve(strict=True)
    physical = _private_dir(real)
    _need((st.st_dev, st.st_ino) == (physical.st_dev, physical.st_ino), "goal_directory_moved")
    if identity is not None:
        _need((st.st_dev, st.st_ino) == identity, "goal_directory_moved")
    state = State(real)
    with goal_lock(state):
        now = _private_dir(real)
        _need((now.st_dev, now.st_ino) == (st.st_dev, st.st_ino), "goal_directory_moved")
        c = read_state(state)
        _need(c["goal_id"] == goal_id, "selected_goal_mismatch")
        # Expiry is authoritative for this projection; nothing is written to Goal's
        # state by the connector. Its own runtime persists expiry on the next touch.
        budget(c, state)
        yield c, real, st


class GoalViewConnector:
    def __init__(self, bridge_dir, seat, *, clock=time.time):
        _need(type(seat) is int and 1 <= seat <= 6, "invalid_seat")
        self.bridge = SeatBridge(bridge_dir, clock=clock)
        self.seat = seat
        self.clock = clock

    @contextmanager
    def _board(self):
        # Preserve the existing bridge's locking order. While we hold this lock
        # the same binding cannot be detached or rebound under us.
        with self.bridge._lock():
            cfg, stock = self.bridge._scope()
            yield cfg, _Batch(stock.dir, clock=self.clock)

    def _binding(self, cfg):
        meta = self.bridge._binding(self.bridge._slot(self.seat), cfg["project"], self.seat)
        _need(meta["mode"] == "local-runner", "connector_needs_local_runner_binding")
        return meta

    def _row(self, tx, cfg):
        _need(tx.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?", (LINK,)).fetchone(),
              "seat_not_linked")
        row = tx.execute(f"SELECT * FROM {LINK} WHERE seat=?", (self.seat,)).fetchone()
        _need(row is not None and row["scope"] == cfg["choice"] and row["project"] == cfg["project"],
              "seat_not_linked")
        return row

    @staticmethod
    def _viewer_hash(tx):
        # Never return the raw bearer to the CLI, an adapter, or a replay journal.
        return _key(tx.execute("SELECT viewer FROM config").fetchone()[0])

    def _guard(self, tx, cfg, meta):
        link = self._row(tx, cfg)
        seat = tx.execute("SELECT * FROM seat WHERE id=?", (self.seat,)).fetchone()
        _need(not link["view_revoked"] and seat is not None and link["binding"] == meta["run"] and
              hmac.compare_digest(link["permit_hash"], _key(meta["permit"])) and
              hmac.compare_digest(link["permit_hash"], seat["permit_hash"]), "seat_scope_revoked")
        # The generation pin is checked *inside the same writer transaction* that
        # publishes a release. A concurrent audience rotation cannot win a gap.
        _need(hmac.compare_digest(link["viewer_hash"], self._viewer_hash(tx)), "viewer_generation_revoked")
        _need(seat["last_seq"] == link["cursor"], "external_publisher_detected")
        return link, seat

    def _emit(self, tx, feed, meta, **receipt):
        seq = tx.execute("SELECT last_seq FROM seat WHERE id=?", (self.seat,)).fetchone()[0] + 1
        _need(feed.emit(self.seat, meta["permit"], dict(seq=seq, **receipt)) == "accepted",
              "connector_receipt_not_accepted")
        tx.execute(f"UPDATE {LINK} SET cursor=? WHERE seat=?", (seq, self.seat))

    def link(self, *, project, root, goal_id, audience, share_goal=False, share_replies=False):
        _need(_id(GOAL_ID, goal_id) and audience == AUDIENCE, "explicit_goal_and_local_owner_required")
        _need(type(share_goal) is bool and type(share_replies) is bool, "explicit_visibility_required")
        with self._board() as (cfg, feed):
            _need(project == cfg["project"], "different_project")
            meta = self._binding(cfg)
            _need((not share_goal or meta["allow_goal"]) and (not share_replies or meta["allow_replies"]),
                  "bridge_does_not_grant_requested_visibility")
            with _source(root, goal_id) as (c, real, st), feed.make_batch() as tx:
                _tables(tx)
                _need(not tx.execute(f"SELECT 1 FROM {LINK} WHERE seat=?", (self.seat,)).fetchone(),
                      "seat_already_linked_use_new_scope_for_a_new_binding")
                seat = tx.execute("SELECT permit_hash,last_seq FROM seat WHERE id=?", (self.seat,)).fetchone()
                p_hash = _key(meta["permit"])
                _need(seat is not None and seat["last_seq"] == 0 and hmac.compare_digest(p_hash, seat["permit_hash"]),
                      "fresh_exclusive_binding_required")
                _need(not tx.execute(f"SELECT 1 FROM {LINK} WHERE root_dev=? AND root_ino=? AND goal_id=?",
                                     (st.st_dev,st.st_ino,goal_id)).fetchone(), "goal_already_linked_to_this_audience")
                first = c["status"] == "queued" and not c["rounds"] and c["current"] and not c["current"]["claimed"]
                tx.execute(f"""INSERT INTO {LINK}(seat,scope,project,binding,permit_hash,viewer_hash,root,
                           root_dev,root_ino,goal_id,worker,provider,spec_hash,show_goal,show_replies,may_anchor)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                           (self.seat,cfg["choice"],project,meta["run"],p_hash,self._viewer_hash(tx),str(real),
                            st.st_dev,st.st_ino,c["goal_id"],c["worker"],c["provider"],c["spec_sha256"],
                            int(share_goal),int(share_replies),int(share_goal and bool(first))))
                if share_goal:
                    self._emit(tx, feed, meta, kind="goal", visibility=PUBLIC_GOAL, text=c["spec"]["goal"])
                return self._report("linked", share_goal=share_goal, share_replies=share_replies)

    @contextmanager
    def _approved_goal(self):
        with self._board() as (cfg, feed):
            meta = self._binding(cfg)
            # Lock ordering: bridge -> its selected Goal -> feed transaction. The
            # Goal runner alone never acquires a bridge or viewer lock. A discovery
            # read is not authority: repeat guards in the writer transaction.
            with feed._tx() as rx:
                row, _ = self._guard(rx, cfg, meta)
                scopes = row["root"], row["goal_id"], (row["root_dev"], row["root_ino"])
            with _source(scopes[0], scopes[1], identity=scopes[2]) as (c, _, __), feed.make_batch() as tx:
                row, seat = self._guard(tx, cfg, meta)
                _need(c["goal_id"] == row["goal_id"] and c["worker"] == row["worker"] and
                      c["provider"] == row["provider"] and c["spec_sha256"] == row["spec_hash"],
                      "goal_binding_changed")
                yield tx, feed, meta, row, seat, c

    def _report(self, outcome, **known):
        return dict(schema=SCHEMA, seat=self.seat, outcome=outcome, **known)

    def status(self):
        with self._board() as (cfg, feed):
            meta = self._binding(cfg)
            with feed._tx() as tx:
                row, _ = self._guard(tx, cfg, meta)
                return self._report("linked", share_goal=bool(row["show_goal"]),
                                    share_replies=bool(row["show_replies"]), audience=AUDIENCE)

    def observe(self, payload):
        required = {"goal_id", "operation_id", "at", "event"}
        _need((_fixed_fields(payload, required) or _fixed_fields(payload, required | {"stage"})) and
              _id(GOAL_ID, payload["goal_id"]) and _id(OP_ID, payload["operation_id"]) and
              type(payload["event"]) is str and payload["event"] in LIFECYCLE, "invalid_lifecycle_projection")
        event, stage = payload["event"], payload.get("stage")
        _need("stage" not in payload or (event in ACTIVE and type(stage) is str and stage in STAGES),
              "invalid_lifecycle_phase")
        observed = _stamp(payload["at"])
        mark = round(observed * 1000)
        digest = sha(canonical(payload))
        with self._approved_goal() as (tx, feed, meta, row, seat, c):
            self._exact(payload, row)
            if row["last_fact_hash"] == digest:
                return self._report("duplicate")
            _need(-.250 <= self.clock() - observed <= 3, "lifecycle_is_stale_or_future")
            _need(row["last_fact_ms"] is None or mark > row["last_fact_ms"], "lifecycle_out_of_order")
            op = payload["operation_id"]
            cur = c["current"]
            if event in ACTIVE:
                _need(c["status"] == "waiting_reply" and cur and cur["claimed"] and cur["id"] == op,
                      "no_matching_active_operation")
                state = "working"
                # Start the display clock only when registered before claim and present
                # at a fresh, independently observed start of the first actual turn.
                # The feed uses its local receipt-time clock; no past time is backfilled.
                if (row["may_anchor"] and row["last_fact_ms"] is None and cur["number"] == 1 and
                        event == "work-started" and stage in (None, "executing") and self.clock() - observed <= 2):
                    self._emit(tx, feed, meta, kind="goal", visibility=PUBLIC_GOAL,
                               text=c["spec"]["goal"], timing="begin")
                fields = ({"turn": {"number": cur["number"], "stage": stage}} if stage and row["show_goal"] else {})
            else:
                _need(row["last_op"] == op and seat["state"] in {"working", "paused", "waiting"},
                      "no_observed_operation_to_pause_or_invalidate")
                if event == "work-paused":
                    _need(cur and cur["claimed"] and cur["id"] == op and c["status"] in {"waiting_reply","paused","blocked"},
                          "observed_pause_does_not_match_the_current_operation")
                state = "paused" if event == "work-paused" else "unknown"
                fields = {}
            self._emit(tx, feed, meta, kind="state", evidence=WORK_STATE, state=state, **fields)
            tx.execute(f"""UPDATE {LINK} SET last_fact_ms=?,last_fact_hash=?,last_op=?,may_anchor=0 WHERE seat=?""",
                       (mark, digest, op if state != "unknown" else None, self.seat))
            return self._report("accepted", state=state)

    @staticmethod
    def _exact(payload, row):
        _need(payload["goal_id"] == row["goal_id"], "selected_goal_mismatch")

    def release(self, payload):
        _need(_fixed_fields(payload, {"goal_id","operation_id","audience","approval","at","text"}) and
              _id(GOAL_ID, payload["goal_id"]) and _id(OP_ID, payload["operation_id"]) and
              payload["audience"] == AUDIENCE and payload["approval"] == APPROVED and
              type(payload["text"]) is str and 0 < len(payload["text"]) <= 16384, "exact_separately_approved_reply_required")
        approved = _stamp(payload["at"])
        op = payload["operation_id"]
        with self._approved_goal() as (tx, feed, meta, row, seat, c):
            self._exact(payload, row)
            _need(row["show_replies"] and meta["allow_replies"], "reply_display_not_granted")
            # A replay never changes history, the current phase or the work lease.
            text_hash = _key(payload["text"])
            old = tx.execute(f"SELECT text_hash FROM {RELEASE} WHERE seat=? AND operation=?",(self.seat,op)).fetchone()
            if old is not None:
                _need(hmac.compare_digest(old["text_hash"],text_hash), "conflicting_public_release")
                return self._report("duplicate")
            _need(-.250 <= self.clock() - approved <= 600, "release_clearance_is_stale_or_future")
            checked = lookup_receipt(c, op)
            _need(checked["status"] == "committed" and checked["no_dispatch"], "reply_not_committed_for_this_goal")
            n = checked["number"]
            _need(type(n) is int and 1 <= n <= RESULT_RECEIPT_LIMIT and n <= len(c["rounds"]),
                  "invalid_goal_witness")
            turn = c["rounds"][n-1]
            _need(turn["number"] == n and turn["operation_id"] == op and turn["reply"] == payload["text"] and
                  issha(turn["artifact_sha256"]) and turn["artifact_sha256"] == checked["artifact_sha256"],
                  "release_does_not_match_exact_committed_reply")
            prev = tx.execute(f"SELECT max(round) FROM {RELEASE} WHERE seat=?",(self.seat,)).fetchone()[0]
            _need(prev is None or n > prev, "older_result_would_replace_a_newer_reply")
            self._emit(tx,feed,meta,kind="reply",visibility=PUBLIC_REPLY,text=payload["text"])
            tx.execute(f"INSERT INTO {RELEASE} VALUES (?,?,?,?)",(self.seat,op,n,text_hash))
            return self._report("accepted", round=n)

    def sync(self):
        """Project verified goal completion or loss of evidence, never infer work from a claim."""
        with self._approved_goal() as (tx, feed, meta, row, seat, c):
            status = c["status"]
            if status == "completed":
                latest = c["rounds"][-1] if c["rounds"] else None
                _need(latest and latest["passed"] is True and latest["feedback"]["passed"] is True and
                      latest["artifact_sha256"] == sha(canonical(c["previous"])),
                      "goal_has_no_verified_completion")
                if seat["state"] != "completed":
                    self._emit(tx,feed,meta,kind="state",evidence=WORK_STATE,state="completed")
                    tx.execute(f"UPDATE {LINK} SET last_op=NULL,may_anchor=0 WHERE seat=?",(self.seat,))
                return self._report("synced", state="completed")
            cur = c["current"]
            if seat["state"] in {"working","waiting","paused"}:
                # No account or claim check can renew a lease. A transition away
                # from the observed operation removes evidence (not "stopped").
                trustworthy = cur and cur["claimed"] and cur["id"] == row["last_op"] and (
                    status == "waiting_reply" or (seat["state"] == "paused" and status in {"paused","blocked"}))
                if not trustworthy:
                    self._emit(tx,feed,meta,kind="state",evidence=WORK_STATE,state="unknown")
                    tx.execute(f"UPDATE {LINK} SET last_op=NULL,may_anchor=0 WHERE seat=?",(self.seat,))
                    return self._report("synced", state="unknown")
            return self._report("unchanged")  # UI's existing evidence lease remains in force

    def revoke(self):
        """Remove only this link's presentation, even if its source/viewer already vanished."""
        with self._board() as (cfg, feed), feed.make_batch() as tx:
            row = self._row(tx,cfg)
            if row["view_revoked"]:
                return self._report("already_revoked")
            # The old permit hash is compared inside this write transaction. A newer
            # independent publisher that reused the seat is not affected.
            n = tx.execute("DELETE FROM seat WHERE id=? AND permit_hash=?",(self.seat,row["permit_hash"])).rowcount
            if n:
                tx.execute("UPDATE config SET rev=rev+1")
            tx.execute(f"DELETE FROM {RELEASE} WHERE seat=?",(self.seat,))
            tx.execute(f"""UPDATE {LINK} SET view_revoked=1,last_op=NULL,last_fact_ms=NULL,last_fact_hash=NULL
                           WHERE seat=?""",(self.seat,))
            return self._report("revoked", view_withdrawn=bool(n))


class Parser(argparse.ArgumentParser):
    def error(self, _message):
        self.exit(2, "IEH Goal view: invalid arguments; see --help\n")


def main(argv=None):
    p = Parser(prog="ieh-goal-view",description=__doc__, allow_abbrev=False)
    p.add_argument("--bridge-dir",type=Path,required=True)
    p.add_argument("--seat",type=int,choices=range(1,7),required=True)
    sub = p.add_subparsers(dest="cmd",required=True)
    a = sub.add_parser("link",help="bind one preselected local Goal to a fresh pre-registered seat")
    a.add_argument("--project",required=True)
    a.add_argument("--goal-state",type=Path,required=True)
    a.add_argument("--goal-id",required=True)
    a.add_argument("--audience",choices=[AUDIENCE],required=True)
    a.add_argument("--share-goal",action="store_true")
    a.add_argument("--share-replies",action="store_true")
    for cmd, descr in (("observe","accept ONE fresh directly observed local lifecycle fact from stdin"),
                       ("release","accept ONE separately authorized already-visible exact reply from stdin"),
                       ("sync","reflect verified completion or remove mismatched work evidence; never dispatch"),
                       ("status","check the link and view grants without revealing content"),
                       ("revoke","withdraw only this exact seat projection; does not stop the Goal")):
        sub.add_parser(cmd, help=descr)
    args = p.parse_args(argv)
    os.umask(0o077)
    try:
        view = GoalViewConnector(args.bridge_dir,args.seat)
        if args.cmd == "link":
            result = view.link(project=args.project,root=args.goal_state,goal_id=args.goal_id,audience=args.audience,
                               share_goal=args.share_goal,share_replies=args.share_replies)
        elif args.cmd in {"observe","release"}:
            frame = _parse(sys.stdin.buffer.read(MAX_LINE + 1))
            result = getattr(view,args.cmd)(frame)
        else:
            result = getattr(view,args.cmd)()
    except ConnectorError as exc:
        print(json.dumps(dict(outcome="denied", reason=str(exc))),file=sys.stderr)
        return 2
    except (BridgeError, FeedError, IEHError, ModeError, OSError, sqlite3.Error, TypeError, KeyError, IndexError,
            UnicodeError, ValueError, RuntimeError, OverflowError):
        print('{"outcome":"denied","reason":"private_scope_or_receipt_unavailable"}',file=sys.stderr)
        return 2
    print(json.dumps(result,sort_keys=True,ensure_ascii=False),flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
