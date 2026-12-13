"""Export an inert receipt or review using a separately trusted local policy, without writing state."""
from __future__ import annotations
import argparse
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import ieh_training_contribution as gate
from ieh_modes import ModeError
from ieh_support import IEHError,canonical


class Parser(argparse.ArgumentParser):
    def error(self,_reason):
        self.exit(2,"ieh-training-contribution: invalid arguments; see --help\n")


def main(argv=None):
    a=Parser(prog="ieh-training-contribution",description=__doc__,allow_abbrev=False)
    sub=a.add_subparsers(dest="action",required=True,parser_class=Parser)
    for n in ("anchor","export"):
        m=sub.add_parser(n)
        m.add_argument("--profile",choices=gate.KINDS,required=True)
        m.add_argument("--state",type=Path,required=True)
        m.add_argument("candidate_sha256")
    policy=sub.add_parser("policy-template")
    policy.add_argument("--audience",choices=gate.AUDIENCES,default="local")
    check=sub.add_parser("review")
    check.add_argument("--policy",type=Path,required=True)
    check.add_argument("--artifact",type=Path,required=True)
    v=a.parse_args(argv)
    try:
        if v.action=="anchor":
            out=gate.anchor(v.profile,v.state,v.candidate_sha256)
        elif v.action=="export":
            out=gate.export(v.profile,v.state,v.candidate_sha256)
        elif v.action=="review":
            out=gate.review(v.artifact,v.policy)
        else:
            out=gate.policy_template(v.audience)
        sys.stdout.buffer.write(canonical(out)+b"\n")
        return 0
    except (IEHError,ModeError,OSError,ValueError,RuntimeError,TypeError,KeyError) as exc:
        reason=exc.code if isinstance(exc,IEHError) else "contribution_local_verification_failed"
        sys.stdout.buffer.write(canonical({"verdict":"rejected","reason":reason,**gate.NO_EFFECT})+b"\n")
        return 4


if __name__=="__main__":
    raise SystemExit(main())
