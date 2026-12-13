"""Anonymous true Chromium + independent frames + genuine scoped local parent accept."""
import json
import os
from pathlib import Path
import sys
import time
import traceback

HERE=Path(__file__).resolve()
PACKAGE=HERE.parents[2]
sys.path[:0]=[str(HERE.parent),str(PACKAGE/"tests"),str(PACKAGE/"server")]
from test_ieh_frontend_dashboard import request
from test_ieh_workflow_review_view import DB,FIELDS,PRIVATE_BODY,PRIVATE_UNIT,ReviewLab


def run_browser():
    import qt
    import slicer
    checks=[]
    samples=[]
    widget=slicer.qSlicerWebWidget()
    widget.size=qt.QSize(375,780)
    widget.show()
    replies=[]
    def receive(_expression,value):
        replies.append(value)
    widget.connect("evalResult(QString,QString)",receive)
    def tick():
        slicer.app.processEvents()
        time.sleep(.012)
    def js(source):
        replies.clear()
        widget.evalJS("JSON.stringify(("+source+") ?? null)")
        until=time.monotonic()+4
        while not replies and time.monotonic()<until:
            tick()
        if not replies:
            raise AssertionError("Chromium JavaScript did not return")
        return json.loads(replies[0]) if replies[0] else None
    def wait(summary, *, initial=False):
        start=time.monotonic()
        while time.monotonic()-start<(8 if initial else 5):
            if js("document.querySelector('#mode-review')?.textContent==="+json.dumps(summary)):
                if not initial:
                    samples.append(time.monotonic()-start)
                return
            tick()
        candidate=js("document.querySelector('#mode-review')?.textContent")
        raise AssertionError(f"Chromium expected {summary}, saw {candidate}")
    def terminal():
        return js("document.querySelector('#mode-review')?.dataset.terminal==='true'")
    def no_private(lab,url):
        code,raw=request(url)
        assert code==200 and set(json.loads(raw)["workspace"]["review"])==FIELDS
        for secret in (str(lab.t.state),lab.t.owner,lab.pin,PRIVATE_UNIT,PRIVATE_BODY,
                       lab.scope["candidate_sha256"],lab.scope["review_spec_sha256"],lab.review_set):
            assert secret is None or secret.encode() not in raw
        assert request(url,access=False)[0] in (401,403)
        assert request(url,method="POST")[0] in (403,405)
        assert js("location.hash===''")
        assert js("document.documentElement.scrollWidth <= innerWidth + 1")
    bad=good=None
    try:
        bad=ReviewLab(good=False)
        with bad.serve(source=object()) as url:
            widget.url=url
            wait("源未接，无法确认",initial=True)
            assert not terminal()
            checks.append("no-host-never-trusts-a-pin-or-caller-object")

        with bad.serve() as url:
            widget.url=url
            wait("待补证（2 项）",initial=True)
            initial=js("performance.timeOrigin")
            frozen=bad.t._private_snapshot(bad.t.state)
            assert not terminal()
            checks.append("missing-evidence-has-no-failure-or-pass")
            bad.install(("delivery","motion"))
            wait("发现缺陷，局部返工（1 项）")
            assert not terminal()
            checks.append("real-independent-fixture-measures-a-bounded-defect")
            bad.install(("delivery","motion"),prior=True)
            wait("待对账（原操作）")
            assert not terminal()
            checks.append("repeated-bounded-defect-reconciles-the-original-operation")
            bad.install(("delivery","motion"),submission="unknown")
            wait("待对账（提交）")
            assert not terminal()
            checks.append("unknown-submission-status-does-not-authorize-replay")
            no_private(bad,url)
            assert bad.t._private_snapshot(bad.t.state)==frozen
            assert js("performance.timeOrigin")==initial

        good=ReviewLab()
        with good.serve() as url:
            widget.url=url
            wait("待补证（2 项）",initial=True)
            initial=js("performance.timeOrigin")
            good.submit()
            wait("待父6整体验收")
            assert not terminal()
            checks.append("genuine-worker-result-is-not-a-parent-acceptance")
            good.install(("delivery","motion"),submission="recorded",parent=good.claimed_parent("9"*64))
            wait("待父6整体验收",initial=True)
            assert not terminal()
            accepted=good.accept(install=False)
            wait("回执待核验")
            assert not terminal()
            checks.append("real-accept-ledger-with-wrong-claimed-receipt-still-not-final")
            good.install(("delivery","motion"),submission="recorded",parent=good.claimed_parent(accepted))
            wait("终验通过（父6有效回执）")
            assert terminal()
            no_private(good,url)
            unchanged=good.t._private_snapshot(good.t.state)
            assert js("performance.timeOrigin")==initial
            checks.append("genuine-exact-candidate-review-set-and-parent-receipt-make-final")

            with good.mu:
                current=good.request
                good.request=None
            wait("回执待核验")
            assert not terminal()
            with good.mu:
                good.request=current
            wait("终验通过（父6有效回执）")
            assert terminal()
            assert good.t._private_snapshot(good.t.state)==unchanged
            db=good.t.state/DB
            aside=db.with_suffix(".anonymous-aside")
            os.replace(db,aside)
            try:
                wait("回执待核验")
                assert not terminal()
            finally:
                os.replace(aside,db)
            wait("终验通过（父6有效回执）")
            assert terminal() and js("performance.timeOrigin")==initial
            checks.append("revocation-and-disconnection-clear-final-until-fresh-authorized-read")
        print("WORKFLOW_REVIEW_BROWSER_QA",json.dumps({"checks":checks,"samples":len(samples),
              "max_seconds":round(max(samples),3),"anonymous":True}),flush=True)
    finally:
        widget.disconnect("evalResult(QString,QString)",receive)
        widget.close()
        if good is not None: good.close()
        if bad is not None: bad.close()


if __name__=="__ieh_frontend_qt__":
    import slicer
    try:
        run_browser()
    except BaseException:
        traceback.print_exc()
        slicer.util.exit(1)
    else:
        slicer.util.exit(0)
elif __name__=="__main__":
    import frontend_browser_e2e as launch
    launch.HERE=HERE
    raise SystemExit(launch.launch())
