"""Local read-only technical witness for one exact, already authorized MP4.

Only the held file descriptor may be read by fixed system FFmpeg tools. This
measures machine-checkable delivery facts, never a visual or action verdict.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import stat
import subprocess
import sys
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from ieh_support import IEHError, canonical, exact, issha, loads, sha

REPORT = "ieh.media-review-report/v1"
WITNESS = "ieh.media-witness/v1"
MAX_REPORT = 64*1024
MAX_FILE = 16*1024**3
MAX_FRAMES = 500_000
MAX_TRACE = 32*1024**2
MAX_SECONDS = 900
_ID = re.compile(r"[a-z][a-z0-9._-]{0,63}\Z")
_RATIO = re.compile(r"[1-9][0-9]{0,8}/[1-9][0-9]{0,8}\Z")
_TRACE_ROW = re.compile(rb"([01]),\s*(-?\d{1,18}),\s*(-?\d{1,18}),\s*(\d{1,12}),\s*(\d{1,12}),\s*([0-9a-f]{64})")
_TIME_BASE = re.compile(rb"#tb ([01]): ([0-9]{1,9}/[0-9]{1,9})")
_DIMENSIONS = re.compile(rb"#dimensions 0: ([0-9]{1,5})x([0-9]{1,5})")
_FLAGS = os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK


class WitnessError(ValueError):
    pass


def _need(condition, code):
    if not condition:
        raise WitnessError(code)


def _int(value, lower, upper):
    return type(value) is int and lower <= value <= upper


def _rat(text, code):
    _need(type(text) is str and _RATIO.fullmatch(text) is not None, code)
    return Fraction(text)


def _msec(seconds):
    _need(seconds >= 0, "invalid_decoded_timeline")
    scaled = seconds * 1000
    return (2*scaled.numerator + scaled.denominator)//(2*scaled.denominator)


def _stamp(fd):
    s = os.fstat(fd)
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


@contextmanager
def _hold(path, *, limit, what):
    p = Path(path)
    _need(p.is_absolute() and len(p.parts)>1 and ".." not in p.parts, "absolute_local_path_required")
    directory = os.open("/",os.O_RDONLY|os.O_DIRECTORY|_FLAGS)
    fd = anchored = None
    try:
        for name in p.parts[1:-1]:
            nxt=os.open(name,os.O_RDONLY|os.O_DIRECTORY|_FLAGS,dir_fd=directory)
            os.close(directory)
            directory=nxt
        # O_PATH inspects a held object without opening a FIFO or a device
        # for I/O. Open for bytes only after proving the held inode is regular.
        anchored=os.open(p.name,os.O_PATH|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=directory)
        s=os.fstat(anchored)
        _need(not stat.S_ISLNK(s.st_mode),f"local_{what}_path_unavailable")
        _need(stat.S_ISREG(s.st_mode) and 0<s.st_size<=limit,f"invalid_{what}_regular_file")
        fd=os.open(f"/proc/self/fd/{anchored}",os.O_RDONLY|os.O_CLOEXEC|os.O_NONBLOCK)
        identity=_stamp(fd)
        _need(identity==_stamp(anchored),f"{what}_changed_during_read")
        yield fd,identity
    except OSError:
        raise WitnessError(f"local_{what}_path_unavailable") from None
    finally:
        if fd is not None:
            os.close(fd)
        if anchored is not None:
            os.close(anchored)
        os.close(directory)


def _read(fd, which):
    raw=os.pread(fd,MAX_REPORT+1,0)
    _need(len(raw)==which[2] and _stamp(fd)==which,"report_changed_during_read")
    return raw


def _content_sha(fd, which, deadline):
    h=hashlib.sha256()
    position=0
    while position<which[2]:
        _need(time.monotonic()<deadline,"local_media_time_limit")
        chunk=os.pread(fd,min(1<<20,which[2]-position),position)
        _need(bool(chunk),"artifact_changed_during_read")
        h.update(chunk)
        position+=len(chunk)
    _need(_stamp(fd)==which,"artifact_changed_during_read")
    return h.hexdigest()


def _remains(path, fd, before, *, limit, what):
    _need(_stamp(fd)==before,f"{what}_changed_during_read")
    try:
        with _hold(path,limit=limit,what=what) as (_,now):
            _need(now==before,f"{what}_changed_during_read")
    except WitnessError:
        raise WitnessError(f"{what}_changed_during_read") from None


def _report(raw, artifact):
    doc=loads(raw,MAX_REPORT,"invalid_media_report_json")
    _need(exact(doc,"schema","artifact_sha256","frames_decoded","video_ms","audio_ms","fps_num","fps_den",
                "review_windows") and doc["schema"]==REPORT,"invalid_media_report_shape")
    _need(doc["artifact_sha256"]==artifact,"report_artifact_sha256_mismatch")
    _need(_int(doc["frames_decoded"],1,MAX_FRAMES) and all(_int(doc[k],1,24*60*60*1000)
          for k in ("video_ms","audio_ms")) and all(_int(doc[k],1,999_999_999) for k in ("fps_num","fps_den")),
          "invalid_media_report_counters")
    fps=Fraction(doc["fps_num"],doc["fps_den"])
    _need((fps.numerator,fps.denominator)==(doc["fps_num"],doc["fps_den"]),"noncanonical_report_frame_rate")
    windows=doc["review_windows"]
    _need(type(windows) is list and 1<=len(windows)<=16,"invalid_media_review_windows")
    ids=set()
    for w in windows:
        _need(exact(w,"id","start_frame","end_frame_exclusive") and type(w["id"]) is str
              and _ID.fullmatch(w["id"]) and w["id"] not in ids
              and _int(w["start_frame"],0,doc["frames_decoded"]-1)
              and _int(w["end_frame_exclusive"],w["start_frame"]+1,doc["frames_decoded"]),
              "invalid_media_review_window")
        ids.add(w["id"])
    return doc


def _tool(name, arguments, fd, deadline, cap):
    binary=f"/usr/bin/{name}"
    _need(os.path.isfile(binary) and os.access(binary,os.X_OK),"local_ffmpeg_tools_unavailable")
    os.lseek(fd,0,os.SEEK_SET)
    try:
        with subprocess.Popen([binary,*arguments],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL,pass_fds=(fd,),close_fds=True,
                              env={"PATH":"/usr/bin:/bin","LC_ALL":"C"}) as p:
            try:
                raw=bytearray()
                with selectors.DefaultSelector() as watch:
                    watch.register(p.stdout,selectors.EVENT_READ)
                    while True:
                        left=deadline-time.monotonic()
                        _need(left>0 and bool(watch.select(left)),"local_media_time_limit")
                        part=os.read(p.stdout.fileno(),65536)
                        if not part:
                            break
                        raw.extend(part)
                        _need(len(raw)<=cap,"local_media_decode_output_too_large")
                left=deadline-time.monotonic()
                _need(left>0,"local_media_time_limit")
                _need(p.wait(timeout=left)==0,"local_media_tool_rejected_input")
                return bytes(raw)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait()
    except subprocess.TimeoutExpired:
        raise WitnessError("local_media_time_limit") from None
    except OSError:
        raise WitnessError("local_media_tool_unavailable") from None


def _in(fd):
    # fd: is a seekable descriptor protocol. No file, concat, HTTP, or
    # external MOV references are allowed even if the input embeds a path.
    return ["-protocol_whitelist","fd,pipe","-f","mov","-enable_drefs","0","-use_absolute_path","0",
            "-fd",str(fd)]


def _probe(fd,deadline):
    rows=_tool("ffprobe",["-v","error","-max_alloc","268435456",*_in(fd),"-show_entries",
          "format=format_name:format_tags=major_brand:stream=index,codec_type,width,height,avg_frame_rate,"
          "time_base,duration_ts,start_pts,sample_rate,channels","-of","json","fd:"],
          fd,deadline,MAX_REPORT)
    data=loads(rows,MAX_REPORT,"invalid_media_probe_output")
    tracks=data.get("streams")
    container=data.get("format")
    brand=(container.get("tags") or {}).get("major_brand") if type(container) is dict else None
    _need(type(brand) is str and len(brand)==4 and brand not in ("qt  ","avif","avis","heic","mif1"),
          "unverified_mp4_container")
    _need(type(tracks) is list and len(tracks)==2 and all(type(t) is dict for t in tracks)
          and {t.get("codec_type") for t in tracks}=={"video","audio"},
          "one_video_and_one_audio_stream_required")
    v=next(t for t in tracks if t["codec_type"]=="video")
    a=next(t for t in tracks if t["codec_type"]=="audio")
    rate=a.get("sample_rate")
    _need(_int(v.get("width"),1,8192) and _int(v.get("height"),1,8192)
          and v["width"]*v["height"]<=40_000_000 and _int(a.get("channels"),1,8)
          and type(rate) is str and rate.isascii() and rate.isdigit() and 1<=len(rate)<=6
          and 8_000<=int(rate)<=192_000,"unsupported_media_dimensions_or_audio")
    for row in (v,a):
        row["tb"]=_rat(row.get("time_base"),"invalid_probe_time_base")
        _need(_int(row.get("duration_ts"),1,10**14) and _int(row.get("start_pts"),-10**14,10**14),
              "missing_mp4_stream_timeline")
    return v,a,int(rate)


def _trace(raw, v, a, rate, windows):
    clocks={}
    count=[0,0]
    first=[None,None]
    end=[None,None]
    last_duration=[0,0]
    full=[hashlib.sha256(),hashlib.sha256()]
    selected=[(w,hashlib.sha256(),0) for w in windows]
    saw_hash=False
    dimensions=None
    for line in raw.splitlines():
        if line.startswith(b"#"):
            if line==b"#hash: SHA256":
                saw_hash=True
            elif (m:=_TIME_BASE.fullmatch(line)) is not None:
                idx=int(m[1])
                _need(idx not in clocks,"ambiguous_decoded_time_base")
                clocks[idx]=_rat(m[2].decode("ascii"),"invalid_decoded_time_base")
            elif (m:=_DIMENSIONS.fullmatch(line)) is not None:
                _need(dimensions is None,"ambiguous_decoded_dimensions")
                dimensions=tuple(map(int,m.groups()))
            continue
        m=_TRACE_ROW.fullmatch(line)
        _need(m is not None and saw_hash,"invalid_decoded_frame_record")
        stream,_,pts,duration,size=map(int,m.groups()[:5])
        _need(stream in clocks and duration>0 and size>0,"invalid_decoded_frame_timing")
        if first[stream] is None:
            first[stream]=pts
        else:
            _need(pts==end[stream],"noncontinuous_decoded_stream")
        if stream==0:
            _need(count[0]<MAX_FRAMES and (not count[0] or duration==last_duration[0]),
                  "constant_video_frame_rate_required")
            for i,(w,h,n) in enumerate(selected):
                if w["start_frame"]<=count[0]<w["end_frame_exclusive"]:
                    h.update(line+b"\n")
                    selected[i]=w,h,n+1
        else:
            _need(size==duration*a["channels"]*2,"audio_sample_duration_mismatch")
        full[stream].update(line+b"\n")
        end[stream]=pts+duration
        last_duration[stream]=duration
        count[stream]+=1
    _need(all(count) and clocks=={0:v["tb"],1:Fraction(1,rate)},"missing_decoded_track_or_wrong_time_base")
    _need(dimensions==(v["width"],v["height"]),"decoded_dimensions_not_declared_dimensions")
    _need(first[0]*clocks[0]==v["start_pts"]*v["tb"] and first[1]*clocks[1]==a["start_pts"]*a["tb"],
          "decoded_stream_start_mismatch")
    step=last_duration[0]*clocks[0]
    fps=1/step
    media_video=(end[0]-first[0])*clocks[0]
    media_audio=(end[1]-first[1])*clocks[1]
    shown_audio=a["duration_ts"]*a["tb"]
    _need(media_video==v["duration_ts"]*v["tb"]==count[0]*step
          and fps==_rat(v.get("avg_frame_rate"),"invalid_declared_video_frame_rate"),
          "declared_video_timeline_not_decoded")
    # Audio decoders may emit the unused tail of the final encoded packet.
    # A duration cannot be fabricated by dropping more than that single tail.
    _need(0<=media_audio-shown_audio<last_duration[1]*clocks[1],"declared_audio_timeline_not_decoded")
    verified_windows=[]
    for w,h,n in selected:
        start,end_ex=w["start_frame"],w["end_frame_exclusive"]
        _need(n==end_ex-start and end_ex<=count[0],"review_window_not_fully_decoded")
        verified_windows.append({**w,"frames_decoded":n,"start_ms":_msec(start*step),
                                  "end_ms_exclusive":_msec(end_ex*step),"decoded_frames_sha256":h.hexdigest()})
    return {"frames_decoded":count[0],"video_ms":_msec(media_video),"audio_ms":_msec(shown_audio),
            "audio_decoded_ms":_msec(media_audio),"fps_num":fps.numerator,"fps_den":fps.denominator,
            "width_px":dimensions[0],"height_px":dimensions[1],
            "audio_channels":a["channels"],"audio_sample_rate_hz":rate,
            "video_decoded_trace_sha256":full[0].hexdigest(),"audio_decoded_trace_sha256":full[1].hexdigest(),
            "review_windows":verified_windows}


def verify(*, artifact, artifact_sha256, report, report_sha256):
    _need(issha(artifact_sha256) and issha(report_sha256),"complete_expected_sha256_required")
    _need(Path(artifact).suffix.lower()==".mp4","mp4_artifact_path_required")
    deadline=time.monotonic()+MAX_SECONDS
    with _hold(report,limit=MAX_REPORT,what="report") as (reportfd,original_report):
        raw=_read(reportfd,original_report)
        _need(sha(raw)==report_sha256,"report_sha256_mismatch")
        expectation=_report(raw,artifact_sha256)
        with _hold(artifact,limit=MAX_FILE,what="artifact") as (fd,original):
            _need(_content_sha(fd,original,deadline)==artifact_sha256,"artifact_sha256_mismatch")
            v,a,rate=_probe(fd,deadline)
            raw_trace=_tool("ffmpeg",["-hide_banner","-nostdin","-v","error","-xerror","-max_alloc","268435456",
                 "-err_detect","explode","-threads","2","-copyts",*_in(fd),"-i","fd:","-map","0:v:0","-map","0:a:0",
                 "-c:v","rawvideo","-threads:v","1","-fps_mode","passthrough","-enc_time_base:v","demux",
                 "-c:a","pcm_s16le","-f","framehash","-hash","sha256","pipe:1"],fd,deadline,MAX_TRACE)
            measured=_trace(raw_trace,v,a,rate,expectation["review_windows"])
            _need(_content_sha(fd,original,deadline)==artifact_sha256,"artifact_changed_during_read")
            _remains(artifact,fd,original,limit=MAX_FILE,what="artifact")
        _need(_read(reportfd,original_report)==raw,"report_changed_during_read")
        _remains(report,reportfd,original_report,limit=MAX_REPORT,what="report")
    for k in ("frames_decoded","video_ms","audio_ms","fps_num","fps_den"):
        _need(measured[k]==expectation[k],f"declared_{k}_mismatch")
    return {"schema":WITNESS,"technical_verified":True,"visual_review_performed":False,"visual_review_passed":False,
            "artifact_sha256":artifact_sha256,"report_sha256":report_sha256,"decoder":"ffmpeg-framehash-sha256",
            **measured}


def cli(argv=None):
    parser=argparse.ArgumentParser(prog="ieh-media-witness",allow_abbrev=False,
                   description="Read one SHA-pinned local MP4 and its original report. No network or visual verdict.")
    parser.add_argument("--artifact",type=Path,required=True,help="absolute nonsymlink MP4 file")
    parser.add_argument("--artifact-sha256",required=True)
    parser.add_argument("--report",type=Path,required=True,help="absolute nonsymlink ieh.media-review-report/v1 JSON")
    parser.add_argument("--report-sha256",required=True,help="SHA-256 of the unchanged original report bytes")
    opts=parser.parse_args(argv)
    try:
        data=verify(**vars(opts))
        status=0
    except (WitnessError,IEHError,OSError,ValueError,TypeError) as error:
        message=getattr(error,"code",str(error) if type(error) is WitnessError else "")
        reason=message if type(message) is str and re.fullmatch(r"[a-z0-9_]{1,80}",message) else "media_witness_unavailable"
        data={"schema":WITNESS,"technical_verified":False,"visual_review_performed":False,
              "visual_review_passed":False,"reason":reason}
        status=4
    sys.stdout.buffer.write(canonical(data)+b"\n")
    return status


if __name__=="__main__":
    raise SystemExit(cli())
