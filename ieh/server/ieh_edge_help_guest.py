"""Trusted guest witness; runs only after the private-root/no-network handshake."""
import base64
import json
from pathlib import Path
import stat
import subprocess
import sys


def main():
    lab = Path("/work/ieh-help-root")
    (lab / "server").mkdir(parents=True)
    (lab / "config").mkdir()
    (lab / "docs").mkdir()
    (lab / "server" / "ieh_help.py").write_bytes(Path("/work/schema.json").read_bytes())
    (lab / "server" / "ieh_support.py").write_bytes(Path("/work/policy.json").read_bytes())
    sealed = json.loads(Path("/work/holdout.json").read_bytes())
    (lab / "config" / "ieh-default.json").write_bytes(base64.b64decode(sealed["config"], validate=True))
    (lab / "docs" / "ieh-help.zh-CN.md").write_bytes(base64.b64decode(sealed["manual"], validate=True))
    state = lab / "state"
    probe = lab / "bad-config.json"
    probe.write_text('{"not_a_setting":"synthetic-only"}')

    def call(action, *, state_path=None, config_path=None):
        argv = [sys.executable, "-I", "-S", "-B", str(lab / "server" / "ieh_help.py"), "--json"]
        if state_path is not None:
            argv += ["--state", str(state_path)]
        if config_path is not None:
            argv += ["--config", str(config_path)]
        result = subprocess.run(argv + [action], cwd=lab, env={}, input=b"",
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=2)
        if len(result.stdout)>32768:
            raise ValueError
        value = json.loads(result.stdout)
        return result.returncode, value

    help_rc, help_info = call("help")
    status_rc, absent = call("status", state_path=state)
    was_missing = not state.exists()
    bad_rc, bad = call("start", state_path=lab / "refused-state", config_path=probe)
    first_rc, first = call("start", state_path=state)
    second_rc, second = call("start", state_path=state)
    after_rc, after = call("status", state_path=state)
    final_rc, final_help = call("help")
    expected = (help_info, absent, bad, first, second, after, final_help)
    marker = state / "ieh-onboarding.seen-v1"
    evidence = [
        help_rc == final_rc == 0 and help_info["show_guide"] and final_help["show_guide"]
        and "manual_markdown" in help_info,
        status_rc == 0 and absent["status"] == "not_started" and was_missing,
        bad_rc == 4 and bad["status"] == "blocked" and not (lab / "refused-state").exists(),
        first_rc == 0 and first["show_guide"] and first["status"] == "first_use",
        second_rc == after_rc == 0 and second["status"] == after["status"] == "already_started"
        and not second["show_guide"] and not after["show_guide"],
        state.exists() and stat.S_IMODE(state.stat().st_mode) == 0o700 and marker.is_dir()
        and not list(marker.iterdir()) and {x.name for x in state.iterdir()} == {marker.name},
        all(all(x.get(field) is False for field in ("work_started", "model_called", "network_used")) for x in expected),
        all(x["requested"].get("effective_verified") is False for x in expected),
    ]
    sys.stdout.write(json.dumps({"checks": evidence}, sort_keys=True, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
