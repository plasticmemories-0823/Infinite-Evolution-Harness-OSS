"""Independent execution windows for a prospectively owned anonymous Goal.

No external provider is connected. No legacy Goal can be adopted or extended.
"""
from __future__ import annotations
from argparse import SUPPRESS
from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import sqlite3
import stat
import subprocess
import time

from ieh_loop_witness import check_spec, observe
import ieh_approved_text_backend as text_backend
from ieh_support import IEHError, canonical, issha, loads, read, sha

NAME = "ieh-owned-windows.sqlite3"
SCHEMA = "ieh.goal-owned-window-fixture/v1"
ARTIFACT = "owned-result.json"
CLI = Path(__file__).resolve().parent.parent / "bin" / "ieh"
PHASES = ("active","paused","withdrawn","completed")


def need(ok, code):
    if not ok:
        raise IEHError(code)


def wall():
    return time.time_ns() // 1_000_000


def mono():
    return time.monotonic_ns()


def marked(st):
    p = st.root / NAME
    return p.exists() or p.is_symlink()


def network_fixture(a):
    a.backend,a.profile_sha=text_backend.select_backend(a.backend)
    need(a.backend in ("owned-local-fixture",text_backend.BACKEND), "owned_window_official_exact_receiver_unavailable")
    need(a.test_local, "owned_window_private_fixture_only")
    names = {x.split(":",1)[0].strip() for x in Path("/proc/net/dev").read_text().splitlines()[2:] if ":" in x}
    routes = Path("/proc/net/route").read_text().splitlines()
    need(a.outside_netns and a.outside_netns != os.readlink("/proc/self/ns/net") and names == {"lo"} and
         all(not x.strip() or x.split()[0] == "Iface" for x in routes), "owned_window_requires_isolated_private_netns")


def pin(st):
    p=st.root/NAME
    a=st.root.lstat(); b=p.lstat()
    need(st.root.resolve(strict=True)==st.root and stat.S_ISDIR(a.st_mode) and a.st_uid==os.geteuid() and
         stat.S_IMODE(a.st_mode)==0o700 and stat.S_ISREG(b.st_mode) and b.st_uid==a.st_uid and
         b.st_nlink==1 and stat.S_IMODE(b.st_mode)==0o600, "owned_window_original_private_store_required")
    return sha(canonical([a.st_dev,a.st_ino,b.st_dev,b.st_ino]))


@contextmanager
def tx(st, *, write=False, init=False, timeout=4):
    ident=pin(st)
    uri=(st.root/NAME).as_uri()+"?mode="+("rw" if write else "ro")
    d=sqlite3.connect(uri,uri=True,isolation_level=None,timeout=timeout)
    d.row_factory=sqlite3.Row
    try:
        if write:
            d.execute("PRAGMA synchronous=FULL")
        else:
            d.execute("PRAGMA query_only=ON")
        need(d.execute("PRAGMA journal_mode").fetchone()[0]=="delete","owned_window_requires_private_rollback_journal")
        d.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        need(pin(st)==ident, "owned_window_physical_store_changed")
        if not init:
            need(one(d,"SELECT pin FROM goal WHERE k=1")==ident,"owned_window_physical_store_changed")
        yield d
        need(pin(st)==ident,"owned_window_physical_store_changed")
        d.commit()
    except BaseException:
        if d.in_transaction:d.rollback()
        raise
    finally:
        d.close()


def one(d, q, *args):
    r=d.execute(q,args).fetchone()
    return r[0] if r else None


def record(d,q,*args):
    r=d.execute(q,args).fetchone()
    return dict(r) if r else None


def outbox(d,g,ordinal,value):
    op=secrets.token_hex(16)
    idem=sha(canonical(["ieh/owned-window-operation/v1",g,op]))
    d.execute("INSERT INTO operation VALUES(?,?,?,?,?,'ready',0)",(ordinal,op,idem,value,g))
    return op


