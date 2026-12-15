"""Local IEH operator entrance. No host agent, account, or remote task creation."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

# Python's isolated mode intentionally omits the script directory. Add only this
# installed server package, never the working directory or a candidate folder.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ieh_goal import evidence, hosted_supervisor, leased_worker, run_goal
from ieh_modes import ModeError, State
from ieh_support import EDGE_IDS, IEHError, ROOT, TRACKS, canonical, settings


class Parser(argparse.ArgumentParser):
    def error(self, _reason):
        self.exit(2, "ieh: invalid arguments; see --help\n"
                     "快速入口 / Quick help: ieh help plan | ieh-help quick | ieh-help manual\n")


def _parser():
    p = Parser(prog="ieh", description=__doc__, allow_abbrev=False)
    p.add_argument("--config", type=Path, default=os.getenv("IEH_CONFIG"))
    p.add_argument("--state", type=Path, default=os.getenv("IEH_STATE"))
    sub = p.add_subparsers(dest="action", required=True)
    from ieh_help import TOPIC_KEYS, add_help_navigation_arguments
    help_page = sub.add_parser("help", help="Read-only local help / 只读本机帮助", allow_abbrev=False)
    help_page.add_argument("topic", choices=TOPIC_KEYS, nargs="?", help="optional help topic / 可选帮助专题")
    add_help_navigation_arguments(help_page)
    init = sub.add_parser("init", help="Prepare root → 6 → 1–5; no native startup without a verified host",
                          allow_abbrev=False,
                          description="New state requests gpt-6.3-astra / persistent by default for all six "
                                      "seats. A bare rerun keeps the saved selection. A different request "
                                      "never overwrites it. Roles are presets, not verified assignments. "
                                      "0 is Dot Chat for read-only progress, not a workstation.",
                          epilog="See docs/ieh-init-parent6.zh-CN.md.")
    init.add_argument("--model", help="Requires --effort. The pair overrides a private configuration.")
    init.add_argument("--effort", help="Override the requested effort, e.g. --effort ultra. Without --model, "
                                      "use the model from the complete private configuration or, if absent, "
                                      "the default.")
    from ieh_goal_loop import parser as loop_parser
    loop_parser(sub)
    from ieh_update import parser as update_parser
    update_parser(sub)
    from ieh_provider_client import parser as provider_parser
    provider_parser(sub)
    sub.add_parser("status")
    start = sub.add_parser("goal-start")
    start.add_argument("track", choices=TRACKS)
    start.add_argument("--seconds", type=int)
    start.add_argument("--checks", type=int, help="Optional owner-selected turn count; no default count limit")
    start.add_argument("--pending", action="store_true", help="Persist only; do not start a local runner")
    advance = sub.add_parser("goal-run")
    advance.add_argument("--one-turn", action="store_true", help="Diagnostic step to verify restart recovery")
    sub.add_parser("goal-pause")
    resume = sub.add_parser("goal-resume")
    resume.add_argument("--state-only", action="store_true")
    sub.add_parser("goal-cancel")
    sub.add_parser("goal-evidence")
    gate = sub.add_parser("goal-wait", help="Set or clear a local pending user input/approval gate")
    gate.add_argument("kind", choices=("input", "approval", "clear"))
    worker = sub.add_parser("_goal-worker", help=argparse.SUPPRESS)
    worker.add_argument("generation")
    worker.add_argument("epoch", type=int)
    worker.add_argument("lease_fd", type=int)
    worker.add_argument("stage", type=int)
    worker.add_argument("attempt", type=int)
    worker.add_argument("--host-id")
    worker.add_argument("--host-lease", type=int)
    worker.add_argument("--host-start", type=int)
    worker.add_argument("--turn-request")
    hosted = sub.add_parser("_goal-hosted", help=argparse.SUPPRESS)
    hosted.add_argument("generation")
    hosted.add_argument("grant_id")
    hosted.add_argument("lease_fd", type=int)
    hosted.add_argument("start", type=int)
    arm = sub.add_parser("host-arm", help="Explicitly grant a finite local wake scope; starts nothing")
    arm.add_argument("--seconds", type=int, required=True)
    arm.add_argument("--starts", type=int, required=True)
    host = sub.add_parser("host-run", help="Serve selected Goal in a bounded foreground process")
    host.add_argument("--once", action="store_true", help="One eligible start, never a polling loop")
    sub.add_parser("host-revoke")
    sub.add_parser("host-status")
    sub.add_parser("host-dry-run")
    sub.add_parser("host-evidence")
    turn_plan = sub.add_parser("turn-plan", help="Read-only capability preview; no host work is started")
    turn_plan.add_argument("route", choices=("local-fixture","codex-app-server","dot-native","work-task"))
    turn_request = sub.add_parser("turn-request", help="Operator grants only one bounded local fixture turn")
    turn_request.add_argument("--seconds", type=int, required=True)
    dispatch = sub.add_parser("turn-dispatch", help="Consume the exact one-time local request")
    dispatch.add_argument("request_id")
    sub.add_parser("turn-status")
    sub.add_parser("turn-revoke")
    reg = sub.add_parser("edge-register", help="Operator only: freeze the approved baseline of one public owner scope")
    reg.add_argument("task", choices=EDGE_IDS)
    reg.add_argument("--checkout", type=Path, required=True)
    reg.add_argument("--baseline", required=True)
    admit = sub.add_parser("edge-admit", help="Operator only: freeze actual approved candidate contribution")
    admit.add_argument("task", choices=EDGE_IDS)
    admit.add_argument("--candidate", required=True)
    scope = sub.add_parser("edge-status")
    scope.add_argument("task", choices=EDGE_IDS)
    plan = sub.add_parser("plan")
    plan.add_argument("track", choices=TRACKS)
    probe = sub.add_parser("probe")
    t = sub.add_parser("training-start")
    t.add_argument("--attempts", type=int)
    t.add_argument("--seconds", type=int)
    sub.add_parser("training-stop")
    sub.add_parser("training-cancel")
    take = sub.add_parser("training-submit")
    take.add_argument("candidate_sha256")
    robot = sub.add_parser("robot-simulate")
    robot.add_argument("candidate_sha256", nargs="?")
    sub.add_parser("system-prompt", help="Read the bundled IEH instructions verbatim / 只读导出 IEH 系统提示词",
                   allow_abbrev=False)
    sub.add_parser("mcp-stdio")
    return p


def _state(args):
    if args.state is None:
        raise IEHError("state_not_configured")
    if args.action == "goal-loop" and args.operation != "start":
        try:
            return State(args.state, create=False)
        except ModeError as exc:
            raise IEHError("loop_original_state_volume_unavailable") from exc
    return State(args.state)


def execute(args):
    if args.action == "init":
        from ieh_parent6_topology import initialize
        return initialize(args.state, config=args.config, model=args.model, effort=args.effort)
    cfg = settings(args.config)
    if args.action in ("plan", "probe"):
        from ieh_plan import make_plan, probe
        return make_plan(cfg, args.track) if args.action == "plan" else probe(cfg)
    if args.action == "mcp-stdio":
        from ieh_mcp import serve
        serve(args.state, cfg)
        return None
    state = _state(args)
    if args.action == "goal-provider":
        from ieh_provider_client import execute as provider_execute
        return provider_execute(state, args)
    if args.action == "goal-loop":
        from ieh_goal_loop import execute as loop_execute
        return loop_execute(state, args)
    if args.action == "turn-plan":
        from ieh_turn_dispatch import preview
        return preview(state, args.route)
    if args.action == "turn-status":
        return state.turn_status()
    if args.action == "turn-request":
        return state.turn_arm(args.seconds)
    if args.action == "turn-revoke":
        return state.turn_revoke()
    if args.action == "turn-dispatch":
        from ieh_turn_dispatch import dispatch
        return dispatch(state, args.request_id)
    if args.action == "edge-register":
        from ieh_edge import register
        return register(state, args.task, args.checkout, args.baseline)
    if args.action == "edge-admit":
        from ieh_edge import admit
        return admit(state, args.task, args.candidate)
    if args.action == "edge-status":
        from ieh_edge import edge_status
        return edge_status(state, args.task)
    if args.action == "status":
        return state.status()
    if args.action == "goal-start":
        view = state.create_goal(args.track, args.checks, cfg["goal_seconds"] if args.seconds is None else args.seconds)
        return view if args.pending else run_goal(state)
    if args.action == "goal-run":
        return run_goal(state, one_turn=args.one_turn)
    if args.action == "goal-evidence":
        return evidence(state)
    if args.action == "goal-wait":
        return state.goal_wait(args.kind)
    if args.action == "_goal-worker":
        return leased_worker(state, args.generation, args.epoch, args.lease_fd, args.stage, args.attempt,
                             args.host_id, args.host_lease, args.host_start, args.turn_request)
    if args.action == "_goal-hosted":
        return hosted_supervisor(state, args.generation, args.grant_id, args.lease_fd, args.start)
    if args.action.startswith("host-"):
        from ieh_host import dry_run, host_evidence, run_host
        if args.action == "host-arm":
            return state.host_arm(args.seconds, args.starts)
        if args.action == "host-status":
            return state.host_status()
        if args.action == "host-revoke":
            return state.host_revoke()
        if args.action == "host-dry-run":
            return dry_run(state)
        if args.action == "host-evidence":
            return host_evidence(state)
        return run_host(state, once=args.once)
    if args.action.startswith("goal-"):
        kind = args.action.removeprefix("goal-")
        view = state.goal_control(kind)
        return run_goal(state) if kind == "resume" and not args.state_only else view
    if (args.action.startswith("training-") or args.action == "robot-simulate") and not (
        ROOT / "server" / "ieh_training.py"
    ).is_file():
        raise IEHError("training_not_in_goal_release")
    if args.action == "training-start":
        return state.start_training(cfg["training_max_attempts"] if args.attempts is None else args.attempts,
                                    cfg["training_seconds"] if args.seconds is None else args.seconds)
    if args.action == "training-stop" or args.action == "training-cancel":
        return state.stop_training(cancel=args.action == "training-cancel")
    if args.action in ("training-submit", "robot-simulate"):
        if args.action == "training-submit":
            from ieh_training import submit
            return submit(state, cfg, args.candidate_sha256)
        raise IEHError("robot_not_in_goal_release")
    raise IEHError("unknown_operation")


def main(argv=None):
    a = _parser().parse_args(argv)
    old = os.umask(0o077)
    try:
        if a.action == "update":
            from ieh_update import report
            result, code = report(a)
            sys.stdout.buffer.write(canonical(result) + b"\n")
            return code
        if a.action == "system-prompt":
            # Raw bytes only. Never send an error JSON object to a prompt consumer.
            from ieh_system_prompt import system_prompt_bytes
            try:
                sys.stdout.buffer.write(system_prompt_bytes())
            except (IEHError, OSError):
                print("ieh: system_prompt_unavailable", file=sys.stderr)
                return 4
            return 0
        if a.action == "help":
            from ieh_help import emit
            return emit("help", config=a.config, lang=a.lang, topic=a.topic, as_json=a.json)
        result = execute(a)
        if result is not None:
            sys.stdout.buffer.write(canonical(result) + b"\n")
        if a.action == "init" and result.get("status") == "blocked":
            return 4
        if a.action == "goal-provider" and result.get("status") in {"unconfirmed", "blocked"}:
            return 4
        if a.action == "turn-dispatch" and result.get("status") != "checkpoint_written":
            return 4
        if a.action in {"goal-run", "goal-start", "goal-resume", "robot-simulate"} and result and (
            result.get("status") in {"blocked", "expired", "budget_limited", "local_work_pending"}
        ):
            return 4
        return 0
    except IEHError as exc:
        sys.stdout.buffer.write(canonical({"status": "blocked", "reason": exc.code}) + b"\n")
        return 4
    except (ModeError, OSError, ValueError, RuntimeError):
        sys.stdout.buffer.write(b'{"status":"blocked","reason":"local_mode_or_environment_unavailable"}\n')
        return 4
    finally:
        os.umask(old)


if __name__ == "__main__":
    raise SystemExit(main())
