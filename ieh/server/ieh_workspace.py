"""Start or open IEH's exact active local Goal; never start or wake a worker."""
from __future__ import annotations

import argparse
from contextlib import suppress
from pathlib import Path
import os
import subprocess
import sys
import time

if __name__ == "__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))

from ieh_frontend import Sources, _ERROR, _SHA, _goal_data, _matches, _readonly_dir
from ieh_parent6_continue import saved_goal
from ieh_parent6_external_status import _project_for
from ieh_support import IEHError, loads

ROOT = Path(__file__).resolve().parents[1]
_EXTERNAL = "ieh.parent6-external-cli/v1"
_BASE_ENV = ("HOME","PATH","LANG","LC_ALL","LC_CTYPE","TMPDIR","XDG_CONFIG_HOME")
_DESKTOP_ENV = ("DISPLAY","WAYLAND_DISPLAY","XDG_RUNTIME_DIR","XDG_DATA_DIRS",
                "XDG_CURRENT_DESKTOP","XDG_SESSION_TYPE","DBUS_SESSION_BUS_ADDRESS","XAUTHORITY")
_MESSAGES = {
    "scope": "目标或外置项目范围待确认；没有打开浏览器。",
    "rules": "任务验收规则尚未冻结；没有打开浏览器。",
    "active": "当前目标不在外置 ACTIVE 状态；没有打开浏览器。",
    "setup": "外置目标启动没有得到确切确认；没有打开浏览器。",
    "launch": "看板没有打开。可用显式 --snapshot 或检查本机环境。",
}


def _fail(code):
    print(_MESSAGES[code],file=sys.stderr)
    return 4


def _env(names):
    # Do not convey parent keys, worker environment, API tokens or Python
    # settings to a product child. Caller chooses GUI via standard desktop.
    return {k:os.environ[k] for k in names if k in os.environ}


def _select(path, expected):
    anchor = _readonly_dir(path)
    goal, _ = saved_goal()
    if (not _matches(_SHA,goal) or expected not in (None,goal)
            or _readonly_dir(path) != anchor):
        raise ValueError("scope")
    project = _project_for(path,goal)
    if not _matches(_SHA,project):
        raise ValueError("scope")
    return goal,project


def _setup(opts, fd, scope):
    args = [sys.executable,"-I","-B",str(ROOT/"server/ieh_workspace_setup.py"),"--state",str(opts.state),
            "--parent-key-fd",str(fd),"--expect-goal",scope[0],"--expect-project",scope[1]]
    if opts.rules is not None:
        args += ["--rules",str(opts.rules)]
    result = subprocess.run(args, env=_env(_BASE_ENV), stdin=subprocess.DEVNULL,
                            capture_output=True, check=False, timeout=20,
                            pass_fds=(fd,), close_fds=True)
    try:
        got = loads(result.stdout,4096,"unconfirmed_workspace_setup")
    except (IEHError, ValueError, TypeError):
        return "setup",None
    if (result.returncode!=0 or got.get("schema")!=_EXTERNAL or got.get("source")!="external_pull"
            or (got.get("goal_id"),got.get("project_id"))!=scope):
        return "setup",None
    if got.get("status")=="pending_owner_rules":
        return "rules",None
    if got.get("status")!="setup_ready" or not _matches(_SHA,got.get("rules_sha256")):
        return "setup",None
    if got.get("goal_status")!="ACTIVE":
        return "active",None
    return None,got["rules_sha256"]


def _frontend(opts, scope):
    # Repeat exact ACTIVE proof within the new read process before binding a
    # listener or requesting the browser. No descriptors other than standard IO.
    args = [str(ROOT/"bin/ieh-frontend"),"--state",str(opts.state),
            "--goal-id",scope[0],"--project-id",scope[1],"--require-active"]
    for field in ("conversation_binding","plan_state","plan_id","training_state","training_scope_id",
                  "training_auto_state","training_auto_scope_id","continuity_plan","continuity_plan_sha256",
                  "review_scope_sha256","port"):
        value = getattr(opts,field)
        if value is not None:
            args += ["--"+field.replace("_","-"),str(value)]
    for flag in ("no_open","snapshot","watch"):
        if getattr(opts,flag):
            args.append("--"+flag.replace("_","-"))
    try:
        # Replace the CLI process so Ctrl+C/SIGTERM targets the actual viewer
        # yet cannot leave its listener as an orphan. Fail closed if this
        # Linux host cannot enumerate and drop inherited descriptors.
        for name in os.listdir("/proc/self/fd"):
            if name.isdecimal() and (fd := int(name)) >= 3:
                with suppress(OSError):
                    os.set_inheritable(fd,False)
        with open(os.devnull,"rb") as none:
            os.dup2(none.fileno(),0)
        os.execve(args[0],args,_env(_BASE_ENV+_DESKTOP_ENV))
    except OSError:
        return _fail("launch")
    raise RuntimeError("unexpected frontend exec return")