def bootstrap(st,a):
    need(not any(st.root.iterdir()),"owned_window_new_state_only")
    need(type(a.window_ms) is int and 800<=a.window_ms<=15000, "owned_window_invalid_execution_window")
    need(all(x is None or issha(x) for x in (a.logical_parent_sha256,a.checkpoint_sha256)),
         "owned_window_non_authorizing_reference_required")
    spec=check_spec(loads(read(a.spec,60000,"owned_window_invalid_spec"),60000,"owned_window_invalid_spec"))
    backend=getattr(a,"backend","owned-local-fixture")
    profile=getattr(a,"profile_sha",None)
    if backend==text_backend.BACKEND:
        need(profile==text_backend.registration(),"owned_text_backend_registration_changed")
        text_backend.accept_spec(spec)
    else:
        need(backend=="owned-local-fixture","owned_window_official_exact_receiver_unavailable")
        check=spec["checks"][0]
        need(spec["artifacts"]==[ARTIFACT] and spec["holdout"]==[] and len(spec["checks"])==1 and
             check["kind"]=="json-equals" and check["artifact"]==ARTIFACT and check["pointer"]=="/value" and
             type(check["value"]) is int and 1<=check["value"]<=12, "owned_window_only_bounded_anonymous_numeric_fixture")
    p=st.root/NAME
    fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600);os.close(fd)
    g=secrets.token_hex(12)
    with tx(st,write=True,init=True) as d:
        # Create schema and initial durable candidate in the very same transaction.
        for ddl in (
         "CREATE TABLE goal(k INTEGER PRIMARY KEY CHECK(k=1), goal TEXT NOT NULL, pin TEXT NOT NULL, boot TEXT NOT NULL,"
         " phase TEXT NOT NULL, owner_epoch INTEGER NOT NULL, current_op TEXT, spec BLOB NOT NULL, spec_sha TEXT NOT NULL,"
         " window_ms INTEGER NOT NULL, logical_parent_sha256 TEXT, checkpoint_sha256 TEXT, backend TEXT NOT NULL, backend_profile_sha TEXT)",
         "CREATE TABLE operation(seq INTEGER PRIMARY KEY, op TEXT UNIQUE NOT NULL, idem TEXT UNIQUE NOT NULL,"
         " input_value INTEGER NOT NULL, goal TEXT NOT NULL, phase TEXT NOT NULL, generation INTEGER NOT NULL)",
         "CREATE TABLE window(id TEXT PRIMARY KEY, op TEXT NOT NULL, generation INTEGER NOT NULL, owner_epoch INTEGER NOT NULL,"
         " issue_wall INTEGER NOT NULL, issue_mono INTEGER NOT NULL, cut_wall INTEGER NOT NULL, cut_mono INTEGER NOT NULL,"
         " phase TEXT NOT NULL, UNIQUE(op,generation))",
         "CREATE TABLE terminal(op TEXT PRIMARY KEY, window_id TEXT UNIQUE NOT NULL, sampled_wall INTEGER NOT NULL,"
         " sampled_mono INTEGER NOT NULL, value INTEGER NOT NULL, artifact_sha TEXT NOT NULL, passed INTEGER NOT NULL)",
         "CREATE TABLE retired_window_rollup(k INTEGER PRIMARY KEY CHECK(k=1), retired_count INTEGER NOT NULL, digest TEXT NOT NULL)",
         "CREATE TABLE text_artifact(op TEXT PRIMARY KEY, body BLOB NOT NULL, body_sha TEXT NOT NULL, feedback BLOB NOT NULL)"
        ):
            d.execute(ddl)
        d.execute("INSERT INTO retired_window_rollup VALUES(1,0,?)",(sha(canonical(["ieh/owned-window-retired/v1",g])),))
        op=outbox(d,g,1,0 if backend==text_backend.BACKEND else 1)
        wire=canonical(spec)
        d.execute("INSERT INTO goal VALUES(1,?,?,?,'active',1,?,?,?,?,?,?,?,?)",
          (g,pin(st),sha(st._boot.encode("ascii")),op,wire,sha(wire),a.window_ms,
           a.logical_parent_sha256,a.checkpoint_sha256,backend,profile))
    dd=os.open(st.root,os.O_DIRECTORY|os.O_RDONLY|os.O_NOFOLLOW)
    try:os.fsync(dd)
    finally:os.close(dd)
    return g


