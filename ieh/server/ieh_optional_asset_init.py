"""Prepare verified image delivery assets once. Download bytes only, never load or run them."""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
import errno
from hashlib import sha256
import os
from pathlib import Path
import re
import secrets
import ssl
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

REVISION = "b05017f9131c72afc957d1d25ea82ded320295ff"
BUNDLE_DIR = f"anime-denoise-{REVISION}"
WEIGHT = "RealESRGAN_x4plus_anime_6B.pth"
RELEASE_TAG = "v0.2.2.4"
SOURCE_LINK = f"https://github.com/CXP-2024/gpt-anime-denoise/tree/{REVISION}"
WEIGHT_RELEASE = f"https://github.com/xinntao/Real-ESRGAN/releases/tag/{RELEASE_TAG}"
RAW_BASE = f"https://raw.githubusercontent.com/CXP-2024/gpt-anime-denoise/{REVISION}"
WEIGHT_URL = f"https://github.com/xinntao/Real-ESRGAN/releases/download/{RELEASE_TAG}/{WEIGHT}"
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
BUDGET_SECONDS = 45.0
READ_TIMEOUT = 12.0
CHUNK = 65536
_CDN = frozenset(("release-assets.githubusercontent.com", "objects.githubusercontent.com"))
_CDN_PATH = re.compile(r"/github-production-release-asset(?:-[a-f0-9]+)?/387326890/[A-Za-z0-9._-]+\Z")
_REDIRECTS = frozenset((301, 302, 303, 307, 308))
_DIGITS = re.compile(r"[0-9]{1,10}\Z")


@dataclass(frozen=True)
class Asset:
    id: str
    path: str
    url: str
    bytes: int
    sha256: str


ASSETS = (
    Asset("license", "LICENSE", RAW_BASE + "/LICENSE", 1143,
          "5adebf7f4574182f49d8a8c1c1eec39537d9137f56fce4d72997a5d4ad6aebdd"),
    Asset("requirements", "requirements.txt", RAW_BASE + "/requirements.txt", 62,
          "d335144a1f6a36dac9eb86f83f9aa9dc120ee02196178517ffbf2eb8585cf3cc"),
    Asset("engine", "denoise.py", RAW_BASE + "/denoise.py", 22259,
          "6ce1a183a6a9337bd798e6a3ba3747a1d4411e33e8d9b42ef6ffcd11d77ed73a"),
    Asset("model", f"models/{WEIGHT}", WEIGHT_URL, 17938799,
          "f872d837d3c90ed2e05227bed711af5671a6fd1c9f7d7e91c911a61f155e99da"),
)


class AssetError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


_ERRORS = {
    20:"official_redirect_refused", 21:"asset_wrong_length", 22:"asset_digest_mismatch",
    23:"official_download_unavailable", 24:"asset_http_response_invalid",
}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, _req, _fp, _code, _msg, _headers, _next):
        return None


def _redirect(asset, location):
    if (asset.id != "model" or type(location) is not str or len(location) > 6144
            or not location.isascii() or any(ord(c) <= 32 or ord(c) == 127 for c in location)):
        raise AssetError("official_redirect_refused")
    try:
        p = urllib.parse.urlsplit(location)
    except ValueError:
        raise AssetError("official_redirect_refused") from None
    if (p.scheme != "https" or p.netloc not in _CDN or p.fragment
            or not _CDN_PATH.fullmatch(p.path) or not p.query):
        raise AssetError("official_redirect_refused")
    try:
        query = urllib.parse.parse_qs(p.query,max_num_fields=32)
    except ValueError:
        raise AssetError("official_redirect_refused") from None
    # The real signed release response advertises the pinned basename. It may use a quoted filename.
    disposition = query.get("response-content-disposition",())
    if disposition and list(disposition) not in ([f"attachment; filename={WEIGHT}"],
                                                [f'attachment; filename="{WEIGHT}"']):
        raise AssetError("official_redirect_refused")
    return location


