"""Owner-private export of explicit IEH generated images; no discovery, upload or generation."""
from __future__ import annotations

import argparse
from contextlib import contextmanager,suppress
import fcntl
import hashlib
import hmac
from io import BytesIO
import json
import os
from pathlib import Path
import re
import secrets
import shutil
from subprocess import SubprocessError
import sys
import tempfile
import warnings

sys.path.insert(0,str(Path(__file__).resolve().parent))
from ieh_anime_postprocess import (
    FORMATS,MAX_BYTES,METHOD,REVISION,EngineUnavailable,owned_dir,read_one,run_engine,
)

SCHEMA="ieh.image-delivery/v1"
ID=re.compile(r"[0-9a-f]{64}")
TAG=re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}")
MEDIA={
    "image/png":".png","image/jpeg":".jpg","image/webp":".webp","image/svg+xml":".svg",
    "image/gif":".gif","image/avif":".avif","image/heic":".heic","image/heif":".heif",
    "image/tiff":".tif","image/bmp":".bmp","image/vnd.microsoft.icon":".ico",
    "image/apng":".apng","image/jxl":".jxl","image/x-exr":".exr","image/vnd.adobe.photoshop":".psd",
}
MEDIA_TYPE=re.compile(r"image/[a-z0-9][a-z0-9.+-]{0,70}")

def ext(media_type):
    return MEDIA.get(media_type,".image")

MAX_PIXELS=16_000_000
MAX_SIDE=8192

class DeliveryError(ValueError):pass
class QualityFailure(RuntimeError):pass

def need(ok,reason):
    if not ok:raise DeliveryError(reason)

def sha(value):return hashlib.sha256(value).hexdigest()
def encoded(value):return json.dumps(value,ensure_ascii=True,allow_nan=False,sort_keys=True,separators=(",",":")).encode("ascii")

def decode(raw):
    def distinct(pairs):
        result={}
        for k,v in pairs:
            need(k not in result,"duplicate_metadata_field")
            result[k]=v
        return result
    try:return json.loads(raw.decode("utf-8"),object_pairs_hook=distinct)
    except (ValueError,UnicodeError,RecursionError):raise DeliveryError("invalid_small_metadata") from None

