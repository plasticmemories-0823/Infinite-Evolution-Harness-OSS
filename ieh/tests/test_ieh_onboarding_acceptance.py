"""Independent acceptance for the Dot first-install handoff, not a live delivery test.

Run in a clean checkout with python3 -I -B. The two trust pins here refer to
anonymous local fixtures; this test does NOT obtain authority from a checkout,
call a model, start workers, contact a chat or write to a real Library.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import tempfile
import unittest


PACKAGE = Path(__file__).resolve().parents[1]
ENTRY = PACKAGE.parent / "install-ieh.py"
MANIFEST = "EXTERNAL-BUNDLE-MANIFEST.json"
GUIDE = "docs/ieh-user-guide.zh-CN.md"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def snapshot(folder):
    """ctimes and inode identities also catch rewrites of identical bytes."""
    result = {}
    for p in sorted(folder.rglob("*")):
        st = p.lstat()
        payload = digest(p.read_bytes()) if stat.S_ISREG(st.st_mode) else None
        result[str(p.relative_to(folder))] = (st.st_mode, st.st_ino, st.st_ctime_ns, payload)
    return result


def object_only(raw):
    def unique(pairs):
        if len(pairs) != len(dict(pairs)):
            raise ValueError("duplicate field")
        return dict(pairs)

    row = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(row, dict):
        raise ValueError("one JSON object expected")
    return row


def text(path):
    return path.read_text(encoding="utf-8")


class ReleaseSurface(unittest.TestCase):
    def test_external_inventory_covers_the_guide_and_entry_points(self):
        doc = object_only((PACKAGE / MANIFEST).read_bytes())
        paths = {row["path"] for row in doc["files"]}
        self.assertEqual(len(paths), len(doc["files"]))
        required = {
            GUIDE, "docs/ieh-dot-continuity.zh-CN.md", "bin/ieh-onboard", "bin/ieh-onboard-dot", "README.md", "skills/ieh-init/SKILL.md",
            "docs/ieh-connect.zh-CN.md", "docs/ieh-connect.en.md",
            "docs/ieh-help.zh-CN.md", "docs/ieh-help.en.md",
            "docs/ieh-manual.zh-CN.md", "docs/ieh-manual.en.md",
            "tests/" + Path(__file__).name,
        }
        required.update("docs/i18n/README." + lang + ".md" for lang in ("en", "es", "fr", "ja"))
        self.assertFalse(required - paths, "installer payload missing first-use assets")
        for row in doc["files"]:
            p = PACKAGE / row["path"]
            self.assertTrue(p.resolve().is_relative_to(PACKAGE) and not p.is_symlink())
            data = p.read_bytes()
            self.assertEqual((len(data), digest(data)), (row["size"], row["sha256"]), row["path"])
            self.assertEqual(bool(p.stat().st_mode & 0o100), bool(int(row["mode"], 8) & 0o100))

    def test_owner_guide_is_standalone_and_covers_boundaries(self):
        body = text(PACKAGE / GUIDE)
        # A file copied on its own into the owner's Library must still work.
        for link in re.findall(r"\]\(([^)\n]+)\)", body):
            self.assertTrue(link.startswith(("#", "https://")), "requires a sibling file")
        for topic in (
            "Dot", r"0\s*[：:]", r"6\s*[：:]", r"(?:五|5)\s*分钟", "原话", "直属",
            "只读", "Goal", "Plan", "训练", "默认关|默认不", "权重",
            "原对话|原会话", "批准|审批", "开工", "回执|证据", "恢复|接续",
            "本机", "原生", "模型", "接通", "离线", "去噪",
        ):
            self.assertRegex(body, topic)

    def test_owner_and_host_agree_on_progress_queue_and_restart(self):
        guide = text(PACKAGE / GUIDE)
        anchors = re.findall(r'<a id="([^"]+)"></a>', guide)
        self.assertEqual(len(anchors), len(set(anchors)))
        for target in re.findall(r"\]\(#([^)]+)\)", guide):
            self.assertIn(target, anchors)
        for name in ("progress", "queue", "restart"):
            self.assertIn(name, anchors)
        self.assertIn("不联系 6 号或 1–5 号", guide)
        self.assertIn("阶段性成品图", guide)
        self.assertIn("宿主", guide)
        self.assertIn("不继承旧聊天", guide)
        self.assertIn("原目标", guide)
        self.assertNotRegex(guide, r"每 5 分钟[^\n]*默认不开")
        docs = PACKAGE / "docs"
        checklist = text(docs / "ieh-dot-continuity.zh-CN.md")
        for topic in ("--safe-for-owner", "confirm-absent", "--owner-confirmed",
                      "launch --workspace", "--caller root", '--caller "$NEW6"',
                      "granted: true", "next_workspace", "host_receipt_sha256", "fork_turns=none"):
            self.assertIn(topic, checklist)
        for lang in ("en", "zh-CN"):
            body = text(docs / ("ieh-connect." + lang + ".md"))
            for topic in ("ieh-dot-continuity.zh-CN.md", "ieh-watch0", "ieh-queue0",
                          "ieh-restart", "launch", "granted: true", "fork_turns=none", 'id="continuity"'):
                self.assertIn(topic, body)
            for stale in ("checks (off by default)", "默认不开"):
                self.assertNotIn(stale, body)

    def test_all_language_entries_still_route_to_the_packaged_operator(self):
        docs = PACKAGE / "docs"
        sources = [PACKAGE / "README.md"] + sorted((docs / "i18n").glob("README.*.md"))
        if ENTRY.is_file():
            sources.append(ENTRY.parent / "README.md")
        for page in sources:
            body = text(page)
            self.assertRegex(body, r"(?m)^> [^\n]*https://github\.com/[^ \n]+")
            self.assertIn("ieh-connect.", body)
            self.assertIn("ieh-user-guide.zh-CN.md", body)
            self.assertRegex(body, r"资料库|文件库|你的库|[Ll]ibrary|ライブラリ|[Bb]iblioteca|[Bb]ibliothèque")
        for operator in (PACKAGE / "skills/ieh-init/SKILL.md", docs / "ieh-connect.en.md",
                         docs / "ieh-connect.zh-CN.md"):
            # A working binary without the install-time handoff is not onboarding.
            for term in ("install-ieh.py", "ieh-onboard-dot", "next", "observe", "0/6"):
                self.assertIn(term, text(operator), operator.name)
        for page in sources + [PACKAGE / "skills/ieh-init/SKILL.md", docs / "i18n/README.md",
                              docs / "ieh-dot-continuity.zh-CN.md"] + [
            docs / ("ieh-" + part + "." + lang + ".md")
            for lang in ("zh-CN", "en") for part in ("connect", "help", "manual")
        ]:
            for link in re.findall(r"\]\(([^)\n]+)\)", text(page)):
                if link.startswith(("https://", "#")):
                    continue
                path = (page.parent / link.split("#", 1)[0]).resolve()
                self.assertTrue(path.is_relative_to(PACKAGE.parent) and path.exists(), (page.name, link))


@unittest.skipUnless(ENTRY.is_file(), "installer belongs to the clean source checkout")
class OwnerHandoff(unittest.TestCase):
    """The test host retains only generated opaque receipts in memory."""

    @classmethod
    def setUpClass(cls):
        area = tempfile.TemporaryDirectory(prefix="ieh-accept-", dir=os.getenv("IEH_TEST_TMP"))
        cls.addClassCleanup(area.cleanup)
        cls.base = Path(area.name).resolve()
        cls.root = cls.base / "anonymous source"
        cls.root.mkdir(0o700)
        shutil.copytree(PACKAGE, cls.root / "ieh", symlinks=True)
        shutil.copyfile(ENTRY, cls.root / ENTRY.name)
        cls.pin = digest((PACKAGE / MANIFEST).read_bytes())
        cls.envbase = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "IEH_OFFLINE": "1",
                       "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
                       "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": ""}

        def git(*args):
            return subprocess.check_output(
                ["/usr/bin/git", "-c", "core.hooksPath=/dev/null", *args], cwd=cls.root,
                env={**cls.envbase, "HOME": str(cls.base)}, stdin=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=30,
            ).decode().strip()

        git("init", "-q")
        git("add", "--", ENTRY.name, "ieh")
        git("-c", "user.name=Fixture", "-c", "user.email=fixture@localhost", "commit", "-qm", "Isolated")
        cls.head = git("rev-parse", "HEAD")

    def setUp(self):
        private = tempfile.TemporaryDirectory(prefix="首次 使用 ", dir=self.base)
        self.addCleanup(private.cleanup)
        self.home = Path(private.name)
        self.prefix = self.home / ".ieh-external"
        self.package = self.prefix / "current" / "ieh"
        self.secret = secrets.token_hex(29)
        self.target = secrets.token_hex(32)
        self.env = {**self.envbase, "HOME": str(self.home), "TMPDIR": str(self.home),
                    "IEH_TEST_CANARY": self.secret, "XDG_DATA_HOME": str(self.home / "data")}
        self.assertFalse(list(self.home.iterdir()))

    def invoke(self, args, data=None, ok=True):
        raw = b"" if data is None else json.dumps(data).encode()
        p = subprocess.run(args, cwd=self.home, env=self.env, input=raw,
                           capture_output=True, timeout=95)
        self.assertFalse(p.stderr, "unexpected diagnostics")
        self.assertFalse(self.secret.encode() in p.stdout, "private marker leaked")
        self.assertFalse(os.fsencode(self.base) in p.stdout, "local path leaked")
        row = object_only(p.stdout)
        if ok is not None:
            self.assertEqual(p.returncode == 0, ok, row.get("reason"))
        if p.returncode:
            self.assertIsNot(row.get("granted"), True)
            self.assertNotEqual(row.get("status"), "delivered")
        return row

    def install(self, git=False):
        args = ["--commit", self.head] if git else ["--manifest-sha256", self.pin]
        report = self.invoke(["/usr/bin/python3", "-I", "-B", "-S", self.root / ENTRY.name,
                              "--prefix", self.prefix, *args])
        self.assertEqual(report["installation"], "current_verified")
        self.assertEqual(report["manifest_sha256"], self.pin)
        self.assertEqual(report["external_verified_count"], 0)
        self.assertFalse((self.prefix / "work").exists())
        for key in ("native_host_connected", "model_verified", "task_authorized", "automatic_dispatch"):
            self.assertIs(report[key], False)
        onboard = report["onboarding"]
        self.assertEqual(onboard["schema"], "ieh.onboarding/v1")
        self.assertIs(onboard["granted"], False)
        self.assertEqual(onboard["manifest_sha256"], self.pin)
        return onboard

    def api(self, action, payload=None, ok=True):
        return self.invoke([self.package / "bin/ieh-onboard", action, "--prefix", self.prefix],
                           payload, ok)

    def status(self):
        before = snapshot(self.prefix)
        row = self.api("status")
        self.assertEqual(snapshot(self.prefix), before, "status rewrote state")
        self.assertIs(row["granted"], False)
        self.assertEqual(row["external_verified_count"], 0)
        self.assertIs(row["accepted_evidence_verified"], False)
        return row

    def grant(self, start, item):
        args = dict(installation_id=start["installation_id"], target_sha256=self.target, item=item)
        grant = self.api("begin", args)
        self.assertIs(grant["granted"], True)
        self.assertEqual(grant[item]["status"], "sending")
        self.assertEqual(grant["target_sha256"], self.target)
        self.assertEqual(grant[item]["content_sha256"], start[item]["content_sha256"])
        return dict(args, attempt_id=grant[item]["attempt_id"],
                    content_sha256=grant[item]["content_sha256"],
                    evidence_sha256=secrets.token_hex(32), result="found")

    def host(self, action, payload=None, ok=True):
        return self.invoke([self.package / "bin/ieh-onboard-dot", action, "--prefix", self.prefix],
                           payload, ok)

    def context(self, report, library=True, messages=True, file=None):
        return {"installation_id": report["installation_id"], "target_sha256": self.target,
                "owner_private": True, "original_chat": True, "dot_root": True,
                "library": library, "messages": messages, "file_sha256": file}

    def next_grant(self, ctx, item):
        event = self.host("next", ctx)
        self.assertEqual(event["item"], item)
        self.assertIs(event["granted"], True)
        self.assertEqual(event["action"], "upload_manual" if item == "manual" else "send_" + item)
        self.assertRegex(event["attempt_id"], r"^[a-f0-9]{64}$")
        return event

    def observation(self, ctx, grant, *, attached=True):
        # Generate a private fixture ID, never an actual remote file or message.
        obj = secrets.token_hex(32)
        item = grant["item"]
        if item == "manual":
            raw = (self.package / GUIDE).read_bytes()
        else:
            raw = grant["body"].encode("utf-8")
            if item in ("combined", "message"):
                self.assertEqual(raw.decode(), self.status()["message"]["text"])
        target = ctx["target_sha256"]
        attempt = grant["attempt_id"]
        files = [ctx["file_sha256"]] if item in ("combined", "attachment") and attached else []
        return dict(installation_id=ctx["installation_id"], target_sha256=target, item=item,
                    attempt_id=attempt,
                    receipt=dict(accepted=True, target_sha256=target, attempt_id=attempt, object_sha256=obj),
                    readback=dict(target_sha256=target, object_sha256=obj, private=True,
                                  dot_authored=True, content_sha256=digest(raw), bytes=len(raw), files=files))

    def archive(self, ctx):
        grant = self.next_grant(ctx, "manual")
        proof = self.observation(ctx, grant)
        self.host("observe", proof)
        self.assertEqual(self.status()["manual"]["status"], "verified")
        return dict(ctx, file_sha256=proof["receipt"]["object_sha256"])

    def test_fresh_install_trust_pins_recheck_and_no_tools(self):
        first = self.install(git=True)
        self.assertEqual(first["status"], "pending")
        self.assertIsNone(first["target_sha256"])
        self.assertEqual(first["host_launcher_suffix"], "current/ieh/bin/ieh-onboard-dot")
        self.assertEqual(first["host_handoff"]["action"], "next")
        self.assertIs(first["host_handoff"]["before_connection"], True)
        self.assertIs(first["host_handoff"]["connection_requires_separate_authorization"], True)
        for item in ("manual", "message", "attachment"):
            self.assertEqual(first[item]["status"], "pending")
            self.assertIsNone(first[item]["attempt_id"])
            self.assertIsNone(first[item]["evidence_sha256"])
        self.assertEqual(first["manual"]["path"], GUIDE)
        raw = (self.package / GUIDE).read_bytes()
        self.assertEqual(raw, (PACKAGE / GUIDE).read_bytes())
        self.assertEqual(first["manual"]["content_sha256"], digest(raw))
        self.assertEqual(first["manual"]["bytes"], len(raw))
        self.assertEqual(first["attachment"]["content_sha256"], digest(raw))
        brief = first["message"]["text"]
        self.assertEqual(first["message"]["content_sha256"], digest(brief.encode()))
        for part in ("Dot", r"0\s*[：:]", r"6\s*[：:]", "原话", "只读", r"(?:五|5)\s*分钟",
                     "本机", "原生", "Goal", "Plan", "训练", "默认关|默认不", "权重",
                     "原对话|原会话", "批准|审批", "开工", "本人|你", "直属",
                     "离线", "去噪", "恢复|接续", "模型", "接通"):
            self.assertRegex(brief, part)
        for topic in ("默认约每 5 分钟", "只读", "不找工位", "阶段性成品图", "宿主调度",
                      "安装不设定时任务", "排队", "原文", "下一条", "重启所有工位",
                      "明确要求", "不继承旧聊天", "父子关系", "思考档位", "原目标",
                      "队列", "不重派", "取消目标"):
            self.assertIn(topic, brief)
        self.assertNotIn("默认不开", brief)
        self.assertFalse((self.prefix / "queue").exists())
        self.assertNotIn("ieh-help start", brief)
        self.assertNotIn("6/6 已接通", brief)
        self.assertEqual(self.status()["installation_id"], first["installation_id"])
        ctx = self.context(first, library=False, messages=False)
        reply = self.host("next", ctx)
        self.assertIs(reply["granted"], False)
        self.assertIn(reply["action"], ("await_messages", "await_library"))
        self.assertEqual(self.status()["status"], "pending")
        before = snapshot(self.home)
        self.assertEqual(self.install()["installation_id"], first["installation_id"])
        self.assertEqual(snapshot(self.home), before)

    def test_library_then_a_single_attached_brief_even_if_no_seats_can_start(self):
        first = self.install()
        ctx = self.archive(self.context(first))
        note = self.next_grant(ctx, "combined")
        receipt = self.observation(ctx, note)
        # Losing the receipt after the external side effect cannot order a resend.
        for item in ("message", "attachment"):
            rec = self.status()[item]
            self.assertEqual((rec["status"], rec["attempt_id"]), ("sending", note["attempt_id"]))
        replay = self.host("next", ctx)
        self.assertIs(replay["granted"], False)
        self.assertEqual(replay["action"], "reconcile_combined")
        self.host("observe", receipt)
        final = self.status()
        self.assertEqual(final["status"], "delivered")
        for item in ("manual", "message", "attachment"):
            self.assertEqual(final[item]["status"], "verified")
        self.assertEqual(len({final[k]["evidence_sha256"] for k in ("manual", "message", "attachment")}), 3)
        before = snapshot(self.prefix)
        repeat = self.install(git=True)
        self.assertEqual(repeat["status"], "delivered")
        self.assertEqual(repeat["host_handoff"]["action"], "none")
        already = self.host("next", ctx)
        self.assertIs(already["granted"], False)
        self.assertEqual(already["action"], "already_delivered")
        self.assertEqual(snapshot(self.prefix), before)

    def test_missing_library_brief_first_later_sends_only_attachment(self):
        first = self.install()
        ctx = self.context(first, library=False)
        note = self.next_grant(ctx, "message")
        self.host("observe", self.observation(ctx, note))
        again = self.install()
        self.assertEqual(again["status"], "partial")
        self.assertEqual(again["message"]["status"], "verified")
        late = self.archive(self.context(again))
        grant = self.next_grant(late, "attachment")
        self.assertNotEqual(grant["body"], note["body"])
        self.host("observe", self.observation(late, grant))
        final = self.status()
        self.assertEqual(final["status"], "delivered")
        self.assertEqual(final["message"]["attempt_id"], note["attempt_id"])

    def test_incomplete_attachment_readback_never_completes_or_resends(self):
        ctx = self.archive(self.context(self.install()))
        note = self.next_grant(ctx, "combined")
        receipt = self.observation(ctx, note, attached=False)
        self.host("observe", receipt, ok=None)
        seen = self.status()
        self.assertEqual(seen["message"]["status"], "verified")
        self.assertEqual(seen["attachment"]["status"], "sending")
        self.assertNotEqual(self.install()["status"], "delivered")
        self.assertIsNot(self.host("next", ctx, ok=None).get("granted"), True)
        self.host("observe", self.observation(ctx, note), ok=False)  # different message
        receipt["readback"]["files"] = [secrets.token_hex(32)]
        self.host("observe", receipt, ok=False)  # different version
        self.assertEqual(self.status()["attachment"]["status"], "sending")
        receipt["readback"]["files"] = [ctx["file_sha256"]]
        self.host("observe", receipt)
        self.assertEqual(self.status()["status"], "delivered")

    def test_wrong_context_private_owner_and_bad_library_readback(self):
        first = self.install()
        ctx = self.context(first)
        for key in ("owner_private", "original_chat", "dot_root"):
            with self.subTest(key=key):
                self.host("next", {**ctx, key: False}, ok=False)
                self.assertEqual(self.status()["status"], "pending")
        note = self.next_grant(ctx, "manual")
        proof = self.observation(ctx, note)
        for key, value in (
            ("private", False), ("target_sha256", secrets.token_hex(32)),
            ("content_sha256", secrets.token_hex(32)), ("object_sha256", secrets.token_hex(32)),
            ("bytes", len(text(self.package / GUIDE))),
        ):
            with self.subTest(key=key):
                modified = {**proof, "readback": {**proof["readback"], key: value}}
                self.host("observe", modified, ok=None)
                self.assertEqual(self.status()["manual"]["status"], "sending")
        self.host("observe", proof)
        self.assertEqual(self.status()["manual"]["status"], "verified")
        self.assertEqual(self.host("next", ctx)["action"], "recover_manual")
        self.assertIsNot(self.host("next", dict(ctx, file_sha256=secrets.token_hex(32)),
                                   ok=None).get("granted"), True)
        other = dict(ctx, target_sha256=secrets.token_hex(32))
        self.host("next", other, ok=False)
        self.assertEqual(self.status()["target_sha256"], self.target)

    def test_unknown_requires_exact_reconciliation_no_destructive_retry(self):
        first = self.install()
        ack = self.grant(first, "manual")
        start = {key: ack[key] for key in ("installation_id", "target_sha256", "item")}
        self.api("reconcile", dict(ack, result="unknown", evidence_sha256=None))
        self.assertIs(self.api("begin", start)["granted"], False)
        self.assertEqual(self.install()["manual"]["attempt_id"], ack["attempt_id"])
        for key in ("installation_id", "target_sha256", "attempt_id", "content_sha256"):
            self.api("reconcile", {**ack, key: secrets.token_hex(32)}, ok=False)
        absent = dict(ack, result="absent", writer_stopped=True,
                      authoritative_absence=True, retry_authorized=True)
        for key in ("writer_stopped", "authoritative_absence", "retry_authorized"):
            for not_true in (False, 1):
                self.api("reconcile", {**absent, key: not_true}, ok=False)
                self.assertIs(self.api("begin", start)["granted"], False)
        self.api("reconcile", absent)
        retry = self.grant(first, "manual")
        self.assertNotEqual(ack["attempt_id"], retry["attempt_id"])
        self.api("reconcile", ack, ok=False)
        self.api("reconcile", retry)
        self.api("reconcile", retry)
        self.assertIs(self.api("begin", start)["granted"], False)
        # Same file, different side effect: a Library digest cannot attest a chat.
        attach = self.grant(first, "attachment")
        self.api("reconcile", dict(attach, evidence_sha256=retry["evidence_sha256"]), ok=False)
        self.assertEqual(self.status()["attachment"]["status"], "sending")

    def test_local_denoise_marker_is_not_a_delivery_receipt(self):
        first = self.install()
        state = self.home / "optional"
        local = self.invoke([self.package / "bin/ieh-help", "--state", state,
                             "--offline", "start", "--json"])
        self.assertEqual(local["status"], "first_use")
        for key in ("work_started", "model_called", "network_used"):
            self.assertIs(local[key], False)
        self.assertEqual(local["anime_denoise"]["asset_fetch_attempts"], 0)
        self.assertEqual(self.status()["status"], "pending")
        self.assertEqual(self.install(), first)

    def test_only_the_pinned_installation_and_original_host_can_prove_delivery(self):
        first = self.install()
        ctx = self.archive(self.context(first, messages=False))
        self.assertEqual(self.host("next", ctx)["action"], "await_messages")
        note = self.next_grant(dict(ctx, messages=True), "combined")
        proof = self.observation(ctx, note)
        for side, key, value in (
            ("receipt", "accepted", False), ("readback", "dot_authored", False),
            ("receipt", "attempt_id", secrets.token_hex(32)),
            ("readback", "target_sha256", secrets.token_hex(32)),
            ("readback", "object_sha256", secrets.token_hex(32)),
        ):
            with self.subTest(side=side, key=key):
                bad = {**proof, side: {**proof[side], key: value}}
                self.host("observe", bad, ok=None)
                current = self.status()
                self.assertEqual(current["message"]["status"], "sending")
                self.assertEqual(current["attachment"]["status"], "sending")
        before = snapshot(self.prefix)
        for launcher in ("ieh-onboard", "ieh-onboard-dot"):
            self.invoke([self.root / "ieh/bin" / launcher, "status", "--prefix", self.prefix], ok=False)
        self.assertEqual(snapshot(self.prefix), before)
        self.host("observe", proof)
        self.assertEqual(self.status()["status"], "delivered")

    def test_installed_manual_mutation_blocks_delivery(self):
        first = self.install()
        path = self.package / GUIDE
        data = path.read_bytes()
        path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        self.host("next", self.context(first), ok=False)
        self.api("begin", dict(installation_id=first["installation_id"], target_sha256=self.target,
                               item="manual"), ok=False)
        self.assertFalse((self.prefix / "work").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
