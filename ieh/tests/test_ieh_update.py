"""Anonymous integration from the exact previously public installation, with real CLI and PID interruption."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[1]
CHECKOUT = HERE.parent
OLD_COMMIT = "95ec07af43352123bfe56de7da314469ab96d481"
OLD_PIN = "7d9e23d079bb9b9fa5c7082e481bdec2f09419861a40d02f638dce67176268f5"
MANIFEST = "EXTERNAL-BUNDLE-MANIFEST.json"
SAFE = {"LANG": "C.UTF-8", "PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0", "GIT_NO_REPLACE_OBJECTS": "1"}
PARENT = "root/anonymous-six"
AGENT = PARENT + "/anonymous-two"
GOAL = "Verify one anonymous update while its prior work stays in place."


def digest(raw):
    return hashlib.sha256(raw if isinstance(raw, bytes) else raw.encode("utf8")).hexdigest()


def wire(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")


def private(path, data):
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as f:
        f.write(data)
    return path


def snapshot(root):
    result = {}
    for p in (root, *root.rglob("*")):
        s = p.lstat()
        b = os.readlink(p) if stat.S_ISLNK(s.st_mode) else digest(p.read_bytes()) if stat.S_ISREG(s.st_mode) else None
        result[str(p.relative_to(root))] = (s.st_dev, s.st_ino, s.st_mode, s.st_nlink, s.st_mtime_ns,
                                         s.st_ctime_ns, b)
    return result


@unittest.skipUnless((CHECKOUT / ".git").is_dir() and (CHECKOUT / "install-ieh.py").is_file(),
                     "requires a source checkout with the previously public Git commit")
class Update(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        old = tempfile.TemporaryDirectory(prefix="ieh-anonymous-public-base-")
        cls.addClassCleanup(old.cleanup)
        cls.old = Path(old.name).resolve()
        raw = subprocess.check_output(["/usr/bin/git", "-C", CHECKOUT, "archive", OLD_COMMIT], env=SAFE, timeout=20)
        subprocess.run(["/usr/bin/tar", "--no-same-owner", "--no-same-permissions", "-xf", "-", "-C", cls.old],
                       check=True, input=raw, env=SAFE, umask=0o022, timeout=20)
        if digest((cls.old / "ieh" / MANIFEST).read_bytes()) != OLD_PIN:
            raise AssertionError("the exact previously public bundle changed")
        cls.new_pin = digest((HERE / MANIFEST).read_bytes())

    def setUp(self):
        outer = os.getenv("IEH_QA_OUTER_NETNS")
        if outer:
            self.assertNotEqual(os.readlink("/proc/self/ns/net"), outer)
        t = tempfile.TemporaryDirectory(prefix="ieh-private-update-fixture-")
        self.addCleanup(t.cleanup)
        self.root = Path(t.name).resolve()
        self.home, self.prefix, self.bootstrap, self.controls = (self.root/n for n in ("home","install","verify-only","keys"))
        for p in (self.home,self.bootstrap,self.controls):
            p.mkdir(mode=0o700)
        self.env = dict(SAFE, HOME=str(self.home), CODEX_HOME=str(self.home/"no-codex"), TMPDIR=str(self.root))
        self.secret = secrets.token_hex(32)
        self.key = private(self.controls/"parent.key", self.secret.encode("ascii"))
        self.grant = self.controls/"seat2.grant"
        self.queue_key = private(self.controls/"queue.key", secrets.token_bytes(32))
        self.queue = self.home/"owner-queue"
        self.queue.mkdir(mode=0o700)
        self.queue_scope = {"target_sha256": digest("anonymous owner and original room")}
        self.install = self.call(["/usr/bin/python3","-I","-B","-S", self.old/"install-ieh.py",
                                  "--prefix",self.prefix,"--manifest-sha256",OLD_PIN])
        self.assertEqual((self.install["installation"],self.install["manifest_sha256"],self.install["files"]),
                         ("current_verified",OLD_PIN,400))
        self.old_code = self.prefix/"releases"/OLD_PIN/"ieh"
        self.source = self.bootstrap/"releases"/self.new_pin/"ieh"
        # This is the documented first upgrade from a genuinely old install:
        # only its trusted verifier runs against the unexecuted new checkout.
        check = self.old_call("ieh-bundle","verify","--source",HERE,"--manifest-sha256",self.new_pin)
        stage = self.old_call("ieh-bundle","stage","--source",HERE,"--prefix",self.bootstrap,
                              "--manifest-sha256",self.new_pin)
        self.assertEqual((check["status"],stage["status"],check["files"],stage["files"]),
                         ("verified","staged",check["files"],check["files"]))
        self.assertFalse((self.bootstrap/"current").exists())
        self.verified_cli = self.source/"bin/ieh"

    def raw(self, argv, *, raw=None, env=None):
        return subprocess.run([str(x) for x in argv], cwd=self.home, env=self.env if env is None else env,
                              input=raw, capture_output=True, timeout=40)

    def call(self, argv, *, rc=0, raw=None, env=None, update=False):
        p = self.raw(argv, raw=raw, env=env)
        self.assertEqual(p.returncode, rc, (Path(argv[0]).name, p.stdout, p.stderr))
        self.assertFalse(p.stderr)
        self.assertNotIn(self.secret.encode(),p.stdout)
        if update:
            self.assertNotIn(str(self.root).encode(),p.stdout)
        row = json.loads(p.stdout)
        if update:
            self.assertEqual(row["schema"], "ieh.update/v1")
            for k in ("automatic_dispatch","network_used","work_state_touched","connection_reset",
                      "tasks_started","running_processes_restarted"):
                self.assertIs(row[k], False)
        return row

    def old_call(self, command,*args, **kw):
        return self.call([self.old_code/"bin"/command,*args],**kw)

    def active_call(self, command,*args, **kw):
        return self.call([self.prefix/"current/ieh/bin"/command,*args],**kw)

    def update(self, action,*args, rc=0, prefix=None, env=None):
        return self.call([self.verified_cli,"update",action,"--prefix",prefix or self.prefix,*args],
                         rc=rc,env=env,update=True)

    def apply_args(self, *, source=None, pin=None, expected=OLD_PIN):
        return ["--source",source or self.source,"--manifest-sha256",pin or self.new_pin,"--expect-current",expected]

    def apply(self, rc=0, **kwargs):
        return self.update("apply",*self.apply_args(**kwargs),rc=rc)

    def q(self, action, doc, *args, from_active=False):
        if action != "status":
            doc = {**doc, "mac": hmac.new(self.queue_key.read_bytes(),
                                          wire(["ieh.queue0/v1",action,doc]),"sha256").hexdigest()}
        f=self.active_call if from_active else self.old_call
        return f("ieh-queue0",action,"--queue",self.queue,"--key-file",self.queue_key,*args,raw=wire(doc))

    def seed(self):
        # An actual external probe of the ordinary public installer, not a
        # native agent. Also leave an actual claimed+STARTED operation and queue.
        workspace=self.prefix/"connection"
        c=lambda action,*args: self.old_call("ieh-connect",action,"--workspace",workspace,*args)
        c("parent","--agent",PARENT,"--worker","2="+AGENT)
        receipt = c("join","--agent",AGENT,"--parent",PARENT,"--seat",2)
        self.assertEqual(next(w["status"] for w in receipt["workers"] if w["seat"]==2),"verified_met")
        self.goal = self.old_call("ieh-goal", GOAL)["goal_text_sha256"]
        work = self.prefix/"work"; work.mkdir(mode=0o700)
        self.ledger = work/"anonymous-goal-ledger"; self.ledger.mkdir(mode=0o700)
        rules = private(self.controls/"rules.json",wire({
            "schema":"ieh.parent6-external-rules/v1","artifacts":["result.txt"],
            "checks":[{"id":"kept","kind":"text-contains","artifact":"result.txt","value":"ok"}]}))
        def owner(*args): return self.old_call("ieh-parent6-external","--state",self.ledger,
                                               "--parent-key-file",self.key,*args)
        self.assertEqual(owner("setup","--rules",rules)["status"],"setup_ready")
        self.op = owner("assign","--seat",2,"--worker",AGENT,"--binding","anonymous-seat2-binding",
                        "--token-out",self.grant)["operation"]["operation_id"]
        a=lambda *args:self.old_call("ieh-parent6-external","--state",self.ledger,"--token-file",self.grant,*args)
        self.assertEqual(a("claim")["request"]["operation_id"],self.op)
        self.assertEqual(a("started","--operation",self.op)["operation"]["status"],"STARTED")
        self.q("init",{**self.queue_scope,"parent_sha256":digest("anonymous owner six"),
                      "predecessor":{"kind":"task","id":self.goal,"project_id":digest("private project"),"epoch":1}})
        private_data = ("Queued, never release: "+self.secret).encode("utf8")
        path = private(self.controls/"queued.txt",private_data)
        self.q("enqueue",{**self.queue_scope,"message_sha256":digest(b"anonymous message event"),
                         "raw_sha256":digest(private_data),
                         "parts":[{"start":0,"end":len(private_data),"name_sha256":digest(b"private queue label")}]},
               "--message-file",path)
        self.queue_before=self.q("status",self.queue_scope)
        self.assertEqual(self.queue_before["pending"],1)

    def continuity_bytes(self):
        return {n:snapshot(p) for n,p in (("connection",self.prefix/"connection"),
                ("onboarding",self.prefix/"onboarding"),("home",self.home),("work",self.prefix/"work"),
                ("credentials",self.controls)) if p.exists()}

    def status(self, **kw):
        return self.update("status",**kw)

    def fault(self, point):
        text = r"""