def current(d):
    a=record(d,"SELECT * FROM goal WHERE k=1")
    need(a and a["phase"] in PHASES,"owned_window_not_enrolled")
    return a,record(d,"SELECT * FROM operation WHERE op=?",a["current_op"])


def require_boot(st,g):
    need(g["boot"]==sha(st._boot.encode("ascii")),"owned_window_verified_new_boot_authority_required")


def require_backend(g,a=None):
    need(a is None or g["backend"]==a.backend,"owned_window_backend_does_not_match_saved_goal")
    if g["backend"]==text_backend.BACKEND:
        need(g["backend_profile_sha"]==text_backend.registration(),"owned_text_backend_registration_changed")
    else:
        need(g["backend"]=="owned-local-fixture","owned_window_official_exact_receiver_unavailable")


def lease(st,a=None):
    with tx(st,write=True) as d:
        g,o=current(d)
        if g["phase"]!="active":
            return {"action":"stop","reason":g["phase"]}
        require_boot(st,g)
        require_backend(g,a)
        need(o and o["goal"]==g["goal"], "owned_window_current_operation_missing")
        if o["phase"]=="sent_unknown":
            return {"action":"hold","reason":"original_send_unconfirmed_no_reissue"}
        w=record(d,"SELECT * FROM window WHERE op=? AND generation=?",o["op"],o["generation"])
        now,m=wall(),mono()
        if o["phase"]=="reserved":
            need(w and w["phase"]=="reserved_not_sent", "owned_window_old_admission_unknown")
            if w["owner_epoch"]==g["owner_epoch"] and now<w["cut_wall"] and m<w["cut_mono"]:
                return {"action":"lease","goal":g["goal"],"op":o["op"],"seq":o["seq"],**w}
            # A single same-volume receiver gate confirms the old permit never crossed send admission.
            # Reopen under the very same transaction; this immutable old row becomes a fence.
            need(w["owner_epoch"]!=g["owner_epoch"] or (now>=w["cut_wall"] and m>=w["cut_mono"]),
                 "owned_window_clock_domains_disagree_hold")
            need(one(d,"SELECT count(*) FROM terminal WHERE op=?",o["op"])==0,"owned_window_old_start_ambiguous")
            why="expired_unsent_fenced" if w["owner_epoch"]==g["owner_epoch"] else "revoked_unsent_fenced"
            d.execute("UPDATE window SET phase=? WHERE id=?",(why,w["id"]))
        else:
            need(o["phase"]=="ready" and w is None,"owned_window_bad_outbox_stage")
        wid=secrets.token_hex(16);gen=o["generation"]+1;per=g["window_ms"]
        d.execute("INSERT INTO window VALUES(?,?,?,?,?,?,?,?,'reserved_not_sent')",
            (wid,o["op"],gen,g["owner_epoch"],now,m,now+per,m+per*1_000_000))
        d.execute("UPDATE operation SET phase='reserved', generation=? WHERE op=?",(gen,o["op"]))
        return {"action":"lease","goal":g["goal"],"op":o["op"],"seq":o["seq"],
                "id":wid,"cut_wall":now+per,"cut_mono":m+per*1_000_000,"generation":gen}


