"""Approved local text backend. Recognizes one installed profile and no user-defined actions."""
from __future__ import annotations
from pathlib import Path
import os
import secrets
import stat
from ieh_support import IEHError, canonical, exact, loads, read, sha

PROFILE_NAME="ieh-owned-text-backend.json"
PROFILE_PATH=Path(__file__).resolve().parent.parent / "config" / PROFILE_NAME
BACKEND="owned-local-text"
ARTIFACT="summary.md"
PROFILE={"schema":"ieh.owned-text-executor-registration/v1","enabled":True,
         "backend":BACKEND,"action":"render-structured-brief-v1",
         "artifact":ARTIFACT,"scope":"explicit-private-local-fixture-only"}
SECTIONS={
    "## Verification":(1,"- Summary reviewed against the approved input facts."),
    "## Handoff":(2,"- Keep this brief with the approved Goal result."),
    "## Next steps":(4,"- Review the recorded facts before further action."),
}


def need(ok,why):
    if not ok:raise IEHError(why)


def registration():
    raw=read(PROFILE_PATH,4096,"owned_text_backend_registration_unavailable",private=True)
    data=loads(raw,4096,"owned_text_backend_registration_unavailable")
    need(data==PROFILE,"owned_text_backend_capability_not_approved")
    return sha(canonical(data))


def select_backend(explicit):
    if explicit is None:
        if PROFILE_PATH.exists() or PROFILE_PATH.is_symlink():
            return BACKEND,registration()
        return "official",None
    if explicit==BACKEND:
        return BACKEND,registration()
    return explicit,None


def clean(v,limit):
    return (type(v) is str and 0<len(v)<limit and v==v.strip() and
        not any(ord(x)<32 or ord(x)==127 for x in v) and not any(s in v for s in SECTIONS))


def context(spec):
    x=loads(spec["context"].encode("utf-8"),12000,"owned_text_structured_facts_required")
    need(exact(x,"title","facts") and clean(x["title"],120) and type(x["facts"]) is list and
         1<=len(x["facts"])<=8 and all(clean(v,500) for v in x["facts"]),
         "owned_text_only_approved_title_and_facts")
    return x


def render(spec,mask):
    need(type(mask) is int and 0<=mask<8,"owned_text_step_outside_renderer")
    c=context(spec)
    lines=["# "+c["title"],"", "## Summary", *["- "+v for v in c["facts"]]]
    for section,(bit,explanation) in SECTIONS.items():
        if mask&bit:
            lines.extend(("",section,explanation))
    return {ARTIFACT:"\n".join(lines)+"\n"}


def accept_spec(spec):
    need(spec["artifacts"]==[ARTIFACT] and spec["holdout"]==[] and 1<=len(spec["checks"])<=8,
         "owned_text_only_fixed_artifact_and_supported_checks")
    baseline=render(spec,0)[ARTIFACT]
    for c in spec["checks"]:
        need(c["kind"]=="text-contains" and c["artifact"]==ARTIFACT and
             (c["value"] in SECTIONS or c["value"] in baseline),"owned_text_check_outside_approved_renderer")


def next_mask(spec,mask,feedback):
    # Receives the independent witness's failure IDs, not instructions in task prose.
    failures=set(feedback["failed"])
    bits=[SECTIONS[c["value"]][0] for c in spec["checks"] if c["id"] in failures and c["value"] in SECTIONS]
    for b in bits:
        if not mask&b:
            return mask|b
    raise IEHError("owned_text_unresolved_check_no_reexecution")


def install_verified(st, artifact, expected):
    need(type(artifact) is str and sha(artifact.encode("utf-8"))==expected,
         "owned_text_committed_artifact_digest_mismatch")
    raw=artifact.encode("utf-8")
    rootfd=os.open(st.root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    tmp=None
    def exact_existing():
        try: fd=os.open(ARTIFACT,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK,dir_fd=rootfd)
        except FileNotFoundError:return False
        except OSError:raise IEHError("owned_text_output_not_safe") from None
        with os.fdopen(fd,"rb") as f:
            s=os.fstat(f.fileno())
            need(stat.S_ISREG(s.st_mode) and s.st_uid==os.geteuid() and
                 s.st_mode&0o077==0 and s.st_nlink==1 and s.st_size==len(raw) and
                 f.read(len(raw)+1)==raw,"owned_text_existing_output_conflict_never_overwrite")
        return True
    try:
        if not exact_existing():
            tmp=".ieh-owned-artifact-"+secrets.token_hex(12)
            fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=rootfd)
            with os.fdopen(fd,"wb") as f:f.write(raw);f.flush();os.fsync(f.fileno())
            try:os.link(tmp,ARTIFACT,src_dir_fd=rootfd,dst_dir_fd=rootfd,follow_symlinks=False)
            except FileExistsError:
                need(exact_existing(),"owned_text_existing_output_conflict_never_overwrite")
            os.unlink(tmp,dir_fd=rootfd);tmp=None
            os.fsync(rootfd)
        return {"name":ARTIFACT,"sha256":expected,"bytes":len(raw),"materialized_local":True}
    finally:
        if tmp is not None:
            try:os.unlink(tmp,dir_fd=rootfd)
            except FileNotFoundError:pass
        os.close(rootfd)
