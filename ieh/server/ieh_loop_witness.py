"""Owner-frozen declarative acceptance. Candidate text is data and is never executed."""
from __future__ import annotations
import json
import re
from ieh_support import IEHError, canonical, exact

_NAME = re.compile(r"[a-zA-Z][a-zA-Z0-9_.-]{0,63}\Z", re.ASCII)
_PATH = re.compile(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,79}(?:/[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,79}){0,3}\Z", re.ASCII)
_MISSING = object()


def no(code):
    raise IEHError(code)


def artifacts(data, allowed):
    if type(data) is not dict or not set(data) <= set(allowed) or len(data) > 16:
        no("invalid_loop_artifacts")
    if any(not isinstance(v, str) or len(v.encode("utf8")) > 32768 for v in data.values()) or len(canonical(data))>80000:
        no("invalid_loop_artifacts")
    return data


def check_spec(s):
    if not exact(s,"goal","context","artifacts","checks","holdout"):
        no("invalid_loop_spec")
    if (type(s["goal"]) is not str or not 0<len(s["goal"].strip())<=512 or type(s["context"]) is not str or len(s["context"])>8000
        or type(s["artifacts"]) is not list or not 1<=len(s["artifacts"])<=16
        or any(type(k) is not str or not _PATH.fullmatch(k) for k in s["artifacts"]) or len(set(s["artifacts"]))!=len(s["artifacts"])):
        no("invalid_loop_spec")
    if type(s["checks"]) is not list or not 1<=len(s["checks"])<=60 or type(s["holdout"]) is not list or len(s["holdout"])>30:
        no("invalid_loop_spec")
    ids = set()
    for c in s["checks"] + s["holdout"]:
        if type(c) is not dict or type(c.get("kind")) is not str:
            no("invalid_loop_check")
        kind=c["kind"]
        keys={"id","artifact","kind","value"} | ({"pointer"} if kind=="json-equals" else set())
        if set(c)!=keys or type(c["id"]) is not str or not _NAME.fullmatch(c["id"]) or c["id"] in ids or c["artifact"] not in s["artifacts"]:
            no("invalid_loop_check")
        ids.add(c["id"])
        value=c["value"]
        if kind in {"text-contains","text-excludes","text-equals"}:
            if not isinstance(value,str) or len(value)>4096 or (kind!="text-equals" and not value): no("invalid_loop_check")
        elif kind=="min-bytes":
            if type(value) is not int or not 1<=value<=32768: no("invalid_loop_check")
        elif kind=="json-equals":
            if (type(c["pointer"]) is not str or not re.fullmatch(r"(/[a-zA-Z0-9._-]{1,64}){0,8}",c["pointer"]) or
                not(value is None or type(value) in {str,bool,int}) or len(canonical(value))>4096): no("invalid_loop_check")
        else: no("invalid_loop_check")
    return s


def decode_json(value):
    def unique(items):
        r={}
        for k,v in items:
            if k in r: raise ValueError
            r[k]=v
        return r
    def invalid(_):
        raise ValueError
    try:
        return json.loads(value,object_pairs_hook=unique,parse_constant=invalid,parse_float=invalid,
                          parse_int=lambda n:int(n) if len(n)<=16 else invalid(n))
    except (ValueError,RecursionError):
        return _MISSING


def pointer(doc,p):
    for part in p.split("/")[1:]:
        if type(doc) is dict and part in doc: doc=doc[part]
        elif type(doc) is list and part.isdigit() and len(part)<=5 and str(int(part))==part and int(part)<len(doc): doc=doc[int(part)]
        else: return _MISSING
    return doc


def observe(s, data):
    parsed={}
    def passed(c):
        name=c["artifact"]
        if name not in data: return False
        text=data[name]
        v=c["value"]; kind=c["kind"]
        if kind=="text-contains": return v in text
        if kind=="text-excludes": return v not in text
        if kind=="text-equals": return v==text
        if kind=="min-bytes": return len(text.encode("utf8"))>=v
        if name not in parsed: parsed[name]=decode_json(text)
        actual=pointer(parsed[name],c["pointer"])
        return actual is not _MISSING and type(actual) is type(v) and actual==v
    failed=[c["id"] for c in s["checks"] if not passed(c)]
    missing=[k for k in s["artifacts"] if k not in data]
    # Reveal no individual private criteria, counts, or partial outcomes.
    holdout=None if failed or missing else all(passed(c) for c in s["holdout"])
    return {"passed":not (failed or missing) and holdout is True,"failed":failed,"holdout_passed":holdout,"missing_artifacts":missing}
