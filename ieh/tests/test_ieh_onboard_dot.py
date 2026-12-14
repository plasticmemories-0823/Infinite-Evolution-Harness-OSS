"""Installed Dot bridge, with private, in-memory stand-ins for both host tools.

Run in a clean verified checkout with python3 -I -B -S. The fixture never
accepts a prefix from the caller, and cannot write a real chat or Library.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
INSTALL = ROOT / "install-ieh.py"
NAME = "ieh-user-guide.zh-CN.md"
ENV = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}


class Tools:
    """Each tool's result and the separately observable object may disagree."""

    def __init__(self, iid):
        self.ctx = dict(owner="owner-test11", original_owner="owner-test11",
                        room="chat-test22", original_room="chat-test22",
                        owner_private=True, original_chat=True, dot_root=True,
                        library=True, messages=True, installation_id=iid)
        self.log, self.items, self.index = [], {}, {}
        self.failure = self.change = None

    def context(self):
        return dict(self.ctx)

    def register(self, kind, attempt, data, attachment=None):
        key = "book-test33" if kind == "manual" else "msg-test-" + str(len(self.log))
        version = "version-test44" if kind == "manual" else None
        fields = dict(owner=self.ctx["owner"], room=self.ctx["room"], object_id=key, version_id=version)
        ack = dict(fields, attempt_id=attempt, accepted=True)
        self.items[key] = dict(fields, data=data, dot_authored=True, private=True,
                               files=[] if attachment is None else [attachment])
        self.index[kind, attempt] = ack
        return dict(ack)

    def put_manual(self, owner, attempt, name, guide):
        self.log.append(("upload", owner, name, guide))
        if self.failure == "denied":
            raise PermissionError("owner-test11")
        ack = self.register("manual", attempt, guide)
        if self.failure == "lost_upload":
            raise TimeoutError("chat-test22")
        if self.failure == "moved":
            self.ctx["room"] = "chat-other"
        return ack

    def send_message(self, room, attempt, body, attachment):
        kind = "message" if attachment is None else "attachment" if body.startswith("补上") else "combined"
        self.log.append((kind, room, body, attachment))
        ack = self.register(kind, attempt, body.encode(), attachment)
        if self.change:
            self.items["book-test33"].update(self.change)
        if self.failure == "lost_message":
            raise ConnectionError("msg-test-2")
        if self.failure == "partial":
            self.items[ack["object_id"]]["files"] = []
        return ack

    def lookup(self, item, attempt):
        return self.index.get((item, attempt))

    def readback(self, item, ack):
        if item == "manual" and self.failure == "library_offline":
            raise ConnectionError("book-test33")
        return dict(self.items[ack["object_id"]])


