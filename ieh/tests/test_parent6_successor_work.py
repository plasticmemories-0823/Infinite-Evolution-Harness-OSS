"""Anonymous real CLI checks of parent-authored, distinct successor work."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing

IEH = Path(__file__).resolve().parents[1]
BIN = IEH/"bin"
OLD = [sys.executable,"-I","-B",str(IEH/"server"/"ieh_parent6_external.py")]
SCHEMA = "ieh.parent6-successor-work/v1"


def wire(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True)


def rules(artifact, value, check="match"):
    return {"schema":"ieh.parent6-external-rules/v1","artifacts":[artifact],
            "checks":[{"id":check,"artifact":artifact,"kind":"text-contains","value":value}]}


class SuccessorTest(unittest.TestCase):
    def setUp(self):
        private = tempfile.TemporaryDirectory(prefix="ieh-successor-qa.")
        self.addCleanup(private.cleanup)
        self.root = Path(private.name).resolve()
        self.home, self.state = self.root/"home",self.root/"state"
        self.home.mkdir(mode=0o700)
        self.state.mkdir(mode=0o700)
        self.env = {"PATH":os.environ["PATH"],"HOME":str(self.home),"LC_ALL":"C"}
        self.goal_text = "Complete three anonymous exact external work items."
        self.goal = self.call([BIN/"ieh-goal"],self.goal_text)["goal_text_sha256"]
        self.owner_file = self.write("owner",secrets.token_hex(32))
        self.rules = rules("first.txt","first-pass")
        self.rules_file = self.write("first-rules.json",wire(self.rules))
        initialized = self.parent("setup","--rules",self.rules_file)
        self.project = initialized["project_id"]
        self.grant = self.root/"grant.json"
        self.parent("assign","--seat","2","--worker","anonymous-seat-two","--binding","bound-seat-two",
                    "--token-out",self.grant)
        self.db = self.state/"ieh-parent6-external.sqlite3"

    def write(self,label,body):
        path=self.root/label
        with os.fdopen(os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),"w",encoding="utf-8") as out:
            out.write(body)
        return path

    def call(self, command, *args, code=0, input=None):
        p = subprocess.run([str(i) for i in [*command,*args]],env=self.env,text=True,capture_output=True,
                           input=input,timeout=15)
        self.assertEqual(p.returncode,code,(p.stdout,p.stderr,args))
        return json.loads(p.stdout)

    def parent(self,*args,code=0):
        return self.call([BIN/"ieh-parent6-external"],"--state",self.state,
                         "--parent-key-file",self.owner_file,*args,code=code)

    def worker(self,*args,code=0,input=None,old=False):
        cmd=OLD if old else [BIN/"ieh-parent6-external"]
        return self.call(cmd,"--state",self.state,"--token-file",self.grant,*args,code=code,input=input)

    def submit(self,op,name,value,*,code=0,old=False):
        return self.worker("submit","--operation",op,"--result","-",code=code,old=old,
                           input=wire({"reply":"anonymous verified output","artifacts":{name:value}}))

    def initial(self):
        first = self.worker("claim")["request"]
        self.assertEqual(first["goal"],self.goal_text)
        self.assertNotIn("work",first)
        op=first["operation_id"]
        self.assertEqual(self.worker("started","--operation",op)["operation"]["status"],"STARTED")
        res=self.submit(op,"first.txt","first-pass")
        self.assertEqual((res["verdict"],res["next_operation"]),("MET",None))
        return op,res

    def item(self,ident,text,acceptance):
        value={"schema":SCHEMA,"work_id":ident,"text":text,"acceptance":acceptance}
        path=self.write(ident+".json",wire(value))
        return path,hashlib.sha256(path.read_bytes()).hexdigest()

    def offer(self,op,evidence,work,*,epoch="1",project=None,seat="2",binding="bound-seat-two",code=0):
        path,raw_sha=work
        return self.parent("offer-successor","--goal-id",self.goal,"--project-id",project or self.project,"--seat",seat,
                           "--binding",binding,"--expected-epoch",epoch,"--after",op,
                           "--verdict-evidence-sha256",evidence,"--work",path,"--work-sha256",raw_sha,code=code)

    def test_two_distinct_successors_durable_exact_and_no_legacy_fallback(self):
        first,out=self.initial()
        proof=out["verdict_evidence_sha256"]
        old=self.worker("result","--operation",first,"--round","1","--artifacts")
        self.assertEqual(old["verdict"],"MET")
        before=hashlib.sha256(self.db.read_bytes()).hexdigest()
        self.assertEqual(self.parent("offer","--seat","2","--after",first,code=4)["reason"],
                         "previous_attempt_not_safe_to_replace")
        same_rules=self.item("relabel","Different text with renamed original criteria.",
                             rules("first.txt","first-pass","renamed-check"))
        self.assertEqual(self.offer(first,proof,same_rules,code=4)["reason"],
                         "successor_distinct_text_and_acceptance_required")
        same_text=self.item("same-text",self.goal_text.upper(),rules("alt.txt","different"))
        self.assertEqual(self.offer(first,proof,same_text,code=4)["reason"],
                         "successor_distinct_text_and_acceptance_required")
        item=self.item("second","Verify the second isolated output.",rules("second.txt","second-pass"))
        self.offer(first,proof,item,epoch="2",code=4)
        self.offer(first,proof,item,binding="foreign",code=4)
        self.offer(first,proof,item,project="a"*64,code=4)
        self.offer(first,"b"*64,item,code=4)
        self.assertEqual(hashlib.sha256(self.db.read_bytes()).hexdigest(),before)
        with ThreadPoolExecutor(max_workers=4) as pool:
            offers=list(pool.map(lambda _:self.offer(first,proof,item),range(4)))
        self.assertEqual(sorted(x["disposition"] for x in offers),["created","replayed","replayed","replayed"])
        second=offers[0]["operation"]["operation_id"]
        self.assertEqual({x["operation"]["operation_id"] for x in offers},{second})
        self.assertEqual((offers[0]["operation"]["status"],offers[0]["operation"]["started_at_ms"]),
                         ("AUTHORIZED",None))
        self.worker("claim","--expect-operation",first,code=4)
        self.assertEqual(self.worker("status")["operation"]["dispatch_state"],"UNCLAIMED")
        claimed=self.worker("claim","--expect-operation",second)["request"]
        self.assertEqual((claimed["goal"],claimed["round"],claimed["artifacts"]), (self.goal_text,2,["second.txt"]))
        self.assertEqual(claimed["work"]["work_id"],"second")
        self.assertEqual(claimed["work"]["work_sha256"],offers[0]["work"]["work_sha256"])
        self.assertEqual(claimed["work"]["acceptance_sha256"],claimed["rules_sha256"])
        self.assertEqual(self.worker("started","--operation",second)["operation"]["status"],"STARTED")
        self.submit(second,"first.txt","first-pass",code=4,old=True)
        self.assertEqual(self.worker("status")["operation"]["status"],"STARTED")
        self.submit(second,"first.txt","first-pass",code=4)
        applied=self.submit(second,"second.txt","second-pass")
        self.assertEqual((applied["verdict"],applied["next_operation"]),("MET",None))
        third_body=self.item("third","Recompute the independent third output.",rules("third.txt","third-pass"))
        third=self.offer(second,applied["verdict_evidence_sha256"],third_body)["operation"]["operation_id"]
        self.assertNotIn(third,(first,second))
        self.assertEqual(self.worker("claim","--expect-operation",third)["request"]["round"],3)
        self.worker("started","--operation",third)
        self.assertEqual(self.submit(third,"third.txt","third-pass")["verdict"],"MET")
        self.assertEqual(self.worker("result","--operation",first,"--round","1","--artifacts"),old)
        self.assertEqual(self.offer(first,proof,item)["operation"]["operation_id"],second)
        with closing(sqlite3.connect(self.db.as_uri()+"?mode=ro",uri=True)) as db:
            rows=db.execute("SELECT acceptance_sha256 FROM ieh_external_successor_verdicts ORDER BY operation_id").fetchall()
            self.assertEqual(len(rows),2)
            self.assertNotEqual(rows[0],rows[1])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ieh_external_successor_write_gates").fetchone(),(0,))
        latest=self.worker("status")["operation"]
        fourth=self.item("fourth","Assess fourth distinct evidence.",rules("fourth.txt","different"))
        self.parent("pause")
        self.offer(third,self.worker("result","--operation",third,"--round","3")["verdict_evidence_sha256"],
                   fourth, code=4)
        self.assertEqual(latest["status"],"SUCCEEDED")
        self.assertEqual(self.worker("status")["goal_status"],"PAUSED")

    def test_governed_entry_keeps_prepared_reservation_after_failed_database_claim(self):
        first, result = self.initial()
        work = self.item("second", "Verify separate output.", rules("second.txt", "second-pass"))
        second = self.offer(first, result["verdict_evidence_sha256"], work)["operation"]["operation_id"]
        # A routine write failure after the program stages its private ticket
        # leaves the exact same uncertain claim, regardless of CLI spelling.
        anonymous_failure = r"""
