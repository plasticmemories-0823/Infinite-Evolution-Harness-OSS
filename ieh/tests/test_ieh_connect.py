"""Command-boundary checks in private temporary workspaces, without spawning a host."""
from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

PACKAGE = Path(__file__).resolve().parents[1]
BIN = PACKAGE / "bin/ieh-connect"
sys.path.insert(0, str(PACKAGE / "server"))
import ieh_connect as api


class ConnectCLI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="ieh-connect-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.work = self.root / "private" / "space · 工作区"
        self.env = dict(PATH=os.environ["PATH"], HOME=str(self.root),
                        TMPDIR=str(self.root), PYTHONPATH=str(self.root), LANG="C.UTF-8")

    def launch(self, *words, exe=BIN):
        return subprocess.Popen([exe, *map(str, words)], cwd=self.root, env=self.env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE)

    def check(self, child, code):
        out, err = child.communicate(timeout=25)
        self.assertEqual(err, b"")
        self.assertEqual(child.returncode, code, out[:400])
        self.assertEqual(out.count(b"\n"), 1)
        result = json.loads(out)
        self.assertIs(result["native_host_connected"], False)
        self.assertIs(result["automatic_dispatch"], False)
        self.assertIs(result["task_authorized"], False)
        self.assertIs(result["model_verified"], False)
        self.assertNotIn(str(self.root), json.dumps(result, ensure_ascii=False))
        if code:
            self.assertEqual(result["status"], "error")
            self.assertEqual(result["next_actions"], [])
            self.assertNotIn(b"DO_NOT_ECHO", out)
        return result

    def cli(self, action, *words, code=0, path=None):
        child = self.launch(action, "--workspace", self.work if path is None else path, *words)
        return self.check(child, code)

    def snapshot(self):
        return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns,
                         stat.S_IMODE(p.stat().st_mode), p.read_bytes()) for p in self.work.iterdir()}

    def test_help_and_rejected_arguments_are_json_without_echo(self):
        for args in [("--help",), ("parent", "--help")]:
            self.assertEqual(self.check(self.launch(*args), 0)["status"], "help")
        for args in [(), ("prepare",), ("bad", "--DO_NOT_ECHO"), ("status", "--work", "DO_NOT_ECHO"),
                     ("verify", "--workspace", self.work, "--agent", "DO_NOT_ECHO"),
                     ("parent", "--workspace", self.work, "--agent", "root/x", "--worker", "6=root/x/y"),
                     ("prepare", "--workspace", self.work, "--workspace", self.work),
                     ("join", "--workspace", self.work, "--seat", "0", "--agent", "DO_NOT_ECHO")]:
            self.check(self.launch(*args), 2)
        self.assertFalse(self.work.exists())

    def test_bad_agent_relationships_never_initialize(self):
        for owner in ("root", "/root//x", "root/a/b", "//root/a", "root/..", "root/a.",
                      "root/DO_NOT_ECHO\n", "/usr/bin", "root/" + "x" * 65):
            self.cli("parent", "--agent", owner, code=4)
        for child in ("root/x", "root/y/a", "/root/x/../y", "root/x/a/b", "root/x/", "/etc/passwd"):
            self.cli("join", "--parent", "root/x", "--seat", "1", "--agent", child, code=4)
        for repeated in ("1=root/x/y", "2=/root/x/a"):
            self.cli("parent", "--agent", "/root/x", "--worker", "1=root/x/a",
                     "--worker", repeated, code=4)
        self.assertFalse(self.work.parent.exists())

    def test_absolute_scope_and_controls(self):
        for raw in (".", "/", "//local/root", "relative", "a/b", str(self.work / ".." / "child"),
                    str(self.work) + "\nDO_NOT_ECHO"):
            self.cli("prepare", path=raw, code=4)
        self.assertFalse(self.work.exists())

    def test_first_prepare_is_not_a_host_start(self):
        # -I prevents this working-directory/PYTHONPATH decoy from being imported.
        (self.root / "ieh_connect_ledger.py").write_text("raise RuntimeError('DO_NOT_ECHO')\n")
        launcher = self.root / "launcher"
        launcher.symlink_to(BIN)
        first = self.check(self.launch("prepare", "--workspace", self.work, exe=launcher), 0)
        self.assertEqual(first["status"], "prepared")
        self.assertEqual((first["model"], first["effort"]), ("gpt-6.3-astra", "persistent"))
        self.assertRegex(first["connection_id"], "^[0-9a-f]{64}$")
        self.assertIsNone(first["parent"])
        self.assertFalse(first["parent_ready"])
        self.assertEqual(first["external_verified_count"], 0)
        self.assertEqual(first["pending_seats"], [1, 2, 3, 4, 5])
        self.assertEqual(first["topology"]["root_children"], [6])
        self.assertEqual(first["topology"]["parent6_children"], [1, 2, 3, 4, 5])
        steps = first["next_actions"]
        self.assertEqual(steps[0]["tool"], "collaboration.list_agents")
        self.assertEqual([(x["caller"], x["seat"]) for x in steps if x.get("tool") ==
                          "collaboration.spawn_agent"], [("root", 6)])
        self.assertFalse(steps[1]["allow_downgrade"])
        self.assertEqual(steps[-1]["caller"], 6)
        self.assertEqual(stat.S_IMODE(self.work.stat().st_mode), 0o700)
        frozen = self.snapshot()
        self.assertEqual(set(frozen), {api.CONFIG, api.LOCK})
        self.assertTrue(all(row[2] == 0o600 for row in frozen.values()))
        self.assertEqual(json.loads(frozen[api.CONFIG][-1])["connection_id"], first["connection_id"])
        self.assertEqual(first, self.cli("prepare"))
        self.assertEqual(self.cli("status")["connection_id"], first["connection_id"])
        self.assertEqual(frozen, self.snapshot())

    def test_profile_is_sticky_not_guessed_or_silently_downgraded(self):
        first = self.cli("prepare", "--effort", "ultra")
        self.assertEqual(first["effort"], "ultra")
        before = self.snapshot()
        self.assertEqual(self.cli("prepare"), first)
        self.cli("prepare", "--effort", "persistent", code=4)
        self.assertEqual(self.snapshot(), before)
        other = self.root / "other"
        pair = self.cli("prepare", "--model", "gpt-6.2", "--effort", "high", path=other)
        self.assertEqual(pair, self.cli("prepare", "--model", "gpt-6.2", path=other))
        self.assertNotEqual(pair["connection_id"], first["connection_id"])
        for params in [("--model", "gpt-6.2"), ("--effort", "unknown"),
                       ("--model", "gpt-6.2", "--effort", "persistent"), ("--model", "")]:
            denied = self.root / "bad"
            self.cli("prepare", *params, path=denied, code=4)
            self.assertFalse((denied / api.CONFIG).exists())
            self.assertFalse((denied / api.LOCK).exists())

    def test_status_and_other_verbs_do_not_create_missing_state(self):
        for params in [("status",), ("verify",), ("parent", "--agent", "root/test"),
                       ("join", "--parent", "root/test", "--agent", "root/test/x", "--seat", "1")]:
            self.cli(*params, code=4)
            self.assertFalse(self.work.parent.exists())
        self.work.mkdir(parents=True, mode=0o700)
        self.cli("status", code=4)
        self.assertEqual(list(self.work.iterdir()), [])

    def test_reject_occupied_unsafe_or_redirected_directory(self):
        self.work.mkdir(parents=True, mode=0o700)
        link = self.root / "alias"
        link.symlink_to(self.work, target_is_directory=True)
        self.cli("prepare", path=link, code=4)
        self.cli("prepare", path=link / "scope", code=4)
        self.work.chmod(0o755)
        self.cli("prepare", code=4)
        self.assertEqual(stat.S_IMODE(self.work.stat().st_mode), 0o755)
        self.assertEqual(list(self.work.iterdir()), [])
        self.work.chmod(0o700)
        (self.work / "foreign").write_bytes(b"DO_NOT_ECHO")
        before = self.snapshot()
        self.cli("prepare", code=4)
        self.assertEqual(self.snapshot(), before)

    def test_reject_copies_digest_damage_and_duplicate_json_keys(self):
        self.cli("prepare")
        copy = self.root / "copy"
        shutil.copytree(self.work, copy)
        self.cli("status", path=copy, code=4)
        self.cli("prepare", path=copy, code=4)
        meta = self.work / api.CONFIG
        body = meta.read_bytes()
        for text in (body.replace(b'"persistent"', b'"ultra"'), b'{"effort":"high",' + body[1:],
                     b'{"bad":"DO_NOT_ECHO"}', b'x' * 2049):
            meta.write_bytes(text)
            self.cli("status", code=4)
            self.cli("prepare", code=4)
            self.assertEqual(meta.read_bytes(), text)

    def test_metadata_and_lock_are_private_regular_single_links(self):
        self.cli("prepare")
        for name in (api.LOCK, api.CONFIG):
            path = self.work / name
            stored = self.root / ("copy-" + name)
            path.rename(stored)
            path.symlink_to(stored)
            self.cli("status", code=4)
            path.unlink()
            os.link(stored, path)
            self.cli("prepare", code=4)
            path.unlink()
            os.mkfifo(path, 0o600)
            self.cli("status", code=4)
            path.unlink()
            stored.rename(path)
            path.chmod(0o640)
            self.cli("prepare", code=4)
            path.chmod(0o600)
            self.assertEqual(self.cli("status")["status"], "prepared")

    def test_no_host_confirmation_or_task_on_prepare_and_early_verify(self):
        self.env["PATH"] = str(self.root / "not-a-path")
        old = self.root / ".ieh-goal"
        old.mkdir(mode=0o700)
        (old / "goal.txt").write_bytes(b"DO_NOT_ECHO\n")
        before = (old / "goal.txt").stat()
        original = self.cli("prepare")
        frozen = self.snapshot()
        for action in ("status", "verify", "prepare"):
            got = self.cli(action)
            self.assertEqual(got["status"], "prepared")
            self.assertEqual(got["external_verified_count"], 0)
            self.assertFalse(got["accepted_evidence_verified"])
            self.assertNotIn("readiness", got)
            self.assertEqual(got["connection_id"], original["connection_id"])
            self.assertEqual(frozen, self.snapshot())
        self.assertEqual((old / "goal.txt").stat().st_mtime_ns, before.st_mtime_ns)
        self.assertEqual((old / "goal.txt").read_bytes(), b"DO_NOT_ECHO\n")

    def test_readers_share_lock_writers_wait_for_reader(self):
        expect = self.cli("prepare")["connection_id"]
        with (self.work / api.LOCK).open("rb") as fd:
            fcntl.flock(fd, fcntl.LOCK_SH)
            self.assertEqual(self.cli("status")["connection_id"], expect)
            writer = self.launch("prepare", "--workspace", self.work)
            try:
                with self.assertRaises(subprocess.TimeoutExpired):
                    writer.wait(timeout=.3)
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
                result = self.check(writer, 0)
        self.assertEqual(result["connection_id"], expect)

    def test_work_directory_stays_dedicated(self):
        self.cli("prepare")
        foreign = self.work / "unrelated-goal"
        foreign.write_bytes(b"DO_NOT_ECHO")
        frozen = self.snapshot()
        for verb in ("prepare", "status", "verify"):
            self.cli(verb, code=4)
            self.assertEqual(self.snapshot(), frozen)
        foreign.unlink()
        # A private incomplete ledger write is not evidence of enrollment.
        orphan = self.work / (".ledger-new-" + "1" * 32)
        orphan.write_bytes(b"DO_NOT_ECHO")
        orphan.chmod(0o600)
        self.assertEqual(self.cli("status")["external_verified_count"], 0)
        self.assertEqual(orphan.read_bytes(), b"DO_NOT_ECHO")
        orphan.chmod(0o644)
        self.cli("prepare", code=4)

    def test_reject_directory_writable_by_others(self):
        self.work.parent.mkdir(mode=0o700)
        self.work.parent.chmod(0o777)
        self.cli("prepare", code=4)
        self.assertFalse(self.work.exists())

    def test_competing_initializers_share_one_connection(self):
        jobs = [self.launch("prepare", "--workspace", self.work) for _ in range(6)]
        results = [self.check(job, 0) for job in jobs]
        self.assertEqual(len(set(x["connection_id"] for x in results)), 1)
        self.assertEqual(set(self.snapshot()), {api.CONFIG, api.LOCK})


