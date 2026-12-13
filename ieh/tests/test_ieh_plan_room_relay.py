"""Actual CLI and original external worker; anonymous transport facts, no Chat calls."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
import shutil
import sys
import unittest
from unittest.mock import patch

import test_ieh_plan_work as fixture


class ExistingRoomRelayTest(unittest.TestCase):
    def setUp(self):
        self.base = fixture.ExternalPlanWorkTest()
        self.addCleanup(self.base.doCleanups)
        self.base.setUp()
        self.current = self.base.draft({
            "title": "同一会话核对候选", "objective": "确认已声明的回滚文案和两个数相加",
            "steps": [{"action": "file-expect-text", "input": "candidate.md", "value": "rollback"},
                      {"action": "sum-integers", "values": [17, 6]}],
        })
        self.rev = self.current["revision_sha256"]
        self.host = {"channel": "chatgpt", "room_id": fixture.ROOM,
                     "owner_id": fixture.OWNER, "direct_owner_room": True}

    def relay(self, action, packet=None, *, rc=0, cap=True, rev=None):
        return self.base.cmd("ieh-plan-room-relay", "--plan-state", self.base.plan,
                             "--expect", rev or self.rev, action, packet=packet, rc=rc,
                             cap=self.base.cap if cap and action != "status" else None)

    def stamp(self):
        return datetime.now(timezone.utc).isoformat()

    def prepare(self):
        return self.relay("prepare", self.host)

    def accepted_display(self, offer, ref="anon-card"):
        return {"presentation_sha256": offer["presentation_sha256"], "submitted_question": offer["question_args"],
                "receipt": {"channel": "chatgpt", "room_id": fixture.ROOM, "message_id": ref,
                            "status": "accepted", "created_at": self.stamp()}}

    def current_delivery(self, reply="anon-answer"):
        return {"delivery_channel": "chatgpt", "room_id": fixture.ROOM, "message_id": reply}

    def current_reply(self, inquiry, delivery, *, card="anon-card", agree=True):
        text = fixture.LABEL if agree else fixture.DECLINE
        return {"delivery": delivery, "lookup_sha256": inquiry["lookup_sha256"],
                "observed": {"before": [], "after": [], "partial": False,
                    "message": {"channel": "chatgpt", "room_id": fixture.ROOM,
                                "message_id": delivery["message_id"], "author_id": fixture.OWNER,
                                "reply_to_message_id": card, "created_at": self.stamp(), "text": text,
                                "selection": {"index": 0 if agree else 1, "label": text},
                                "unchanged_and_visible": True}},
                "current_and_unwithdrawn": True}

    def allow(self):
        self.relay("register", self.accepted_display(self.prepare()))
        event = self.current_delivery()
        request = self.relay("lookup-decision", event)
        return self.current_reply(request, event)

    def test_exact_current_room_through_relay_to_real_original_worker(self):
        before = self.base.goal_rows()
        self.assertEqual(len(before), 1)
        self.assertEqual(before[0][2], "STARTED")  # Not the Plan's STARTED.
        self.assertEqual(self.relay("status")["phase"], "not_prepared")
        p = self.prepare()
        self.assertEqual(p["phase"], "prepared_not_displayed")
        self.assertFalse(p["message_sent"])
        self.assertEqual(p["question_args"], {"destination": {"room_id": fixture.ROOM},
                         "question": self.current["question"], "options": self.current["options"]})
        self.assertEqual(self.relay("prepare", self.host, rc=4)["reason"],
                         "plan_relay_question_already_prepared_do_not_resend")
        shown = self.accepted_display(p)
        d = self.relay("register", shown)
        self.assertEqual(d, self.relay("register", shown))
        self.assertEqual(d["phase"], "displayed_waiting_owner")
        self.assertTrue(d["display_observed"])
        self.assertFalse(d["approval_recorded"] or d["start_observed"])
        incoming = self.current_delivery()
        exact = self.relay("lookup-decision", incoming)
        self.assertEqual(exact["read_args"], {"room_id": fixture.ROOM, "message_id": incoming["message_id"],
                                              "before": 0, "after": 0})
        self.assertFalse(exact["message_read_by_relay"])
        reply = self.current_reply(exact, incoming)
        reply["observed"]["message"]["selection"] = None  # Exact written same-card choice is accepted.
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(self.relay, "receive", reply) for _ in range(2)]
            first, again = [j.result() for j in jobs]
        self.assertEqual(first, again)
        self.assertEqual(first["phase"], "approved_waiting_original_worker")
        self.assertTrue(first["approval_recorded"])
        self.assertFalse(first["claim_observed"] or first["start_observed"] or first["worker_started_by_relay"])
        self.assertEqual(self.base.goal_rows(), before)
        self.assertNotEqual(first["operation_id"], self.base.op)
        self.assertEqual(first["work_operation_id"], self.base.op)

        # The ordinary 0 path is still a read-only observer, never a relay
        # caller (and never a way to claim the just-approved Plan).
        same_files = self.base.file_state(self.base.db, *self.base.plan.iterdir())
        project = self.base.goal_proc("status")["project_id"]
        chat = self.base.cmd("ieh-chat0", "--text", "0 做的怎么样了", "--goal-id", self.base.goal,
                             "--external-state", self.base.goal_dir, "--external-project-id", project)
        self.assertEqual([chat["actor"], chat["kind"]], ["dot_chat", "progress"])
        self.assertEqual(same_files, self.base.file_state(self.base.db, *self.base.plan.iterdir()))

        # Only the actual original worker, not a relay call, opens the real child.
        r = self.base.worker(first["operation_id"])
        self.assertEqual([row["value"] for row in r["result"]], [True, 23])
        after = self.relay("status")
        self.assertEqual(after["phase"], "completed")
        self.assertTrue(all(after[k] for k in ("display_observed", "approval_recorded", "claim_observed",
                                              "start_observed", "terminal_observed")))
        self.assertFalse(after["native_host_connected"] or after["worker_started_by_relay"])
        self.assertEqual(after["receipt_count"], 3)
        self.assertEqual(self.relay("receive", reply), after)
        self.base.worker(first["operation_id"], rc=4)
        goal = self.base.goal_proc("status", grant=self.base.grant)
        self.assertEqual(goal["operation"]["operation_id"], self.base.op)
        self.assertEqual(goal["operation"]["status"], "STARTED")
        unchanged = self.base.file_state(self.base.db, *self.base.plan.iterdir())
        self.relay("status")
        self.assertEqual(unchanged, self.base.file_state(self.base.db, *self.base.plan.iterdir()))
        self.assertNotIn(fixture.OWNER, str(after))
        self.assertNotIn(fixture.ROOM, str(after))

    def test_current_plan_terminal_survives_goal_round_close_and_successor_without_replay(self):
        packet = self.allow()
        approval = self.relay("receive", packet)
        self.assertEqual(approval, self.relay("receive", packet))
        self.assertEqual(approval["phase"], "approved_waiting_original_worker")
        self.assertEqual(approval["receipt_count"], 0)
        self.assertFalse(approval["start_observed"])
        plan_op = approval["operation_id"]
        new_reply = self.current_delivery("anon-second-approval")
        lookup = self.relay("lookup-decision", new_reply)
        repeat = self.relay("receive", self.current_reply(lookup,new_reply), rc=4)
        self.assertEqual(repeat["reason"], "plan_room_already_reserved")
        self.assertEqual(approval, self.relay("status"))

        done = self.base.worker(plan_op)
        self.assertEqual(done["status"], "completed")
        self.assertEqual(done["receipt_count"], 3)
        self.assertTrue(done["executed_by_original_worker"])
        exact = self.relay("status")
        spent = self.base.private(self.base.creds/"spent.claim", self.base.ticket.read_text())

        # Finish the Goal round independently of the Plan using the actual
        # authorized worker CLI; its later receipt is not a Plan terminal.
        goal = self.base.goal_proc("status")
        settled = self.base.cmd(
            "ieh-parent6-external", "--state", self.base.goal_dir, "--token-file", self.base.grant,
            "submit", "--operation", self.base.op, "--result", "-",
            packet={"reply":"匿名第一轮真实结算", "artifacts":{"proof.md":"ok"}},
        )
        self.assertEqual(settled["verdict"], "MET")
        self.assertEqual(settled["operation"]["status"], "SUCCEEDED")
        with self.subTest(stage="closed_original_round"):
            report = self.relay("status")
            self.assertEqual((report["phase"], report["receipt_count"]), ("completed", 3))
            self.assertEqual(report, exact)
            self.assertEqual(self.base.plan_proc("status", "--expect", self.rev)["status"], "completed")

        # A genuinely different action on the same seat must not replace the
        # earlier Plan evidence with its own STARTED or make the old Plan run.
        work = self.base.private(self.base.creds/"next-work.json", json.dumps({
            "schema": "ieh.parent6-successor-work/v1", "work_id": "separate-goal-followup",
            "text": "独立的新目标工位任务，不是 Plan 再执行。",
            "acceptance": {"schema": "ieh.parent6-external-rules/v1", "artifacts":["check.md"],
                           "checks":[{"id":"check","artifact":"check.md","kind":"text-contains","value":"pass"}]},
        }, ensure_ascii=False))
        queued = self.base.goal_proc(
            "offer-successor", "--goal-id", self.base.goal, "--project-id", goal["project_id"],
            "--seat",4,"--binding","anonymous-lane4","--expected-epoch",goal["goal_epoch"],
            "--after",self.base.op,"--verdict-evidence-sha256",settled["verdict_evidence_sha256"],
            "--work",work,"--work-sha256",hashlib.sha256(work.read_bytes()).hexdigest(),
        )["operation"]
        self.assertNotEqual(queued["operation_id"], self.base.op)
        self.assertEqual(queued["round"], 2)
        new = self.base.goal_proc("claim", "--expect-operation", queued["operation_id"], grant=self.base.grant)
        self.assertEqual(new["request"]["work"]["work_id"], "separate-goal-followup")
        newly_started = self.base.goal_proc("started", "--operation", queued["operation_id"], grant=self.base.grant)
        self.assertEqual(newly_started["status"], "started")

        paths = (self.base.db, *sorted(self.base.plan.iterdir()))
        goal_dir_entries = tuple(sorted(self.base.goal_dir.iterdir()))
        before = self.base.file_state(*paths)
        with self.subTest(stage="later_round_started"):
            report = self.relay("status")
            self.assertEqual((report["phase"], report["receipt_count"]), ("completed", 3))
            self.assertEqual(report, exact)
            self.assertEqual(report["work_operation_id"], self.base.op)
            self.assertEqual(report["receipt_count"], 3)
            self.assertFalse(report["native_host_connected"] or report["worker_started_by_relay"])
        self.relay("receive", packet, rc=4)
        self.base.worker(plan_op, ticket=spent, rc=4)
        self.base.worker(plan_op, rc=4)
        self.assertEqual(self.base.file_state(*paths), before)
        self.assertEqual(tuple(sorted(self.base.plan.iterdir())), paths[1:])
        self.assertEqual(tuple(sorted(self.base.goal_dir.iterdir())), goal_dir_entries)

        # Even these valid historical receipts can't be read from a copied
        # ledger inode or after switching the saved Goal, and don't authorize.
        original = self.base.goal_dir/"retained.sqlite3"
        self.base.db.rename(original)
        shutil.copy2(original, self.base.db)
        try:
            wrong = self.relay("status")
            self.assertEqual(wrong["phase"], "reconcile_only")
            self.assertEqual(wrong["receipt_count"], 0)
            self.assertFalse(wrong["start_observed"] or wrong["terminal_observed"])
        finally:
            original.replace(self.base.db)
        other_home = self.base.root/"other-anonymous-home"
        other_home.mkdir(mode=0o700)
        self.base.env["HOME"] = str(other_home)
        self.base.cmd("ieh-goal", "另一个匿名 Goal，不读取前一个计划证据")
        other = self.relay("status")
        self.assertEqual(other["phase"], "reconcile_only")
        self.assertEqual(other["receipt_count"], 0)
        self.assertFalse(other["start_observed"] or other["terminal_observed"])

    def test_local_conversation_choice_cannot_act_as_retained_room_evidence(self):
        state = self.base.root/"synthetic-conversation"
        opened = self.base.cmd("ieh-plan-conversation", "--state", state, "open")
        self.assertTrue(opened["synthetic"])
        def converse(action, *args, rc=0):
            return self.base.cmd("ieh-plan-conversation", "--state", state,
                                 "--conversation", opened["conversation_id"], action, *args, rc=rc)
        converse("investigate")
        converse("ask")
        converse("answer", "--question","coverage","--choice","mobile")
        converse("ask")
        converse("answer", "--question","focus","--choice","readability")
        reviewed = converse("present")["draft"]["revision_sha256"]
        converse("choose", "--decision","implement","--expect","f"*64,rc=4)
        first = converse("choose", "--decision","implement","--expect",reviewed)
        self.assertEqual(first, converse("choose", "--decision","implement","--expect",reviewed))
        self.assertEqual(first, converse("handoff", "--expect",reviewed))
        self.assertEqual(first["status"], "not_running")
        self.assertFalse(first["is_execution_authority"] or first["goal_started"] or first["dispatched"])
        valid_packet = self.allow()
        before = self.base.file_state(self.base.db,*sorted(self.base.plan.iterdir()))
        self.relay("receive", first, rc=4)
        self.relay("receive", valid_packet, cap=False, rc=4)
        self.base.cmd("ieh-plan-room-relay", "--plan-state",self.base.plan,
                      "--expect", self.rev, "receive", packet=valid_packet, cap="ac"*32,rc=4)
        self.assertEqual(before, self.base.file_state(self.base.db,*sorted(self.base.plan.iterdir())))
        self.assertEqual(self.relay("status")["phase"], "displayed_waiting_owner")
        self.assertEqual(len(self.base.goal_rows()), 1)

    def test_missing_or_non_exact_readback_and_withdrawal_never_authorize(self):
        sent = self.allow()
        for update, observed, packet in [
            ({"author_id": "wrong-owner"}, {}, {}),
            ({"room_id": "wrong-room"}, {}, {}),
            ({"message_id": "wrong-message"}, {}, {}),
            ({"reply_to_message_id": "wrong-card"}, {}, {}),
            ({"unchanged_and_visible": False}, {}, {}),
            ({"text": "好", "selection": None}, {}, {}),
            ({"selection": {"index": 1, "label": fixture.LABEL}}, {}, {}),
            ({}, {"partial": True}, {}),
            ({}, {"before": [{"message_id":"not-the-current-one"}]}, {}),
            ({}, {"message": None}, {}),
            ({}, {}, {"lookup_sha256": "f"*64}),
            ({}, {}, {"current_and_unwithdrawn": False}),
        ]:
            with self.subTest(update=update, observed=observed, packet=packet):
                forged = deepcopy(sent)
                forged["observed"]["message"].update(update)
                forged["observed"].update(observed)
                forged.update(packet)
                self.relay("receive", forged, rc=4)
                state = self.relay("status")
                self.assertEqual(state["phase"], "displayed_waiting_owner")
                self.assertFalse(state["approval_recorded"] or state["start_observed"])
        # A missing trusted withdrawal check is not an explicit decline.
        missing = {k: v for k, v in sent.items() if k != "current_and_unwithdrawn"}
        self.relay("receive", missing, rc=4)
        self.assertEqual(self.relay("status")["phase"], "displayed_waiting_owner")
        # Only a verified same-owner same-card No stops the path.
        reply = self.current_delivery("anon-no")
        query = self.relay("lookup-decision", reply)
        end = self.relay("receive", self.current_reply(query, reply, agree=False))
        self.assertEqual(end["phase"], "withdrawn")
        self.assertFalse(end["approval_recorded"] or end["start_observed"])
        self.relay("receive", sent, rc=4)
        self.assertEqual(len(self.base.goal_rows()), 1)

    def test_stale_card_cannot_pin_new_revision_or_prevent_its_valid_send(self):
        p = self.prepare()
        a = self.accepted_display(p, "prior-card")
        self.relay("register", a)
        old = self.rev
        self.current = self.base.plan_proc("revise", "--expect", old, root=True,
                    packet={**self.base.base_recipe, "title": "本轮新改稿"})
        self.rev = self.current["revision_sha256"]
        self.assertEqual(self.relay("status", rev=old, rc=4)["reason"], "plan_relay_exact_current_revision_required")
        prepared = self.prepare()
        self.relay("register", a, rc=4)
        bad = self.accepted_display(prepared,"prior-card")
        self.relay("register", bad, rc=4)
        self.assertEqual(self.relay("status")["phase"], "prepared_not_displayed")
        forged_content = deepcopy(self.accepted_display(prepared,"new-card"))
        forged_content["submitted_question"]["question"] += "变更影响范围"
        self.relay("register", forged_content, rc=4)
        new = self.relay("register", self.accepted_display(prepared, "new-card"))
        self.assertEqual(new["phase"], "displayed_waiting_owner")
        request = self.current_delivery()
        req = self.relay("lookup-decision", request)
        self.relay("receive", self.current_reply(req, request, card="prior-card"), rc=4)
        self.assertFalse(self.relay("status")["approval_recorded"])

    def test_no_root_cap_or_verified_direct_owner_and_ambiguous_send_do_not_progress(self):
        self.relay("prepare", self.host, cap=False, rc=4)
        self.relay("prepare", {**self.host,"direct_owner_room":False}, rc=4)
        self.relay("prepare", {**self.host,"owner_id":"other-owner"}, rc=4)
        p = self.prepare()
        ack = self.accepted_display(p)
        ack["receipt"]["status"] = "unconfirmed"
        self.relay("register", ack, rc=4)
        self.relay("lookup-decision", self.current_delivery(), rc=4)
        self.assertEqual(self.relay("status")["phase"], "prepared_not_displayed")
        self.relay("register", self.accepted_display(p))
        for event in ({"delivery_channel":"slack","room_id":fixture.ROOM,"message_id":"reply"},
                      {"delivery_channel":"chatgpt","room_id":"other-room","message_id":"reply"},
                      self.current_delivery("anon-card")):
            self.relay("lookup-decision", event, rc=4)
        self.assertEqual(len(self.base.goal_rows()), 1)

    def test_chatgpt_read_result_needs_a_verified_canonical_parent_for_exact_text(self):
        accepted = self.accepted_display(self.prepare())
        self.relay("register", accepted)
        evt = self.current_delivery()
        request = self.relay("lookup-decision", evt)
        context = {"unchanged_and_visible": True, "current_and_unwithdrawn": True}
        # This envelope matches observed field names, not a claimed actual reply.
        result = {"room_id": fixture.ROOM, "before": [], "after": [], "partial": False,
                  "message": {"channel": "chatgpt", "author": "user", "author_id": fixture.OWNER,
                              "message_id": evt["message_id"], "reply_to_id": "anon-route:anon-card",
                              "reply_root_message_id": None, "sent_at": self.stamp(),
                              "content": fixture.LABEL, "deleted_at": None, "message_metadata": {},
                              "request_id": None}}
        packet = {"delivery": evt, "lookup_sha256": request["lookup_sha256"], "read_result": result,
                  "verified_context": context}
        prebound = self.relay("receive-chatgpt", packet, rc=4)
        self.assertEqual(prebound["reason"], "plan_relay_canonical_current_card_reference_required")
        stale = {**accepted, "verified_card_context": {"accepted_card_message_id": "old-card",
                                                       "canonical_reply_reference": "anon-route:anon-card"}}
        self.relay("register", stale, rc=4)
        payload = {**accepted, "verified_card_context": {"accepted_card_message_id": "anon-card",
                                                         "canonical_reply_reference": "anon-route:anon-card"}}
        self.relay("register", payload)
        wrong_canon = deepcopy(payload)
        wrong_canon["verified_card_context"]["canonical_reply_reference"] = "anon-route:other-card"
        self.assertEqual(self.relay("register", wrong_canon, rc=4)["reason"],
                         "plan_relay_conflicting_card_reply_reference")
        for (change_record, fact) in (
            ({"reply_to_id": None}, {}), ({"reply_to_id": "anon-card"}, {}),
            ({"content": "一般普通消息"}, {}), ({"author":"aeon"}, {}),
            ({"deleted_at": self.stamp()}, {}), ({}, {"original_card_reply_reference": "anon-route:anon-card"}),
            ({}, {"unchanged_and_visible": False}),
            ({}, {"current_and_unwithdrawn": False}),
        ):
            with self.subTest(record=change_record, facts=fact):
                bad = deepcopy(packet)
                bad["read_result"]["message"].update(change_record)
                bad["verified_context"].update(fact)
                self.relay("receive-chatgpt", bad, rc=4)
        self.assertEqual(self.relay("status")["phase"], "displayed_waiting_owner")
        approved = self.relay("receive-chatgpt", packet)
        self.assertEqual(approved["phase"], "approved_waiting_original_worker")
        self.assertTrue(approved["approval_recorded"])
        self.assertFalse(approved["start_observed"] or approved["native_host_connected"])
        self.assertEqual(len(self.base.goal_rows()), 1)
        original = self.base.worker(approved["operation_id"])
        self.assertEqual(original["receipt_count"], 3)
        self.assertEqual(self.relay("status")["phase"], "completed")

    def test_an_existing_manual_card_needs_exact_relay_receipt_before_receive(self):
        p = self.prepare()
        display = self.accepted_display(p)
        # Reproduce a verified base ACK without the relay marker (also models
        # loss between the two disk writes). Do not pretend it crossed the relay.
        self.base.plan_proc("register", root=True, packet={"receipt": display["receipt"],
            "sent_question": {k: display["submitted_question"][k] for k in ("question", "options")}})
        status = self.relay("status")
        self.assertEqual(status["phase"], "display_not_verified_by_this_relay")
        self.relay("lookup-decision", self.current_delivery(), rc=4)
        marked = self.relay("register", display)
        self.assertEqual(marked["phase"], "displayed_waiting_owner")
        self.assertEqual(marked, self.relay("register", display))

    def test_after_authenticated_claim_without_start_show_only_reconciliation(self):
        a = self.relay("receive", self.allow())
        sys.path.insert(0, str(fixture.PACKAGE/"server"))
        self.addCleanup(sys.path.remove, str(fixture.PACKAGE/"server"))
        import ieh_plan_work as impl
        with patch.dict(os.environ, {"HOME": str(self.base.home)}), patch.object(
                impl.Pipe, "event", side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                impl.work(self.base.plan, a["operation_id"], self.base.grant, self.base.ticket)
        s = self.relay("status")
        self.assertEqual(s["phase"], "claimed_start_unconfirmed")
        self.assertTrue(s["claim_observed"])
        self.assertFalse(s["start_observed"] or s["terminal_observed"])
        self.base.worker(a["operation_id"], rc=4)
        self.assertEqual(s, self.relay("status"))
        self.base.goal_proc("pause")
        frozen = (self.base.db,*sorted(self.base.plan.iterdir()))
        before = self.base.file_state(*frozen)
        self.assertEqual(s, self.relay("status"))
        self.base.worker(a["operation_id"], rc=4)
        self.assertEqual(before, self.base.file_state(*frozen))


if __name__ == "__main__":
    unittest.main(verbosity=2)