def atomic(path,blob):
    fd,name=tempfile.mkstemp(prefix=".ieh-image-tmp-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(blob);f.flush();os.fsync(f.fileno())
        os.replace(name,path)
        dirfd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:os.fsync(dirfd)
        finally:os.close(dirfd)
    finally:
        with suppress(FileNotFoundError):os.unlink(name)

@contextmanager
def exclusive(directory):
    fd=os.open(owned_dir(directory),os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX)
        yield
    finally:os.close(fd)

def _inspect(data,suffix):
    try:
        from PIL import Image, ImageFile
    except ImportError:
        raise QualityFailure("image_validation_unavailable") from None
    expected={".png":"PNG",".jpg":"JPEG",".webp":"WEBP"}[suffix]
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error",Image.DecompressionBombWarning)
            with Image.open(BytesIO(data),formats=[expected]) as im:
                w,h=im.size
                if im.format!=expected or not 0<w<=MAX_SIDE or not 0<h<=MAX_SIDE or w*h>MAX_PIXELS:
                    raise QualityFailure("unsupported_dimensions_or_format")
                if getattr(im,"is_animated",False) or getattr(im,"n_frames",1)!=1:
                    raise QualityFailure("animated_input_preserved")
                if im.getexif().get(274,1)!=1:
                    raise QualityFailure("orientation_metadata_not_supported")
                if ImageFile.LOAD_TRUNCATED_IMAGES:
                    raise QualityFailure("image_validation_unavailable")
                im.load()
                normalized=im.convert("RGBA")
                normalized.info["ieh_source_icc_sha256"]=sha(im.info["icc_profile"]) if isinstance(im.info.get("icc_profile"),bytes) else None
                return normalized
    except QualityFailure:
        raise
    except (OSError,ValueError,TypeError,Image.DecompressionBombError,Image.DecompressionBombWarning):
        raise QualityFailure("raster_validation_failed") from None

def quality(original,cleaned):
    from PIL import Image, ImageChops, ImageFilter, ImageStat
    report={"dimensions_preserved":original.size==cleaned.size,"alpha_preserved":False,"guard_only":True}
    if not report["dimensions_preserved"]:
        return report
    report["alpha_preserved"]=(original.getchannel("A").tobytes()==cleaned.getchannel("A").tobytes())
    report["color_profile_preserved"]=original.info.get("ieh_source_icc_sha256")==cleaned.info.get("ieh_source_icc_sha256")
    if not (report["alpha_preserved"] and report["color_profile_preserved"]):
        return report
    thumb=lambda im:Image.alpha_composite(Image.new("RGBA",im.size,(127,127,127,255)),im).convert("RGB").resize(
        (min(im.width,128),min(im.height,128)),Image.Resampling.BOX)
    a,b=thumb(original),thumb(cleaned)
    report["color_difference"]=round(sum(ImageStat.Stat(ImageChops.difference(a,b)).mean)/3,3)
    # Broad shape guard only, not aesthetics. Never expose an over-smoothed or
    # unrelated result solely because it decoded. Dense pixel noise may still vary.
    ga,gb=[x.convert("L").filter(ImageFilter.GaussianBlur(1)).filter(ImageFilter.FIND_EDGES) for x in (a,b)]
    edges=[ImageStat.Stat(x.crop((1,1,x.width-1,x.height-1)) if min(x.size)>3 else x).mean[0] for x in (ga,gb)]
    report["coarse_edge_ratio"]=round(edges[1]/edges[0],3) if edges[0]>1.5 else None
    r=report["coarse_edge_ratio"]
    report["passes_guard"]=report["color_difference"]<=28 and (r is None or 0.43<=r<=2.3)
    return report

def _name_ok(token):
    return type(token) is str and ID.fullmatch(token) is not None

class ImageDelivery:
    def __init__(self,state,*,create=False):
        self.state=owned_dir(Path(state).absolute())
        self.dir=self.state/"ieh-image-delivery-v1"
        self.config=self.dir/"config.json"
        self.producer_file=self.dir/"producer.grant"
        if create:
            self.dir.mkdir(mode=0o700,exist_ok=True)
            with exclusive(self.dir):
                if not self.config.exists():
                    need(not any(self.dir.iterdir()),"new_dedicated_delivery_scope_required")
                    token=secrets.token_hex(32)
                    atomic(self.producer_file,token.encode("ascii"))
                    atomic(self.config,encoded(dict(schema=SCHEMA,producer_sha256=sha(token.encode("ascii")))))
        owned_dir(self.dir)
        conf=decode(read_one(self.config,2048,private=True))
        need(type(conf) is dict and set(conf)=={"schema","producer_sha256"} and conf["schema"]==SCHEMA and
             _name_ok(conf["producer_sha256"]),"invalid_image_delivery_scope")
        self.producer_sha256=conf["producer_sha256"]

    def _allow(self,producer):
        need(type(producer) is bytes and len(producer)==64 and hmac.compare_digest(sha(producer),self.producer_sha256),
             "producer_not_authorized")

    def register_generated(self,producer,*,output_ref,media_type,raw,operation,source="generated-adapter"):
        """An approved adapter calls only on returned generation/edit bytes; not on uploaded references."""
        self._allow(producer)
        need(type(output_ref) is str and TAG.fullmatch(output_ref) and type(raw) is bytes and 0<len(raw)<=MAX_BYTES,
             "bounded_generated_output_required")
        need(type(media_type) is str and MEDIA_TYPE.fullmatch(media_type) and type(operation) is str and operation in {"generate","edit"}
             and type(source) is str and source in {"generated-adapter","workbench-verified-pair"},"unsupported_delivery_descriptor")
        ident=sha(encoded([source,output_ref]))
        suffix=ext(media_type)
        label=dict(schema=SCHEMA,output_id=ident,source=source,operation=operation,media_type=media_type,
                   original_name="original"+suffix,original_sha256=sha(raw),original_bytes=len(raw),
                   outcome="registered",denoise_attempted=False)
        dst=self.dir/ident
        with exclusive(self.dir):
            if os.path.lexists(dst):
                entry=self._record(dst)
                need(all(entry[k]==label[k] for k in ("output_id","source","operation","media_type","original_sha256",
                                                        "original_bytes")),"conflicting_generated_output")
                self._original(dst,entry)
                return ident
            d=Path(tempfile.mkdtemp(prefix=".admit-",dir=self.dir))
            try:
                atomic(d/label["original_name"],raw)
                atomic(d/"receipt.json",encoded(label))
                os.rename(d,dst)
                fd=os.open(self.dir,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
                try:os.fsync(fd)
                finally:os.close(fd)
            finally:
                if d.exists():shutil.rmtree(d)
        return ident

    def _record(self,where):
        owned_dir(where)
        row=decode(read_one(where/"receipt.json",8192,private=True))
        need(type(row) is dict and row["schema"]==SCHEMA and row["output_id"]==where.name and
             type(row["media_type"]) is str and MEDIA_TYPE.fullmatch(row["media_type"]) and row["original_name"]=="original"+ext(row["media_type"]) and
             _name_ok(row["original_sha256"]) and row["outcome"] in {"registered","processing","processed","original_fallback"},
             "invalid_delivery_record")
        return row

    @staticmethod
    def _original(where,entry):
        data=read_one(where/entry["original_name"],MAX_BYTES,private=True)
        need(len(data)==entry["original_bytes"] and sha(data)==entry["original_sha256"],"preserved_original_failed_integrity")
        return data

    @staticmethod
    def _answer(where,entry,*,outcome=None,reason=None):
        result=outcome or entry["outcome"]
        raw=where/entry["original_name"]
        picked=where/"cleaned.png" if result=="processed" else raw
        return {**entry,"outcome":result,"reason":reason or entry.get("reason"),
                "original":str(raw),"deliver":str(picked),
                "deliver_sha256":entry["cleaned_sha256"] if result=="processed" else entry["original_sha256"],
                "deliver_media_type":"image/png" if result=="processed" else entry["media_type"]}

    def deliver(self,ident,*,raw=False,asset_state=None):
        need(_name_ok(ident) and type(raw) is bool,"invalid_selected_output")
        where=self.dir/ident
        with exclusive(where):
            rec=self._record(where)
            original=self._original(where,rec)
            if raw:
                return self._answer(where,rec,outcome="raw_requested",reason="explicit_raw_request")
            if rec["outcome"]=="processed":
                try:ready=read_one(where/"cleaned.png",MAX_BYTES,private=True)
                except OSError:ready=b""
                if not ready or sha(ready)!=rec["cleaned_sha256"]:
                    return self._answer(where,rec,outcome="original_fallback",reason="cleaned_copy_integrity_failed")
                return self._answer(where,rec)
            if rec["outcome"]=="original_fallback":
                return self._answer(where,rec)
            def keep(outcome,reason,**fields):
                rec.update(outcome=outcome,reason=reason,**fields)
                atomic(where/"receipt.json",encoded(rec))
            if rec["outcome"]=="processing":
                # A prior runtime could have run without persisting its result. Preserve exact
                # original instead of retrying. Marked durably BEFORE the spawn.
                keep("original_fallback","prior_denoise_outcome_unconfirmed")
                return self._answer(where,rec)
            rec.update(default_method=METHOD,engine_revision=REVISION)
            suffix=ext(rec["media_type"])
            if suffix not in FORMATS:
                reason=("vector_preserved" if suffix==".svg" else "gif_container_preserved" if suffix==".gif" else
                        "animated_input_preserved" if suffix==".apng" else "unsupported_image_format")
                keep("original_fallback",reason)
                return self._answer(where,rec)
            inp=out=None
            def mark():
                need(rec["outcome"]=="registered","attempt_already_recorded")
                keep("processing","one_local_attempt_started",denoise_attempted=True)
            try:
                inp=_inspect(original,suffix)
                cleaned=run_engine(original,suffix,asset_state=asset_state if asset_state is not None else self.state,
                                     output_dir=where,mark_started=mark)
                need(rec["outcome"]=="processing","runtime_did_not_record_attempt")
                if type(cleaned) is not bytes or not 0<len(cleaned)<=MAX_BYTES:
                    raise QualityFailure("processed_png_missing")
                out=_inspect(cleaned,".png")
                result=quality(inp,out)
                if not result.get("passes_guard"):
                    keep("original_fallback","processed_copy_failed_quality_guard",quality=result)
                else:
                    atomic(where/"cleaned.png",cleaned)
                    keep("processed","offline_denoise_completed",quality=result,
                         pixels_changed=inp.tobytes()!=out.tobytes(),cleaned_sha256=sha(cleaned),cleaned_bytes=len(cleaned))
            except EngineUnavailable as e:
                keep("original_fallback",e.code)
            except QualityFailure as e:
                keep("original_fallback",str(e))
            except (OSError,SubprocessError):
                keep("original_fallback","local_runtime_io_failed")
            finally:
                for frame in (inp,out):
                    if frame is not None:frame.close()
            return self._answer(where,rec)

    def publish_generated(self,producer,*,output_ref,media_type,data,operation,raw=False,asset_state=None):
        """Synchronous producer delivery gateway. It does not acquire or send generation input."""
        need(type(raw) is bool,"explicit_raw_selection_required")
        ident=self.register_generated(producer,output_ref=output_ref,media_type=media_type,raw=data,operation=operation)
        return self.deliver(ident,raw=raw,asset_state=asset_state)

    def accept_workbench(self,producer,*,image,receipt,raw=False,asset_state=None):
        # Trusted operator selects this exact final pair from the known legacy
        # generator. The unsigned old receipt alone is not remote attestation.
        self._allow(producer)
        need(type(raw) is bool,"explicit_raw_selection_required")
        image,receipt=Path(image).absolute(),Path(receipt).absolute()
        need(image.suffix.lower()==".png" and receipt==image.with_suffix(image.suffix+".source.json"),
             "select_the_exact_workbench_png_pair")
        meta=decode(read_one(receipt,16384))
        data=read_one(image,MAX_BYTES)
        fields={"provider","host","model","route","environment","size","operation","prompt_sha256",
                "references_sha256","sha256","attempts"}
        need(type(meta) is dict and set(meta)==fields and meta["provider"]=="images_api" and
             meta["host"]=="api.openai.com" and type(meta["model"]) is str and
             re.fullmatch(r"gpt-image-[a-z0-9.-]{1,64}",meta["model"]) and meta["route"] in {"explicit_file","cloud_binding"} and
             (meta["environment"] is None or type(meta["environment"]) is str) and type(meta["size"]) is str and
             meta["operation"] in {"edit","generate"} and _name_ok(meta["prompt_sha256"]) and
             type(meta["references_sha256"]) is list and len(meta["references_sha256"])<=32 and
             all(_name_ok(x) for x in meta["references_sha256"]) and meta["sha256"]==sha(data) and
             type(meta["attempts"]) is int and 1<=meta["attempts"]<=3 and data.startswith(b"\x89PNG\r\n\x1a\n"),
             "workbench_receipt_not_matching_known_generated_png")
        ident=self.register_generated(producer,output_ref=sha(encoded(meta)),media_type="image/png",raw=data,
                                      source="workbench-verified-pair",operation=meta["operation"])
        return self.deliver(ident,raw=raw,asset_state=asset_state)

class Parser(argparse.ArgumentParser):
    def error(self,_):
        self.exit(2,"IEH image delivery: invalid arguments; see --help\n")

def main():
    os.umask(0o077)
    p=Parser(prog="ieh-image-deliver",description=__doc__,allow_abbrev=False)
    p.add_argument("--state",type=Path,required=True,help="existing explicitly selected owner-only IEH scope")
    p.add_argument("--asset-state",type=Path,help="same prepared IEH scope as default, or another owner-approved explicit asset scope")
    sub=p.add_subparsers(dest="action",required=True)
    sub.add_parser("init",help="prepare private outputs and producer grant; no generation or denoise")
    a=sub.add_parser("accept-workbench",help="trusted producer: export one verified final Workbench PNG pair")
    a.add_argument("--image",type=Path,required=True);a.add_argument("--receipt",type=Path,required=True)
    a.add_argument("--producer-file",type=Path,required=True)
    a.add_argument("--raw",action="store_true",help="explicitly keep and deliver only the untouched original")
    q=sub.add_parser("deliver",help="return a selected existing output, using default denoise if not already processed")
    q.add_argument("output_id");q.add_argument("--raw",action="store_true")
    arg=p.parse_args()
    try:
        g=ImageDelivery(arg.state,create=arg.action=="init")
        if arg.action=="init":
            result=dict(schema=SCHEMA,ready=True,producer_file=str(g.producer_file),started=False)
        elif arg.action=="accept-workbench":
            grant=read_one(arg.producer_file,64,private=True)
            result=g.accept_workbench(grant,image=arg.image,receipt=arg.receipt,raw=arg.raw,asset_state=arg.asset_state)
        else:
            result=g.deliver(arg.output_id,raw=arg.raw,asset_state=arg.asset_state)
        print(json.dumps(result,ensure_ascii=False,sort_keys=True))
        return 0
    except (DeliveryError,OSError,TypeError,KeyError,RuntimeError):
        print('{"outcome":"denied","reason":"private_output_or_producer_not_available"}',file=sys.stderr)
        return 2

if __name__=="__main__":
    raise SystemExit(main())