import os,signal,sys
from pathlib import Path
package=Path(sys.argv[1])
sys.path.insert(0,str(package/"server"))
from ieh_main import main
import ieh_bundle as bundle
def die():
    os.kill(os.getpid(),signal.SIGKILL)
def wrap_write(*args,**kwargs):
    result=original_write(*args,**kwargs)
    if args[1]==bundle.MANIFEST:
        die()
    return result
def wrap_replace(*args,**kwargs):
    if args[1]=="current" and phase=="before":
        die()
    result=original_replace(*args,**kwargs)
    if args[1]=="current" and phase=="after":
        die()
    return result
phase=sys.argv[2]
if phase=="stage":
    original_write=bundle.write
    bundle.write=wrap_write
else:
    original_replace=os.replace
    os.replace=wrap_replace
raise SystemExit(main(["update","apply"]+sys.argv[3:]))
"""
        p = self.raw(["/usr/bin/python3","-I","-B","-c",text,self.source,point,
                      "--prefix",self.prefix,*self.apply_args()])
        self.assertEqual((p.returncode,p.stdout,p.stderr),(-signal.SIGKILL,b"",b""))

    def test_public_400_install_updates_ordinary_cli_and_keeps_work_and_rollback(self):
        self.seed()
        before = self.continuity_bytes()
        report = self.apply()
        self.assertEqual((report["status"],report["previous_version"],report["version"]),
                         ("updated",OLD_PIN,self.new_pin))
        self.assertEqual(self.continuity_bytes(),before)
        new=self.active_call("ieh","update","status",update=True)
        self.assertEqual((new["status"],new["manifest_sha256"]),("current_verified",self.new_pin))
        c=self.active_call("ieh-connect","status","--workspace",self.prefix/"connection")
        self.assertEqual(c["connection_id"],self.install["connection_id"])
        self.assertEqual(next(x["status"] for x in c["workers"] if x["seat"]==2),"verified_met")
        now=self.active_call("ieh-parent6-external","--state",self.ledger,"--token-file",self.grant,"status")
        self.assertEqual((now["goal_id"],now["operation"]["operation_id"],now["operation"]["status"]),
                         (self.goal,self.op,"STARTED"))
        self.assertEqual(self.q("status",self.queue_scope,from_active=True),self.queue_before)
        exact=snapshot(self.prefix)
        self.assertEqual(self.apply()["status"],"unchanged")
        self.assertEqual(snapshot(self.prefix),exact)
        rolled=self.active_call("ieh","update","rollback","--manifest-sha256",OLD_PIN,"--expect-current",self.new_pin,
                                update=True)
        self.assertEqual((rolled["status"],rolled["version"]),("rolled_back",OLD_PIN))
        self.assertEqual(self.continuity_bytes(),before)
        self.assertEqual(self.status()["version"],OLD_PIN)
        self.assertEqual(self.update("rollback","--manifest-sha256",OLD_PIN,"--expect-current",self.new_pin)["status"],
                         "unchanged")
        print("PUBLIC_UPDATE_PROOF",json.dumps({"old_manifest":OLD_PIN,"new_manifest":self.new_pin,
              "old_files":400,"new_files":report["files"],"same_connection":True,"same_active_goal_operation":True,
              "same_queue":True,"same_keys_and_onboarding_bytes":True,"rollback_verified":True},sort_keys=True))

    def test_bad_pin_corrupted_bundle_stale_expectation_and_unmanaged_prefix_do_not_write(self):
        before=snapshot(self.prefix)
        self.assertEqual(self.apply(rc=4,pin="1"*64)["reason"],"manifest_sha256_mismatch")
        broken=self.root/"broken-source"
        shutil.copytree(self.source,broken)
        with (broken/"bin/ieh").open("ab") as f:
            f.write(b"\n# anonymous corruption test\n")
        changed=self.apply(source=broken,rc=4)
        self.assertEqual(changed["reason"],"unsafe_file_or_mode")
        blocked=self.apply(expected="f"*64,rc=4)
        self.assertEqual(blocked["reason"],"current_changed")
        self.assertEqual(snapshot(self.prefix),before)
        foreign=self.root/"not-installed"; foreign.mkdir(mode=0o700)
        old=snapshot(foreign)
        self.assertEqual(self.update("apply",*self.apply_args(),prefix=foreign,rc=4)["reason"],
                         "existing_verified_current_required")
        self.assertEqual(snapshot(foreign),old)
        other=self.prefix/"releases"/self.new_pin; other.mkdir(mode=0o700)
        foreign_payload=private(other/"foreign-record",b"do not touch")
        blocked=self.apply(rc=4)
        self.assertEqual(blocked["status"],"blocked")
        self.assertEqual(foreign_payload.read_bytes(),b"do not touch")
        self.assertEqual(self.status()["version"],OLD_PIN)

    def test_real_interruption_during_materialization_leaves_old_intact_then_can_update(self):
        before=self.continuity_bytes()
        self.fault("stage")
        self.assertEqual(self.status()["version"],OLD_PIN)
        self.assertFalse((self.prefix/"releases"/self.new_pin).exists())
        self.assertTrue(any((self.prefix/"releases").glob(".ieh-update-stage-*")))
        self.assertEqual(self.continuity_bytes(),before)
        self.assertEqual(self.apply()["status"],"updated")
        self.assertEqual(self.continuity_bytes(),before)

    def test_real_interruption_pre_current_replace_retains_verified_target_and_old_current(self):
        before=self.continuity_bytes()
        self.fault("before")
        self.assertEqual(self.status()["version"],OLD_PIN)
        self.assertTrue((self.prefix/"releases"/self.new_pin/"receipt.json").is_file())
        self.assertEqual(self.continuity_bytes(),before)
        self.assertEqual(self.apply()["status"],"updated")
        self.assertEqual(self.continuity_bytes(),before)

    def test_real_interruption_post_replace_reconciles_committed_version_not_replays(self):
        before=self.continuity_bytes()
        self.fault("after")
        self.assertEqual(self.status()["version"],self.new_pin)
        self.assertEqual(self.continuity_bytes(),before)
        stable=snapshot(self.prefix)
        self.assertEqual(self.apply()["status"],"unchanged")
        self.assertEqual(snapshot(self.prefix),stable)

    def test_only_one_switch_when_two_local_invocations_race(self):
        before=self.continuity_bytes()
        with ThreadPoolExecutor(max_workers=2) as pool:
            rows=list(pool.map(lambda _:self.apply(),range(2)))
        self.assertEqual(sorted(r["status"] for r in rows),["unchanged","updated"])
        self.assertEqual(self.status()["version"],self.new_pin)
        self.assertEqual(self.continuity_bytes(),before)

    def test_legacy_release_label_restricted_to_independent_old_pin(self):
        prefix=self.root/"known-legacy"; prefix.mkdir(mode=0o700)
        self.old_call("ieh-bundle","stage","--prefix",prefix,"--source",self.old/"ieh",
                      "--manifest-sha256",OLD_PIN,"--version",OLD_COMMIT)
        self.old_call("ieh-bundle","activate","--prefix",prefix,"--manifest-sha256",OLD_PIN,
                      "--version",OLD_COMMIT,"--expect-current","none")
        self.assertEqual(self.update("status",prefix=prefix,rc=4)["reason"],"current_manifest_sha256_required")
        self.assertEqual(self.update("status","--current-manifest-sha256",OLD_PIN,prefix=prefix)["version"],OLD_COMMIT)
        opts=self.apply_args(expected=OLD_COMMIT)
        self.assertEqual(self.update("apply",*opts,prefix=prefix,rc=4)["reason"],"current_manifest_sha256_required")
        self.assertEqual(self.update("apply",*opts,"--expect-current-manifest-sha256",OLD_PIN,prefix=prefix)["status"],"updated")
        out=self.update("rollback","--manifest-sha256",OLD_PIN,"--version",OLD_COMMIT,"--expect-current",self.new_pin,
                        prefix=prefix)
        self.assertEqual((out["status"],out["version"]),("rolled_back",OLD_COMMIT))

    def test_update_does_not_read_mode_configuration_or_state_argument(self):
        absent=self.root/"missing-mode-config"
        env=dict(self.env,IEH_CONFIG=str(absent),IEH_STATE=str(absent/"state"))
        self.assertEqual(self.status(env=env)["status"],"current_verified")
        self.assertFalse(absent.exists())
        self.assertEqual(self.update("apply",*self.apply_args(),env=env)["status"],"updated")
        self.assertFalse(absent.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
