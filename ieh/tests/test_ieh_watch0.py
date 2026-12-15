"""Real CLI against fresh private external ledgers; no live grants or host."""
import base64
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import struct
import sys
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_parent6_external_integration as fixture


CLI = fixture.PACKAGE / "bin" / "ieh-watch0"


def _chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def _png(*, color=2, hidden=b"", pixel=b"\0\xaa\xbb\xcc", stream=b"", size=(1, 1)):
    return (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", struct.pack(">IIBBBBB", *size, 8, color, 0, 0, 0))
            + hidden + _chunk(b"IDAT", zlib.compress(pixel) + stream) + _chunk(b"IEND", b""))


def _post(text="桥墩已对齐，继续核对岸线。", image=_png()):
    data = {"summary": text}
    if image is not None:
        data["png_base64"] = base64.b64encode(image).decode("ascii")
    return data


class Watch0(unittest.TestCase):
    def setUp(self):
        f = self.f = fixture.ExternalIntegration()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f._prepared(seats=(1, 2))
        self.owner = f._file(f.base / "owner", f.owner.encode())
        self.scope = ["--state", f.state, "--goal-id", fixture.GOAL_ID, "--project-id", f.project]

    def _call(self, action, *args, scope=None, data=None, ok=True):
        proc = self.f._call([CLI, action, *(self.scope if scope is None else scope), *args], body=data)
        if ok:
            self.assertEqual((proc.returncode, proc.stderr), (0, b""))
        else:
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(proc.stdout, b"")
        for private in (self.f.owner, self.f._binding(1), self.f._worker_id(1), str(self.f.base), fixture.GOAL.strip()):
            self.assertNotIn(private.encode(), proc.stderr + proc.stdout)
        return proc.stdout

    def _status(self, **kwargs):
        status = json.loads(self._call("status", **kwargs))
        self.assertEqual(status["schema"], "ieh.watch0/v1")
        self.assertEqual([row["seat"] for row in status["seats"]], [6, 1, 2, 3, 4, 5])
        self.assertTrue(status["read_only"])
        self.assertFalse(status["native_host_connected"] or status["background_wake"])
        return status

    def _row(self, n=1):
        return next(r for r in self._status()["seats"] if r["seat"] == n)

    def _start(self):
        op = self.f._claim(1)
        self.f._started(op)
        return op

    @staticmethod
    def _select(row):
        return ["--seat", row["seat"], "--operation", row["operation_id"] or "parent", "--version", row["version"]]

    def _register(self, row, *, data=None, ok=True, cap=None, attested=True):
        if cap is None:
            cap = (["--parent-key-file", self.owner] if row["seat"] == 6
                   else ["--token-file", self.f.seats[row["seat"]]])
        args = self._select(row) + cap + (["--safe-for-owner"] if attested else [])
        raw = self._call("register", *args, data=_post() if data is None else data, ok=ok)
        if ok:
            result = json.loads(raw)
            if row["seat"] != 6:
                self.assertEqual(result["status"], "staged_for_parent6_review")
                result = self._release(row, result["draft_sha256"])
            self.assertEqual(result["status"], "registered")
            self.assertNotEqual(result["version"], row["version"])
            return result

    def _release(self, row, review_sha256, *, ok=True, key=None):
        return json.loads(self._call("release", *self._select(row), "--parent-key-file", key or self.owner,
                                     "--safe-for-owner", "--review-sha256", review_sha256, ok=ok)) if ok else self._call(
            "release", *self._select(row), "--parent-key-file", key or self.owner,
            "--safe-for-owner", "--review-sha256", review_sha256, ok=False)

    def _image(self, row, *, sha=None, **kwargs):
        return self._call("image", *self._select(row), "--sha256", sha or row["image"]["sha256"], **kwargs)

    def test_receipts_only_status_unclaimed_claimed_started_settled(self):
        self.assertEqual(self._row()["reason"], "awaiting_start")
        self.assertIsNone(self._row()["version"])
        self.assertIsNone(self._row(3)["operation_id"])
        op = self.f._claim(1)
        row = self._row()
        self.assertEqual(row["reason"], "awaiting_reconciliation")
        self.assertEqual(row["operation_id"], op["operation_id"])
        self.assertIsNone(row["version"])
        self.f._started(op)
        status = self._status()
        self.assertEqual(status["status"], "observed")
        self.assertEqual(status["seats"][1]["status"], "working")
        self.assertEqual(status["seats"][1]["receipt"]["kind"], "STARTED")
        self.assertEqual(status["seats"][0]["status"], "unknown")
        self.f._submit(op, fixture.READY)
        before = self.f._private_snapshot(self.f.base)
        terminal = self._row()
        self.assertEqual(before, self.f._private_snapshot(self.f.base))
        self.assertEqual((terminal["operation_status"], terminal["verdict"]), ("SUCCEEDED", "MET"))
        self.assertNotIn(fixture.READY["reply"], str(terminal))

    def test_owner_and_worker_image_roundtrip_and_read_only(self):
        self._start()
        db = self.f.state / fixture.DB
        initial = db.read_bytes()
        for n in (1, 6):
            old = self._row(n)
            registered = self._register(old)
            row = self._row(n)
            self.assertEqual(row["version"], registered["version"])
            self.assertEqual(row["summary"], _post()["summary"])
            self.assertEqual(row["image"]["sha256"], hashlib.sha256(_png()).hexdigest())
            self.assertNotIn("png_base64", row)
            self.assertIsInstance(row["registered_at_ms"], int)
            before = self.f._private_snapshot(self.f.base)
            self.assertEqual(self._image(row), _png())
            self._image(row, sha="0" * 64, ok=False)
            self._register(old, ok=False)
            self.assertEqual(before, self.f._private_snapshot(self.f.base))
            self._register(row, data=_post("准备验收。", None))
            self.assertIsNone(self._row(n)["image"])
            self._image(row, ok=False)
        self.assertEqual(initial, db.read_bytes())

    def test_old_ack_is_history_not_liveness_or_filename(self):
        self._start()
        self._register(self._row())
        row = self._row()
        now = row["registered_at_ms"] + 60_000
        code = (
            "import sys,json;sys.path.insert(0,sys.argv[1]);import ieh_watch0 as w;"
            "w._now=lambda:int(sys.argv[2]);scope=sys.argv[3:];"
            "r=w.read_status(*scope)['seats'][1];"
            "assert w.read_image(*scope,seat=1,operation=r['operation_id'],"
            "version=r['version'],sha256=r['image']['sha256']);print(json.dumps(r))")
        actual = self.f._json(self.f._call([sys.executable, "-I", "-S", "-B", "-c", code,
                                          fixture.PACKAGE / "server", now, *self.scope[1::2]]))
        self.assertEqual((actual["status"], actual["reason"]), ("unknown", "expired"))
        self.assertEqual(actual["historical"]["kind"], "STARTED")
        self.assertEqual(actual["registered_at_ms"], row["registered_at_ms"])
        self.assertIsNone(actual["receipt"])

    def test_accepted_keeps_terminal_history_without_a_live_receipt_or_image(self):
        op = self._start()
        self._register(self._row())
        published = self._row()
        self.f._submit(op, fixture.READY)
        second = self.f._claim(2)
        self.f._started(second)
        self.f._submit(second, fixture.READY)
        self.f._accept(op)
        done = self._status()
        self.assertEqual(done["goal_status"], "ACCEPTED")
        for n in (1, 2):
            row = done["seats"][n]
            self.assertEqual((row["status"], row["reason"], row["verdict"]), ("unknown", "goal_inactive", "MET"))
            self.assertEqual((row["historical"]["source"], row["historical"]["kind"]),
                             ("external_pull", "SUCCEEDED"))
            self.assertEqual(row["historical"]["goal_epoch"] + 1, done["goal_epoch"])
            self.assertTrue(all(row[k] is None for k in ("receipt", "image", "version", "summary")))
        self._image(published, ok=False)

    def test_signed_failure_is_neither_success_nor_a_live_share(self):
        # The public worker CLI emits STARTED and submission receipts.
        # Its storage API can also receive verified, scoped failure frames.
        self._start()
        self._register(self._row())
        old = self._row()
        code = (
            "import sys,time;sys.path.insert(0,sys.argv[1]);"
            "import ieh_parent6_external as e;"
            "from ieh_parent6_external_state import Parent6ExternalState;"
            "token=e.valid_token(e.loads(e.read_file(sys.argv[3],4096),4096,'invalid'));"
            "ticket=e.get_ticket(sys.argv[3]+'.claim',token);"
            "state=Parent6ExternalState(sys.argv[2]);"
            "op=state.record_worker_receipt(**e.args_for(token),round=ticket['round'],"
            "operation_id=ticket['operation_id'],expected_epoch=ticket['goal_epoch'],"
            "claim_ticket=ticket['claim_ticket'],receipt_id='test-backend-failure',sequence=2,"
            "kind='FAILED',evidence_sha256='4'*64,observed_at_ms=e.now_ms());"
            "assert op['status']=='FAILED'")
        proc = self.f._call([sys.executable, "-I", "-S", "-B", "-c", code, fixture.PACKAGE / "server",
                            self.f.state / fixture.DB, self.f.seats[1]])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        row = self._row()
        self.assertEqual((row["operation_status"], row["status"], row["verdict"]), ("FAILED", "idle", None))
        self.assertEqual(row["receipt"]["kind"], "FAILED")
        self.assertIsNone(row["version"])
        self._image(old, ok=False)

    def test_rollover_and_pause_invalidate_worker_and_parent(self):
        op = self._start()
        self._register(self._row())
        self._register(self._row(6))
        old = (self._row(), self._row(6))
        measured = self.f._submit(op, fixture.NOT_READY)
        self.f._parent("offer", "--seat", 1, "--after", op["operation_id"],
                       "--review-verdict-sha256", measured["verdict_evidence_sha256"])
        for item in old:
            self._image(item, ok=False)
            self.assertIsNone(self._row(item["seat"])["summary"])
        self._start()
        self._register(self._row())
        new = self._row()
        self.f._parent("pause")
        closed = self._status()
        self.assertEqual(closed["goal_status"], "PAUSED")
        self.assertTrue(all(row["image"] is None and row["version"] is None for row in closed["seats"]))
        self._image(new, ok=False)
        self.f._parent("resume")
        self._image(new, ok=False)

    def test_scope_token_bound_and_invalid_cli_never_echoes(self):
        self._start()
        row = self._row()
        self._register(row, cap=["--token-file", self.f.seats[2]], ok=False)
        self._register(row, cap=["--parent-key-file", self.owner], ok=False)
        self._register(self._row(6), cap=["--token-file", self.f.seats[1]], ok=False)
        self._register(row, attested=False, ok=False)
        self._call("status", "--token-file", self.f.seats[1], ok=False)
        self._call("status", "--goal-id", self.f.owner, ok=False)
        self._call("register", "--seat", "1", "--operation", "0" * 32, "--version", row["version"],
                   "--token-file", self.f.seats[1], "--safe-for-owner", data=_post(), ok=False)
        self.assertEqual(self._row()["version"], row["version"])
        self._register(row)
        row = self._row()
        for pos, wrong in ((1, self.f.base / "missing"), (3, "1"*64), (5, "2"*64)):
            scope = self.scope.copy()
            scope[pos] = wrong
            self.assertNotEqual(self._status(scope=scope)["status"], "observed")
            self._image(row, scope=scope, ok=False)
        self.assertFalse((self.f.base / "missing").exists())

    def test_no_payload_paths_hidden_text_transparency_metadata_or_tail(self):
        self._start()
        row = self._row()
        for image in [b"", b"GIF89a", _png() + b"extra", _png(hidden=_chunk(b"tEXt", b"path\0private")),
                      _png(color=6, pixel=b"\0\x71\x81\x7e\0"), _png(pixel=b"\x05\x80\x80\x80"),
                      _png()[:-1], _png(size=(8192, 8192)), _png(stream=zlib.compress(b"hidden"))]:
            self._register(row, data=_post(image=image), ok=False)
        for data in ({"summary": "本机", "path": str(self.owner)}, _post("key\nanother"),
                     _post("秘密 " + self.f.owner), _post("\u202eabc"), _post("file:///private/file.png")):
            self._register(row, data=data, ok=False)
        opaque = _png(color=6, pixel=b"\0\x71\x81\x7e\xff")
        self._register(row, data=_post(image=opaque))
        self.assertEqual(self._image(self._row()), opaque)

    def test_deny_tamper_copy_and_links(self):
        self._start()
        self._register(self._row())
        row = self._row()
        stage = self.f.state / ".ieh-watch0-1.stage"
        self.assertEqual(stage.stat().st_mode & 0o777, 0o600)
        saved = self.f.base / "saved"
        os.link(stage, saved)
        self._image(row, ok=False)
        self.assertIsNone(self._row()["summary"])
        saved.unlink()
        stage.rename(saved)
        stage.symlink_to(saved)
        self._image(row, ok=False)
        self.assertIsNone(self._row()["summary"])
        stage.unlink()
        self.f._file(stage, saved.read_bytes())
        self.assertIsNone(self._row()["summary"])
        stage.unlink()
        saved.rename(stage)
        blob = stage.read_bytes()
        stage.write_bytes(blob[:-1] + bytes([blob[-1] ^ 255]))
        self.assertIsNone(self._row()["image"])
        stage.write_bytes(blob)
        stage.chmod(0o644)
        self.assertIsNone(self._row()["summary"])
        stage.chmod(0o600)
        stage.write_bytes(blob.replace(b'"width":1', b'"width":7'))
        self.assertIsNone(self._row()["image"])

    def test_ledger_receipt_corruption_is_not_a_real_operation(self):
        op = self._start()
        self._register(self._row())
        row = self._row()
        with sqlite3.connect(self.f.state / fixture.DB) as db:
            db.execute("UPDATE receipts SET frame_sha256=? WHERE operation_id=?",
                       ("9"*64, op["operation_id"]))
        self._image(row, ok=False)
        self.assertIsNone(self._row()["version"])

    def test_image_rechecks_the_open_descriptor_before_releasing_bytes(self):
        self._start()
        self._register(self._row())
        row = self._row()
        # Hold the replacement in an isolated anonymous process, triggered
        # deterministically between the original read and its final stat.
        code = """
import sys, os
sys.path.insert(0, sys.argv[1])
import ieh_watch0 as w
scope = sys.argv[2:5]
path = w.Path(scope[0]) / w._name(1)
original = w._png
observed = []
def swap(raw):
    observed.append(True)
    path.rename(path.with_suffix('.saved'))
    path.write_bytes(b'not a share')
    return original(raw)
w._png = swap
try:
    w.read_image(*scope,seat=1,operation=sys.argv[5],version=sys.argv[6],sha256=sys.argv[7])
except (ValueError, OSError):
    assert observed
else:
    raise AssertionError('replacement during image validation was accepted')
"""
        proc = self.f._call([sys.executable, "-I", "-S", "-B", "-c", code, fixture.PACKAGE / "server",
                            *self.scope[1::2], row["operation_id"], row["version"], row["image"]["sha256"]])
        self.assertEqual((proc.returncode, proc.stdout), (0, b""), proc.stderr)
        self._image(row, ok=False)

    def test_concurrent_publishers_exact_version_has_only_one_winner(self):
        self._start()
        row = self._row()
        args = [CLI, "register", *self.scope, *self._select(row),
                "--token-file", self.f.seats[1], "--safe-for-owner"]
        methods = [lambda text=text: self.f._call(args, body=_post(text)) for text in ("第一幅", "第二幅")]
        results = self.f._simultaneous(*methods)
        self.assertEqual(sorted(p.returncode for p in results), [0, 4])
        winner = json.loads(next(p.stdout for p in results if p.returncode == 0))
        self.assertIsNone(self._row()["summary"])
        self._release(row, winner["draft_sha256"])
        self.assertIn(self._row()["summary"], {"第一幅", "第二幅"})

    def test_legacy_python_alias_and_independent_cli_state_separation(self):
        f = self.f
        before = f._private_snapshot(f.state)
        legacy = [sys.executable, "-I", "-B", fixture.PACKAGE / "server/ieh_parent6_external.py"]
        audit = f._json(f._call([*legacy, "--state", f.state, "--parent-key-file", self.owner,
                                "reconcile", "--goal-id", fixture.GOAL_ID, "--project-id", f.project,
                                "--expected-epoch", 1]))
        self.assertEqual(audit["status"], "reconciliation_observed")
        self.assertFalse(audit["redispatch_authorized"])
        generic = f._call([fixture.PACKAGE / "bin/ieh", "--state", f.state, "goal-start", "math", "--pending"])
        self.assertNotEqual(generic.returncode, 0)
        board = f._call([fixture.PACKAGE / "bin/ieh-seat-feed", "--state-dir", f.state, "init"])
        self.assertNotEqual(board.returncode, 0)
        self.assertEqual(f._private_snapshot(f.state), before)
        separate = f.base / "fixture-only"
        separate.mkdir(mode=0o700)
        local = f._call([fixture.PACKAGE / "bin/ieh", "--state", separate, "goal-start", "math", "--pending"])
        self.assertEqual(local.returncode, 0, local.stderr)
        self.assertTrue((separate / "ieh-modes.json").is_file())

    def test_mcp_readonly_on_empty_fixture_and_does_not_expose_dispatch(self):
        empty = self.f.base / "empty-private-fixture"
        empty.mkdir(mode=0o700)
        before = self.f._private_snapshot(empty)
        names = ("ieh_goal_status", "ieh_goal_evidence", "ieh_host_status", "ieh_parent6_offer")
        replies = []
        for name in names:
            packet = {"jsonrpc":"2.0", "id":1, "method":"tools/call", "params":{"name":name,"arguments":{}}}
            p = self.f._call([fixture.PACKAGE / "bin/ieh","--state",empty,"mcp-stdio"], body=packet)
            self.assertEqual(p.returncode, 0, p.stderr)
            replies.append(json.loads(p.stdout))
        self.assertTrue(all("result" in r for r in replies[:3]))
        self.assertEqual(replies[-1]["error"]["message"], "invalid_tool_arguments")
        self.assertEqual(self.f._private_snapshot(empty), before)

    def test_dot0_fault_audit_exact_epoch_no_writer_no_native_route(self):
        self._start()
        f = self.f
        dot = [fixture.PACKAGE / "bin/ieh-dot0", "fault-audit", *self.scope, "--expected-epoch"]
        before = f._private_snapshot(f.state)
        result = f._json(f._call([*dot, 1]))
        self.assertEqual(result["status"], "fault_audit_observed")
        self.assertEqual([row["seat"] for row in result["checkpoints"]], [1])
        for key in ("native_same_seat_resume_supported", "parent6_fault_confirmed", "old_execution_exit_confirmed",
                    "resume_performed", "automatic_dispatch", "host_restart_performed"):
            self.assertIs(result[key], False)
        self.assertIs(result["read_only"], True)
        stale = f._json(f._call([*dot, 2]), rc=4)
        self.assertEqual(stale["status"], "unverified")
        self.assertNotIn("checkpoints", stale)
        self.assertEqual(f._private_snapshot(f.state), before)

    def test_child_draft_private_exact_parent_review_and_no_repeat(self):
        self._start()
        row = self._row()
        chosen = _post("阶段记录，等待复核。")
        stage = json.loads(self._call("register", *self._select(row), "--token-file", self.f.seats[1],
                                      "--safe-for-owner", data=chosen))
        self.assertEqual((stage["status"], stage["version"], stage["visible_to_audit"]),
                         ("staged_for_parent6_review", row["version"], False))
        self.assertIsNone(self._row()["summary"])
        self._image(row, sha=hashlib.sha256(_png()).hexdigest(), ok=False)
        self._call("review", *self._select(row), "--parent-key-file", self.f.seats[2], ok=False)
        self._release(row, stage["draft_sha256"], key=self.f.seats[1], ok=False)
        self._release(row, "c"*64, ok=False)
        review = json.loads(self._call("review", *self._select(row), "--parent-key-file", self.owner))
        self.assertEqual((review["draft_sha256"], review["summary"], review["png_base64"]),
                         (stage["draft_sha256"], chosen["summary"], chosen["png_base64"]))
        self._release(row, review["draft_sha256"])
        final = self._row()
        self.assertEqual(final["parent6_review_sha256"], review["draft_sha256"])
        self.assertEqual(self._image(final), _png())
        self._release(row, review["draft_sha256"], ok=False)
        self._release(final, review["draft_sha256"], ok=False)


if __name__ == "__main__":
    unittest.main()
