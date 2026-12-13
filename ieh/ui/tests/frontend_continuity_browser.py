"""Real Chromium reading a true anonymous successor and worker, no queues written by UI."""
import json
import os
from pathlib import Path
import sys
import time
import traceback

HERE=Path(__file__).resolve()
PACKAGE=HERE.parents[2]
sys.path.insert(0,str(HERE.parent))
sys.path.insert(0,str(PACKAGE/"tests"))
from ieh_continuity_qaharness import work_round
from test_ieh_continuity_workbench import (NEW_RESULT, configure, driver, plan_file, successor,
                                            terminal_initial, wait_gate)
from test_ieh_frontend_dashboard import Harness, GOAL, request


def run_browser():
    import qt
    import slicer
    samples=[]
    checks=[]
    h=Harness(goal_seats=(1,))
    widget=None

    try:
        first=terminal_initial(h)
        plan=plan_file(h,"browser-frozen-outline.json",[(1,[successor(),wait_gate("waiting_material")])])
        configure(h,plan)
        widget=slicer.qSlicerWebWidget()
        widget.size=qt.QSize(375,780)
        widget.show()
        replies=[]
        def receive(_expression,value):
            replies.append(value)
        widget.connect("evalResult(QString,QString)",receive)
        def tick():
            slicer.app.processEvents(); time.sleep(.012)
        def js(source):
            replies.clear()
            widget.evalJS("JSON.stringify(("+source+") ?? null)")
            until=time.monotonic()+4
            while not replies and time.monotonic()<until:
                tick()
            if not replies:
                raise AssertionError("Chromium JavaScript did not return")
            return json.loads(replies[0]) if replies[0] else None
        def has(selector,text):
            return f"document.querySelector({json.dumps(selector)})?.textContent.includes({json.dumps(text)})"
        def wait(selector,text,seconds=4):
            s=time.monotonic()
            while time.monotonic()-s<seconds:
                if js(has(selector,text)):
                    return time.monotonic()-s
                tick()
            raise AssertionError("browser did not see the expected same-scope status: "+text)
        def tone(value):
            return js("document.querySelector('#mode-goal-continuity')?.dataset.tone==="+json.dumps(value))
        with h.serve(auto=False,workspace=True) as (url,_):
            code,raw=request(url)
            assert code==200 and json.loads(raw)["workspace"]["goal_continuity"]["state"]=="ready"
            assert str(plan[0]).encode() not in raw and h.t.owner.encode() not in raw
            widget.url=url
            wait("#mode-goal-continuity","有后续候选，待父级核准",8)
            assert js(has("#mode-goal","已启用")) and not tone("checked")
            opened=js("performance.timeOrigin")
            assert js("location.hash===''")
            wait('.seat-row[data-seat="2"] .state-label',"工位未授权")
            wait('.seat-row[data-seat="6"] .state-label',"父级协调")
            checks.append("confirmed-goal-and-pinned-candidate-are-not-running")
            grant=driver(h,plan,tick=True)["offers"]
            assert len(grant)==1 and grant[0]["worker_started"] is False and grant[0]["round"]==2
            op=grant[0]["operation_id"]
            assert op!=first
            samples.append(wait("#mode-goal-continuity","有可做任务却未开工：续做故障"))
            assert tone("fault")
            wait('.seat-row[data-seat="1"] .state-label',"待领取")
            wait("#work-time-label","入队已过")
            assert js("document.querySelector('#work-time').textContent!=='未知'")
            assert js("(() => {const a=document.querySelector('.seat-row[data-seat=\"1\"] .state-short'); return getComputedStyle(a).display!=='none' && a.textContent==='待领取'})()")
            assert not js(has('.seat-row[data-seat="1"] .state-label',"工作中"))
            assert js("document.documentElement.scrollWidth <= innerWidth + 1")
            out=os.environ.get("IEH_QA_SCREENSHOT")
            if out:
                widget.grab().save(out)
            checks.append("authorized-new-work-with-no-worker-is-a-fault")

            with work_round(h,2,expected=op) as real:
                claim=real.expect("claim")
                assert claim["id"]==op and claim["after"]==first
                samples.append(wait("#mode-goal-continuity","等原操作对账，非运行"))
                assert not tone("checked")
                wait('.seat-row[data-seat="1"] .state-label',"等开工回执")
                wait("#work-time-label","领取已过")
                assert not js(has('.seat-row[data-seat="1"] .state-label',"工作中"))
                wait('.seat-row[data-seat="1"] .state-label',"阻塞待对账",18)
                wait("#work-time","未知")
                assert js("document.querySelector('#detail-status').dataset.tone==='bad'")
                checks.append("naturally-aged-claim-is-blocked-no-clock-no-replay")
                real.start()
                samples.append(wait("#mode-goal-continuity","有工位开工已核实"))
                assert tone("checked")
                wait('.seat-row[data-seat="1"] .state-label',"工作中")
                wait("#work-time-label","开工已过")
                assert js(has("#last-confirm","开工于"))
                c0=js("document.querySelector('#work-time').textContent")
                end=time.monotonic()+1.2
                while time.monotonic()<end:
                    tick()
                assert js("document.querySelector('#work-time').textContent")!=c0
                assert js(has("#turn-phase","第 2 轮"))
                checks.append("claim-is-not-start-and-fresh-exact-new-worker-is-working")

                db=h.t.state/"ieh-parent6-external.sqlite3"
                disconnected=h.t.state/"anonymous-temporarily-disconnected.sqlite3"
                os.replace(db,disconnected)
                try:
                    samples.append(wait("#mode-goal","待确认"))
                    wait('.seat-row[data-seat="1"] .state-label',"来源未接")
                    wait("#work-time","未知")
                    assert js("document.querySelector('#mode-goal-continuity').hidden")
                    assert not tone("checked")
                finally:
                    os.replace(disconnected,db)
                samples.append(wait("#mode-goal-continuity","有工位开工已核实"))
                assert tone("checked")
                checks.append("source-disconnection-clears-green-and-revalidates-on-return")

                wait("#mode-goal-continuity","回执已过期，运行待确认",18)
                assert not tone("checked")
                wait('.seat-row[data-seat="1"] .state-label',"回执已过期")
                wait("#work-time","未知")
                assert js(has("#mode-goal","已启用"))
                assert js("performance.timeOrigin")==opened
                checks.append("real-time-receipt-expiry-never-stays-green")
                done=real.submit(payload=NEW_RESULT)
                assert done["verdict"]=="MET" and done["next"] is None
            samples.append(wait("#mode-goal-continuity","续做计划标记：等材料"))
            assert not tone("checked")
            assert not js(has("#mode-goal-continuity","续做故障"))
            wait("#detail-status","计划标记：等材料")
            wait("#work-time","未知")
            before=h.t._private_snapshot(h.t.state)
            wait("#goal-text",GOAL.strip())
            delay=time.monotonic()+1.1
            while time.monotonic()<delay:
                tick()
            assert before==h.t._private_snapshot(h.t.state)
            checks.append("legitimate-pinned-wait-is-not-running-or-an-unstarted-offer")
            widget.disconnect("evalResult(QString,QString)",receive)
        print("CONTINUITY_BROWSER_QA",json.dumps({"checks":checks,"observable_updates":len(samples),
                                                 "max_seconds":round(max(samples),3),"anonymous":True}),flush=True)
    finally:
        if widget is not None: widget.close()
        h.close()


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