def guarded(st,d,wid,phase,a=None):
    g,o=current(d)
    require_boot(st,g)
    require_backend(g,a)
    need(g["phase"]=="active" and o and o["goal"]==g["goal"],"owned_window_current_owner_not_active")
    w=record(d,"SELECT * FROM window WHERE id=?",wid)
    need(w and w["phase"]==phase and w["owner_epoch"]==g["owner_epoch"] and w["op"]==o["op"] and
         w["generation"]==o["generation"],"owned_window_stale_or_unadmitted_execution_window")
    return g,o,w


def note_send(st,wid,a=None):
    with tx(st,write=True) as d:
        _,o,w=guarded(st,d,wid,"reserved_not_sent",a)
        if wall()>=w["cut_wall"] or mono()>=w["cut_mono"]:
            return False
        d.execute("UPDATE window SET phase='sent_unknown' WHERE id=?",(wid,))
        d.execute("UPDATE operation SET phase='sent_unknown' WHERE op=?",(o["op"],))
        return True


def worker(st,wid,a=None):
    with tx(st,write=True) as d:
        g,o,w=guarded(st,d,wid,"sent_unknown",a)
        need(o["phase"]=="sent_unknown" and one(d,"SELECT COUNT(*) FROM terminal WHERE op=?",o["op"])==0,
             "owned_window_exact_once_effect_gate_closed")
        now,m=wall(),mono()
        need(now<w["cut_wall"] and m<w["cut_mono"],"owned_window_past_window_no_effect")
        spec=loads(g["spec"],60000,"owned_window_invalid_spec")
        need(sha(canonical(spec))==g["spec_sha"],"owned_window_original_spec_changed")
        # Real isolated child computes this anonymous input. Only the same SQLite transaction owns the effect.
        if g["backend"]==text_backend.BACKEND:
            v=o["input_value"]
            artifacts=text_backend.render(spec,v)
            body=artifacts[text_backend.ARTIFACT].encode("utf-8")
        else:
            v=sum(1 for _ in range(o["input_value"]))
            body=canonical({"value":v})
            artifacts={ARTIFACT:body.decode("ascii")}
        feedback=observe(spec,artifacts)
        accepted=feedback["passed"]
        body_sha=sha(body)
        if g["backend"]==text_backend.BACKEND:
            successor=None if accepted else text_backend.next_mask(spec,v,feedback)
            d.execute("INSERT INTO text_artifact VALUES(?,?,?,?)",
                      (o["op"],body,body_sha,canonical(feedback)))
        else:
            successor=v+1
        require_backend(g,a)
        need(wall()<w["cut_wall"] and mono()<w["cut_mono"],"owned_window_past_window_no_effect")
        d.execute("INSERT INTO terminal VALUES(?,?,?,?,?,?,?)",
            (o["op"],wid,now,m,v,body_sha,int(accepted)))
        d.execute("UPDATE window SET phase='committed_once' WHERE id=?",(wid,))
        d.execute("UPDATE operation SET phase='committed_once' WHERE op=?",(o["op"],))
        if accepted:
            d.execute("UPDATE goal SET phase='completed',current_op=NULL WHERE k=1")
        else:
            # From this observed failed input, advance under the original objective. No overall turn or time limit.
            nxt=outbox(d,g["goal"],o["seq"]+1,successor)
            d.execute("UPDATE goal SET current_op=? WHERE k=1",(nxt,))
        need(wall()<w["cut_wall"] and mono()<w["cut_mono"],"owned_window_past_window_no_effect")
    return {"status":"local_worker_committed","native_started":False}