def _local_https_proxy(value):
    """Use the host's loopback egress route without accepting a remote or credentialed proxy."""
    if type(value) is not str or len(value) > 80:
        return None
    if not re.fullmatch(r"http://(?:127\.0\.0\.1|localhost|\[::1\]):[0-9]{1,5}/?", value):
        return None
    try:
        p=urllib.parse.urlsplit(value)
        if not p.port or p.port > 65535:
            return None
    except ValueError:
        return None
    return f"http://{p.netloc}"


def _system_ca_file(value):
    """Accept only system-managed CA material outside the workspace and user cache."""
    if type(value) is not str or not value.startswith("/") or len(value)>512:
        return None
    try:
        p=Path(value).resolve(strict=True)
        roots=(Path("/etc/ssl"),Path("/usr/local/share/ca-certificates"),Path("/usr/share/ca-certificates"))
        if not any(root in p.parents for root in roots):
            return None
        s=p.stat()
        if (not stat.S_ISREG(s.st_mode) or s.st_mode&0o022 or not 0<s.st_size<=2*1024*1024
                or (os.geteuid()!=0 and (s.st_uid==os.geteuid() or os.access(p,os.W_OK)))):
            return None
        if any(d.stat().st_mode&0o022 or (os.geteuid()!=0 and os.access(d,os.W_OK)) for d in p.parents):
            return None
        return str(p)
    except (OSError,RuntimeError,ValueError):
        return None


def _opener():
    proxy=_local_https_proxy(os.environ.get("IEH_PINNED_ASSET_EGRESS"))
    cafile=_system_ca_file(os.environ.get("IEH_PINNED_ASSET_CA")) if proxy else None
    context = ssl.create_default_context(purpose=ssl.Purpose.SERVER_AUTH)
    if cafile:
        context.load_verify_locations(cafile=cafile)
    routes={"https":proxy} if proxy else {}
    return urllib.request.build_opener(urllib.request.ProxyHandler(routes), _NoRedirect(),
                                       urllib.request.HTTPSHandler(context=context))


def _open(asset, opener):
    # The caller chooses a hard-coded ID. No URL, auth header, certificate bypass or extra weight is accepted.
    current = asset.url
    for hop in range(2):
        req = urllib.request.Request(current,headers={"User-Agent":"IEH-pinned-assets/1","Accept-Encoding":"identity"},
                                     method="GET")
        try:
            return opener.open(req,timeout=READ_TIMEOUT)
        except urllib.error.HTTPError as e:
            try:
                if e.code not in _REDIRECTS:
                    raise AssetError("official_download_unavailable") from None
                if hop:
                    raise AssetError("official_redirect_refused") from None
                targets = e.headers.get_all("Location",[])
                if len(targets)!=1:
                    raise AssetError("official_redirect_refused") from None
                current = _redirect(asset,targets[0])
            finally:
                e.close()
    raise AssetError("official_redirect_refused")


def _transfer(asset, output, opener):
    with _open(asset,opener) as response:
        if response.status!=200 or response.headers.get("Content-Encoding","identity").lower()!="identity":
            raise AssetError("asset_http_response_invalid")
        declared = response.headers.get_all("Content-Length",[])
        if declared and (len(declared)!=1 or not _DIGITS.fullmatch(declared[0]) or int(declared[0])!=asset.bytes):
            raise AssetError("asset_wrong_length")
        check=sha256()
        n=0
        while True:
            fragment=response.read(min(CHUNK,asset.bytes-n+1))
            if not fragment:
                break
            n+=len(fragment)
            if n>asset.bytes:
                raise AssetError("asset_wrong_length")
            check.update(fragment)
            output.write(fragment)
        if n!=asset.bytes:
            raise AssetError("asset_wrong_length")
        if check.hexdigest()!=asset.sha256:
            raise AssetError("asset_digest_mismatch")
        output.flush()


