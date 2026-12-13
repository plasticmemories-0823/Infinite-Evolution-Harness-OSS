#!/usr/bin/env python3
"""Offline Chromium acceptance against IEH's actual loopback feed and two registered anonymous processes.

No existing user sessions, service, keys, paid API, Dot conversation, or browser profile.
Only a *new* --artifacts directory can be written. No URLs, prompts from users or view tokens in reports.
"""
from __future__ import annotations
from contextlib import ExitStack
from datetime import datetime, timezone
import argparse, hashlib, json, os, select, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
TESTS=Path(__file__).resolve().parent;HERE=TESTS.parent; ROOT=HERE.parents[1]

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend-root",type=Path,default=ROOT,help="checkout including ieh/server/ieh_seat_feed.py and qa/ieh_seat_acceptance.py")
    parser.add_argument("--help-root",type=Path,default=ROOT,help="optional checkout containing zh-CN manual")
    parser.add_argument("--artifacts",type=Path,help="new directory: anonymous PNGs and receipt-free JSON verification")
    a=parser.parse_args(); backend=a.backend_root.resolve();server_dir=backend/"ieh/server"
    if not (server_dir/"ieh_seat_feed.py").is_file() or not (backend/"qa/ieh_seat_acceptance.py").is_file():parser.error("supply --backend-root with the integrated seat feed and its acceptance producer")
    if a.artifacts and a.artifacts.exists():parser.error("artifact destination must be new")
    sys.path.insert(0,str(server_dir));from ieh_seat_feed import SeatFeed,LocalView
    checks=[];screens={};clock_values=[]
    def record(label):checks.append(label)
    with tempfile.TemporaryDirectory(prefix="ieh-ui-anonymous-") as tmp,ExitStack() as clean:
        base=Path(tmp);(base/"profile").mkdir(mode=0o700)
        os.environ.update(QT_QPA_PLATFORM="offscreen",QT_OPENGL="software",QTWEBENGINE_CHROMIUM_FLAGS="--disable-dev-shm-usage --disable-gpu --disable-background-networking",XDG_CACHE_HOME=str(base/"profile"),XDG_RUNTIME_DIR=str(base/"profile"),XDG_CONFIG_HOME=str(base/"profile"),XDG_DATA_HOME=str(base/"profile"))
        from PyQt6.QtCore import QUrl
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtWebEngineCore import QWebEngineUrlRequestInterceptor,qWebEngineChromiumVersion
        from PyQt6.QtWebEngineWidgets import QWebEngineView
        class Demo(SeatFeed):
            # The production snapshot is unmodified except for this renderer's explicit demo disclosure.
            def snapshot(self, viewer):return dict(super().snapshot(viewer),demo=True)
        d=base/"data";perm=base/"perm";perm.mkdir(mode=0o700);plugin=base/"ieh";(plugin/"ui").mkdir(parents=True)
        for name in ("index.html","seats.js","seats.css"):shutil.copyfile(HERE/name,plugin/"ui"/name)
        hlp=a.help_root/"ieh/docs/ieh-help.zh-CN.md"
        if hlp.is_file():(plugin/"docs").mkdir();shutil.copyfile(hlp,plugin/"docs"/hlp.name)
        feed=Demo(d,create=True,lease=8);viewer=feed.viewer();port=0;srv=None
        def service(on):
            nonlocal srv,port
            if not on:
                if srv:srv.shutdown();srv.server_close();srv=None
                return
            srv=LocalView(feed,port,plugin_dir=plugin,interval=.075,ping=.4);port=srv.server_port
            threading.Thread(target=srv.serve_forever,kwargs={"poll_interval":.05},daemon=True).start()
        clean.callback(service,False);service(True)
        app=QApplication(["ieh-seat-ui-offline"]);view=QWebEngineView();view.resize(1140,760)
        class Gate(QWebEngineUrlRequestInterceptor):
            def __init__(self):super().__init__();self.streams=0;self.external=0;self.bad_url=False
            def interceptRequest(self,info):
                u=info.requestUrl()
                if u.scheme() in ("data","about"):return
                if u.scheme()!="http" or u.host()!="127.0.0.1" or u.port()!=port:self.external+=1;info.block(True);return
                if u.hasQuery():self.bad_url=True;info.block(True);return
                if u.path()=="/api/ieh/seats/events":self.streams+=1
        gate=Gate();view.page().profile().setUrlRequestInterceptor(gate);view.show()
        def pump(t=.025):
            end=time.monotonic()+t
            while time.monotonic()<end:app.processEvents();time.sleep(.003)
        def js(expression):
            r=[];view.page().runJavaScript(expression,lambda x:r.append(x));end=time.monotonic()+3
            while not r and time.monotonic()<end:pump(.009)
            if not r:raise AssertionError("DOM probe stalled")
            return r[0]
        def wait(code, label, timeout=9):
            end=time.monotonic()+timeout
            while not js(code):
                if time.monotonic()>end:raise AssertionError(label+" (DOM condition timed out)")
                pump()
        def line(p,expect):
            if not select.select([p.stdout],[],[],5)[0] or p.stdout.readline().strip()!=expect:raise AssertionError("anonymous worker control failed")
        def launch(args):
            p=subprocess.Popen([sys.executable,"-B",*map(str,args)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
            def close():
                if p.poll() is None:
                    p.terminate()
                    try:p.wait(timeout=1)
                    except subprocess.TimeoutExpired:p.kill();p.wait()
                p.stdin.close();p.stdout.close()
            clean.callback(close);line(p,"ready");return p
        def command(p,s):p.stdin.write(s+"\n");p.stdin.flush()
        def action(cmd,**extra):command(pa,json.dumps({"command":cmd,**extra},ensure_ascii=False));line(pa,"ok" if cmd!="finish" else "done")
        def snap(i):return feed.snapshot(viewer)["seats"][i-1]
        def permit(i,**kw):
            tok=feed.register(i,**kw);out=perm/str(i);out.touch(mode=0o600);out.write_text(tok,"ascii");return out
        def choose(i):js("document.querySelector('[data-seat=\"%s\"] button').click()"%i)
        def capture(name):
            if not a.artifacts:return
            a.artifacts.mkdir(mode=0o700,parents=True,exist_ok=True)
            pump(.12);path=a.artifacts/(name+".png")
            assert view.grab().save(str(path));screens[path.name]=hashlib.sha256(path.read_bytes()).hexdigest()
        public_text="document.querySelector('#conversation').textContent"
        phase="document.querySelector('#connection')?.dataset.phase"
        clock="document.querySelector('#work-time').textContent"
        body="document.body.innerText"
        pane=".map(m=>m.textContent)"
        # Deliberate private URL minted by an empty ephemeral feed; never print it.
        view.load(QUrl(f"http://127.0.0.1:{port}/#token={viewer}"))
        wait(phase+"==='live'","private loopback/stream authorization")
        assert js("document.querySelectorAll('#seats > li[data-seat]').length===6 && Array.from(document.querySelectorAll('.state-label')).every(x=>x.textContent==='状态未知') && !document.querySelector('#sample-flag').hidden && !location.hash && !localStorage.length && !sessionStorage.length")
        assert js("document.querySelector('#conversation').children.length===0");js("window.name='ieh-single-navigation-proof'");record("six empty unknown seats; private fragment removed; no browser storage")
        p1=permit(1,share_goal=True,share_user_turns=True);p5=permit(5,share_goal=True)
        pa=launch((TESTS/"publisher.py",server_dir,d,p1))
        pb=launch((backend/"qa/ieh_seat_acceptance.py","--anonymous-worker",d,p5))
        wait("document.querySelector('[data-seat=\"5\"] .state-label').textContent==='等待中'","independent producers registered")
        # Actual scenario control sent to and published by producer 1; no made-up human history.
        action("turn",text="请复核本次匿名样稿，给出字节数和校验摘要。")
        action("start");wait("document.querySelector('#detail-status').textContent==='工作中'","real local active state")
        action("report");one=snap(1)["latest_reply"]["text"]
        wait(public_text+".includes("+json.dumps(one)+")","first explicit result")
        wait("document.querySelectorAll('#conversation [data-role=user]').length===1 && document.querySelectorAll('#conversation [data-role=assistant]').length===1","only captured real scenario turns")
        assert js("document.querySelector('#goal-text').textContent")==("【"+snap(1)["goal"]["text"]+"】")
        deadline=time.monotonic()+4.3
        while len(clock_values)<3 and time.monotonic()<deadline:
            v=js(clock)
            if not clock_values or v!=clock_values[-1]:clock_values.append(v)
            pump(.04)
        assert len(clock_values)==3 and all(x and x!="未知" for x in clock_values),clock_values
        as_seconds=lambda h: sum(v*k for v,k in zip(map(int,h.split(":")),(3600,60,1)))
        assert all(as_seconds(b)-as_seconds(a)==1 for a,b in zip(clock_values,clock_values[1:])),clock_values
        action("report");two=snap(1)["latest_reply"]["text"];wait(public_text+".includes("+json.dumps(two)+")","second true result in same tab");capture("desktop-working")
        record("selected transcript: real two-process receipts; authorized prompt and exact multiline work result; one-tab updates")
        record("goal text from explicit goal envelope, work clock advances per second without a reload")
        action("pause");wait("document.querySelector('#detail-status').textContent==='已暂停'","pause evidence")
        frozen=js(clock);pump(1.12);assert js(clock)==frozen!="未知";record("paused time frozen, no wall-clock inflation")
        choose(5);assert one not in js(public_text)
        command(pb,"go");line(pb,"paused");ta=snap(5)["latest_reply"]["text"]
        wait(public_text+".includes("+json.dumps(ta)+")","first independent arithmetic receipt")
        command(pb,"resume");exit_code=pb.wait(timeout=5);assert exit_code==0
        token5=p5.read_text("ascii")
        feed.emit(5,token5,dict(kind="state",evidence="work-lifecycle",seq=8,state="completed" if exit_code==0 else "failed"))
        tb=snap(5)["latest_reply"]["text"];wait(public_text+".includes("+json.dumps(tb)+") && document.querySelector('#detail-status').textContent==='已完成'","second real arithmetic receipt and witnessed exit")
        assert js("document.querySelectorAll('#conversation [data-role=user]').length===0")
        assert [ta,tb]==js("Array.from(document.querySelectorAll('#conversation .msg-body'))"+pane)
        assert js("document.querySelector('[data-seat=\"5\"] .reply-text').textContent")==tb
        assert one not in js(public_text) and "acceptance-private-control-only" not in js(body)
        assert js("document.querySelector('#goal-text').textContent")==("【"+snap(5)["goal"]["text"]+"】")
        capture("desktop-verbatim");record("two actual arithmetic steps seen separately, no invented user turn or private control output; no cross-seat mixing")
        # Join a mobile width, then choose and expand the six seats; no hidden off-viewport goal footer.
        view.resize(365,740);pump(.18)
        def fit():
            assert js("document.documentElement.scrollWidth<=innerWidth && document.querySelector('#goal-strip').getBoundingClientRect().bottom<=innerHeight+1 && document.querySelector('#goal-strip').getBoundingClientRect().top>=0 && document.querySelector('#seat-heading').getBoundingClientRect().top>=0")
        fit();assert js("getComputedStyle(document.querySelector('#rail-toggle')).display!=='none'")
        js("document.querySelector('#rail-toggle').click()");assert js("document.querySelector('.rail').dataset.expanded==='true'");choose(1);fit();choose(5);fit()
        capture("mobile-verbatim");record("365px narrow selected station, readable exact transcript, expandable rail, fixed goal/footer, no horizontal overflow")
        # Preserve a reading position across later receipts on the *same* mobile page.
        choose(1);action("start")
        for _ in range(9):pump(.09);action("report")
        wait("document.querySelectorAll('#conversation .message').length>=10","bounded public history")
        js("document.querySelector('#scroll').scrollTop=42");pump(.08)
        anchor="""(()=>{const p=document.querySelector('#scroll'),y=p.getBoundingClientRect().top;const r=[...p.querySelectorAll('.message')].find(n=>n.getBoundingClientRect().bottom>y);return r?[r.dataset.msg,Math.round(r.getBoundingClientRect().top-y)]:null;})()"""
        first=js(anchor);assert first is not None and js("document.querySelector('#scroll').scrollHeight-document.querySelector('#scroll').clientHeight>100")
        pump(.1);action("report")
        wait("!document.querySelector('#jump').hidden","kept reading position");assert js(anchor)==first
        js("document.querySelector('#jump').click()");assert js("document.querySelector('#scroll').scrollHeight-document.querySelector('#scroll').clientHeight-document.querySelector('#scroll').scrollTop<3")
        record("new reply does not steal history scroll; jump-to-latest works")
        literal="样例中的 <b>标签</b> 必须留作原文。"
        action("turn",text=literal);wait(public_text+".includes("+json.dumps(literal)+")","publication kept verbatim")
        assert not js("document.querySelector('#conversation .msg-body b')!==null")
        record("accepted visible text stays inert in the live DOM")
        # Verify full withdrawal even while the conversation is selected.
        choose(5);feed.withdraw(5);wait("!document.querySelector('#conversation').children.length && document.querySelector('#detail-status').textContent==='状态未知'","producer withdrawal clears all visible data")
        assert tb not in js(body) and ta not in js(body) and js(clock)=="未知";record("withdrawal removes goal, both original replies and history without reload")
        choose(1);actual_first=snap(1)["latest_reply"]["text"];wait(public_text+".includes("+json.dumps(actual_first)+")","pre-disconnect content")
        # Stop the actual HTTP listener and its streams, then recreate it on the same loopback port.
        n=gate.streams;service(False)
        wait(phase+"==='offline'","actual connection loss");assert actual_first not in js(body) and js(clock)=="未知" and js("document.querySelector('#last-confirm').textContent.startsWith('最后确认')")
        capture("disconnected");service(True);wait(phase+"==='live' && "+public_text+".includes("+json.dumps(actual_first)+")","same-page reconnect",12)
        assert gate.streams>n and js("window.name")== "ieh-single-navigation-proof";record("real service stop/restart: denial-by-default, retained status timestamp only, automatic same-page authenticated recovery")
        action("describe")
        wait("document.querySelector('#goal-text').textContent.includes('起始时间未获确认') && "+clock+"==='未知' && document.querySelector('#detail-status').textContent==='工作中'","late goal attachment discloses only what is known")
        record("late attachment can show real goal and fresh working state without manufacturing elapsed work time")
        # Probe the expiry by keeping the transport alive without dispatching new worker-state evidence.
        wait("document.querySelector('#detail-status').textContent==='状态未知'||document.querySelector('#detail-status').textContent==='状态待确认'","work lease expiry independent of heartbeats",11)
        assert js(phase)=="live" and js(clock)=="未知"
        record("transport remains connected as state goes stale; no stale work clock")
        js("document.querySelector('#open-help').click()");wait("document.querySelector('#help').open","help opens")
        if hlp.is_file():
            js("document.querySelector('#manual-open').click()");wait("document.querySelector('#manual').dataset.loaded==='1'","fixed manual route readable")
        js("document.querySelector('#close-help').click()");record("help opens on demand only; no state-changing frontend request")
        feed.rotate_viewer();wait(phase+"==='revoked'","actual viewer rotation")
        assert actual_first not in js(body) and js(clock)=="未知" and js("document.querySelector('#last-confirm').textContent==='尚无状态确认'")
        assert not gate.bad_url and not gate.external;record("end-to-end revocation clears entire view and stops retry; no external requests, tokens in queries, storage, or historical user sessions")
        action("finish");pa.wait(timeout=4)
        result={"schema":"ieh.ui.acceptance/v1","anonymous_demo":True,"passed":True,"chromium":qWebEngineChromiumVersion(),"observed_clock_values":clock_values,"tests":checks,"screenshots_sha256":screens,"time_utc":datetime.now(timezone.utc).isoformat(),"production_deployment":False,"host_chat_access":False}
        result["frontend_assets_sha256"]={n:hashlib.sha256((HERE/n).read_bytes()).hexdigest() for n in ("index.html","seats.js","seats.css")}
        result["backend_source_sha256"]=hashlib.sha256((server_dir/"ieh_seat_feed.py").read_bytes()).hexdigest()
        if a.artifacts:(a.artifacts/"ui-verification.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n","utf8")
        print(json.dumps(result,ensure_ascii=False))
        view.close();app.processEvents()
if __name__=="__main__":main()
