"""Run IEH dashboard QA in a new Linux network namespace with only lo up."""
import argparse
import fcntl
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
PY = sys.executable
NETNS = "/proc/self/ns/net"


def isolated(expected):
    if os.readlink(NETNS) == expected:
        raise RuntimeError("QA requires a new network namespace")
    devices = {line.split(":",1)[0].strip() for line in Path("/proc/net/dev").read_text().splitlines() if ":" in line}
    if devices != {"lo"}:
        raise RuntimeError("QA network namespace must contain only loopback")
    # Linux SIOCGIFFLAGS/SIOCSIFFLAGS; unlike ip(8), doesn't depend on NETLINK
    # being available. These change lo in the verified new namespace ONLY.
    with socket.socket() as loopback:
        request = fcntl.ioctl(loopback,0x8913,struct.pack("16sh14x",b"lo",0))
        flags = struct.unpack("16sh14x",request)[1]
        if not flags & 1:
            fcntl.ioctl(loopback,0x8914,struct.pack("16sh14x",b"lo",flags|1))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--node",default=shutil.which("node"),help="local Node executable")
    p.add_argument("--slicer",default="/opt/slicer/5.12.4/Slicer")
    p.add_argument("--screenshot",help="optional fresh output path for the anonymous real-browser preview")
    p.add_argument("--skip-browser",action="store_true")
    p.add_argument("--training-auto",action="store_true",help="test actual isolated Training runner and read-only view")
    p.add_argument("--goal-continuity",action="store_true",help="test the actual same-Goal scheduler and external worker view")
    p.add_argument("--workflow-review",action="store_true",help="test the read-only review with true anonymous scoped parent evidence")
    args = p.parse_args()
    if args.workflow_review and (args.goal_continuity or args.training_auto):
        p.error("workflow review uses its own anonymous browser fixture")
    if not args.node:
        p.error("--node points to an already installed Node executable")
    outer = os.environ.get("IEH_QA_OUTER_NETNS")
    if outer is None:
        clean = {"PATH":"/usr/bin:/bin","LANG":"C.UTF-8",
                 "IEH_QA_OUTER_NETNS":os.readlink(NETNS)}
        return subprocess.call(["unshare","-Urn",PY,"-I","-B",__file__,"--node",args.node,*sys.argv[1:]],
                               cwd=ROOT,env=clean)
    isolated(outer)
    commands = [[PY,"-I","-B","tests/test_ieh_frontend_dashboard.py","-v"],
                [PY,"-I","-B","tests/test_ieh_workspace.py","-v"],
                [PY,"-I","-B","tests/test_ieh_mode_progress_view.py","-v"],
                [PY,"-I","-B","tests/test_ieh_seat_checkpoint_view.py","-v"],
                [PY,"-I","-B","tests/test_ieh_frontend_plan_history.py","-v"],
                [args.node,"--test","ui/tests/wire.cjs","ui/tests/turn-model-wire.cjs","ui/tests/seat-checkpoint-wire.cjs"]]
    if args.training_auto:
        commands.append([PY,"-I","-B","tests/test_ieh_frontend_training_auto.py","-v"])
    if args.goal_continuity:
        commands.append([PY,"-I","-B","tests/test_ieh_continuity_workbench.py","-v"])
    if args.workflow_review:
        commands.append([PY,"-I","-B","tests/test_ieh_workflow_review_view.py","-v"])
    if not args.skip_browser:
        script=("frontend_workflow_review_browser.py" if args.workflow_review else
                "frontend_continuity_browser.py" if args.goal_continuity else "frontend_browser_e2e.py")
        browser=[PY,"-I","-B","ui/tests/"+script,"--slicer",args.slicer]
        if args.training_auto:
            browser.append("--training-auto")
        if args.screenshot:
            browser += ["--screenshot",str(Path(args.screenshot).absolute())]
        commands.append(browser)
    for cmd in commands:
        status=subprocess.call(cmd,cwd=ROOT)
        if status:
            return status
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