def _parser():
    p = argparse.ArgumentParser(prog="ieh-workspace",allow_abbrev=False,
                                description="IEH 外置本机工作台。只在明确的 start 或 open 请求中打开，不派工。")
    actions = p.add_subparsers(dest="action",required=True)
    for action, summary in (("start","用当前保存 Goal 真实启动本机外置状态，再打开工作台"),
                            ("open","只读打开已经 ACTIVE 的本机工作台")):
        c = actions.add_parser(action,help=summary,description=summary,allow_abbrev=False)
        c.add_argument("--state",required=True,type=Path,help="现有、自有 0700 私有外置状态目录")
        c.add_argument("--expect-goal",help="可选：严格要求当前本机 Goal 与这个 SHA-256 相符")
        if action=="start":
            c.add_argument("--parent-key-fd",required=True,type=int,help="该外置状态已授权父能力的只读 FD，不传给前端")
            c.add_argument("--rules",type=Path,help="私有且冻结的公开任务规则；规则没有就不打开")
        for flag, typ in (("conversation-binding",Path),("plan-state",Path),("plan-id",str),
                          ("training-state",Path),("training-scope-id",str),("training-auto-state",Path),
                          ("training-auto-scope-id",str),("continuity-plan",Path),
                          ("continuity-plan-sha256",str),("review-scope-sha256",str),("port",int)):
            c.add_argument("--"+flag,type=typ)
        surface = c.add_mutually_exclusive_group()
        surface.add_argument("--snapshot",action="store_true",help="只输出一次安全快照，不调用浏览器")
        surface.add_argument("--watch",action="store_true",help="在终端每秒读取，不调用浏览器")
        surface.add_argument("--no-open",action="store_true",help="仅启动回环看板，打印私有链接")
    return p


def main(argv=None):
    parser = _parser()
    opts = parser.parse_args(argv)
    fd = getattr(opts,"parent_key_fd",None)
    if fd is not None and fd < 3:
        parser.error("父能力必须用单独的文件描述符（>=3）")
    try:
        if (opts.port is not None and not 0<=opts.port<=65535
                or opts.expect_goal is not None and not _matches(_SHA,opts.expect_goal)
                or (opts.plan_state is None)!=(opts.plan_id is None)
                or (opts.training_state is None)!=(opts.training_scope_id is None)
                or (opts.training_auto_state is None)!=(opts.training_auto_scope_id is None)
                or (opts.continuity_plan is None)!=(opts.continuity_plan_sha256 is None)
                or (opts.review_scope_sha256 is not None and not _matches(_SHA,opts.review_scope_sha256))):
            return _fail("scope")
        try:
            scope = _select(opts.state,opts.expect_goal)
        except _ERROR:
            return _fail("scope")
        rules = None
        if opts.action=="start":
            try:
                blocked,rules = _setup(opts,fd,scope)
            except (_ERROR + (subprocess.TimeoutExpired,)):
                return _fail("setup")
            if blocked is not None:
                return _fail(blocked)
        src = Sources(opts.state,scope[0],scope[1])
        view,_,_ = _goal_data(src,time.time_ns()//1_000_000)
        if not view:
            return _fail("scope")
        if view.get("status")!="ACTIVE":
            return _fail("active")
        if not _matches(_SHA,view.get("rules_sha256")):
            return _fail("rules")
        if rules is not None and rules != view["rules_sha256"]:
            return _fail("setup")
    finally:
        if fd is not None:
            with suppress(OSError):
                os.close(fd)
    return _frontend(opts,scope)


if __name__=="__main__":
    raise SystemExit(main())
