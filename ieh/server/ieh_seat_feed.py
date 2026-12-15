"""IEH private six-seat view. Only deliberate public-reply and work-state receipts go in.

No log importer, scheduler, Codex session reader, model request or network writer.
The local operator and their specifically registered producer are the trust boundary.
"""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import sys
import threading
import time


SCHEMA = 'ieh.seats/v1'
DB_NAME = 'ieh-seats.sqlite3'
APP_ID = 0x49454853
DB_VERSION = 3  # v2 scopes stay readable/writable without modification (no per-turn phases)
TERMINAL = {'completed', 'failed', 'stopped'}
LIVE = {'working', 'waiting', 'paused'}
HISTORY = 12               # at most 12 exact replies per seat, latest included
ACKS = 32                  # late retries never resurrect older evicted receipts
MAX_REPLY = 16384          # UTF-8 bytes per reply; no silent truncation or rewriting
PUBLIC_REPLY = 'user-visible/work-output'
PUBLIC_GOAL = 'user-visible/goal'
PUBLIC_TURN = 'user-visible/authorized-user-turn'
WORK_STATE = 'work-lifecycle'
# Only declared public identifiers, not arbitrary source text. Change this list deliberately.
MODEL_IDS = frozenset(('gpt-6.3-astra','gpt-6.2-astra','gpt-6.2-sol','gpt-6.1-terra','gpt-6.1-sol','gpt-6-astra','gpt-6-sol','gpt-6-luna','gpt-5.5','gpt-5.6-luna','local-fixture-a','local-fixture-b'))
EFFORTS = frozenset(('none','minimal','low','medium','high','xhigh','max','ultra','persistent'))
BASES = {'configured':'explicit-run-configuration','observed':'direct-host-receipt',
         'launch':'direct-host-launch-ack'}
LAUNCH_TABLE = 'model_launch_ack'
LAUNCH_DDL = ('CREATE TABLE IF NOT EXISTS '+LAUNCH_TABLE+
              ' (seat INTEGER PRIMARY KEY REFERENCES seat(id) ON DELETE CASCADE, model TEXT, effort TEXT, '
              'at REAL NOT NULL, viewer_hash TEXT NOT NULL, revoked INTEGER NOT NULL DEFAULT 0)')

def _has_launch_table(db):
    # Existing v3 boards can be read unchanged. The optional table appears only
    # inside the transaction accepting the first covered launch acknowledgment.
    return db.execute('SELECT 1 FROM sqlite_schema WHERE type=? AND name=?', ('table', LAUNCH_TABLE)).fetchone() is not None

def valid_model_params(model, effort):
    return ((model is None or (type(model) is str and model in MODEL_IDS))
            and (effort is None or (type(effort) is str and effort in EFFORTS)))