def projection(st):
    with tx(st) as d:
        g,o=current(d)
        ops=[dict(r) for r in d.execute(
            "SELECT o.seq,o.op,o.idem,o.phase,o.generation,t.window_id,t.value,t.artifact_sha,t.passed, "
            "CASE WHEN t.op IS NULL THEN 0 ELSE 1 END AS local_effect_count "
            "FROM operation o LEFT JOIN terminal t ON t.op=o.op ORDER BY seq")]
        wins=[dict(r) for r in d.execute(
            "SELECT o.seq,w.id,w.op,o.idem,w.generation,w.issue_wall,w.issue_mono,w.cut_wall,w.cut_mono,w.phase "
            "FROM window w JOIN operation o ON o.op=w.op ORDER BY o.seq,w.generation")]
        return {"schema":SCHEMA,"goal_id":g["goal"],"status":g["phase"],"control_epoch":g["owner_epoch"],
                "current_operation_id":g["current_op"],"current_backend":g["backend"],"goal_deadline":None,"max_goal_turns":None,"goal_restart_cap":None,
                "logical_parent_sha256":g["logical_parent_sha256"],"checkpoint_sha256":g["checkpoint_sha256"],
                "original_boot_matched":g["boot"]==sha(st._boot.encode("ascii")),
                "operations":ops,"windows":wins,"native_actor_started":False,"external_wake_used":False,
                "official_backend_registered":False,"product_release_ready":False}


def result(st,a):
    with tx(st) as d:
        g,_=current(d)
        require_backend(g,a)
        need(g["phase"]=="completed" and g["backend"]==text_backend.BACKEND,
             "owned_text_verified_result_not_available")
        r=record(d,"SELECT t.op,t.window_id,t.artifact_sha,a.body,a.body_sha,a.feedback "
                 "FROM operation o JOIN terminal t ON t.op=o.op JOIN text_artifact a ON a.op=t.op "
                 "WHERE o.seq=(SELECT max(seq) FROM operation) AND t.passed=1")
        need(r and r["body_sha"]==r["artifact_sha"]==sha(r["body"]) and
             loads(r["feedback"],8000,"owned_text_verified_result_not_available")["passed"] is True,
             "owned_text_verified_result_not_available")
        made=text_backend.install_verified(st,r["body"].decode("utf-8","strict"),r["body_sha"])
        return {**made,"goal_id":g["goal"],"operation_id":r["op"],"window_id":r["window_id"],
                "verified":True,"native_actor_started":False}


def activity(st):
    """Bounded, source-only projection; never turns a reservation into liveness."""
    with tx(st) as d:
        g,o=current(d)
        same_boot=g["boot"]==sha(st._boot.encode("ascii"))
        w=None
        if o and o["generation"]:
            w=record(d,"SELECT id,generation,phase FROM window WHERE op=? AND generation=?",
                     o["op"],o["generation"])
            need(w is not None,"owned_window_current_cursor_missing")
        latest=record(d,
            "SELECT o.seq,o.op,o.idem,t.window_id,t.sampled_wall,t.artifact_sha,t.passed "
            "FROM operation o JOIN terminal t ON t.op=o.op JOIN window w ON w.id=t.window_id AND w.op=o.op "
            "WHERE o.seq IN (SELECT seq FROM operation ORDER BY seq DESC LIMIT 2) "
            "AND o.phase='committed_once' AND w.phase='committed_once' "
            "AND t.sampled_wall<w.cut_wall AND t.sampled_mono<w.cut_mono ORDER BY o.seq DESC LIMIT 1")
        summary=record(d,"SELECT retired_count,digest FROM retired_window_rollup WHERE k=1")
        need(summary is not None,"owned_window_recovery_metadata_unavailable")
        phase=None if o is None else o["phase"]
        state="unknown"
        if g["phase"] in ("paused","withdrawn","completed"):
            state=g["phase"]
        elif same_boot and phase in ("ready","reserved"):
            state="awaiting_start_evidence"
        elif same_boot and phase=="sent_unknown":
            state="awaiting_exact_reconciliation"
        return {"schema":"ieh.goal-owned-window-activity/v1","goal_id":g["goal"],"goal_status":g["phase"],
                "owner_epoch":g["owner_epoch"],"same_boot":same_boot,"display_state":state,
                "desired_work":g["phase"]=="active",
                "goal_deadline":None,"max_goal_turns":None,"goal_restart_cap":None,
                "current":None if o is None else {"round":o["seq"],"operation_id":o["op"],
                    "idempotency_key":o["idem"],"outbox_phase":phase,"window":w},
                "latest_history":None if latest is None else {
                    "goal_id":g["goal"],"operation_id":latest["op"],"round":latest["seq"],
                    "window_id":latest["window_id"],"observed_start_utc_ms":latest["sampled_wall"],
                    "receipt_kind":"verified_anonymous_local_start_and_terminal",
                    "artifact_sha256":latest["artifact_sha"],"passed":bool(latest["passed"])},
                "retired_unused_windows":summary["retired_count"],"retired_window_rollup_sha256":summary["digest"],
                "active_now_confirmed":False,"runtime_authority":False,"native_actor_started":False}


