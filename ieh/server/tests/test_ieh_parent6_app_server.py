"""Real no-model App Server entry plus separate event-mapping contract tests."""
from dataclasses import replace
import hashlib
import hmac
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

SERVER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER))

from ieh_parent6_app_server import AuthorizedTurnObserver, ProtocolRefused, ReadOnlyStdio, TurnLink, decode_frame, real_probe
from ieh_parent6_continue import Operation, canonical

NOW = 1773000000000
KEY = b"anonymous-observer-test-not-production"


def proof(t):
    return hmac.new(KEY, canonical(t), hashlib.sha256).hexdigest()


def verify_link(op, link, ack, p):
    return type(p) is str and hmac.compare_digest(p, proof([op.identity, link.turn_key, link.rpc_id, ack]))


def verify_event(link, seq, frame, p):
    return type(p) is str and hmac.compare_digest(p, proof([link.turn_key, seq, frame]))


class ObserverContract(unittest.TestCase):
    def setUp(self):
        self.o = AuthorizedTurnObserver(verify_link=verify_link, verify_frame=verify_event, clock_ms=lambda: NOW)
        self.op = Operation("a"*64, 2, "child-instance", 1, 1, "b"*32, "ieh-req-1")
        self.link = TurnLink(self.op.identity, "official-pipe", "generation-1", 24, "native-thread", "native-turn")
        self.ack = {"id": 24, "result": {"turn": {"id": "native-turn", "status": "inProgress", "items": []}}}

    def attach(self, observer=None):
        return (observer or self.o).attach(self.op, self.link, self.ack,
            proof=proof([self.op.identity, self.link.turn_key, self.link.rpc_id, self.ack]))

    def frame(self, method="turn/started", status="inProgress", **kw):
        return {"method": method, "params": {"threadId": kw.get("thread", "native-thread"),
                "turn": {"id": kw.get("turn", "native-turn"), "status": status,
                         "items": [{"type": "agentMessage", "text": "SENSITIVE PRIVATE TEXT"}]}}}

    def consume(self, n, frame, *, connection=None, ext_proof=None):
        return self.o.consume(*(connection or self.link.channel), n, frame,
                              proof=ext_proof if ext_proof is not None else proof([self.link.turn_key,n,frame]))

    def test_ack_only_link_start_and_terminal_separate_from_goal(self):
        self.assertEqual(self.attach(), "linked_ack_not_started")
        self.assertIsNone(self.consume(1, self.ack))
        start = self.consume(2, self.frame())
        self.assertEqual((start["kind"], start["sequence"]), ("STARTED", 1))
        self.assertNotIn("SENSITIVE", json.dumps(start))
        self.assertEqual(self.attach(), "already_linked")
        self.assertIsNone(self.consume(3, self.frame()))
        end = self.consume(4, self.frame("turn/completed", "completed"))
        self.assertEqual((end["kind"], end["sequence"], end["goal_satisfied"], end["runtime_authority"]),
                         ("TERMINAL_OBSERVED", 2, False, False))
        self.assertIsNone(self.consume(5, self.frame("turn/completed", "completed")))

    def test_no_truth_from_unrelated_or_forged_events_and_old_epoch(self):
        with self.assertRaisesRegex(ProtocolRefused, "trusted_receiver_not_connected"):
            self.attach(AuthorizedTurnObserver())
        self.attach()
        self.assertIsNone(self.consume(1, self.frame(), ext_proof={"official": True}))
        self.assertIsNone(self.consume(1, self.frame(thread="other-thread")))
        self.assertIsNone(self.consume(1, self.frame(turn="other-turn")))
        self.assertIsNone(self.consume(1, self.frame(), connection=("official-pipe","wrong-epoch")))
        self.assertEqual(self.o.detach(*self.link.channel),1)
        self.assertIsNone(self.consume(2,self.frame()))
        with self.assertRaisesRegex(ProtocolRefused, "invalid_native_turn_link"):
            self.attach()

    def test_terminal_before_start_cannot_later_be_replayed_as_fresh(self):
        self.attach()
        end = self.frame("turn/completed", "completed")
        self.assertIsNone(self.consume(4, end))
        self.assertIsNone(self.consume(3, self.frame()))
        self.assertIsNone(self.consume(4, end))

    def test_trusted_own_receiver_pre_ack_notification_can_be_matched_after_ack(self):
        self.attach()
        s = self.frame()
        e = self.frame("turn/completed", "failed")
        frames = ((1,s,proof([self.link.turn_key,1,s])), (2,e,proof([self.link.turn_key,2,e])))
        out = self.o.consume_before_ack(self.link, frames)
        self.assertEqual([r["native_turn_status"] for r in out],["inProgress", "failed"])

    def test_mismatched_ack_and_duplicate_twice_bound_native_turn_deny(self):
        wrong = replace(self.link, rpc_id=25)
        with self.assertRaisesRegex(ProtocolRefused,"missing_exact_turn_start_ack"):
            self.o.attach(self.op, wrong, self.ack, proof="x")
        self.attach()
        other = replace(self.op, seat=3, operation_id="c"*32)
        link = replace(self.link, operation_identity=other.identity)
        p = proof([other.identity,link.turn_key,link.rpc_id,self.ack])
        with self.assertRaisesRegex(ProtocolRefused,"native_turn_conflicts_with_another_operation"):
            self.o.attach(other,link,self.ack,proof=p)

    def test_probe_statically_denies_model_or_history_rpcs(self):
        stream = ReadOnlyStdio(None)
        stream.state = "READY"
        for method in ("turn/start","thread/start","thread/resume","thread/turns/list",
                       "thread/goal/set", "account/login/start"):
            with self.assertRaisesRegex(ProtocolRefused,"model_or_unapproved_rpc_denied"):
                stream._request(method,{})
        with self.assertRaisesRegex(ProtocolRefused, "only_fresh_synthetic_thread_allowed"):
            stream._request("thread/read", {"threadId": "any-user-thread", "includeTurns": True})
        with self.assertRaisesRegex(ProtocolRefused, "alternate_codex_binary_must_be_independently_pinned"):
            real_probe(codex="/untrusted/path")
        for raw in (b'{"id":1,"id":2}', b'{"id":NaN}', b'[]'):
            with self.assertRaises(ProtocolRefused):
                decode_frame(raw)


@unittest.skipUnless(os.getenv("IEH_CHECK_REAL_APP_SERVER") == "1", "explicit opt-in to real local no-model probe")
class RealAppServer(unittest.TestCase):
    def test_installed_official_cli_over_isolated_stdio(self):
        binary = SERVER.parent/"bin"/"ieh-parent6-app-server"
        p = subprocess.run([str(binary),"probe","--enable-goals"], capture_output=True,
                           check=True, text=True, timeout=30)
        native = json.loads(p.stdout)
        self.assertEqual(native["status"],"isolated_official_protocol_ready")
        self.assertTrue(native["isolated_no_loaded_threads"])
        self.assertTrue(native["goal_get_recognized_for_absent_thread"])
        self.assertFalse(native["real_worker_thread_verified"])
        self.assertFalse(native["any_model_or_session_started"])
        self.assertFalse(native["send_enabled"])


if __name__ == "__main__":
    unittest.main()
