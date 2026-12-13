"""Execute exactly the pinned offline anime-denoise routine, not downloaded or request-supplied code."""
from __future__ import annotations

import ctypes
import errno
import hashlib
import importlib.util
import os
from pathlib import Path
import resource
import runpy
import signal
import stat
import subprocess
import sys
import tempfile

REVISION="b05017f9131c72afc957d1d25ea82ded320295ff"
BUNDLE_DIR="anime-denoise-"+REVISION
METHOD="esrgan60_l0"
WEIGHT="RealESRGAN_x4plus_anime_6B.pth"
ASSETS={
    "denoise.py": (22259, "6ce1a183a6a9337bd798e6a3ba3747a1d4411e33e8d9b42ef6ffcd11d77ed73a"),
    "requirements.txt": (62, "d335144a1f6a36dac9eb86f83f9aa9dc120ee02196178517ffbf2eb8585cf3cc"),
    "LICENSE": (1143, "5adebf7f4574182f49d8a8c1c1eec39537d9137f56fce4d72997a5d4ad6aebdd"),
    "models/"+WEIGHT: (17938799, "f872d837d3c90ed2e05227bed711af5671a6fd1c9f7d7e91c911a61f155e99da"),
}
FORMATS={".png",".jpg",".webp"}
MAX_BYTES=64*1024*1024
TIMEOUT=240

class EngineUnavailable(RuntimeError):
    def __init__(self,code):self.code=code;super().__init__(code)

def owned_dir(path):
    st=path.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.geteuid() or stat.S_IMODE(st.st_mode)!=0o700:
        raise OSError("expected owner-private directory")
    return path

def read_one(path,max_size,*,private=False):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as fp:
        st=os.fstat(fp.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or not 0<st.st_size<=max_size or
                (private and (st.st_uid!=os.geteuid() or stat.S_IMODE(st.st_mode)!=0o600))):
            raise OSError("expected one bounded regular file")
        raw=fp.read(max_size+1)
        if not 0<len(raw)<=max_size:
            raise OSError("invalid file size")
        return raw

def bundle(asset_state):
    """Trust bytes, not an existence flag. Take an in-memory snapshot for this one launch."""
    try:
        root=owned_dir(owned_dir(Path(asset_state).absolute())/BUNDLE_DIR)
        owned_dir(root/"models")
        data={}
        for name,(size,pin) in ASSETS.items():
            raw=read_one(root/name,size)
            if len(raw)!=size or hashlib.sha256(raw).hexdigest()!=pin:
                raise EngineUnavailable("asset_integrity_failed")
            data[name]=raw
        return data
    except FileNotFoundError:
        raise EngineUnavailable("verified_assets_unavailable") from None
    except OSError:
        raise EngineUnavailable("asset_integrity_failed") from None

def offline_lock():
    """Kernel deny-new-sockets for this worker (including extensions), not a general OS sandbox."""
    if not sys.platform.startswith("linux"):
        raise EngineUnavailable("offline_guard_unavailable")
    try:
        lib=ctypes.CDLL("libseccomp.so.2")
    except OSError:
        raise EngineUnavailable("offline_guard_unavailable") from None
    lib.seccomp_init.argtypes=(ctypes.c_uint32,);lib.seccomp_init.restype=ctypes.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes=(ctypes.c_char_p,);lib.seccomp_syscall_resolve_name.restype=ctypes.c_int
    lib.seccomp_rule_add.argtypes=(ctypes.c_void_p,ctypes.c_uint32,ctypes.c_int,ctypes.c_uint)
    lib.seccomp_load.argtypes=(ctypes.c_void_p,);lib.seccomp_release.argtypes=(ctypes.c_void_p,)
    ctx=lib.seccomp_init(0x7fff0000)  # allow ordinary computation and existing local asset reads
    if not ctx:raise EngineUnavailable("offline_guard_unavailable")
    try:
        forbidden=("socket","socketcall","socketpair","connect","bind","listen","accept","accept4","sendto",
                   "sendmsg","sendmmsg","recvfrom","recvmsg","recvmmsg","io_uring_setup","execve","execveat")
        known={}
        for name in forbidden:
            nr=lib.seccomp_syscall_resolve_name(name.encode("ascii"))
            if nr>=0:
                known[name]=nr
                if lib.seccomp_rule_add(ctx,0x00050000|errno.EPERM,nr,0)<0:
                    raise EngineUnavailable("offline_guard_unavailable")
        if not {"socket","connect","execve"}<=set(known) or lib.seccomp_load(ctx)!=0:
            raise EngineUnavailable("offline_guard_unavailable")
    finally:
        lib.seccomp_release(ctx)