def compact(st, limit=16, timeout=4):
    """Only aggregate already fenced unused windows of terminal operations."""
    with tx(st,write=True,timeout=timeout) as d:
        g,o=current(d)
        require_boot(st,g)
        old=d.execute(
          "SELECT w.id,w.op,w.generation,w.phase,w.cut_wall,w.cut_mono "
          "FROM window w JOIN terminal t ON t.op=w.op JOIN operation o ON o.op=w.op "
          "WHERE w.phase IN ('expired_unsent_fenced','revoked_unsent_fenced') AND w.id<>t.window_id "
          "AND o.phase='committed_once' AND (? IS NULL OR w.op<>?) "
          "ORDER BY o.seq,w.generation LIMIT ?",(g["current_op"],g["current_op"],limit)).fetchall()
        roll=record(d,"SELECT retired_count,digest FROM retired_window_rollup WHERE k=1")
        need(roll is not None,"owned_window_recovery_metadata_unavailable")
        digest=roll["digest"]
        for row in old:
            v=dict(row)
            digest=sha(canonical(["ieh/owned-window-retired/v1",g["goal"],digest,v]))
            n=d.execute("DELETE FROM window WHERE id=? AND phase=?",(v["id"],v["phase"])).rowcount
            need(n==1,"owned_window_maintenance_changed_no_commit")
        if old:
            d.execute("UPDATE retired_window_rollup SET retired_count=?,digest=? WHERE k=1",
                      (roll["retired_count"]+len(old),digest))
        return {"retired_unused_windows_compacted":len(old),"runtime_authority":False}


def control(st,a):
    with tx(st,write=True) as d:
        g,_=current(d)
        need(a.goal==g["goal"],"owned_window_exact_goal_control_required")
        target={"pause":"paused","resume":"active","withdraw":"withdrawn"}[a.owned_window_action]
        if g["phase"] not in ("completed","withdrawn") and g["phase"]!=target:
            d.execute("UPDATE goal SET phase=?,owner_epoch=owner_epoch+1 WHERE k=1",(target,))
    return projection(st)


def child(st,a,wid):
    argv=[str(CLI),"--state",str(st.root),"goal-loop","owned-window","consume","--test-local",
          "--backend",a.backend,"--outside-netns",a.outside_netns,"--window-id",wid]
    try:
        p=subprocess.run(argv,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                         cwd=st.root,env={"PATH":"/usr/bin:/bin","LANG":"C.UTF-8"},timeout=18,check=False)
    except (OSError,subprocess.TimeoutExpired):
        return None
    return p.returncode


