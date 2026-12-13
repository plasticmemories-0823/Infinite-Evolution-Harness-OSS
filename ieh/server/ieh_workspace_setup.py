"""Exact-scope owner setup child for ieh-workspace, never a task dispatcher."""
from __future__ import annotations

import argparse
from pathlib import Path
import os
import sys

if __name__ == "__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))

import ieh_parent6_external as external
from ieh_support import IEHError, canonical, loads


def setup(opts):
    authority=external.parent_secret(opts)
    goal,text,project=external._parent_goal(opts.state)
    external.need((goal,project)==(opts.expect_goal,opts.expect_project),"setup_expected_scope_mismatch")

    def verify():
        external._confirm_current_goal(goal)
        external.need(external._project_identity(opts.state,goal)==project,"setup_expected_scope_changed")

    rules=None
    if opts.rules is not None:
        raw=external.read_file(opts.rules,external.MAX_RULES)
        rules=loads(raw,external.MAX_RULES,"invalid_public_rules_json")
        external.rule_spec(rules,text)
    verify()
    state=external._open(opts.state,create=True)
    verify()
    state.initialize(goal,text,project_id=project,goal_text_sha256=goal,parent_authority=authority,rules=rules)
    checked=external._snap(state,goal,project,authority)
    verify()
    return external.response("setup_ready" if checked.get("rules_sha256") else "pending_owner_rules",
                             goal_id=goal,project_id=project,rules_sha256=checked.get("rules_sha256"),
                             goal_status=checked.get("status"),parent_seat=6,children=list(external.CHILDREN))


def main():
    parser=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    parser.add_argument("--state",type=Path,required=True)
    parser.add_argument("--parent-key-fd",type=int,required=True)
    parser.add_argument("--expect-goal",required=True)
    parser.add_argument("--expect-project",required=True)
    parser.add_argument("--rules",type=Path)
    opts=parser.parse_args()
    before=os.umask(0o077)
    try:
        external.need(external.digest(opts.expect_goal) and external.digest(opts.expect_project),
                      "setup_expected_scope_mismatch")
        out,rc=setup(opts),0
    except (IEHError,OSError,ValueError,RuntimeError,ImportError) as err:
        reason=getattr(err,"code",None)
        if reason is None and isinstance(err,(external.ExternalError,IEHError)):
            reason=str(err)
        if not external.ident(reason):
            reason="exact_local_setup_unconfirmed"
        out,rc=external.response("denied",reason=reason),4
    finally:
        os.umask(before)
    sys.stdout.buffer.write(canonical(out)+b"\n")
    return rc


if __name__=="__main__":
    raise SystemExit(main())