class ConnectInstructions(unittest.TestCase):
    """Pure data tests. They never register host identities or issue a work order."""
    def test_direct_parent_and_incremental_bindings(self):
        opts = api.arguments(["parent", "--workspace", "/example", "--agent", "/root/p",
                              "--worker", "2=/root/p/b", "--worker", "5=root/p/a"])
        self.assertEqual(opts.agent, "root/p")
        self.assertEqual(opts.bindings, {2: "root/p/b", 5: "root/p/a"})

    def test_only_new_workers_get_conditional_dispatch(self):
        stages = ["unbound", "binding", "unclaimed", "started", "verified_met"]
        rows = [{"seat": i, "agent": f"root/p/w{i}" if i != 1 else None, "status": stage}
                for i, stage in enumerate(stages, 1)]
        values = dict(parent="root/p", status="waiting", workers=rows, native_host_connected=False,
                      external_verified_count=2, pending_seats=[1, 2, 3, 4], ignored="DO_NOT_ECHO")
        view = api.public_view(values)
        self.assertNotIn("ignored", view)
        steps = api.instructions(view, dict(model="gpt-6.3-astra", effort="persistent"))
        self.assertEqual([s["seat"] for s in steps if s["action"] == "reuse_or_spawn"], [1])
        self.assertEqual([s["caller"] for s in steps if s["action"] == "join"], [1, 2, 3, 4])
        self.assertTrue(all(s["caller"] == 6 for s in steps if s["action"] != "join"))
        # Child re-entry reports only to its original parent. No sibling
        # provisioning, parent-only verification or further spawn suggestion.
        replay = api.instructions(view, {}, "join")
        self.assertEqual([(x["caller"], x["action"]) for x in replay], [(6, "status")])
        self.assertEqual(api.instructions({"status": "external_verified"}, {}), [])
        for changes in [dict(external_verified_count=6), dict(external_verified_count=True),
                        dict(status="external_verified"), dict(native_host_connected=True),
                        dict(pending_seats=[1, 2]), dict(accepted_evidence_verified=True)]:
            with self.assertRaises(api.IEHError):
                api.public_view({**values, **changes})


if __name__ == "__main__":
    unittest.main()