def drive(st,a):
    expired=None
    rejected_stale=False
    calls=0
    lost_reply=False
    while True:
        turn=lease(st,a)
        if turn["action"]!="lease":
            state=projection(st)
            materialized=result(st,a) if state["status"]=="completed" and state["current_backend"]==text_backend.BACKEND else None
            return {**state,"verified_local_artifact":materialized,"driver_stopped":turn["reason"],
                    "fixture_expired_unsent":expired,"stale_window_rejected":rejected_stale,
                    "worker_invocations":calls,"worker_reply_unknown":lost_reply}
        if a.exercise_expire_unused and turn["seq"]==2 and expired is None:
            expired={k:turn[k] for k in ("goal","op","seq","id","generation","cut_wall","cut_mono")}
            # Actual wall and monotonic clocks; does not send a request to the old window.
            while wall()<turn["cut_wall"] or mono()<turn["cut_mono"]:time.sleep(0.008)
            continue
        if expired and not rejected_stale and turn["op"]==expired["op"]:
            before=projection(st)
            rc=child(st,a,expired["id"])
            need(rc==4 and projection(st)==before,"owned_window_expired_receiver_did_not_refuse")
            rejected_stale=True
        if not note_send(st,turn["id"],a):
            # Leased, not sent. Only lease() may authoritatively retire the old unsent window.
            continue
        calls+=1
        rc=child(st,a,turn["id"])
        if rc!=0:
            lost_reply=True
        # Outcome comes from the same receiver ledger, never from process exit or stdout.
        with tx(st) as d:
            committed=one(d,"SELECT window_id FROM terminal WHERE op=?",turn["op"])==turn["id"]
        if not committed:
            return {**projection(st),"driver_stopped":"original_send_unconfirmed_no_reissue",
                    "fixture_expired_unsent":expired,"stale_window_rejected":rejected_stale,
                    "worker_invocations":calls,"worker_reply_unknown":True}
        # Bounded best-effort archival; an unrelated busy maintenance path cannot stop new work.
        try:
            compact(st,limit=2,timeout=0)
        except (IEHError, OSError, sqlite3.Error):
            pass


def parser(verbs):
    t=verbs.add_parser("owned-window",help="Prospective IEH-owned execution window fixture; no native route",allow_abbrev=False)
    sub=t.add_subparsers(dest="owned_window_action",required=True)
    for action in ("start","status","activity","result","compact","pause","resume","withdraw","continue","consume"):
        p=sub.add_parser(action,allow_abbrev=False)
        p.add_argument("--backend",choices=("owned-local-fixture",text_backend.BACKEND,"official"),default=None,help=SUPPRESS)
        p.add_argument("--test-local",action="store_true",help=SUPPRESS)
        p.add_argument("--outside-netns",help=SUPPRESS)
        if action=="start":
            p.add_argument("--spec",type=Path,required=True)
            p.add_argument("--execution-window-ms",dest="window_ms",type=int,default=1800,help=SUPPRESS)
            p.add_argument("--exercise-expire-unused",action="store_true",help=SUPPRESS)
            p.add_argument("--logical-parent-sha256",help=SUPPRESS)
            p.add_argument("--checkpoint-sha256",help=SUPPRESS)
        if action in ("pause","resume","withdraw"):p.add_argument("--goal",required=True)
        if action=="consume":p.add_argument("--window-id",required=True)


def execute(st,a):
    network_fixture(a)
    try:
        if a.owned_window_action=="start":
            bootstrap(st,a)
            return drive(st,a)
        if a.owned_window_action=="status":return projection(st)
        if a.owned_window_action=="activity":return activity(st)
        if a.owned_window_action=="result":return result(st,a)
        if a.owned_window_action=="compact":return compact(st)
        if a.owned_window_action=="consume":return worker(st,a.window_id,a)
        if a.owned_window_action=="continue":
            # Its current cursor is the authoritative Goal/outbox/window, on the original physical store.
            # Read and verify the bounded projection; lease() independently rechecks before any write.
            activity(st)
            a.exercise_expire_unused=False
            return drive(st,a)
        before=control(st,a)
        if a.owned_window_action=="resume" and before["status"]=="active":
            a.exercise_expire_unused=False
            return drive(st,a)
        return before
    except sqlite3.Error:
        raise IEHError("owned_window_local_store_unavailable_no_retry") from None
