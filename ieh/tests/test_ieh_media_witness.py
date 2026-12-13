"""Controlled local clip: actual ffmpeg decode, same byte identity and strict report."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT/"bin/ieh-media-witness"
SERVER = ROOT/"server"
sys.path.insert(0,str(SERVER))
from ieh_loop_witness import check_spec, observe


def file_sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class MediaWitnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not os.access("/usr/bin/ffmpeg",os.X_OK) or not os.access("/usr/bin/ffprobe",os.X_OK):
            raise unittest.SkipTest("local system ffmpeg and ffprobe are required")
        local = TemporaryDirectory(prefix="ieh-media-fixture.")
        cls.addClassCleanup(local.cleanup)
        cls.root = Path(local.name).resolve()
        cls.fixture = cls.root/"sample.mp4"
        subprocess.run(["/usr/bin/ffmpeg","-v","error","-nostdin","-f","lavfi",
                        "-i","testsrc2=s=96x64:r=24000/1001","-f","lavfi",
                        "-i","sine=frequency=440:sample_rate=48000","-t","2.002","-threads","1",
                        "-c:v","libx264","-c:a","aac","-ac","2",str(cls.fixture)],
                       text=True,capture_output=True,check=True,timeout=20)

    def setUp(self):
        shot=TemporaryDirectory(prefix="ieh-media-case.")
        self.addCleanup(shot.cleanup)
        self.path=Path(shot.name).resolve()
        self.media=self.path/"input.mp4"
        shutil.copyfile(self.fixture,self.media)
        self.sha=file_sha(self.media)
        self.report=self.path/"original-report.json"
        self.expectation={"schema":"ieh.media-review-report/v1","artifact_sha256":self.sha,
                          "frames_decoded":48,"video_ms":2002,"audio_ms":2002,"fps_num":24000,"fps_den":1001,
                          "review_windows":[{"id":"contact","start_frame":10,"end_frame_exclusive":14},
                                            {"id":"tail","start_frame":46,"end_frame_exclusive":48}]}
        self.renew()

    def renew(self,**edits):
        self.report.write_text(json.dumps({**self.expectation,**edits},sort_keys=True),encoding="ascii")

    def args(self,media=None,sha=None,report=None,report_sha=None):
        path=report or self.report
        return ["--artifact",str(media or self.media),"--artifact-sha256",sha or self.sha,
                "--report",str(path),"--report-sha256",report_sha or file_sha(path)]

    def call(self,*args,code=0,program=None):
        cmd=[str(BIN)] if program is None else program
        p=subprocess.run([*cmd,*args],text=True,capture_output=True,timeout=15)
        self.assertEqual(p.returncode,code,(p.stdout,p.stderr))
        return json.loads(p.stdout)

    def test_real_fractional_decode_and_review_windows_pass_declarative_rule(self):
        original_report=(self.report.read_bytes(), self.report.stat().st_mtime_ns)
        w=self.call(*self.args())
        self.assertEqual(w["schema"],"ieh.media-witness/v1")
        self.assertIs(w["technical_verified"],True)
        self.assertIs(w["visual_review_performed"],False)
        self.assertIs(w["visual_review_passed"],False)
        self.assertEqual((w["artifact_sha256"],w["report_sha256"]), (self.sha,file_sha(self.report)))
        self.assertEqual((w["frames_decoded"],w["fps_num"],w["fps_den"],w["video_ms"],w["audio_ms"]),
                         (48,24000,1001,2002,2002))
        self.assertEqual((w["width_px"],w["height_px"],w["audio_channels"],w["audio_sample_rate_hz"]),(96,64,2,48000))
        self.assertGreaterEqual(w["audio_decoded_ms"],w["audio_ms"])
        self.assertLess(w["audio_decoded_ms"]-w["audio_ms"],22)
        self.assertEqual([x["frames_decoded"] for x in w["review_windows"]],[4,2])
        self.assertEqual([x["end_ms_exclusive"] for x in w["review_windows"]],[584,2002])
        self.assertNotEqual(w["review_windows"][0]["decoded_frames_sha256"],
                            w["review_windows"][1]["decoded_frames_sha256"])
        self.assertEqual(w,self.call(*self.args()))
        self.assertEqual((self.report.read_bytes(),self.report.stat().st_mtime_ns),original_report)
        self.assertEqual(file_sha(self.media),self.sha)
        artifact="technical.json"
        checks=[{"id":ident,"artifact":artifact,"pointer":ptr,"kind":"json-equals","value":val}
           for ident,ptr,val in (("same-bytes","/artifact_sha256",self.sha),("fps-num","/fps_num",24000),
                ("fps-den","/fps_den",1001),("frame-window","/review_windows/0/frames_decoded",4),
                ("technical","/technical_verified",True),("no-visual-attestation","/visual_review_passed",False))]
        spec=check_spec({"goal":"Anonymous technical witness","context":"","artifacts":[artifact],
                         "checks":checks,"holdout":[]})
        self.assertTrue(observe(spec,{artifact:json.dumps(w)})["passed"])
        checks[-1]["value"]=True  # The same real report cannot pass a visual-approval rule.
        spec=check_spec({"goal":"Anonymous visual claim","context":"","artifacts":[artifact],
                         "checks":checks,"holdout":[]})
        self.assertFalse(observe(spec,{artifact:json.dumps(w)})["passed"])

    def test_wrong_version_and_untrusted_claims_never_emit_a_witness(self):
        for field,value in (("frames_decoded",49),("video_ms",2001),("audio_ms",2001),("fps_num",24)):
            self.renew(**{field:value})
            original=self.report.read_bytes()
            r=self.call(*self.args(),code=4)
            self.assertEqual(r["reason"],f"declared_{field}_mismatch")
            self.assertIs(r["technical_verified"],False)
            self.assertNotIn("review_windows",r)
            self.assertEqual(self.report.read_bytes(),original)
        self.renew(visual_review_passed=True)
        self.assertEqual(self.call(*self.args(),code=4)["reason"],"invalid_media_report_shape")
        self.renew()
        self.assertEqual(self.call(*self.args(report_sha="f"*64),code=4)["reason"],"report_sha256_mismatch")
        other=self.path/"different-version.mp4"
        other.write_bytes(self.media.read_bytes()+b"changed-version")
        self.assertEqual(self.call(*self.args(media=other),code=4)["reason"],"artifact_sha256_mismatch")
        other.write_bytes(b"not an ordinary video")
        self.renew(artifact_sha256=file_sha(other))
        self.assertEqual(self.call(*self.args(media=other,sha=file_sha(other)),code=4)["reason"],
                         "local_media_tool_rejected_input")

    def test_local_symlink_and_nonregular_inputs_denied(self):
        alias=self.path/"alias.mp4"
        alias.symlink_to(self.media)
        self.assertEqual(self.call(*self.args(media=alias),code=4)["reason"],"local_artifact_path_unavailable")
        fifo=self.path/"unreadable.mp4"
        os.mkfifo(fifo)
        self.assertEqual(self.call(*self.args(media=fifo),code=4)["reason"],"invalid_artifact_regular_file")
        reports_link=self.path/"alias-report.json"
        reports_link.symlink_to(self.report)
        self.assertEqual(self.call(*self.args(report=reports_link),code=4)["reason"],"local_report_path_unavailable")

    def test_replaced_artifact_or_report_during_real_decode_rejected(self):
        # A deterministic test adapter swaps an identical-byte leaf *after*
        # the real decoder finishes but before the verifier's recheck. The
        # production entry has no injectable command or mutation option.
        driver=r"""
from pathlib import Path
import os
import shutil
import sys
sys.path.insert(0,sys.argv[1])
import ieh_media_witness as m
target=Path(sys.argv[2])
real=m._tool
def swap(name,*a,**k):
    r=real(name,*a,**k)
    if name=="ffmpeg":
        assert b"#hash: SHA256" in r
        moved=target.with_name("anonymous-new")
        shutil.copyfile(target,moved)
        os.replace(moved,target)
    return r
m._tool=swap
raise SystemExit(m.cli(sys.argv[3:]))
"""
        for file, reason in ((self.media,"artifact_changed_during_read"),(self.report,"report_changed_during_read")):
            with self.subTest(file=file.name):
                before=file.stat().st_ino
                p=[sys.executable,"-I","-B","-c",driver,str(SERVER),str(file)]
                got=self.call(*self.args(),code=4,program=p)
                self.assertNotEqual(file.stat().st_ino,before)
                self.assertEqual(got["reason"],reason)
                self.assertIs(got["technical_verified"],False)
