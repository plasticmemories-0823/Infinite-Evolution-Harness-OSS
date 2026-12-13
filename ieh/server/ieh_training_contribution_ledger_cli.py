"""Explicit local ledger commands. No remote writes, publication, or execution authorization."""
from __future__ import annotations

import argparse
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import ieh_training_contribution as gate
import ieh_training_contribution_ledger as ledger
import ieh_training_ledger_policy as policy
from ieh_support import IEHError, canonical, read


class Parser(argparse.ArgumentParser):
    def error(self,_reason):
        self.exit(2,"ieh-training-contribution-ledger: invalid arguments; see --help\n")


def main(argv=None):
    ap = Parser(prog="ieh-training-contribution-ledger",description=__doc__,allow_abbrev=False)
    commands = ap.add_subparsers(dest="action",required=True,parser_class=Parser)
    ai = commands.add_parser("admin-init")
    ai.add_argument("directory",type=Path)
    sign = commands.add_parser("admin-sign")
    sign.add_argument("--authority",required=True,type=Path)
    sign.add_argument("--policy",required=True,type=Path)
    for action in ("init","policy-draft","policy-apply","consume","status"):
        sub = commands.add_parser(action)
        sub.add_argument("--state",required=True,type=Path)
        if action == "init":
            sub.add_argument("--admin-public",required=True,type=Path)
        elif action == "policy-draft":
            sub.add_argument("--audience",choices=gate.AUDIENCES)
        elif action == "policy-apply":
            sub.add_argument("--signed-policy",required=True,type=Path)
        elif action == "consume":
            sub.add_argument("--artifact",required=True,type=Path)
    a = ap.parse_args(argv)
    try:
        if a.action == "admin-init":
            out = policy.admin_init(a.directory)
        elif a.action == "admin-sign":
            out = policy.admin_sign(a.authority,read(a.policy,policy.LIMIT,"ledger_policy_invalid",private=True))
        elif a.action == "init":
            out = ledger.init(a.state,a.admin_public)
        elif a.action == "policy-draft":
            out = ledger.policy_draft(a.state,a.audience)
        elif a.action == "policy-apply":
            out = ledger.policy_apply(a.state,read(a.signed_policy,policy.LIMIT,"ledger_policy_invalid",private=True))
        elif a.action == "consume":
            out = ledger.consume(a.state,read(a.artifact,gate.MAX_ARTIFACT,"contribution_artifact_invalid"))
        else:
            out = ledger.status(a.state)
        sys.stdout.buffer.write(canonical(out)+b"\n")
        return 0
    except (IEHError, OSError, sqlite3.Error, ValueError, RuntimeError, TypeError, KeyError) as exc:
        reason = exc.code if isinstance(exc,IEHError) else "ledger_local_verification_failed"
        sys.stdout.buffer.write(canonical({"status":"rejected","reason":reason,**gate.NO_EFFECT})+b"\n")
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