def _worker(argv):
    # stdout carries only incoming bytes to a caller-owned *staging* file, not a shell or main bundle.
    if len(argv)!=2 or argv[0]!="--fetch-pinned":
        return 24
    asset=next((a for a in ASSETS if a.id==argv[1]),None)
    if asset is None:
        return 24
    try:
        _transfer(asset,sys.stdout.buffer,_opener())
        return 0
    except AssetError as e:
        return next((code for code,name in _ERRORS.items() if name==e.code),24)
    except (OSError,ValueError,RuntimeError,urllib.error.URLError):
        return 23


def _fetch(asset, output, seconds):
    # A fixed trusted local helper is killed on deadline even for DNS stalls or trickling bytes.
    # Pass only a vetted loopback HTTPS route. No ambient proxy credentials, browser state or API keys.
    env={"LANG":"C.UTF-8","PATH":"/usr/bin:/bin"}
    proxy=_local_https_proxy(os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy"))
    if proxy:
        env["IEH_PINNED_ASSET_EGRESS"]=proxy
        cafile=_system_ca_file(os.environ.get("SSL_CERT_FILE"))
        if cafile:
            env["IEH_PINNED_ASSET_CA"]=cafile
    try:
        p=subprocess.run([sys.executable,"-I","-B",str(Path(__file__).resolve()),"--fetch-pinned",asset.id],
                         stdin=subprocess.DEVNULL,stdout=output,stderr=subprocess.DEVNULL,
                         timeout=seconds,check=False,env=env,cwd="/")
    except subprocess.TimeoutExpired:
        raise AssetError("asset_time_budget") from None
    if p.returncode:
        raise AssetError(_ERRORS.get(p.returncode,"official_download_unavailable"))


def _private_dir(fd):
    st=os.fstat(fd)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.geteuid() or stat.S_IMODE(st.st_mode)&0o077:
        raise AssetError("asset_cache_not_private")


def _check_file(parent,n,asset):
    fd=os.open(n,FILE_FLAGS,dir_fd=parent)
    with os.fdopen(fd,"rb") as stream:
        s=os.fstat(stream.fileno())
        if (not stat.S_ISREG(s.st_mode) or s.st_uid!=os.geteuid() or stat.S_IMODE(s.st_mode)&0o177
                or s.st_nlink!=1 or s.st_size!=asset.bytes):
            raise AssetError("asset_cache_integrity_failure")
        h=sha256()
        left=asset.bytes
        while left:
            part=stream.read(min(CHUNK,left))
            if not part:
                raise AssetError("asset_cache_integrity_failure")
            left-=len(part)
            h.update(part)
        if stream.read(1) or h.hexdigest()!=asset.sha256:
            raise AssetError("asset_cache_integrity_failure")


def _verify_dir(bundle):
    _private_dir(bundle)
    if set(os.listdir(bundle))!={"LICENSE","requirements.txt","denoise.py","models"}:
        raise AssetError("asset_cache_integrity_failure")
    model=os.open("models",DIR_FLAGS,dir_fd=bundle)
    try:
        _private_dir(model)
        if set(os.listdir(model))!={WEIGHT}:
            raise AssetError("asset_cache_integrity_failure")
        for asset in ASSETS:
            dst,n=(model, WEIGHT) if asset.id=="model" else (bundle,asset.path)
            _check_file(dst,n,asset)
    finally:
        os.close(model)


def verify_cached_assets(state_fd):
    """Validate only the complete cache under an opened private IEH state; starts nothing."""
    _private_dir(state_fd)
    try:
        pinned=os.open(BUNDLE_DIR,DIR_FLAGS,dir_fd=state_fd)
    except FileNotFoundError:
        return False
    except OSError:
        raise AssetError("asset_cache_integrity_failure") from None
    try:
        _verify_dir(pinned)
        return True
    except OSError:
        raise AssetError("asset_cache_integrity_failure") from None
    finally:
        os.close(pinned)


def _publish(parent, staging):
    # IEH's Linux host requires a no-replace atomic directory commit. An existing or dangling link is never replaced.
    libc=ctypes.CDLL(None,use_errno=True)
    try:
        rename=libc.renameat2
    except AttributeError:
        raise AssetError("asset_atomic_cache_unavailable") from None
    rename.argtypes=(ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint)
    rename.restype=ctypes.c_int
    if rename(parent,os.fsencode(staging),parent,os.fsencode(BUNDLE_DIR),1)!=0:
        if ctypes.get_errno()==errno.EEXIST:
            if verify_cached_assets(parent):
                return False
            raise AssetError("asset_cache_integrity_failure")
        raise AssetError("asset_atomic_cache_unavailable")
    return True


def _clean(root, name, bundle, model):
    # Only fixed names inside the private staging descriptors are ever removed.
    try:
        for asset in ASSETS:
            parent,target=(model,WEIGHT) if asset.id=="model" else (bundle,asset.path)
            if parent is not None:
                try: os.unlink(target,dir_fd=parent)
                except FileNotFoundError: pass
        if bundle is not None:
            try: os.rmdir("models",dir_fd=bundle)
            except FileNotFoundError: pass
        os.rmdir(name,dir_fd=root)
    except OSError:
        pass  # A killed/inaccessible staging path is never a verified or exposed bundle.


def _result(status,attempts=0,reason=None):
    data={"status":status,"assets_verified":status=="assets_verified",
          "cache_directory":BUNDLE_DIR if status=="assets_verified" else None,
          "runtime":"not_checked","asset_fetch_attempts":attempts,
          "dependencies_installed":False,"downloaded_code_executed":False,
          "source_commit":REVISION,"source_license":"MIT","source_url":SOURCE_LINK,
          "weight_release_url":WEIGHT_RELEASE}
    if reason: data["reason"]=reason
    return data


def cached_status(state_fd):
    try:
        return _result("assets_verified" if verify_cached_assets(state_fd) else "not_attempted")
    except (AssetError,OSError):
        return _result("preparation_failed",reason="asset_cache_integrity_failure")


def prepare_assets(state_fd, *, offline=False, fetch=None):
    """One caller may request the fixed bundle; failure leaves the broader IEH first-use marker intact."""
    cached=cached_status(state_fd)
    if cached["status"]!="not_attempted":
        return cached
    if offline:
        return _result("skipped_offline")
    fetch=_fetch if fetch is None else fetch
    staging=".ieh-anime-denoise-"+secrets.token_hex(16)
    bundle=model=None
    started=published=False
    attempts=0
    expires=time.monotonic()+BUDGET_SECONDS
    try:
        os.mkdir(staging,0o700,dir_fd=state_fd)
        started=True
        bundle=os.open(staging,DIR_FLAGS,dir_fd=state_fd)
        os.mkdir("models",0o700,dir_fd=bundle)
        model=os.open("models",DIR_FLAGS,dir_fd=bundle)
        for asset in ASSETS:
            remaining=expires-time.monotonic()
            if remaining<=0:
                raise AssetError("asset_time_budget")
            parent,n=(model,WEIGHT) if asset.id=="model" else (bundle,asset.path)
            fd=os.open(n,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=parent)
            with os.fdopen(fd,"wb") as output:
                attempts+=1
                fetch(asset,output,remaining)
                output.flush()
                os.fsync(output.fileno())
            _check_file(parent,n,asset)
        _verify_dir(bundle)
        os.fsync(model)
        os.fsync(bundle)
        published=_publish(state_fd,staging)
        if published:
            os.fsync(state_fd)
        return _result("assets_verified",attempts)
    except (AssetError,OSError,RuntimeError) as e:
        return _result("preparation_failed",attempts,getattr(e,"code","asset_cache_unavailable"))
    finally:
        if started and not published:
            _clean(state_fd,staging,bundle,model)
        if model is not None:
            os.close(model)
        if bundle is not None:
            os.close(bundle)


if __name__=="__main__":
    raise SystemExit(_worker(sys.argv[1:]))