# Last-resort rejection of obvious secret shapes. Not a classifier for arbitrary secrets.
SECRET_SHAPE = re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:sk-|ghp_|github_pat_|xox[baprs]-)[A-Za-z0-9_-]{14,}|(?:authorization\s*:\s*bearer|(?:api[_ -]?key|access[_ -]?token|password|passwd|secret)\s*[=:])\s*["\']?\S{5,}|://[^\s/:@]+:[^\s/@]+@', re.I)
CAP = re.compile(r'[A-Za-z0-9_-]{43}')
EMBEDDED_CAP = re.compile(r'(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{43}(?![A-Za-z0-9_-])')


class FeedError(ValueError):
    """Deliberately contains no raw input or private messages."""


class Denied(FeedError):
    pass


def _check(ok, msg):
    if not ok:
        raise FeedError(msg)


def _seat(n):
    _check(type(n) is int and 1 <= n <= 6, 'seat must be 1..6')
    return n


def valid_turn(value):
    return (type(value) is dict and set(value) == {'number', 'stage'}
            and type(value['number']) is int and 1 <= value['number'] <= 2147483647
            and type(value['stage']) is str and value['stage'] in ('executing', 'verifying'))


def _new_cap():
    return secrets.token_urlsafe(32)


def _digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def _private_path(path, directory=False):
    s = path.lstat()  # never follow the final component
    expect = 0o700 if directory else 0o600
    _check((stat.S_ISDIR(s.st_mode) if directory else stat.S_ISREG(s.st_mode))
           and s.st_uid == os.geteuid() and stat.S_IMODE(s.st_mode) == expect
           and (directory or s.st_nlink == 1), 'use a private owner-only directory (0700) or regular file (0600)')


def _reply_text(text, caps, permit_hashes):
    _check(isinstance(text, str) and text.strip() and len(text) <= MAX_REPLY,
           'empty, oversized or invalid public reply')
    try:
        data = text.encode('utf-8')
    except UnicodeEncodeError:
        raise FeedError('invalid public reply encoding') from None
    _check(len(data) <= MAX_REPLY and not any((ord(c) < 32 and c not in '\n\t') or 127 <= ord(c) <= 159 for c in text),
           'oversized or unsupported control characters in public reply')
    _check(not SECRET_SHAPE.search(text) and not any(c in text for c in caps) and
           not any(_digest(m.group()) in permit_hashes for m in EMBEDDED_CAP.finditer(text)), 'credential-like content rejected; nothing stored')
    return text


DDL = (
    'CREATE TABLE config (only INTEGER PRIMARY KEY CHECK(only=1), epoch TEXT NOT NULL, rev INTEGER NOT NULL, viewer TEXT NOT NULL, lease INTEGER NOT NULL)',
    'CREATE TABLE seat (id INTEGER PRIMARY KEY, permit_hash TEXT NOT NULL, scope TEXT NOT NULL, keep_history INTEGER NOT NULL, last_seq INTEGER NOT NULL, state TEXT NOT NULL, observed REAL, reply_count INTEGER NOT NULL, allow_goal INTEGER NOT NULL, allow_user INTEGER NOT NULL, goal_text TEXT, goal_at REAL, goal_seq INTEGER, work_ms INTEGER NOT NULL DEFAULT 0, timer_ok INTEGER NOT NULL DEFAULT 0, anchor REAL, segment REAL, turn_count INTEGER NOT NULL DEFAULT 0)',
    'CREATE TABLE model_params (seat INTEGER PRIMARY KEY REFERENCES seat(id) ON DELETE CASCADE, source TEXT NOT NULL, cfg_model TEXT, cfg_effort TEXT, obs_model TEXT, obs_effort TEXT, obs_at REAL)',
    'CREATE TABLE turn_phase (seat INTEGER PRIMARY KEY REFERENCES seat(id) ON DELETE CASCADE, number INTEGER NOT NULL, stage TEXT NOT NULL, visible INTEGER NOT NULL)',
    'CREATE TABLE reply (seat INTEGER NOT NULL REFERENCES seat(id) ON DELETE CASCADE, seq INTEGER NOT NULL, at REAL NOT NULL, text TEXT NOT NULL, PRIMARY KEY(seat,seq))',
    'CREATE TABLE turn (seat INTEGER NOT NULL REFERENCES seat(id) ON DELETE CASCADE, seq INTEGER NOT NULL, at REAL NOT NULL, role TEXT NOT NULL, text TEXT NOT NULL, PRIMARY KEY(seat,seq))',
    'CREATE TABLE ack (seat INTEGER NOT NULL REFERENCES seat(id) ON DELETE CASCADE, seq INTEGER NOT NULL, digest TEXT NOT NULL, PRIMARY KEY(seat,seq))',
)


class SeatFeed:
    def __init__(self, directory, *, create=False, lease=90, clock=time.time):
        # Refuse broad existing directories; creating feed files inside an unrelated project is accidental disclosure.
        self.dir = Path(directory).absolute()
        self.path = self.dir / DB_NAME
        # This older, explicitly separate owner view cannot become a second
        # ingress into an external Parent 6 Goal or its review sidecars.
        _check(not os.path.lexists(self.dir / "ieh-parent6-external.sqlite3"),
               "external Parent 6 state requires its governed router")
        self.clock = clock
        if create:
            _check(type(lease) is int and 1 <= lease <= 3600, 'lease must be 1..3600 seconds')
            try:
                self.dir.mkdir(mode=0o700)
            except FileExistsError:
                pass
        _private_path(self.dir, directory=True)
        if create:
            fd = os.open(self.dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                if not self.path.exists():
                    _check(not any(self.dir.iterdir()), 'use a new dedicated empty directory')
                    os.close(os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600))
                    with self._tx(write=True, check=False) as db:
                        for sql in DDL:
                            db.execute(sql)
                        db.execute('PRAGMA application_id=%d' % APP_ID)
                        db.execute('PRAGMA user_version=%d' % DB_VERSION)
                        db.execute('INSERT INTO config VALUES (1,?,0,?,?)', (secrets.token_hex(16), _new_cap(), lease))
            finally:
                os.close(fd)
        with self._tx():
            pass

    @contextmanager
    def _tx(self, *, write=False, check=True):
        _private_path(self.dir, directory=True)
        _private_path(self.path)
        uri = self.path.as_uri() + ('?mode=rw' if write else '?mode=ro')
        with closing(sqlite3.connect(uri, uri=True, isolation_level=None, timeout=3)) as db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('PRAGMA trusted_schema=OFF')
            if write:
                db.execute('PRAGMA secure_delete=ON')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            try:
                if check:
                    _check(db.execute('PRAGMA application_id').fetchone()[0] == APP_ID and
                           db.execute('PRAGMA user_version').fetchone()[0] in (2, DB_VERSION), 'not a compatible IEH seat-feed directory; use a new private scope')
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def viewer(self):  # local operator only; not reachable over HTTP
        with self._tx() as db:
            return db.execute('SELECT viewer FROM config').fetchone()[0]

    def rotate_viewer(self):
        with self._tx(write=True) as db:
            db.execute('UPDATE config SET viewer=?, rev=rev+1', (_new_cap(),))

    def register(self, seat, *, history=True, share_goal=False, share_user_turns=False, model_source=None):
        _seat(seat)
        _check(all(type(v) is bool for v in (history,share_goal,share_user_turns)) and not (share_user_turns and not history),
               'visibility must be explicit; user turns require history permission')
        _check(model_source is None or (type(model_source) is str and model_source in ('settings','verified-host')), 'choose an explicit approved model-parameter source')
        permit = _new_cap()
        with self._tx(write=True) as db:
            _check(not db.execute('SELECT id FROM seat WHERE id=?', (seat,)).fetchone(), 'seat already registered; withdraw first')
            # scope here is a fresh pseudonymous binding, not a job name or a host session id.
            db.execute('INSERT INTO seat(id,permit_hash,scope,keep_history,last_seq,state,reply_count,allow_goal,allow_user) VALUES (?,?,?,?,0,\'unknown\',0,?,?)',
                       (seat, _digest(permit), secrets.token_hex(8), int(history), int(share_goal), int(share_user_turns)))
            if model_source is not None:
                _check(db.execute('PRAGMA user_version').fetchone()[0] == DB_VERSION, 'model display needs a new viewer scope')
                db.execute('INSERT INTO model_params(seat,source) VALUES (?,?)', (seat,model_source))
            db.execute('UPDATE config SET rev=rev+1')
        return permit

    def withdraw(self, seat):
        _seat(seat)
        with self._tx(write=True) as db:
            n = db.execute('DELETE FROM seat WHERE id=?', (seat,)).rowcount
            if n:
                db.execute('UPDATE config SET rev=rev+1')
        return bool(n)

    def emit(self, seat, permit, item):
        """Local trusted-producer API. Only the four allowlisted receipt shapes are accepted.

        On retry return duplicate / expired without republishing; gaps require the sender to resend the missing sequence.
        Never capture arbitrary stdout, private channels, source metadata or task/probe inputs.
        """
        _seat(seat)
        if not isinstance(permit, str) or not CAP.fullmatch(permit):
            raise Denied('unregistered or withdrawn source')
        with self._tx(write=True) as db:
            row = db.execute('SELECT * FROM seat WHERE id=?', (seat,)).fetchone()
            if not row or not hmac.compare_digest(row['permit_hash'], _digest(permit)):
                raise Denied('unregistered or withdrawn source')
            _check(type(item) is dict and type(item.get('seq')) is int and 1 <= item['seq'] <= 2**53-1,
                   'invalid receipt; supply an explicit positive sequence number')
            kind = item.get('kind')
            phase = None
            seq = item['seq']
            public_fields = {'kind','visibility','seq','text'}
            if isinstance(kind, str) and kind in {'reply','goal','user_turn'} and (set(item)==public_fields or
                    (kind=='goal' and set(item)==public_fields|{'timing'} and item['timing']=='begin')):
                required = {'reply': PUBLIC_REPLY, 'goal': PUBLIC_GOAL, 'user_turn': PUBLIC_TURN}[kind]
                _check(item['visibility'] == required and (kind != 'goal' or row['allow_goal']) and
                       (kind != 'user_turn' or row['allow_user']), 'content outside the registered visibility grant')
                viewer = db.execute('SELECT viewer FROM config').fetchone()[0]
                hashes = {x[0] for x in db.execute('SELECT permit_hash FROM seat')}
                value = _reply_text(item['text'], (permit, viewer), hashes)
                if kind == 'goal':
                    _check(len(value.encode('utf-8')) <= 2048, 'goal text too long')
            elif kind == 'state' and item.get('evidence') == WORK_STATE and set(item) in ({'kind','evidence','seq','state'}, {'kind','evidence','seq','state','turn'}):
                value = item['state']
                _check(isinstance(value, str) and value in LIVE | TERMINAL | {'unknown'}, 'invalid direct work state')
                if 'turn' in item:
                    _check(valid_turn(item['turn']) and value == 'working', 'turn stage needs a covered active observation')
                    _check(db.execute('PRAGMA user_version').fetchone()[0] == DB_VERSION,
                           'turn stages require a fresh v3 viewer scope; old data was not modified')
                    _check(row['allow_goal'] or db.execute('SELECT 1 FROM model_params WHERE seat=?',(seat,)).fetchone(),
                           'turn context not granted for this seat')
                    phase = item['turn']
            elif kind=='model_params':
                basis=item.get('basis')
                _check(type(basis) is str and basis in BASES and item.get('evidence')==BASES[basis] and
                       set(item)==({'kind','seq','evidence','basis','model','effort'}|({'number'} if basis=='observed' else set())) and
                       valid_model_params(item['model'],item['effort']) and db.execute('PRAGMA user_version').fetchone()[0]==DB_VERSION,
                       'only covered typed model settings or direct turn receipts are accepted')
                source=db.execute('SELECT source FROM model_params WHERE seat=?',(seat,)).fetchone()
                _check(source is not None and (basis=='configured' or source['source']=='verified-host') and
                       (basis!='observed' or (type(item['number']) is int and 1<=item['number']<=2147483647)) and
                       (basis!='launch' or item['model'] is not None or item['effort'] is not None), 'model projection or actual-host evidence not granted')
                value=json.dumps([basis,item['model'],item['effort'],item.get('number')], separators=(',',':'))
            else:
                raise FeedError('unrecognized or unapproved receipt shape')
            fingerprint = _digest(kind + '\0' + (('begin' if item.get('timing')=='begin' else 'unwitnessed')+'\0' if kind=='goal' else '') + value + (f"\0turn={phase['number']}:{phase['stage']}" if phase else ''))
            if seq <= row['last_seq']:
                old = db.execute('SELECT digest FROM ack WHERE seat=? AND seq=?', (seat, seq)).fetchone()
                if old:
                    _check(hmac.compare_digest(old[0], fingerprint), 'conflicting receipt for an acknowledged sequence')
                return 'duplicate' if old else 'expired'
            _check(seq == row['last_seq'] + 1, 'sequence gap; retry missing receipts before advancing')
            now = self.clock()
            if kind=='model_params':
                if basis=='configured':
                    db.execute('UPDATE model_params SET cfg_model=?,cfg_effort=?,obs_model=NULL,obs_effort=NULL,obs_at=NULL WHERE seat=?',
                               (item['model'],item['effort'],seat))
                elif basis=='launch':
                    # Record one fixed startup fact, not a current execution assertion
                    # or a replacement for configured/observed parameters.
                    _check(row['state'] not in TERMINAL and (row['state']!='unknown' or row['observed'] is None),
                           'a run ended or lost evidence; new launch needs a new binding')
                    db.execute(LAUNCH_DDL)
                    _check(not db.execute('SELECT 1 FROM '+LAUNCH_TABLE+' WHERE seat=?',(seat,)).fetchone(),
                           'launch snapshot already acknowledged; a new launch requires a new source binding')
                    viewer = db.execute('SELECT viewer FROM config').fetchone()[0]
                    db.execute('INSERT INTO '+LAUNCH_TABLE+'(seat,model,effort,at,viewer_hash) VALUES (?,?,?,?,?)',
                               (seat,item['model'],item['effort'],now,_digest(viewer)))
                else:
                    lease=db.execute('SELECT lease FROM config').fetchone()[0]
                    active=db.execute('SELECT number FROM turn_phase WHERE seat=? AND visible=1',(seat,)).fetchone()
                    _check(active is not None and active['number']==item['number'] and row['state']=='working' and
                           self._effective(row,now,lease)[1], 'current fresh directly observed turn does not match')
                    db.execute('UPDATE model_params SET obs_model=?,obs_effort=?,obs_at=? WHERE seat=?',
                               (item['model'],item['effort'],now,seat))
            elif kind == 'state':
                _check(row['state'] not in TERMINAL or value == row['state'], 'terminal source cannot be reopened; withdraw and register a new source')
                if db.execute('PRAGMA user_version').fetchone()[0] == DB_VERSION:
                    if phase:
                        _check(row['goal_seq'] is not None or db.execute('SELECT 1 FROM model_params WHERE seat=?',(seat,)).fetchone(),
                               'no approved goal or model scope for this turn')
                        old = db.execute('SELECT number,stage FROM turn_phase WHERE seat=?', (seat,)).fetchone()
                        _check(old is None or phase['number'] > old['number'] or
                               (phase['number'] == old['number'] and (old['stage'] == 'executing' or phase['stage'] == 'verifying')),
                               'turn number or stage regressed within this goal')
                        if not old or old['number'] != phase['number']:
                            db.execute('UPDATE model_params SET obs_model=NULL,obs_effort=NULL,obs_at=NULL WHERE seat=?',(seat,))
                        db.execute('INSERT INTO turn_phase VALUES (?,?,?,1) ON CONFLICT(seat) DO UPDATE SET number=excluded.number,stage=excluded.stage,visible=1',
                                   (seat,phase['number'],phase['stage']))
                    else:
                        db.execute('UPDATE turn_phase SET visible=0 WHERE seat=?', (seat,))
                        db.execute('UPDATE model_params SET obs_model=NULL,obs_effort=NULL,obs_at=NULL WHERE seat=?',(seat,))
                if value=='unknown' and _has_launch_table(db):
                    # Explicit evidence loss invalidates the scope's startup record
                    # without letting a repeated or orphaned launch republish itself.
                    db.execute('UPDATE '+LAUNCH_TABLE+' SET revoked=1 WHERE seat=?', (seat,))
                prev = row['state']
                seen = row['observed']
                lease = db.execute('SELECT lease FROM config').fetchone()[0]
                fresh = seen is not None and 0 <= now-seen < lease
                ms, good = row['work_ms'], row['timer_ok']
                if prev in LIVE and not fresh or value == 'unknown' or (seen is None and value in TERMINAL):
                    good = 0  # an unobserved gap is not a known working duration
                if prev == 'working' and fresh and row['anchor'] is not None and now >= row['anchor']:
                    ms += round((now-row['anchor'])*1000)
                seg = ((row['segment'] if prev == 'working' and fresh and row['segment'] is not None else now)
                       if value == 'working' else None)
                db.execute('UPDATE seat SET state=?,observed=?,work_ms=?,timer_ok=?,anchor=?,segment=? WHERE id=?',
                           (value, now, ms, good, now if value == 'working' else None, seg, seat))
            elif kind == 'goal':
                # Learning an existing target's text is not evidence of its original start time.
                # Only a trusted launcher present at the actual new-goal boundary can opt into a new timer.
                # Publishing text never renews the state lease.
                lease = db.execute('SELECT lease FROM config').fetchone()[0]
                if db.execute('PRAGMA user_version').fetchone()[0] == DB_VERSION:
                    db.execute('DELETE FROM turn_phase WHERE seat=?', (seat,))
                    db.execute('UPDATE model_params SET obs_model=NULL,obs_effort=NULL,obs_at=NULL WHERE seat=?',(seat,))
                beginning = item.get('timing')=='begin'
                live = row['state'] == 'working' and 0 <= now-row['observed'] < lease
                _check(row['state'] not in TERMINAL, 'terminal source cannot change goal')
                db.execute('UPDATE seat SET goal_text=?,goal_at=?,goal_seq=?,work_ms=0,timer_ok=?,anchor=?,segment=? WHERE id=?',
                           (value,now,seq,int(beginning and (row['state'] != 'working' or live)),now if beginning and live else None,now if beginning and live else None,seat))
            else:
                if kind == 'reply':
                    cap = HISTORY if row['keep_history'] else 1
                    db.execute('INSERT INTO reply VALUES (?,?,?,?)', (seat, seq, now, value))
                    db.execute('DELETE FROM reply WHERE seat=? AND seq NOT IN (SELECT seq FROM reply WHERE seat=? ORDER BY seq DESC LIMIT ?)', (seat, seat, cap))
                    db.execute('UPDATE seat SET reply_count=reply_count+1 WHERE id=?', (seat,))
                if row['keep_history']:
                    db.execute('UPDATE seat SET turn_count=turn_count+1 WHERE id=?', (seat,))
                    db.execute('INSERT INTO turn VALUES (?,?,?,?,?)', (seat,seq,now,'user' if kind=='user_turn' else 'assistant',value))
                    db.execute('DELETE FROM turn WHERE seat=? AND seq NOT IN (SELECT seq FROM turn WHERE seat=? ORDER BY seq DESC LIMIT ?)', (seat,seat,HISTORY))
            db.execute('INSERT INTO ack VALUES (?,?,?)', (seat, seq, fingerprint))
            db.execute('DELETE FROM ack WHERE seat=? AND seq<=?', (seat, seq-ACKS))
            db.execute('UPDATE seat SET last_seq=? WHERE id=?', (seq, seat))
            db.execute('UPDATE config SET rev=rev+1')
        return 'accepted'

    @staticmethod
    def _effective(row, now, lease):
        state = row['state']
        fresh = (state not in LIVE or (0 <= now-row['observed'] < lease and
                 (row['anchor'] is None or now >= row['anchor'])))
        return (state if fresh else 'unknown'), fresh

    @staticmethod
    def _authorize(db, viewer):
        if not isinstance(viewer, str) or not CAP.fullmatch(viewer):
            raise Denied('viewer not authorized')
        cfg = db.execute('SELECT * FROM config').fetchone()
        if not hmac.compare_digest(cfg['viewer'], viewer):
            raise Denied('viewer not authorized')
        return cfg

    def revision(self, viewer):
        # This cheap idle path never loads goals, the transcript or reply bodies.
        now = self.clock()
        with self._tx() as db:
            cfg = self._authorize(db, viewer)
            stale = sum(1 << (r['id']-1) for r in db.execute('SELECT id,state,observed,anchor FROM seat')
                        if not self._effective(r,now,cfg['lease'])[1])
            if db.execute('PRAGMA user_version').fetchone()[0]==DB_VERSION:
                stale|=sum(1<<(r['seat']+5) for r in db.execute('SELECT seat,obs_at FROM model_params WHERE obs_at IS NOT NULL')
                           if not 0<=now-r['obs_at']<cfg['lease'])
            return f"{cfg['epoch']}.{cfg['rev']}.{stale}"

    def snapshot(self, viewer):
        """One transaction checks current viewing rights, reads six seats, and marks absent liveness unknown."""
        now = self.clock()
        with self._tx() as db:
            cfg = self._authorize(db, viewer)
            rows = {r['id']: r for r in db.execute('SELECT * FROM seat')}
            phases = {p['seat']:dict(number=p['number'],stage=p['stage']) for p in
                      db.execute('SELECT seat,number,stage FROM turn_phase WHERE visible=1')} if db.execute('PRAGMA user_version').fetchone()[0] == DB_VERSION else {}
            models = {p['seat']:p for p in db.execute('SELECT * FROM model_params')} if db.execute('PRAGMA user_version').fetchone()[0] == DB_VERSION else {}
            launches = {m['seat']:m for m in db.execute('SELECT seat,model,effort,at FROM '+LAUNCH_TABLE+
                        ' WHERE revoked=0 AND viewer_hash=?', (_digest(viewer),))} if _has_launch_table(db) else {}
            result, stale_mask = [], 0
            for i in range(1,7):
                r = rows.get(i)
                if not r:
                    result.append(dict(id=i, source='unavailable', state='unknown', observed_at=None,
                                       expires_at=None, goal=None, turn=None, model_params=None, conversation=[], work_time={'confirmed_ms':None,'running_since':None,'segment_started_at':None,'complete':False}, latest_reply=None, history=[], history_visible=False, history_truncated=False))
                    continue
                state, fresh = self._effective(r, now, cfg['lease'])
                if not fresh:
                    stale_mask |= 1 << (i-1)
                entries = [dict(id=f"{r['scope']}.{v['seq']}", at=_iso(v['at']), text=v['text']) for v in
                           db.execute('SELECT seq,at,text FROM reply WHERE seat=? ORDER BY seq', (i,))]
                if r['keep_history']:
                    turns = [dict(id=f"{r['scope']}.{t['seq']}", at=_iso(t['at']), text=t['text'], role=t['role'],
                                 source='operator' if t['role']=='user' else 'seat') for t in
                             db.execute('SELECT seq,at,text,role FROM turn WHERE seat=? ORDER BY seq',(i,))]
                else:
                    turns = [dict(entries[-1], role='assistant', source='seat')] if entries else []
                goal = (dict(id=f"{r['scope']}.{r['goal_seq']}", at=_iso(r['goal_at']), text=r['goal_text'])
                        if r['goal_text'] is not None else None)
                known = bool(r['timer_ok'] and state != 'unknown' and r['observed'] is not None)
                timer = dict(confirmed_ms=r['work_ms'] if known else None, complete=known,
                             running_since=_iso(r['anchor']) if known and state=='working' and r['anchor'] is not None else None,
                             segment_started_at=_iso(r['segment']) if known and state=='working' and r['segment'] is not None else None)
                params=None
                if i in models:
                    m=models[i]; obs=m['obs_at']; valid=obs is not None and 0<=now-obs<cfg['lease']
                    if obs is not None and not valid: stale_mask |= 1<<(i+5)
                    launch = launches.get(i)
                    params=dict(configured=dict(model=m['cfg_model'],effort=m['cfg_effort']),
                                launch=(dict(model=launch['model'],effort=launch['effort'],at=_iso(launch['at'])) if launch else None),
                                observed=(dict(model=m['obs_model'],effort=m['obs_effort'],at=_iso(obs),expires_at=_iso(obs+cfg['lease']))
                                          if valid and state=='working' and fresh and i in phases else None))
                result.append(dict(id=i, source='registered', model_params=params, state=state, conversation=turns, goal=goal, work_time=timer,
                              turn=phases.get(i) if state=='working' and fresh and goal is not None else None,
                              observed_at=_iso(r['observed']) if r['observed'] is not None else None,
                              expires_at=_iso(r['observed'] + cfg['lease']) if r['state'] in LIVE else None,
                              latest_reply=entries[-1] if entries else None, history=entries if r['keep_history'] else [],
                              history_visible=bool(r['keep_history']), history_truncated=bool(r['keep_history'] and (r['reply_count'] > len(entries) or r['turn_count'] > len(turns)))))
            cursor = f"{cfg['epoch']}.{cfg['rev']}.{stale_mask}"
        return dict(schema=SCHEMA, cursor=cursor, seats=result)


STATIC = {'/': ('ui/index.html','text/html; charset=utf-8'),
          '/index.html': ('ui/index.html','text/html; charset=utf-8'),
          '/seats.js': ('ui/seats.js','text/javascript; charset=utf-8'),
          '/seats.css': ('ui/seats.css','text/css; charset=utf-8'),
          '/ieh/help.zh-CN.md': ('docs/ieh-help.zh-CN.md','text/plain; charset=utf-8')}


class LocalView(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, feed, port, *, plugin_dir=None, interval=.25, ping=10):
        self.feed = feed
        self.plugin_dir = Path(plugin_dir or Path(__file__).resolve().parents[1]).resolve()
        self.interval, self.ping = interval, ping
        self.streams = threading.BoundedSemaphore(8)
        self.stopping = threading.Event()
        super().__init__(('127.0.0.1', port), ViewHandler)

    def shutdown(self):
        self.stopping.set()
        return super().shutdown()

    def server_close(self):
        self.stopping.set()
        super().server_close()


class ViewHandler(BaseHTTPRequestHandler):
    # No request/access text or user-provided headers/URLs are logged.
    server_version = 'IEH'
    sys_version = ''
    protocol_version = 'HTTP/1.0'

    def log_message(self, *args):
        return

    def _headers(self, status, mime='text/plain; charset=utf-8', size=None):
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        if size is not None:
            self.send_header('Content-Length', str(size))
        if status == 405:
            self.send_header('Allow','GET')
        self.end_headers()

    def _result(self, code, body=b'', mime='text/plain; charset=utf-8'):
        self._headers(code, mime, len(body))
        if body:
            self.wfile.write(body)

    def _read_only(self):
        self._result(405)

    do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_HEAD = _read_only

    def do_GET(self):
        try:
            self.connection.settimeout(8)
            port = self.server.server_port
            valid_hosts = {f'127.0.0.1:{port}', f'localhost:{port}'}
            if port == 80:
                valid_hosts |= {'127.0.0.1', 'localhost'}
            host = self.headers.get('Host')
            origins = self.headers.get_all('Origin', [])
            if (host not in valid_hosts or len(self.headers.get_all('Host', [])) != 1 or
                    (origins and origins != ['http://'+host])):
                return self._result(403)
            # Never accept credentials in URLs, arbitrary local files, or an API path prefix match.
            if '?' in self.path or '#' in self.path:
                return self._result(404)
            if self.path in STATIC:
                rel, mime = STATIC[self.path]
                path = self.server.plugin_dir / rel
                if (not path.is_file() or path.is_symlink() or path.parent.is_symlink()
                        or path.stat().st_size > 1_000_000):
                    return self._result(404)
                return self._result(200, path.read_bytes(), mime)
            if self.path not in ('/api/ieh/seats','/api/ieh/seats/events'):
                return self._result(404)
            auth = self.headers.get_all('Authorization', [])
            if len(auth) != 1 or not auth[0].startswith('Bearer '):
                return self._result(403)
            viewer = auth[0][7:]
            snap = self.server.feed.snapshot(viewer)
            if self.path == '/api/ieh/seats':
                return self._result(200, _wire(snap), 'application/json; charset=utf-8')
            if not self.server.streams.acquire(blocking=False):
                return self._result(429)
            try:
                self._stream(snap, viewer)
            finally:
                self.server.streams.release()
        except Denied:
            self._result(403)
        except (BrokenPipeError, ConnectionError, TimeoutError):
            return
        except (OSError, sqlite3.Error, FeedError):
            # No backend exception, request text, credential or path is passed to the caller.
            self._result(503)

    def _stream(self, snap, viewer):
        self._headers(200, 'text/event-stream; charset=utf-8')
        # An old/forged/future cursor can never retrieve withdrawn material. Every connection
        # reauthorizes, then REPLACES its view with the current, bounded authorized history.
        last = ''
        last_send = time.monotonic()
        while not self.server.stopping.is_set():
            if snap['cursor'] != last:
                self.wfile.write(b'event: snapshot\nid: '+snap['cursor'].encode('ascii')+b'\ndata: '+_wire(snap)+b'\n\n')
                self.wfile.flush()
                last = snap['cursor']
                last_send = time.monotonic()
            elif time.monotonic()-last_send >= self.server.ping:
                self.wfile.write(b': keepalive\n\n')  # never dispatch a state change based on transport liveness
                self.wfile.flush()
                last_send = time.monotonic()
            if self.server.stopping.wait(self.server.interval):
                break
            try:
                if self.server.feed.revision(viewer) != last:
                    snap = self.server.feed.snapshot(viewer)  # new view revalidates scope in its own snapshot transaction
            except Denied:
                self.wfile.write(b'event: revoked\ndata: {}\n\n')
                self.wfile.flush()
                break
            except (FeedError, OSError, sqlite3.Error):
                break  # reconnect must reauthorize; no duplicate/partial headers


def _wire(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(',',':'), allow_nan=False).encode('utf-8')


def _port(value):
    try:
        n = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError('port must be 1..65535') from None
    if n not in range(1, 65536):
        raise argparse.ArgumentTypeError('port must be 1..65535')
    return n


def _json_in():
    data = sys.stdin.buffer.read(131073)
    _check(0 < len(data) <= 131072, 'expected a single bounded work receipt on stdin')
    def distinct(pairs):
        result = {}
        for k, v in pairs:
            _check(k not in result, 'duplicate JSON key in receipt')
            result[k] = v
        return result
    try:
        return json.loads(data.decode('utf-8'), object_pairs_hook=distinct)
    except (ValueError, UnicodeError, RecursionError):
        raise FeedError('invalid bounded receipt JSON') from None


def main(argv=None):
    p = argparse.ArgumentParser(description='IEH six-seat local owner-only receipt view (no uploads/host discovery)')
    p.add_argument('--state-dir', required=True, help='new/dedicated 0700 directory for this single audience')
    sub = p.add_subparsers(dest='cmd', required=True)
    init = sub.add_parser('init', help='create or check the dedicated directory (no sample data)')
    init.add_argument('--lease', type=int, default=90, help='freshness in seconds, set at creation only')
    srv = sub.add_parser('serve', help='serve a read-only loopback API and optional bundled UI')
    srv.add_argument('--port', type=_port, default=18765)
    link = sub.add_parser('view-link', help='print a private local URL to your own terminal; never share/log this output')
    link.add_argument('--port', type=_port, default=18765)
    reg = sub.add_parser('register', help='authorize ONE trusted producer for a seat; grant specifies what it may make visible')
    reg.add_argument('seat', type=int, choices=range(1,7))
    reg.add_argument('--permit-out', required=True, type=Path, help='create new owner-only single-source permit file under a private directory')
    reg.add_argument('--model-source', choices=('settings','verified-host'), help='explicitly permit configuration only, or trusted official host turn receipts as well')
    reg.add_argument('--latest-only', action='store_true', help='retain only the latest authorized reply, no read-access to history')
    reg.add_argument('--share-goal', action='store_true', help='allow separately published public goal text for this binding only')
    reg.add_argument('--share-user-turns', action='store_true', help='allow separately published, explicitly authorized user turns (requires history)')
    emit = sub.add_parser('emit', help='trusted producer: send a deliberately constructed user-facing receipt on stdin, never an ordinary log')
    emit.add_argument('seat', type=int, choices=range(1,7))
    emit.add_argument('--permit-file', required=True, type=Path)
    withdraw = sub.add_parser('withdraw', help='revoke producer, logically remove its stored replies, clear connected views; does not stop its actual job')
    withdraw.add_argument('seat', type=int, choices=range(1,7))
    sub.add_parser('rotate-viewer', help='invalidate all current viewer links/streams; issue a new link with view-link')
    args = p.parse_args(argv)
    try:
        feed = SeatFeed(args.state_dir, create=args.cmd in ('init','serve'), lease=getattr(args, 'lease', 90))
        if args.cmd == 'serve':
            with LocalView(feed, args.port) as srv:
                print(f'IEH private read-only seat feed: 127.0.0.1:{srv.server_port} (use view-link locally)', flush=True)
                srv.serve_forever()
        elif args.cmd == 'view-link':
            print(f'http://127.0.0.1:{args.port}/#token={feed.viewer()}')
        elif args.cmd == 'register':
            _private_path(args.permit_out.absolute().parent, directory=True)
            fd = os.open(args.permit_out, os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW, 0o600)
            granted = False
            try:
                with os.fdopen(fd, 'w', encoding='ascii') as out:
                    permit = feed.register(args.seat, history=not args.latest_only, share_goal=args.share_goal, share_user_turns=args.share_user_turns, model_source=args.model_source)
                    granted = True
                    out.write(permit)
                print('registered')
            except BaseException:
                if granted:
                    # Never withdraw an unrelated newer binding from a racing maintainer.
                    with feed._tx(write=True) as db:
                        removed = db.execute('DELETE FROM seat WHERE id=? AND permit_hash=?', (args.seat,_digest(permit))).rowcount
                        if removed:
                            db.execute('UPDATE config SET rev=rev+1')
                args.permit_out.unlink(missing_ok=True)
                raise
        elif args.cmd == 'emit':
            _private_path(args.permit_file.absolute().parent, directory=True)
            _private_path(args.permit_file)
            with args.permit_file.open('r', encoding='ascii') as src:
                permit = src.read(45)
            print(feed.emit(args.seat, permit, _json_in()))
        elif args.cmd == 'withdraw':
            print('withdrawn' if feed.withdraw(args.seat) else 'already unavailable')
        elif args.cmd == 'rotate-viewer':
            feed.rotate_viewer()
            print('old viewer links revoked')
        else:
            print('ready')
        return 0
    except KeyboardInterrupt:
        return 130
    except FeedError as e:
        print('IEH: '+str(e), file=sys.stderr)
    except (OSError, sqlite3.Error, UnicodeError):
        print('IEH: private directory, permit, port, or store unavailable; no receipt exposed', file=sys.stderr)
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