def _invoke(stage):
    """Worker entry, called only by local operator gateway after opening one exact staged output."""
    try:
        stage=owned_dir(Path(stage).absolute())
        raw_names=[p for p in FORMATS if (stage/("input"+p)).is_file()]
        if len(raw_names)!=1:raise EngineUnavailable("runtime_failed")
        # No ambient credentials, HTTP secret, API routes, directory lookup or inheritance.
        code=read_one(stage/"denoise.py",ASSETS["denoise.py"][0],private=True)
        if hashlib.sha256(code).hexdigest()!=ASSETS["denoise.py"][1]:
            raise EngineUnavailable("asset_integrity_failed")
        raw_weights=read_one(stage/"models"/WEIGHT,ASSETS["models/"+WEIGHT][0],private=True)
        if hashlib.sha256(raw_weights).hexdigest()!=ASSETS["models/"+WEIGHT][1]:
            raise EngineUnavailable("asset_integrity_failed")
        del raw_weights
        resource.setrlimit(resource.RLIMIT_FSIZE,(MAX_BYTES+1,MAX_BYTES+1))
        offline_lock()  # installed before importing untrusted image bytes or modeling deps
        # Check only the selected algorithm's real imports at the audited pin.
        if not all(importlib.util.find_spec(m) for m in ("torch","spandrel","psutil","PIL","numpy")):
            raise EngineUnavailable("runtime_dependencies_unavailable")
        src=stage/"denoise.py"
        sys.argv=[str(src), "--method",METHOD,"--device","cpu","--models",str(stage/"models"),
                  "--out",str(stage/"out"),"--",str(stage/("input"+raw_names[0]))]
        try:
            runpy.run_path(str(src),run_name="__main__")
        except (ImportError, ModuleNotFoundError):
            raise EngineUnavailable("runtime_dependencies_unavailable") from None
    except EngineUnavailable as e:
        return {"offline_guard_unavailable":80,"runtime_dependencies_unavailable":81,
                "asset_integrity_failed":82,"runtime_failed":83}.get(e.code,83)
    except (OSError,ValueError):
        return 83
    return 0

def run_engine(raw,suffix,*,asset_state,output_dir,mark_started):
    # Resource validation and staging do not start the runtime. Once launched, never
    # auto-retry a local output after loss of acknowledgment.
    packed=bundle(asset_state)
    with tempfile.TemporaryDirectory(prefix=".anime-",dir=output_dir) as d:
        stage=Path(d);(stage/"models").mkdir(mode=0o700);(stage/"out").mkdir(mode=0o700)
        def safe_write(path,data):
            fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
            with os.fdopen(fd,"wb") as f:f.write(data)
        for name,data in packed.items():safe_write(stage/name,data)
        del packed
        safe_write(stage/("input"+suffix),raw)
        env={"HOME":d,"TMPDIR":d,"XDG_CACHE_HOME":d,"PATH":"/usr/bin:/bin","LC_ALL":"C.UTF-8",
             "OMP_NUM_THREADS":"2","MKL_NUM_THREADS":"2","OPENBLAS_NUM_THREADS":"2","CUDA_VISIBLE_DEVICES":""}
        mark_started()
        with subprocess.Popen([sys.executable,"-I","-B",__file__,str(stage)],cwd=stage,env=env,close_fds=True,
                   stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True) as p:
            try:
                code=p.wait(timeout=TIMEOUT)
            except subprocess.TimeoutExpired:
                try:os.killpg(p.pid,signal.SIGKILL)
                except ProcessLookupError:pass
                p.wait(timeout=5)
                raise EngineUnavailable("local_runtime_timed_out") from None
        if code:
            raise EngineUnavailable({80:"offline_guard_unavailable",81:"runtime_dependencies_unavailable",
                82:"asset_integrity_failed"}.get(code,"local_runtime_failed"))
        try:
            return read_one(stage/"out"/("input_"+METHOD+".png"),MAX_BYTES)
        except OSError:raise EngineUnavailable("processed_png_missing") from None

if __name__=="__main__":
    raise SystemExit(_invoke(sys.argv[1]) if len(sys.argv)==2 else 2)
