"""Owner-initiated, local-only signed intake for the fixed IEH card-grid fixture."""
from __future__ import annotations
import argparse
import os
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import ieh_training_grid_intake as grid
from ieh_modes import ModeError
from ieh_support import IEHError,canonical,loads,read


def main(argv=None):
    p=argparse.ArgumentParser(prog="ieh-training-grid-intake",description=__doc__,allow_abbrev=False)
    sub=p.add_subparsers(dest="action",required=True)
    sub.add_parser("source-card")
    sub.add_parser("sample")
    a=sub.add_parser("authority-init")
    a.add_argument("directory",type=Path)
    for name in ("trust-local","start","stop","status","receive","staged","export"):
        k=sub.add_parser(name)
        k.add_argument("--state",type=Path,required=True)
        if name=="start":
            k.add_argument("--attempts",type=int,default=4)
            k.add_argument("--seconds",type=int,default=180)
        if name=="trust-local":
            k.add_argument("--public-record",required=True,type=Path)
        if name=="receive":
            k.add_argument("--envelope",required=True,type=Path)
        if name in ("staged","export"):
            k.add_argument("candidate_sha256")
    s=sub.add_parser("sign")
    s.add_argument("--authority",type=Path,required=True)
    s.add_argument("--receiver",required=True)
    s.add_argument("--candidate",type=Path,required=True)
    a=p.parse_args(argv)
    mask=os.umask(0o077)
    try:
        if a.action=="source-card": result=grid.source_card()
        elif a.action=="sample": result=grid.sample()
        elif a.action=="authority-init": result=grid.authority_init(a.directory)
        elif a.action=="trust-local": result=grid.trust_local(a.state,a.public_record)
        elif a.action=="start": result=grid.start(a.state,a.attempts,a.seconds)
        elif a.action=="stop": result=grid.stop(a.state)
        elif a.action=="status": result=grid.status(a.state)
        elif a.action=="sign":
            result=grid.sign(a.authority,a.receiver,loads(read(a.candidate,4096,"grid_contribution_invalid"),
                                                         4096,"grid_contribution_invalid"))
        elif a.action=="receive": result=grid.receive(a.state,a.envelope)
        else: result=grid.read_staged(a.state,a.candidate_sha256,a.action=="export")
        sys.stdout.buffer.write(canonical(result)+b"\n")
        return 0
    except (IEHError,ModeError,OSError,ValueError,RuntimeError,TypeError,KeyError) as exc:
        reason=exc.code if isinstance(exc,IEHError) else "grid_local_environment_unavailable"
        sys.stdout.buffer.write(canonical({"status":"rejected","reason":reason,"network_used":False,
                                           "runtime_changed":False,"git_pr_created":False})+b"\n")
        return 4
    finally:
        os.umask(mask)


if __name__=="__main__":
    raise SystemExit(main())
