"""Real QtWebEngine/Chromium browser QA for the IEH owner-local dashboard."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import traceback

HERE=Path(__file__).resolve()
PACKAGE=HERE.parents[2]
sys.path.insert(0,str(PACKAGE/"tests"))
from test_ieh_frontend_dashboard import Harness, GOAL, CURRENT_REPLY, CURRENT_USER, OLDER_REPLY, NOT_READY, READY, request
from test_ieh_mode_progress_view import actual_plan_windows, read_checkpoint


def run_browser():
    import qt
    import slicer
    checks=[]
    samples=[]
    auto_view=os.environ.get("IEH_QA_TRAINING_AUTO")=="1"
    h=Harness(training=not auto_view)
    h.prepare_plan(register=False)
    stack=ExitStack()
    lab=None
    if auto_view:
        from test_ieh_frontend_training_auto import AutoLab, DB as AUTO_DB
        lab=AutoLab(h.t)
        stack.enter_context(lab.run_until_idle())
        h.training_auto_options=lab.view_args()
    widget=slicer.qSlicerWebWidget()
    widget.size=qt.QSize(375,780)
    widget.show()
    replies=[]
    def eval_success(_expression,text):
        replies.append(text)
    widget.connect("evalResult(QString,QString)",eval_success)

    def tick():
        slicer.app.processEvents()
        time.sleep(.012)

    def js(source):
        replies.clear()
        widget.evalJS("JSON.stringify((" + source + ") ?? null)")
        deadline=time.monotonic()+4
        while not replies and time.monotonic()<deadline:
            tick()
        if not replies:
            raise AssertionError("Chromium JavaScript did not return")
        return json.loads(replies[0]) if replies[0] else None

    def wait(source, *, within=5):
        begin=time.monotonic()
        while time.monotonic()-begin<within:
            if js(source):
                return time.monotonic()-begin
            tick()
        diagnostic=js("({phase:document.querySelector('#connection')?.dataset.phase, "
                      "goal:document.querySelector('#mode-goal')?.textContent, "
                      "plan:document.querySelector('#mode-plan')?.textContent, "
                      "training:document.querySelector('#mode-training')?.textContent, "
                      "ready:document.readyState, online:navigator.onLine, "
                      "foundFragment:Boolean(location.hash),bodyWidth:document.documentElement?.scrollWidth, "
                      "viewport:innerWidth,resources:performance.getEntriesByType('resource').length})")
        raise AssertionError("Chromium did not observe predicate: "+source+" "+json.dumps(diagnostic))

    def has(selector,text):
        return f"document.querySelector({json.dumps(selector)})?.textContent.includes({json.dumps(text)})"

    def wait_receipt(selector,text):
        samples.append(wait(has(selector,text),within=3))

    try:
        with h.serve(auto=False,workspace=True) as (url,_):
            status, data=request(url)
            assert status==200 and json.loads(data)["workspace"]["training_phase"]==(
                "waiting_no_new_source" if auto_view else "pending_review")
            widget.url=url
            wait(has("#mode-training","进程在场，等待新来源" if auto_view else "候选待复核"),within=8)
            if auto_view:
                assert js(has("#mode-training-name","自主训练"))
                assert not js(has("#mode-training","工作中"))
                observed=json.loads(data)["workspace"]["training_auto"]
                assert (observed["isolated_active_count"],observed["runner_state"],observed["active_work_confirmed"])==(3,"present",False)
                assert js("!document.querySelector('#mode-training-advice').hidden")
                assert js(has("#mode-training-advice","隔离建议 3 条"))
                checks.append("reading-actual-training-idle-is-not-working")
            else:
                assert js("document.querySelector('#mode-training-advice').hidden")
            wait(has("#mode-plan","待在原会话展示"))
            h.register_plan()
            wait_receipt("#mode-plan","等你在原会话确认")
            checks.append("exact-plan-card-presentation-and-owner-choice")
            wait(has("#goal-text",GOAL.strip()))
            assert js("location.hash")==""                    # private fragment already removed
            assert js("document.documentElement.scrollWidth <= innerWidth + 1")
            assert js("(() => {const a=document.querySelector('#mode-goal').parentNode.getBoundingClientRect(),"
                      " b=document.querySelector('#mode-plan').parentNode.getBoundingClientRect();"
                      "return b.top>=a.bottom || a.right<=b.left})()")
            assert js("document.querySelector('#seats').scrollWidth <= document.querySelector('#seats').clientWidth + 1")
            assert js("[...document.querySelectorAll('#seats .seat-row')].length")==6
            assert js("document.querySelectorAll('#conversation .message').length")==0
            wait(has("#empty-title","当前对话未接入"))
            assert js("!document.querySelector('#goal-elapsed').hidden")
            started_view=js("performance.timeOrigin")
            checks.append("real-local-scope-plan-and-training")

            # Same browser page, same external Goal, no status derived from this feed's text.
            feed,_=h.attach_feed()
            wait(has("#conversation",CURRENT_REPLY))
            assert js(has("#conversation",CURRENT_USER))
            assert not js(has("#conversation",OLDER_REPLY))
            assert js("document.querySelectorAll('#conversation script').length")==0
            assert js(has('.seat-row[data-seat="1"] .state-label',"待领取"))
            assert js("document.querySelector('#model-detail').hidden")
            checks.append("approved-exact-conversation-no-old-message-or-model-inference")

            one=h.t._claim(1,number=1)
            wait_receipt('.seat-row[data-seat="1"] .state-label',"等开工回执")
            h.t._started(one)
            wait_receipt('.seat-row[data-seat="1"] .state-label',"工作中")
            assert js(has('#detail-status',"工作中"))
            assert js(has("#work-time-label","开工已过"))
            wrong=h.t._submit(one,NOT_READY)
            assert wrong["verdict"]=="UNMET"
            wait_receipt('.seat-row[data-seat="1"] .state-label',"待领取")
            two=h.t._claim(1,number=2)
            wait_receipt('.seat-row[data-seat="1"] .state-label',"等开工回执")
            h.t._started(two)
            wait_receipt('.seat-row[data-seat="1"] .state-label',"工作中")
            right=h.t._submit(two,READY)
            assert right["verdict"]=="MET" and right["next_operation"] is None
            wait_receipt('.seat-row[data-seat="1"] .state-label',"本轮通过")
            assert js(has("#mode-goal","已启用"))  # Seat MET is not acceptance of the Goal.
            checks.append("actual-operational-receipts")

            h.approve_plan()
            wait_receipt("#mode-plan","已批准，等原工位领取")
            before_plan=h.t._private_snapshot(h.plan)
            wait(has("#mode-plan","已批准，等原工位领取"))
            assert h.t._private_snapshot(h.plan)==before_plan
            with actual_plan_windows(h) as windows:
                windows.wait("claim")
                read_checkpoint(h,1)
                wait_receipt("#mode-plan","原工位已领取，开工待核")
                assert not js(has("#mode-plan","已见原工位开工"))
                windows.resume()
                windows.wait("start")
                read_checkpoint(h,2)
                wait_receipt("#mode-plan","已见原工位开工，等终态回执")
                assert not js(has("#mode-plan","已完成"))
                assert not js(has("#mode-plan","工作中"))
                windows.resume()
                windows.finish()
            wait_receipt("#mode-plan","已完成")
            checks.append("generic-plan-original-worker-claim-start-terminal")
            origin=read_checkpoint(h,3)
            # Exercise a real successor outside the viewer. A valid old Plan
            # result does not promote that new Goal round to approved/started.
            outer=h.t._submit(h.plan_worker,NOT_READY)
            assert outer["verdict"]=="UNMET" and outer["next_operation"]["round"]==2
            wait_receipt("#mode-plan","原轮已完成")
            wait(has('.seat-row[data-seat="5"] .state-label',"待领取"))
            nxt=h.t._claim(5,number=2)
            assert nxt["operation_id"]!=origin["work_operation_id"]
            wait_receipt('.seat-row[data-seat="5"] .state-label',"等开工回执")
            assert js(has("#mode-plan","原轮已完成"))
            h.t._started(nxt)
            wait_receipt('.seat-row[data-seat="5"] .state-label',"工作中")
            js("document.querySelector('.seat-row[data-seat=\"5\"] button').click()")
            wait(has("#turn-phase","第 2 轮"))
            assert js(has("#mode-plan","原轮已完成"))
            assert not js(has("#mode-plan","批准")) and not js(has("#mode-plan","开工"))
            assert js("location.hash==='' && document.documentElement.scrollWidth <= innerWidth+1")
            order=read_checkpoint(h,3)
            assert order["receipt_sha256"]==origin["receipt_sha256"] and order["work_operation_id"]==origin["work_operation_id"]
            if not auto_view and os.environ.get("IEH_QA_SCREENSHOT"):
                widget.grab().save(os.environ["IEH_QA_SCREENSHOT"])
            js("document.querySelector('.seat-row[data-seat=\"1\"] button').click()")
            wait(has("#seat-heading","1"))
            checks.append("original-plan-terminal-is-historical-during-real-new-goal-round")
            before={str(path):h.t._private_snapshot(path)
                    for path in (h.t.state,h.mode,h.plan,h.feed_dir)}
            training_before=lab.fingerprint() if auto_view else None
            # Several real SSE reads and navigation between seats cause no state mutation.
            js("document.querySelector('.seat-row[data-seat=\"5\"] button').click()")
            wait(has("#seat-heading","5"))
            assert js("document.querySelectorAll('#conversation .message').length")==0
            js("document.querySelector('.seat-row[data-seat=\"1\"] button').click()")
            wait(has("#conversation",CURRENT_REPLY))
            # Let a new live snapshot replace the previous frame.
            until=time.monotonic()+1.1
            while time.monotonic()<until:tick()
            assert before=={str(path):h.t._private_snapshot(path)
                            for path in (h.t.state,h.mode,h.plan,h.feed_dir)}
            checks.append("no-writes-and-seat-isolation")
            if auto_view:
                status=lab.status()
                assert status["runner_lock_held"] and status["phase"]=="waiting_no_new_source"
                assert status["isolated_active_count"]==3
                assert lab.fingerprint()==training_before
                assert not js(has("#mode-training","工作中"))
            out=os.environ.get("IEH_QA_SCREENSHOT")
            if auto_view:
                stack.close()  # only our anonymous runner exits; its control state remains enabled
                detached=lab.status()
                assert detached["enabled"] and not detached["runner_lock_held"]
                wait_receipt("#mode-training","进程未连接，待恢复")
                assert js(has("#mode-goal","已启用"))
                assert js("document.querySelector('#mode-training').dataset.recovery==='true'")
                assert not js(has("#mode-training","等待新来源"))
                assert not js(has("#mode-training","工作中"))
                assert not js(has("#mode-training","已完成"))
                assert js(has("#mode-training-advice","隔离建议 3 条"))
                if out:
                    widget.grab().save(out)
                checks.append("training-process-loss-with-active-goal-is-visible")
                # Substitute only the anonymous auto DB into a different directory.
                # Its volume binding must fail closed on the same browser page.
                real=lab.path.with_name("qa-moved-authorized-training")
                os.replace(lab.path,real)
                lab.path.mkdir(mode=0o700)
                shutil.copy2(real/AUTO_DB,lab.path/AUTO_DB)
                wrong_before=lab.fingerprint()
                try:
                    wait_receipt("#mode-training","待确认")
                    assert js("document.querySelector('#mode-training').dataset.recovery==='false'")
                    assert js("document.querySelector('#mode-training-advice').hidden")
                    assert js(has("#mode-goal","已启用"))
                    assert lab.fingerprint()==wrong_before
                finally:
                    shutil.rmtree(lab.path)
                    os.replace(real,lab.path)
                wait_receipt("#mode-training","进程未连接，待恢复")
                events=stack.enter_context(lab.run_until_idle())
                assert "evaluating_pinned_source" not in events
                wait_receipt("#mode-training","进程在场，等待新来源")
                assert js(has("#mode-training-advice","隔离建议 3 条"))
                assert js("document.querySelector('#mode-training').dataset.recovery==='false'")
                assert not js(has("#mode-training","工作中"))
                assert js("performance.timeOrigin")==started_view
                checks.append("wrong-training-scope-clears-and-original-checkpoint-rejoins")
            elif out and not Path(out).exists():
                widget.grab().save(out)

            wait(has("#last-confirm","最后一次已验收"),within=17)
            assert js(has("#detail-status","待续派"))
            assert js(has("#work-time","未知"))
            assert not js(has('.seat-row[data-seat="1"] .state-label',"工作中"))
            checks.append("expiration-retains-only-known-terminal-history")

            original=h.t.state/"ieh-parent6-external.sqlite3"
            paused=h.t.state/"anonymous-qa-disconnected.sqlite3"
            os.replace(original,paused)
            try:
                wait_receipt("#goal-text","待确认")
                wait(has("#empty-title","当前对话未接入"))
                assert js("document.querySelectorAll('#conversation .message').length")==0
                assert not js(has('.seat-row[data-seat="1"] .state-label',"工作中"))
                assert js("document.querySelector('#goal-elapsed').hidden")
                assert not js(has("#last-confirm","最后一次已验收"))
            finally:
                os.replace(paused,original)
            wait_receipt("#goal-text",GOAL.strip())
            wait(has("#conversation",CURRENT_REPLY))
            feed.rotate_viewer()
            wait(has("#empty-title","当前对话未接入"))
            assert js("document.querySelectorAll('#conversation .message').length")==0
            assert js("performance.timeOrigin")==started_view
            checks.append("source-loss-reconnect-and-viewer-revocation-no-reload")

        print("FRONTEND_BROWSER_QA",json.dumps({"checks":checks,"max_visible_update_seconds":round(max(samples),3),
                                                 "latency_samples":len(samples),"anonymous":True}),flush=True)
    finally:
        widget.disconnect("evalResult(QString,QString)",eval_success)
        widget.close()
        stack.close()
        h.close()


def launch():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--slicer",default="/opt/slicer/5.12.4/Slicer")
    p.add_argument("--screenshot")
    p.add_argument("--training-auto",action="store_true")
    args=p.parse_args()
    with tempfile.TemporaryDirectory(prefix="ieh-frontend-browser-profile-") as profile:
        env={k:os.environ[k] for k in ("PATH","LANG","IEH_QA_OUTER_NETNS") if k in os.environ}
        env.update(HOME=profile,XDG_CONFIG_HOME=profile,XDG_DATA_HOME=profile,XDG_CACHE_HOME=profile,
                   XDG_RUNTIME_DIR=profile,QT_QPA_PLATFORM="offscreen",QT_OPENGL="software",
                   LIBGL_ALWAYS_SOFTWARE="1",QT_QUICK_BACKEND="software",
                   QT_QPA_PLATFORM_PLUGIN_PATH="/usr/lib/x86_64-linux-gnu/qt5/plugins/platforms",
                   QTWEBENGINE_CHROMIUM_FLAGS="--disable-background-networking --no-proxy-server --disable-dev-shm-usage --disable-gpu --disable-gpu-compositing",
                   PYTHONDONTWRITEBYTECODE="1")
        if args.training_auto:
            env["IEH_QA_TRAINING_AUTO"]="1"
        if args.screenshot:
            target=Path(args.screenshot).absolute()
            if target.exists():
                raise ValueError("screenshot must be a fresh anonymous artifact")
            env["IEH_QA_SCREENSHOT"]=str(target)
        if os.geteuid()==0:
            env["QTWEBENGINE_DISABLE_SANDBOX"]="1"  # Anonymous local QA exercises authored loopback only.
        code="import runpy; runpy.run_path("+repr(str(HERE))+",run_name='__ieh_frontend_qt__')"
        return subprocess.run([args.slicer,"--launcher-no-splash","--no-splash","--no-main-window",
            "--disable-settings","--disable-cli-modules","--disable-loadable-modules",
            "--disable-scripted-loadable-modules","--python-code",code],
            cwd=profile,env=env,timeout=65).returncode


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
    raise SystemExit(launch())
