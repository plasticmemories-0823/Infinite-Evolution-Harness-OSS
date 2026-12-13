"""IEH: explicit local operator/runner projection into a pre-existing private seat feed.

This is not a host subscriber or a task runner. It never discovers sessions, imports
chats/logs, reads credentials from the environment, contacts a service, or starts work.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import sys
import time

# The -I launch path intentionally uses only the sibling in this trusted installation.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ieh_seat_feed import CAP, FeedError, SeatFeed, PUBLIC_GOAL, PUBLIC_REPLY, WORK_STATE, valid_turn, valid_model_params, BASES

SCHEMA = 'ieh.seat-bridge/v1'
SCOPE = 'ieh.seat-bridge-scope/v1'
OWNER = 'ieh.seat-bridge-owner/v1'
OWNER_FILE = '.ieh-seat-bridge-owner.json'
BINDING = 'ieh.seat-bridge-binding/v1'
GRANT = 'ieh.seat-bridge-grant/v1'
START = 'ieh.seat-bridge-start/v1'
APPROVED = '可公开给用户'
MAX_LINE = 131072
MAX_BATCH = 64
SLUG = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}/[A-Za-z0-9][A-Za-z0-9_.-]{0,63}')
SOURCE = re.compile(r'[a-z][a-z0-9-]{0,47}')
RUN = re.compile(r'[0-9a-f]{32}')
HEX = re.compile(r'[0-9a-f]{64}')
STAMP = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z')
MODES = {'local-runner','verified-host'}
IDENT = {'project','seat','source','run'}
BASE = IDENT | {'schema','seq','at','kind','proof'}
BRIDGE_META = IDENT | {'schema','mode','allow_replies','allow_goal','history'}
GRANT_FIELDS = BRIDGE_META | {'role','key'}
EVENT_FIELDS = {'seq','at','kind','proof'}
OUT = {'work-started':'working','work-observed':'working','work-resumed':'working',
       'waiting-for-input':'waiting','waiting-for-approval':'waiting','work-paused':'paused',
       'evidence-lost':'unknown'}
HOST_END = {'work-completed':'completed','work-failed':'failed','work-stopped':'stopped'}


class BridgeError(ValueError):
    """Errors contain no event body, host id, secret or path."""


def _need(ok, why):
    if not ok: raise BridgeError(why)


def _match(pattern, val):
    return type(val) is str and pattern.fullmatch(val) is not None


def _shape(val, fields):
    return type(val) is dict and set(val) == fields


def _pick(val, fields):
    return {k:val[k] for k in fields}


def _json(value):
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',',':'),allow_nan=False).encode('utf-8')
    except (ValueError,TypeError,UnicodeError,RecursionError):
        raise BridgeError('not canonical UTF-8 JSON') from None


def _parse(raw):
    def distinct(kvs):
        out={}
        for k,v in kvs:
            _need(k not in out,'duplicate JSON field')
            out[k]=v
        return out
    try:
        _need(0 < len(raw) <= MAX_LINE,'empty or oversized JSON receipt')
        return json.loads(raw.decode('utf-8'), object_pairs_hook=distinct, parse_constant=lambda _: _need(False,'nonfinite JSON value'))
    except (ValueError,UnicodeError,RecursionError):
        raise BridgeError('invalid bounded JSON receipt') from None


def _private_dir(path):
    s=path.lstat()
    _need(stat.S_ISDIR(s.st_mode) and s.st_uid==os.geteuid() and stat.S_IMODE(s.st_mode)==0o700,
          'use a dedicated owner-only directory (0700)')
    return s


@contextmanager
def _dir_lock(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _safe_read(path):
    _private_dir(path.parent)
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as f:
        st=os.fstat(f.fileno())
        _need(stat.S_ISREG(st.st_mode) and st.st_uid==os.geteuid() and st.st_nlink==1 and
              stat.S_IMODE(st.st_mode)==0o600 and 0<st.st_size<=MAX_LINE, 'use a private regular grant/state file (0600)')
        return _parse(f.read(MAX_LINE+1))


def _safe_write(path, obj):
    raw=_json(obj)+b'\n'
    _private_dir(path.parent)
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(raw); f.flush(); os.fsync(f.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def _seat(seat):
    return type(seat) is int and 1<=seat<=6


def _validate_meta(a, schema):
    _need(a['schema']==schema and _match(SLUG,a['project']) and _seat(a['seat']) and
          _match(SOURCE,a['source']) and _match(RUN,a['run']) and type(a['mode']) is str and a['mode'] in MODES and
          type(a.get('allow_model',False)) is bool and all(type(a[k]) is bool for k in ('allow_replies','allow_goal','history')), 'invalid project/source/seat binding')


def _validate_grant(grant, role=None):
    _need(_shape(grant,GRANT_FIELDS) or _shape(grant,GRANT_FIELDS|{'allow_model'}), 'invalid private issuer grant')
    _validate_meta(grant,GRANT)
    _need(grant['role'] in ('runtime','publisher') and (role is None or grant['role']==role) and _match(HEX,grant['key']),
          'issuer not approved for this receipt type')


def read_grant(path):
    out=_safe_read(Path(path).absolute()); _validate_grant(out)
    return out


def now_stamp():
    """Current local receipt time, to be taken at the actual witnessed boundary."""
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00','Z')


def _stamp(raw):
    _need(_match(STAMP,raw),'observation must use UTC with milliseconds')
    try: return datetime.fromisoformat(raw[:-1]+'+00:00').timestamp()
    except (OverflowError,ValueError): raise BridgeError('invalid observation time') from None


def _seq(n):
    _need(type(n) is int and 1<=n<2**53,'supply the next positive source sequence')
    return n


def _tag(key, obj):
    return hmac.new(bytes.fromhex(key),_json(obj),hashlib.sha256).hexdigest()


def _text(val,max_bytes):
    _need(type(val) is str and val.strip() and len(val)<=max_bytes, 'missing or oversized approved text')
    try: data=val.encode('utf-8')
    except UnicodeError: raise BridgeError('invalid approved text encoding') from None
    _need(len(data)<=max_bytes and not any((ord(c)<32 and c not in '\n\t') or 127<=ord(c)<=159 for c in val),
          'oversized or invalid control characters')
    return data


def _projection(meta, e):
    kind, proof = e['kind'],e['proof']
    seq=_seq(e['seq']); _stamp(e['at'])
    if kind=='model_params':
        _need(type(proof) is dict and meta.get('allow_model',False) and proof.get('authority')==meta['mode'],
              'runtime model-parameter display is not authorized')
        basis=proof.get('basis')
        _need(type(basis) is str and basis in BASES and proof.get('evidence')==BASES[basis] and
              _shape(proof,{'authority','basis','evidence','model','effort'}|({'number'} if basis=='observed' else set())) and
              valid_model_params(proof['model'],proof['effort']), 'invalid covered model parameters')
        if basis in ('observed','launch'):
            _need(meta['mode']=='verified-host', 'a matching trusted host receipt is required')
        if basis=='observed':
            _need(type(proof['number']) is int and 1<=proof['number']<=2147483647,
                  'a matching trusted host turn is required')
        if basis=='launch':
            _need(proof['model'] is not None or proof['effort'] is not None,
                  'the exact launch acknowledgement reported no approved fields')
        return dict(kind=kind,seq=seq,**{k:v for k,v in proof.items() if k!='authority'})
    if kind=='state':
        _need(type(proof) is dict and proof.get('authority')==meta['mode'] and type(proof.get('event')) is str,
              'state requires a direct authenticated runtime receipt')
        fact=proof['event']
        if fact=='process-exit' and meta['mode']=='local-runner':
            _need(_shape(proof,{'authority','event','exit_code'}) and type(proof['exit_code']) is int and
                  -127<=proof['exit_code']<=255, 'direct exit status is required')
            code=proof['exit_code']
            status='completed' if code==0 else 'failed' if code>0 else 'stopped'
        else:
            names=OUT | (HOST_END if meta['mode']=='verified-host' else {})
            if 'turn' in proof:
                _need(_shape(proof,{'authority','event','turn'}) and (meta['allow_goal'] or meta.get('allow_model')) and
                      fact in ('work-started','work-observed','work-resumed') and valid_turn(proof['turn']),
                      'turn stage needs a covered observed execution or verification boundary')
            else:
                _need(_shape(proof,{'authority','event'}), 'unrecognized runtime fact')
            _need(fact in names, 'heartbeat, liveness, prompt and guessed states are not work evidence')
            status=names[fact]
        return dict(kind='state',seq=seq,evidence=WORK_STATE,state=status,**({'turn':proof['turn']} if 'turn' in proof else {}))
    _need(kind in ('reply','goal'),'only direct lifecycle, approved goal and released work update are supported')
    if kind=='reply':
        _need(meta['allow_replies'],'this seat does not allow work updates')
    else:
        _need(meta['allow_goal'],'this seat does not allow visible goal text')
    fields={'approval','release','text'}
    _need(_shape(proof,fields) or (kind=='goal' and _shape(proof,fields|{'anchor'})),
          'only separately approved work output may enter this bridge')
    label='already-visible-user-update' if kind=='reply' else 'approved-visible-goal'
    _need(proof['approval']==APPROVED and proof['release']==label,'no distinct approval or public release receipt')
    _text(proof['text'], 2048 if kind=='goal' else 16384)
    if 'anchor' in proof:
        a=proof['anchor']
        _need(_shape(a,{'at','tag'}) and _match(HEX,a['tag']),'unknown goal-start evidence')
        _stamp(a['at'])
    return dict(kind=kind,seq=seq,text=proof['text'],visibility=PUBLIC_GOAL if kind=='goal' else PUBLIC_REPLY)


def issue(grant, body):
    """Seal a deliberately projected event; authorization cannot be inferred from text."""
    _need(_shape(body,EVENT_FIELDS), 'unexpected field in projected receipt')
    role='runtime' if body['kind'] in ('state','model_params') else 'publisher'
    _validate_grant(grant,role)
    out=dict(schema=SCHEMA, **_pick(grant,IDENT), **body)
    _projection(grant,out)
    return dict(out,signature=_tag(grant['key'],out))


def _goal_claim(meta, seq, at, text):
    return dict(schema=START, **_pick(meta,IDENT), seq=_seq(seq),at=at,
                text_sha256=hashlib.sha256(_text(text,2048)).hexdigest())


def witness_start(runtime_grant, seq, at, text):
    """Separate role; call only when directly present at the real approved goal start."""
    _validate_grant(runtime_grant,'runtime')
    _need(runtime_grant['allow_goal'],'this seat does not allow visible goal text')
    _stamp(at)
    return dict(at=at,tag=_tag(runtime_grant['key'],_goal_claim(runtime_grant,seq,at,text)))


class SeatBridge:
    def __init__(self, directory, *, clock=time.time):
        self.dir=Path(directory).absolute()
        self.clock=clock
        _private_dir(self.dir)

    def _lock(self):
        return _dir_lock(self.dir)

    @classmethod
    def initialize(cls, directory, feed_dir, project):
        _need(_match(SLUG,project),'choose the exact same-project owner/repository mapping first')
        d=Path(directory).absolute()
        target=Path(feed_dir).absolute()
        s=_private_dir(target)
        _need(not d.resolve()==target.resolve(),'bridge needs its own directory, separate from the feed')
        feed=SeatFeed(target)  # validates the already configured feed without loading conversations
        st=feed.path.lstat()
        try: d.mkdir(mode=0o700)
        except FileExistsError: pass
        b=cls(d)
        with b._lock():
            _need(not any(d.iterdir()), 'bridge scope already initialized or not empty; use a new private directory')
            marker=target/OWNER_FILE
            with _dir_lock(target):
                # Each feed has a single explicit same-project bridge. Do not silently combine
                # a previously mapped feed with a sibling project or a second owner scope.
                _need(not os.path.lexists(marker),'feed is already bound to a private bridge; use that scope or a new feed')
                choice=secrets.token_hex(16)
                _safe_write(marker,dict(schema=OWNER,project=project,choice=choice))
                try:
                    _safe_write(d/'scope.json',dict(schema=SCOPE,project=project,choice=choice,feed=str(target.resolve()),
                         device=s.st_dev,inode=s.st_ino,store_device=st.st_dev,store_inode=st.st_ino))
                except BaseException:
                    marker.unlink(missing_ok=True)
                    raise
        return b

    def _scope(self):
        cfg=_safe_read(self.dir/'scope.json')
        _need(_shape(cfg,{'schema','project','choice','feed','device','inode','store_device','store_inode'}) and
              cfg['schema']==SCOPE and _match(SLUG,cfg['project']) and _match(RUN,cfg['choice']) and type(cfg['feed']) is str and
              Path(cfg['feed']).is_absolute(), 'invalid private bridge scope')
        target=Path(cfg['feed']); s=_private_dir(target)
        _need((cfg['device'],cfg['inode'])==(s.st_dev,s.st_ino),'selected feed location changed; explicit new mapping required')
        feed=SeatFeed(target)
        st=feed.path.lstat()
        _need((cfg['store_device'],cfg['store_inode'])==(st.st_dev,st.st_ino),'selected feed store was replaced; new mapping required')
        marker=_safe_read(target/OWNER_FILE)
        _need(marker==dict(schema=OWNER,project=cfg['project'],choice=cfg['choice']), 'feed is bound to a different project or bridge')
        return cfg,feed

    def _slot(self, seat):
        _need(_seat(seat),'seat must be 1..6')
        return self.dir/f'seat-{seat}'

    def _binding(self, path, project, seat):
        info=_safe_read(path/'binding.json')
        _need((_shape(info,BRIDGE_META|{'permit'}) or _shape(info,BRIDGE_META|{'permit','allow_model'})) and _match(CAP,info['permit']), 'invalid explicit seat mapping')
        _validate_meta(info,BINDING)
        _need(info['project']==project and info['seat']==seat, 'mismatched seat and project')
        return info

    def bind(self, seat, source, mode, *, replies=False, goal=False, history=False, model=False):
        """Explicit owner action. Never replaces a seat registered by another source."""
        path=self._slot(seat)
        _need(_match(SOURCE,source) and type(mode) is str and mode in MODES and
              all(type(x) is bool for x in (replies,goal,history,model)),'invalid binding or grant')
        with self._lock():
            cfg,feed=self._scope()
            meta=dict(schema=BINDING,project=cfg['project'],source=source,seat=seat,run=secrets.token_hex(16),
                      mode=mode,allow_replies=replies,allow_goal=goal,history=history,**({'allow_model':True} if model else {}))
            path.mkdir(mode=0o700)
            permit=None
            try:
                # Issue keys only to this known owner-only local board directory; never echo.
                for role in ('runtime','publisher'):
                    if role=='publisher' and not (replies or goal):
                        continue
                    g=dict(meta,schema=GRANT,role=role,key=secrets.token_hex(32))
                    _safe_write(path/(role+'.grant'),g)
                permit=feed.register(seat,history=history,share_goal=goal,share_user_turns=False,model_source=(('verified-host' if mode=='verified-host' else 'settings') if model else None))
                _safe_write(path/'binding.json',dict(meta,permit=permit))  # last: no partial binding ever ingests
            except BaseException:
                for name in ('binding.json','runtime.grant','publisher.grant'):
                    (path/name).unlink(missing_ok=True)
                path.rmdir()
                if permit:
                    # The slot we registered while holding this bridge scope remains unknown if
                    # creation failed. Do NOT withdraw by seat alone when this binding wasn't saved.
                    raise BridgeError('binding not saved; check that dedicated feed slot before explicit owner withdrawal') from None
                raise
        return meta

    def detach(self, seat):
        """Stop bridge ingest and retire its grants; does NOT clear the feed/stop the job."""
        path=self._slot(seat)
        with self._lock():
            cfg,_=self._scope()
            self._binding(path,cfg['project'],seat)  # only remove files for that exact mapping
            (path/'binding.json').unlink()
            for name in ('runtime.grant','publisher.grant'):
                (path/name).unlink(missing_ok=True)
            path.rmdir()

    def apply(self,event):
        _need(_shape(event,BASE|{'signature'}) and event['schema']==SCHEMA and
              _match(HEX,event['signature']), 'only the signed local projection envelope is accepted')
        path=self._slot(event['seat'])
        with self._lock():
            cfg,feed=self._scope()
            try:
                meta=self._binding(path,cfg['project'],event['seat'])
            except FileNotFoundError:
                raise BridgeError('source not registered in this seat') from None
            _need(all(event[k]==meta[k] for k in IDENT),'receipt is for a different project, seat, source, or retired task')
            kind=event['kind']
            _need(kind in ('state','reply','goal','model_params'),'receipt type not allowed')
            role='runtime' if kind in ('state','model_params') else 'publisher'
            g=_safe_read(path/(role+'.grant'))
            _validate_grant(g,role)
            _need(g.get('allow_model',False)==meta.get('allow_model',False) and all(g[k]==meta[k] for k in BRIDGE_META-{'schema'}),'issuer does not match the explicit mapping')
            _need(hmac.compare_digest(event['signature'],_tag(g['key'],_pick(event,BASE))),'receipt seal not authorized')
            value=_projection(meta,event)
            now=self.clock()
            at=_stamp(event['at'])
            _need(-.250<=now-at<=(3 if kind in ('state','model_params') else 600), 'stale or future source observation; re-observe, do not replay as live')
            if kind=='goal' and 'anchor' in event['proof']:
                a=event['proof']['anchor']; anchor_at=_stamp(a['at'])
                _need(-.250<=now-anchor_at<=2 and -.250<=at-anchor_at<=2,
                      'goal start is not a fresh observed boundary; publish goal without a clock')
                runtime=_safe_read(path/'runtime.grant')
                _validate_grant(runtime,'runtime')
                _need(all(runtime[k]==meta[k] for k in BRIDGE_META-{'schema'}) and
                      hmac.compare_digest(a['tag'],_tag(runtime['key'],_goal_claim(meta,value['seq'],a['at'],value['text']))),
                      'goal timing has no authorized independent runtime receipt')
                value['timing']='begin'
            return feed.emit(meta['seat'],meta['permit'],value)


def _one():
    return _parse(sys.stdin.buffer.read(MAX_LINE+1))


def _emit(msg):
    print(_json(msg).decode('utf-8'),flush=True)


def main(argv=None):
    p=argparse.ArgumentParser(description='IEH explicit local seat source bridge (no host discovery or remote write)')
    sub=p.add_subparsers(dest='cmd',required=True)
    init=sub.add_parser('init',help='explicitly bind a private scope to one existing feed and same repository')
    init.add_argument('--bridge-dir',required=True,type=Path);init.add_argument('--feed-dir',required=True,type=Path);init.add_argument('--project',required=True)
    bind=sub.add_parser('bind',help='register one new seat and local issuer grants; never auto-discover')
    bind.add_argument('--bridge-dir',required=True,type=Path)
    bind.add_argument('seat',type=int,choices=range(1,7)); bind.add_argument('--source',required=True)
    bind.add_argument('--mode',choices=tuple(sorted(MODES)),required=True)
    bind.add_argument('--allow-replies',action='store_true'); bind.add_argument('--allow-goal',action='store_true');bind.add_argument('--history',action='store_true')
    bind.add_argument('--allow-model',action='store_true',help='allow approved configured model parameters; verified-host sources may also report actual turn values')
    revoke=sub.add_parser('detach',help='stop ingest for one explicit seat; use the feed owner command to clear its existing view')
    revoke.add_argument('--bridge-dir',required=True,type=Path);revoke.add_argument('seat',type=int,choices=range(1,7))
    seal=sub.add_parser('seal',help='authorized issuer only: deliberate normalized JSON on stdin, signed JSON to local pipe')
    seal.add_argument('--grant-file',required=True,type=Path)
    anchor=sub.add_parser('witness-start',help='runtime issuer present at true start; read {seq,at,text}; output only the detached receipt')
    anchor.add_argument('--grant-file',required=True,type=Path)
    app=sub.add_parser('apply',help='root operator only: bounded signed JSONL on stdin; never pass a log or chat export')
    app.add_argument('--bridge-dir',required=True,type=Path)
    args=p.parse_args(argv)
    try:
        match args.cmd:
            case 'init':
                SeatBridge.initialize(args.bridge_dir,args.feed_dir,args.project); _emit({'result':'ready'})
            case 'bind':
                _emit(SeatBridge(args.bridge_dir).bind(args.seat,args.source,args.mode,
                    replies=args.allow_replies,goal=args.allow_goal,history=args.history,model=args.allow_model))
            case 'detach':
                SeatBridge(args.bridge_dir).detach(args.seat); _emit({'result':'ingest-disabled','historical-view-unchanged':True})
            case 'seal':
                _emit(issue(read_grant(args.grant_file),_one()))
            case 'witness-start':
                o=_one()
                _need(_shape(o,{'seq','at','text'}),'need only seq, observed time and already approved goal text')
                _emit(witness_start(read_grant(args.grant_file),o['seq'],o['at'],o['text']))
            case 'apply':
                b=SeatBridge(args.bridge_dir)
                count=0
                while line:=sys.stdin.buffer.readline(MAX_LINE+1):
                    count+=1
                    _need(count<=MAX_BATCH,'more than 64 receipts; earlier acknowledgements still stand')
                    e=_parse(line); ack=b.apply(e)
                    _emit({'seat':e['seat'],'seq':e['seq'],'result':ack})
                _need(count>0,'supply at least one signed receipt on stdin')
        return 0
    except BridgeError as e:
        print('IEH bridge: '+str(e),file=sys.stderr)
    except (OSError,FeedError,sqlite3.Error):
        print('IEH bridge: private mapping or target feed denied/unavailable; no additional receipt accepted',file=sys.stderr)
    except KeyboardInterrupt:
        return 130
    return 2


if __name__=='__main__':
    raise SystemExit(main())