@unittest.skipUnless(INSTALL.is_file(), "requires the installer in the source checkout")
class HostBridge(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="ieh-host-probe-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.prefix = root / "私有 fixture"
        self.release = self.prefix / "current" / "ieh"
        self.installed = self.install()
        self.assertEqual(self.installed["status"], "pending")
        self.host = Tools(self.installed["installation_id"])
        # Never use a module from another fixture or checkout for this prefix.
        server = self.release / "server"
        guard = mock.patch.dict(sys.modules)
        guard.start()
        self.addCleanup(guard.stop)
        for path in server.glob("ieh*.py"):
            sys.modules.pop(path.stem, None)
        # The connection validator imports the installed ledger lazily.
        path_guard = mock.patch.object(sys, "path", [str(server), *sys.path])
        path_guard.start()
        self.addCleanup(path_guard.stop)
        import ieh_onboard_dot
        self.dot = ieh_onboard_dot
        self.assertEqual(Path(self.dot.__file__).resolve().parent, server.resolve())

    def install(self):
        # Test-only pin for a previously verified fixture, not a trust procedure.
        inventory = ROOT / "ieh/EXTERNAL-BUNDLE-MANIFEST.json"
        pin = hashlib.sha256(inventory.read_bytes()).hexdigest()
        cmd = ["/usr/bin/python3", "-I", "-B", "-S", INSTALL, "--prefix", self.prefix,
               "--manifest-sha256", pin]
        run = subprocess.run(cmd, capture_output=True, env=ENV, cwd=self.prefix.parent, timeout=100)
        self.assertEqual((run.returncode, run.stderr), (0, b""), run.stdout)
        output = json.loads(run.stdout)
        self.assertEqual(output["installation"], "current_verified")
        self.assertEqual(output["external_verified_count"], 0)
        return output["onboarding"]

    def cli(self, action="status", request=None):
        payload = None if request is None else json.dumps(request).encode()
        if payload:
            self.redacted(payload)
        cmd = [self.release / "bin/ieh-onboard-dot", action, "--prefix", self.prefix]
        run = subprocess.run(cmd, input=payload, capture_output=True, env=ENV,
                             cwd=self.prefix.parent, timeout=60)
        self.assertEqual((run.returncode, run.stderr), (0, b""), run.stdout)
        self.redacted(run.stdout)
        return json.loads(run.stdout)

    def redacted(self, data):
        for token in (b"owner-test11", b"chat-test22", b"book-test33", b"version-test44", b"msg-test-"):
            self.assertNotIn(token, data)

    def drive(self):
        view = self.dot.deliver(self.prefix, self.host)
        self.redacted(json.dumps(view).encode())
        self.redacted((self.prefix / "onboarding/state.json").read_bytes())
        self.assertIs(view["automatic_dispatch"], False)
        self.assertIs(view["native_host_connected"], False)
        self.assertIs(view["task_authorized"], False)
        self.assertFalse((self.prefix / "work").exists())
        return view

    def effects(self):
        return [x[0] for x in self.host.log]

    def test_single_original_message_and_verified_guide_no_duplicate_on_install(self):
        result = self.drive()
        self.assertEqual(result["status"], "delivered")
        self.assertEqual(result["external_verified_count"], 0)
        book = (self.release / "docs" / NAME).read_bytes()
        self.assertEqual(self.host.log, [
            ("upload", "owner-test11", NAME, book),
            ("combined", "chat-test22", self.installed["message"]["text"], "book-test33")])
        self.assertEqual(len({result[key]["evidence_sha256"] for key in self.dot.ITEMS}), 3)
        self.assertEqual(self.cli()["status"], "delivered")
        self.assertEqual(self.install()["status"], "delivered")
        self.assertEqual(self.drive()["action"], "already_delivered")
        self.assertEqual(self.effects(), ["upload", "combined"])

    def test_no_host_wrong_scope_or_missing_permission(self):
        self.assertEqual(self.dot.deliver(self.prefix, None)["action"], "host_unavailable")
        for key, bad in (("owner", "stranger"), ("room", "elsewhere"), ("owner_private", False),
                         ("dot_root", False), ("original_chat", False), ("messages", 1)):
            with self.subTest(key=key), mock.patch.dict(self.host.ctx, {key: bad}):
                self.assertEqual(self.drive()["status"], "blocked")
        self.host.ctx.update(messages=False, library=False)
        self.assertEqual(self.drive()["status"], "pending")
        self.assertEqual(self.cli()["status"], "pending")
        self.assertFalse(self.effects())

    def test_text_first_when_library_unavailable_attach_later(self):
        self.host.ctx.update(library=False)
        self.assertEqual(self.drive()["message"]["status"], "verified")
        self.assertEqual(self.drive()["action"], "await_library")
        self.host.ctx.update(library=True)
        self.assertEqual(self.drive()["status"], "delivered")
        self.assertEqual(self.effects(), ["message", "upload", "attachment"])
        self.assertEqual(self.host.log[-1][2], self.dot.FOLLOWUP)

    def test_only_manual_until_original_messages_are_available(self):
        self.host.ctx.update(messages=False)
        self.assertEqual(self.drive()["action"], "await_messages")
        self.assertEqual(self.effects(), ["upload"])
        self.host.ctx.update(messages=True)
        self.assertEqual(self.drive()["status"], "delivered")
        self.assertEqual(self.effects(), ["upload", "combined"])

    def test_denied_library_no_retry_even_when_permission_returns(self):
        self.host.failure = "denied"
        self.assertEqual(self.drive()["message"]["status"], "verified")
        self.host.failure = None
        result = self.drive()
        self.assertEqual(result["manual"]["status"], "sending")
        self.assertIs(result["granted"], False)
        self.assertEqual(self.effects(), ["upload", "message"])

    def test_lost_library_receipt_reconcile_same_object_before_supplement(self):
        self.host.failure = "lost_upload"
        self.assertEqual(self.drive()["manual"]["status"], "sending")
        self.assertEqual(self.effects(), ["upload", "message"])
        self.host.failure = None
        self.assertEqual(self.drive()["status"], "delivered")
        self.assertEqual(self.effects(), ["upload", "message", "attachment"])

    def test_library_readback_offline_requires_recheck(self):
        self.host.failure = "library_offline"
        self.assertEqual(self.drive()["manual"]["status"], "sending")
        self.host.failure = None
        self.assertEqual(self.drive()["status"], "delivered")
        self.assertEqual(self.effects(), ["upload", "message", "attachment"])

    def test_lost_message_ack_reconcile_only(self):
        self.host.failure = "lost_message"
        self.assertEqual(self.drive()["status"], "blocked")
        self.assertEqual(self.cli()["message"]["status"], "sending")
        self.host.failure = None
        self.assertEqual(self.drive()["status"], "delivered")
        self.assertEqual(self.effects(), ["upload", "combined"])

    def test_same_message_partial_then_confirmed(self):
        self.host.failure = "partial"
        self.assertEqual(self.drive()["action"], "reconcile_combined")
        self.assertEqual(self.drive()["message"]["status"], "verified")
        self.host.items["msg-test-2"]["files"] = ["book-test33"]
        self.assertEqual(self.drive()["status"], "delivered")
        self.assertEqual(self.effects(), ["upload", "combined"])

    def test_never_redirect_after_context_switch(self):
        self.host.failure = "moved"
        self.assertEqual(self.drive()["status"], "blocked")
        self.assertEqual(self.cli()["manual"]["status"], "sending")
        self.assertEqual(self.effects(), ["upload"])

    def test_entry_replaced_with_same_id_or_changed_content(self):
        self.host.change = dict(version_id="version-new")
        self.assertEqual(self.drive()["status"], "blocked")
        mirror = self.host.items["book-test33"]
        mirror.update(version_id="version-test44", data=b"unrelated")
        self.assertEqual(self.drive()["status"], "blocked")
        self.assertNotEqual(self.cli()["status"], "delivered")
        self.assertEqual(self.effects(), ["upload", "combined"])

    def test_private_adapter_projections_drive_installed_cli(self):
        ctx = self.host.context()
        grant = self.cli("next", self.dot.project_next(ctx))
        self.assertIs(grant["granted"], True)
        self.assertEqual(grant["action"], "upload_manual")
        book = (self.release / "docs" / NAME).read_bytes()
        manual = self.host.put_manual(ctx["owner"], grant["attempt_id"], NAME, book)
        rb = self.host.readback("manual", manual)
        proof = self.dot.project(ctx, grant, manual, rb)
        self.assertEqual(self.cli("observe", proof)["manual"]["status"], "verified")
        grant = self.cli("next", self.dot.project_next(ctx, manual))
        self.assertEqual(grant["action"], "send_combined")
        self.assertIs(grant["granted"], True)
        sent = self.host.send_message(ctx["room"], grant["attempt_id"], grant["body"], manual["object_id"])
        rb = self.host.readback("combined", sent)
        self.assertEqual(self.host.readback("manual", manual)["data"], book)
        proof = self.dot.project(ctx, grant, sent, rb, manual)
        self.assertEqual(self.cli("observe", proof)["status"], "delivered")
        self.assertEqual(self.drive()["action"], "already_delivered")
        self.assertEqual(self.effects(), ["upload", "combined"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