import sys
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
import ieh_parent6_external as route
from ieh_parent6_reconcile import ReconciledParent6State
with patch.object(ReconciledParent6State, "claim", side_effect=route.ExternalError("fixture_write_unavailable")):
    raise SystemExit(route.main(sys.argv[2:]))
"""
        failed = self.call([sys.executable,"-I","-B","-c",anonymous_failure,IEH/"server"],
                           "--state",self.state,"--token-file",self.grant,
                           "claim","--expect-operation",second,code=4)
        self.assertEqual(failed["reason"],"fixture_write_unavailable")
        path = Path(str(self.grant) + ".claim")
        original = path.read_bytes()
        self.assertEqual(json.loads(original)["phase"], "prepared")
        denied = self.worker("claim", "--expect-operation", second, code=4)
        self.assertEqual(denied["reason"], "claim_delivery_not_confirmed_do_not_replay")
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(self.worker("status")["operation"]["dispatch_state"], "UNCLAIMED")

    def test_legacy_executable_uses_same_exact_cli_and_cannot_claim_twice(self):
        first, result = self.initial()
        work = self.item("second", "Verify same governed entry point.", rules("second.txt", "second-pass"))
        second = self.offer(first, result["verdict_evidence_sha256"], work)["operation"]["operation_id"]
        with closing(sqlite3.connect(self.db.as_uri()+"?mode=ro",uri=True)) as db:
            before = db.execute("SELECT COUNT(*) FROM operations").fetchone()
        claim = self.worker("claim", "--expect-operation", second, old=True)
        self.assertEqual((claim["status"],claim["request"]["operation_id"],claim["request"]["work"]["work_id"]),
                         ("claimed",second,"second"))
        reserved = Path(str(self.grant) + ".claim").read_bytes()
        self.assertNotEqual(self.worker("claim", "--expect-operation", second)["status"],"claimed")
        self.assertEqual(Path(str(self.grant) + ".claim").read_bytes(),reserved)
        with closing(sqlite3.connect(self.db.as_uri()+"?mode=ro",uri=True)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM operations").fetchone(),before)

    def test_new_work_unmet_retry_retains_own_acceptance(self):
        first,result=self.initial()
        work=self.item("retry-spec","Produce this separate criterion until it is independently clear.",
                       rules("extra.txt","right-answer"))
        item=self.offer(first,result["verdict_evidence_sha256"],work)["operation"]
        current=item["operation_id"]
        self.worker("claim")
        self.worker("started","--operation",current)
        miss=self.submit(current,"extra.txt","not-there")
        self.assertEqual(miss["verdict"],"UNMET")
        self.assertIsNone(miss["next_operation"])
        self.assertTrue(miss["needs_parent_review"])
        retry=self.parent("offer","--seat",2,"--after",current,"--review-verdict-sha256",
                          miss["verdict_evidence_sha256"])["operation"]
        request=self.worker("claim","--expect-operation",retry["operation_id"])["request"]
        self.assertEqual((request["round"],request["work"]["work_id"],request["artifacts"]),
                         (3,"retry-spec",["extra.txt"]))
        self.worker("started","--operation",request["operation_id"])
        self.assertEqual(self.submit(request["operation_id"],"extra.txt","right-answer")["verdict"],"MET")
