"""Use only an explicit offline simulated witness with a guarded Training ledger."""
from __future__ import annotations

import argparse
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import ieh_training_contribution as gate
import ieh_training_guarded_ledger as guard
import ieh_training_ledger_policy as policy
from ieh_support import IEHError, canonical, read


class Parser(argparse.ArgumentParser):
    def error(self,_reason):
        self.exit(2,"ieh-training-guarded-ledger: invalid arguments; see --help\n")


def main(argv=None):
    p = Parser(prog="ieh-training-guarded-ledger",description=__doc__,allow_abbrev=False)
    actions = p.add_subparsers(dest="action",required=True,parser_class=Parser)
    for action in ("init","policy-draft","witness-advance","sync","consume","status"):
        a = actions.add_parser(action)
        a.add_argument("--state",required=True,type=Path)
        a.add_argument("--witness",required=True,type=Path)
        if action == "init":
            a.add_argument("--authority",required=True,type=Path)
            a.add_argument("--simulate-authority-boundary",action="store_true")
        elif action == "policy-draft":
            a.add_argument("--audience",choices=gate.AUDIENCES)
        elif action == "witness-advance":
            a.add_argument("--signed-policy",required=True,type=Path)
        elif action == "consume":
            a.add_argument("--artifact",required=True,type=Path)
    z = p.parse_args(argv)
    pair = z.state,z.witness
    try:
        if z.action == "init":
            out = guard.init(*pair,z.authority,simulate=z.simulate_authority_boundary)
        elif z.action == "policy-draft":
            out = guard.policy_draft(*pair,z.audience)
        elif z.action == "witness-advance":
            out = guard.advance(*pair,read(z.signed_policy,policy.LIMIT,"ledger_policy_invalid",private=True))
        elif z.action == "sync":
            out = guard.sync(*pair)
        elif z.action == "consume":
            out = guard.consume(*pair,read(z.artifact,gate.MAX_ARTIFACT,"contribution_artifact_invalid"))
        else:
            out = guard.status(*pair)
        sys.stdout.buffer.write(canonical(out)+b"\n")
        return 0
    except (IEHError,OSError,sqlite3.Error,ValueError,RuntimeError,TypeError,KeyError) as exc:
        reason = exc.code if isinstance(exc,IEHError) else "guarded_local_verification_failed"
        sys.stdout.buffer.write(canonical({"status":"rejected","reason":reason,**gate.NO_EFFECT})+b"\n")
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
