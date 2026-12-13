"""Current Plan range preview from its actual CLI; synthetic timeline only."""
from copy import deepcopy
import hashlib
import json
import unittest

import test_ieh_plan_work as fixture


def hash_bytes(value):
    return hashlib.sha256(value).hexdigest()


def tag(value):
    return hash_bytes(value.encode())


def json_sha(value):
    return hash_bytes(json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode("ascii"))


def span(name, start, end, material=None):
    return {"id": name, "start_ms": start, "end_ms": end, "content_sha256": tag(material or name)}


def dep(name, *needs, content=None):
    return {"id": name, "content_sha256": tag(content or name), "depends_on": list(needs)}


def site(name, segment, dependency):
    return {"id": name, "segment_id": segment, "dependency_id": dependency}


class PlanImpactTest(unittest.TestCase):
    def setUp(self):
        self.base = fixture.ExternalPlanWorkTest()
        self.addCleanup(self.base.doCleanups)
        self.base.setUp()
        self.plan_body = {"title":"匿名段落影响", "objective":"检查候选改动边界", "steps":[
            {"action":"sum-integers","values":[5,6]}]}
        self.plan = self.base.draft(self.plan_body)
        self.rev = self.plan["revision_sha256"]
        self.manifest = {"schema":"ieh.plan-impact-manifest/v1", "timeline_id":"synthetic-edit",
                         "candidate_sha256":tag("complete sample A"), "duration_ms":6000,
                         "inventory": {name:True for name in ("segments","windows","dependencies","callsites")},
                         "segments": [span(name,i*1000,(i+1)*1000) for i,name in enumerate("ABCDEF")],
                         "windows": [span("cue",1000,1500), span("different",5000,5500)],
                         "dependencies": [dep("curve"), dep("ink","curve"), dep("glyph","ink"),
                                          dep("other")],
                         "callsites": [site("ink-in-C","C","ink"),site("glyph-in-E","E","glyph"),
                                       site("other-in-D","D","other")]}
        self.old = self.write("baseline.json", self.manifest)
        self.scope = self.call("scopes", "--manifest", self.old[0], "--manifest-sha256", self.old[1])
        self.accepted = {"schema":"ieh.plan-impact-accepted/v1", "timeline_id":self.manifest["timeline_id"],
                         "candidate_sha256":self.manifest["candidate_sha256"], "manifest_sha256":self.old[1],
                         "accepted":[{"id":name,"segment_scope_sha256":scope,"output_sha256":tag("output:"+name),
                                       "evidence_sha256":tag("anon-independent-receipt:"+name)}
                                      for name,scope in self.scope["segment_scope_sha256"].items()]}
        self.accepted_file = self.write("prior-evidence.json",self.accepted)

    def write(self, file, content):
        p = self.base.private(self.base.creds/file, json.dumps(content, ensure_ascii=False))
        return p, hash_bytes(p.read_bytes())

    def candidate(self, change=None):
        version = deepcopy(self.manifest)
        version["candidate_sha256"] = tag("complete sample B")
        if change is not None:
            change(version)
        return version

    def call(self, *args, rc=0):
        return self.base.cmd("ieh-plan-impact",*args,rc=rc)

    def preview(self, item, *, rc=0, rev=None, accepted=None, extra=()):
        known = self.accepted_file if accepted is None else accepted
        accepted_args = () if known is False else ("--accepted",known[0],"--accepted-sha256",known[1])
        return self.call("preview","--plan-state", self.base.plan,"--expect-revision",rev or self.rev,
                         "--baseline",self.old[0],"--baseline-sha256",self.old[1],
                         "--candidate",item[0],"--candidate-sha256",item[1],
                         *accepted_args,*extra,rc=rc)

    def flags(self,result):
        self.assertTrue(result["read_only"] and result["requires_same_room_owner_approval_of_exact_current_revision"])
        for key in ("work_started","task_dispatched","authorization_created","native_host_connected",
                    "execution_authorized","full_replay_authorized"):
            self.assertIs(result[key],False, key)

    def test_move_rechecks_old_and_new_half_open_windows_not_between_preserves_prior_pass(self):
        v = self.candidate(lambda x:x["windows"].__setitem__(0,span("cue",4000,4500)))
        candidate = self.write("candidate.json",v)
        stable = self.base.file_state(self.old[0],candidate[0],self.accepted_file[0],self.base.db,*self.base.plan.iterdir())
        result = self.preview(candidate)
        self.flags(result)
        out = result["impact"]
        self.assertEqual(out["status"],"known_scope_only")
        self.assertEqual([(s["id"],s["start_ms"],s["end_ms"]) for s in out["known_recheck_segments"]],
                         [("B",1000,2000),("E",4000,5000)])
        self.assertEqual([r["id"] for r in out["preserved_segments"]],list("ACDF"))
        self.assertEqual([r["id"] for r in out["held_prior_outputs"]],list("BE"))
        self.assertEqual([x["kind"] for x in out["changes"]],["window"])
        self.assertEqual(result["review_reference"], {"candidate_sha256": v["candidate_sha256"],
                         "criterion_sha256":out["impact_sha256"],"potential_units":["B","E"],
                         "is_defect_evidence":False,"requires_independent_review":True})
        self.assertEqual(out["impact_sha256"],json_sha({k:a for k,a in out.items() if k!="impact_sha256"}))
        self.assertEqual(result["preview_sha256"],json_sha({k:a for k,a in result.items() if k!="preview_sha256"}))
        self.assertEqual(result,self.preview(candidate,extra=("--verify-preview-sha256",result["preview_sha256"])))
        self.assertEqual(stable,self.base.file_state(self.old[0],candidate[0],self.accepted_file[0],
                                                     self.base.db,*self.base.plan.iterdir()))

    def test_shared_transitive_dependency_lists_all_old_and_new_callsites(self):
        a = self.candidate(lambda x:x["dependencies"].__setitem__(0,dep("curve",content="updated curve")))
        out = self.preview(self.write("shared.json",a))["impact"]
        self.assertEqual([s["id"] for s in out["known_recheck_segments"]],["C","E"])
        self.assertEqual({(r["version"],r["callsite_id"],tuple(r["matched_dependencies"]))
                          for r in out["known_impacted_callsites"]}, {
                             (kind, name, ("curve",)) for kind in ("baseline","candidate")
                             for name in ("ink-in-C","glyph-in-E")})
        self.assertEqual([x["id"] for x in out["preserved_segments"]],list("ABDF"))

    def test_changed_callsite_keeps_old_traces_and_new_scope_without_expanding(self):
        def change(document):
            document["callsites"][0]=site("ink-in-C","A","ink")
            document["segments"][5]=span("F",5000,6000,"revised frame")
        out=self.preview(self.write("local.json",self.candidate(change)))["impact"]
        self.assertEqual([r["id"] for r in out["known_recheck_segments"]],list("ACF"))
        self.assertEqual([r["id"] for r in out["preserved_segments"]],list("BDE"))
        self.assertEqual({(r["version"],r["segment_id"]) for r in out["known_impacted_callsites"]},
                         {("baseline","C"),("candidate","A")})
        self.assertEqual(len(out["changes"]),2)

    def test_missing_dependencies_inventory_and_ranges_never_call_full_replay(self):
        def change(document):
            document["inventory"]["callsites"] = False
            document["dependencies"][0] = dep("curve","dynamic-missing",content="new material")
            document["callsites"].append(site("unplaced-call","unknown-segment","curve"))
            document["segments"].remove(document["segments"][5])
        report = self.preview(self.write("partial.json",self.candidate(change)))
        self.flags(report)
        self.assertEqual(report["status"],"manual_scope_review")
        out=report["impact"]
        self.assertEqual(report["possible_host_actions"],["resolve_unknown_scope"])
        self.assertEqual([r["id"] for r in out["known_recheck_segments"]],list("CE"))
        self.assertEqual(out["preserved_segments"],[])
        self.assertEqual({r["id"] for r in out["held_prior_outputs"]},set("ABCDEF"))
        self.assertEqual({r["kind"] for r in out["unknown_scope"]},
              {"inventory_incomplete","unknown_dependency_reference","unknown_callsite_segment","segment_range_uncovered"})

    def test_unchanged_without_exact_old_review_is_not_a_pass(self):
        old_evidence = deepcopy(self.accepted)
        old_evidence["accepted"][0]["segment_scope_sha256"] = "9"*64
        a = self.candidate(lambda x:x["windows"].__setitem__(0,span("cue",1000,1500,"sharper flash")))
        path=self.write("flash.json",a)
        fake=self.write("different-review.json",old_evidence)
        r=self.preview(path,accepted=fake)["impact"]
        self.assertEqual(r["unchanged_without_verified_acceptance"],[{"id":"A","reason":"accepted_evidence_scope_mismatch"}])
        self.assertEqual([s["id"] for s in r["known_recheck_segments"]],["B"])
        self.assertEqual([s["id"] for s in r["preserved_segments"]],list("CDEF"))
        no_record=self.preview(path,accepted=False)["impact"]
        self.assertEqual(no_record["preserved_segments"],[])
        self.assertEqual([s["id"] for s in no_record["unchanged_without_verified_acceptance"]],list("ACDEF"))

    def test_current_revision_marker_is_visible_and_never_an_approval(self):
        old_rev=self.rev
        item=self.write("candidate.json",self.candidate(lambda x:x["windows"].__setitem__(0,span("cue",3000,3500))))
        previous=self.preview(item)
        self.assertFalse(previous["current_revision_mentions_exact_impact"])
        self.plan=self.base.plan_proc("revise","--expect",self.rev,root=True,packet={
            **self.plan_body,"objective":"按确定影响复核 " + previous["same_revision_scope_marker"]})
        self.rev=self.plan["revision_sha256"]
        self.assertIn(previous["same_revision_scope_marker"], self.plan["question"])
        stale=self.preview(item,rev=old_rev,rc=4)
        self.assertEqual(stale["reason"],"plan_impact_exact_current_revision_required")
        fresh=self.preview(item)
        self.flags(fresh)
        self.assertTrue(fresh["current_revision_mentions_exact_impact"])
        self.assertEqual(fresh["impact"]["impact_sha256"],previous["impact"]["impact_sha256"])
        self.assertNotEqual(fresh["preview_sha256"], previous["preview_sha256"])
        self.preview(item,extra=("--verify-preview-sha256",previous["preview_sha256"]),rc=4)
        # Even a valid anonymous approval on the existing bounded worker recipe
        # is not permission to run the preview's proposed host tools.
        self.base.plan_proc("register",packet=self.base.offer(self.plan,"current-review"),root=True)
        a=self.base.plan_proc("approve",packet=self.base.owner_choice("current-review",self.rev),root=True)
        self.assertEqual(a["status"],"approved_waiting_original_worker")
        self.flags(self.preview(item))
        self.assertFalse(self.base.plan_proc("status")["start_observed"])

    def test_manifest_file_pins_and_untraceable_candidate_change_require_review(self):
        new=self.write("different-full-release.json",self.candidate())
        flagged=self.preview(new)
        self.assertEqual(flagged["status"],"manual_scope_review")
        self.assertEqual(flagged["impact"]["known_recheck_segments"],[])
        self.assertIn("new_candidate_has_no_traceable_change",{x["kind"] for x in flagged["impact"]["unknown_scope"]})
        self.assertEqual(self.preview((new[0],"0"*64),rc=4)["reason"],"plan_impact_manifest_digest_changed")
        scoped=deepcopy(self.accepted)
        scoped["candidate_sha256"]="0"*64
        self.assertEqual(self.preview(new,accepted=self.write("wrong-source.json",scoped),rc=4)["reason"],
                         "plan_impact_exact_baseline_evidence_required")
        invalid=deepcopy(self.accepted)
        invalid["accepted"][0]["id"]=[]
        self.assertEqual(self.preview(new,accepted=self.write("invalid-type.json",invalid),rc=4)["reason"],
                         "plan_impact_invalid_baseline_evidence")


if __name__ == "__main__":
    unittest.main(verbosity=2)
