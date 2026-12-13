"""Chromium + actual anonymous IEH goal-loop CLI acceptance. No real host, browser grant or HTTP write."""
import argparse
from contextlib import ExitStack
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json, os, subprocess, tempfile, threading, time
from pathlib import Path

UI=Path(__file__).resolve().parents[1]
def j(x):return json.dumps(x,ensure_ascii=True,separators=(",",":"),sort_keys=True)
def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--backend-root",type=Path,default=UI.parents[1],help="Trusted checkout with goal-loop and CAS")
    ap.add_argument("--artifacts",type=Path,help="New directory for anonymous proof and screenshot")
    args=ap.parse_args();root=args.backend_root.resolve(strict=True);cli=root/"ieh/bin/ieh";fixture=root/"qa/fixtures/ieh-provider-goal.json"
    if not fixture.is_file():ap.error("backend with goal-loop fixture is required")
    out=args.artifacts
    if out and out.exists():ap.error("output must be new")
    checks=[];os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="ieh-goal-controls-") as tmp, ExitStack() as clean:
        t=Path(tmp);state=t/"state";state.mkdir(mode=0o700);home=t/"profile";home.mkdir(mode=0o700)
        os.environ.update(QT_QPA_PLATFORM="offscreen",QT_OPENGL="software",QTWEBENGINE_CHROMIUM_FLAGS="--disable-dev-shm-usage --disable-gpu --disable-background-networking",XDG_RUNTIME_DIR=str(home),XDG_CONFIG_HOME=str(home),XDG_CACHE_HOME=str(home),XDG_DATA_HOME=str(home))
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtCore import QUrl,Qt
        from PyQt6.QtTest import QTest
        from PyQt6.QtWebEngineCore import QWebEngineUrlRequestInterceptor,qWebEngineChromiumVersion
        from PyQt6.QtWebEngineWidgets import QWebEngineView
        def run(*args,data=None,code=0):
            p=subprocess.run([str(cli),"--state",str(state),"goal-loop",*map(str,args)],input=j(data).encode() if data else b"",capture_output=True,timeout=10)
            assert p.returncode==code,(args,p.stdout[:500],p.stderr[:200]);return json.loads(p.stdout)
        first=run("start","--provider","external","--worker","controls-qa","--spec",fixture,"--seconds",120,"--max-turns",4)
        scope={"kind":"anonymous-local","session":"isolated-session","run":"anonymous-run","seat":4,"goal":first["goal_id"]}
        paths={"/ieh-goal-controls.html":"text/html; charset=utf-8","/ieh-goal-controls.css":"text/css","/ieh-goal-controls.mjs":"text/javascript"}
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path not in paths:self.send_error(404);return
                raw=(UI/self.path[1:]).read_bytes();self.send_response(200);self.send_header("Content-Type",paths[self.path]);self.send_header("Cache-Control","no-store");self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
            def log_message(self,*args):pass
        http=ThreadingHTTPServer(("127.0.0.1",0),Handler);threading.Thread(target=http.serve_forever,daemon=True).start();clean.callback(http.server_close);clean.callback(http.shutdown)
        port=http.server_port;app=QApplication(["anonymous-goal-controls"]);view=QWebEngineView();view.resize(365,720)
        class Gate(QWebEngineUrlRequestInterceptor):
            external=writes=0
            def interceptRequest(self,i):
                u=i.requestUrl()
                if u.scheme() in ("data","about"):return
                if u.scheme()!="http" or u.host()!="127.0.0.1" or u.port()!=port:self.external+=1;i.block(True)
                if bytes(i.requestMethod())!=b"GET":self.writes+=1;i.block(True)
        gate=Gate();view.page().profile().setUrlRequestInterceptor(gate);view.show();view.load(QUrl("http://127.0.0.1:%d/ieh-goal-controls.html"%port))
        def pump(span=.02):
            end=time.monotonic()+span
            while time.monotonic()<end:app.processEvents();time.sleep(.003)
        def js(expr):
            arr=[];view.page().runJavaScript(expr,lambda x:arr.append(x));end=time.monotonic()+4
            while not arr:
                if time.monotonic()>end:raise AssertionError("DOM probe timed out")
                pump(.005)
            return arr[0]
        def wait(expr):
            end=time.monotonic()+5
            while not js(expr):
                if time.monotonic()>end:raise AssertionError(expr)
                pump()
        ph="document.querySelector('#qa .ieh-gc-phase').textContent";m="document.querySelector('#qa .ieh-gc-action')"
        c="document.querySelector('#qa .ieh-gc-confirm')";back="document.querySelector('#qa .ieh-gc-back')";fb="document.querySelector('#qa .ieh-gc-feedback').textContent"
        wait("document.querySelector('#controls .ieh-gc-action')?.disabled===true")
        assert js("document.querySelector('#controls .ieh-gc-phase').textContent")=="未连接"
        checks.append("shipping entry read-only, no mutation endpoint")
        js('''(async()=>{const mod=await import(new URL('./ieh-goal-controls.mjs', location.href).href); window.q={mod,commands:[]};let n=document.createElement("div");n.id="qa";document.querySelector("#controls").replaceWith(n);document.querySelector("h1").textContent="匿名目标测试";document.querySelector(".context").textContent="仅操作本次隔离的本机目标，不是你的真实工位。";q.widget=mod.mountGoalControls(n);q.ready=true;})(),null''');wait("window.q?.ready===true")
        js("q.scope="+j(scope)+";q.bind=()=>q.h=q.widget.attach({scope:q.scope,request:x=>q.commands.push(x)});q.bind();true")
        seq=0
        def put(raw=None,receipt=None,proof=None,allowed=("pause","resume"),ttl=60000):
            nonlocal seq
            seq+=1;now=int(time.time()*1000);env={"scope":scope,"sequence":seq,"observedAt":now,"expiresAt":now+ttl,"allowed":list(allowed),"receipt":receipt,"verification":proof}
            return js("q.frame=q.mod.projectLoopStatus("+j(run("status") if raw is None else raw)+","+j(env)+");q.h.observe(q.frame)")
        assert put(first) and js(ph)=="等待领取" and not js(m+".disabled")
        checks.append("authorized local scope and queued distinct from working")
        js(m+".click();true");assert js("document.activeElement==="+back)
        QTest.keyClick(view.focusProxy(),Qt.Key.Key_Escape);pump();assert js("q.commands.length===0 && "+c+".hidden")
        js(m+".focus();true");QTest.keyClick(view.focusProxy(),Qt.Key.Key_Return);pump();assert not js(c+".hidden")
        js(back+".click();true");assert js("document.activeElement==="+m)
        checks.append("keyboard Enter / Escape, safe focus and focus return")
        js(m+".click();true");assert put(first,allowed=()) and js(c+".hidden && "+m+".disabled && q.commands.length===0")
        assert put(first);checks.append("withdrawn operation during confirmation not sent")
        blocked=run("block","approval","--if-goal",scope["goal"],"--if-revision",first["revision"])
        assert put(blocked) and js(ph)=="等待批准" and js(m+".disabled")
        assert run("claim","--worker","controls-qa")["request"] is None
        # Explicit trusted CLI resolves the fixture's gate; the UI must never grant this to itself.
        first=run("resume","--if-goal",scope["goal"],"--if-revision",blocked["revision"])
        assert put(first) and js(ph)=="等待领取"
        checks.append("approval block prevents claims and offers no browser approval shortcut")
        js(m+".click();"+c+".click();"+c+".click();true");req=json.loads(js("JSON.stringify(q.commands[0])"))
        assert req["action"]=="pause" and req["scope"]==scope and req["expectedRevision"]==first["revision"] and js("q.commands.length===1") and js(ph)=="等待领取" and js(m+".disabled")
        assert put(first,receipt={"id":"other","disposition":"applied"}) and js(m+".disabled")
        checks.append("single send, no optimistic pause, unrelated receipt ignored")
        paused=run("pause","--if-goal",req["scope"]["goal"],"--if-revision",req["expectedRevision"]);assert run("claim","--worker","controls-qa")["request"] is None
        assert put(paused,receipt={"id":req["id"],"disposition":"applied"}) and js(ph)=="已暂停" and js(m+".textContent")=="继续目标" and "已确认" in js(fb)
        checks.append("actual CAS pause stops claims; only scoped receipt confirms")
        if out:
            js("document.activeElement.blur();true")
            out.mkdir(parents=True,mode=0o700);pump(.1);assert view.grab().save(str(out/"goal-controls-mobile-paused.png"))
        assert js("document.documentElement.scrollWidth<=innerWidth && "+m+".getBoundingClientRect().height>=44 && !!document.querySelector('#qa [role=status]')")
        checks.append("365px viewport, 44px touch target, polite feedback")
        js(m+".click();"+c+".click();true");resume=json.loads(js("JSON.stringify(q.commands[1])"))
        assert run("resume","--if-goal",scope["goal"],"--if-revision",first["revision"],code=4)["reason"]=="goal_or_revision_has_changed"
        live=run("resume","--if-goal",scope["goal"],"--if-revision",resume["expectedRevision"])
        assert put(live,receipt={"id":resume["id"],"disposition":"applied"}) and js(ph)=="等待领取" and "已确认" in js(fb)
        checks.append("actual CAS resume and stale mutation rejection")
        op=run("claim","--worker","controls-qa")["request"]["operation_id"];assert put() and js(ph)=="等待结果"
        bad={"reply":"I declare success.","artifacts":{"intro.md":"工位: working","states.json":'{"active":"true"}'}}
        retry=run("reply",op,"--worker","controls-qa","--result","-",data=bad);assert not retry["passed"] and put(retry) and js(ph)=="等待领取"
        checks.append("failed independent check queues next round despite worker success claim")
        op=run("claim","--worker","controls-qa")["request"]["operation_id"]
        good={"reply":"Updated the data.","artifacts":{"intro.md":"工位: working","states.json":'{"active":true}'}}
        done=run("reply",op,"--worker","controls-qa","--result","-",data=good);assert put(done) and js(ph)=="等待验收凭据"
        rounds=run("evidence")["rounds"];data=run("result")["artifacts"]
        assert [r["passed"] for r in rounds]==[False,True] and data==good["artifacts"] and done["latest"]["artifact_sha256"]==sha256(j(data).encode()).hexdigest()
        witness={"kind":"independent","result":"pass","scope":scope,"sha256":sha256(j(rounds).encode()).hexdigest()}
        assert put(done,proof={**witness,"scope":{**scope,"seat":3}}) and js(ph)=="等待验收凭据"
        assert put(done,proof=witness) and js(ph)=="已验收达标" and js(m+".disabled")
        assert js("!q.h.observe({...q.frame,sequence:q.frame.sequence-1}) && !q.h.observe({...q.frame,scope:{...q.scope,seat:3},sequence:q.frame.sequence+1})")
        checks.append("two-turn independent evidence, wrong-seat receipt, replay and unverified completion")
        js("q.old=q.h;q.h.disconnect();true");assert js(ph)=="连接中断" and js("!q.old.observe({...q.frame,sequence:1000})")
        js("q.bind();true");assert put(done,proof=witness,ttl=400);wait(ph+"==='状态已过期'")
        assert js(m+".disabled && q.commands.length===2");checks.append("disconnect clears state, old binding dead, expiry and no resends")
        js("q.bind();true");assert put(done,proof=witness);js("window.dispatchEvent(new Event('offline'));true");assert js(ph)=="未连接"
        js("q.h=q.widget.attach({scope:{...q.scope,kind:'production'},request:()=>q.commands.push('bad')});true");assert js(ph)=="未授权" and js(m+".disabled")
        assert not js("localStorage.length||sessionStorage.length") and gate.external==0 and gate.writes==0
        checks.append("offline, non-anonymous bindings fail closed; no external request, storage or HTTP writes")
        # A dropped transport reply proves nothing. Unknown delivery is not an automatic retry.
        js("q.h=q.widget.attach({scope:q.scope,request:()=>{q.loss=(q.loss||0)+1;return Promise.reject(Error())}});true")
        assert put(first) and js(ph)=="等待领取"
        js(m+".click();"+c+".click();true");wait(fb+".includes('不会重发')")
        assert js("q.loss===1 && "+m+".disabled")
        js("q.h.disconnect();q.h=q.widget.attach({scope:q.scope});true");assert put(done,proof=witness) and js("q.loss===1 && "+m+".disabled")
        checks.append("lost acknowledgement remains uncertain across disconnect; strictly read-only rebind never retries")
        # Run a second independent anonymous goal with one allowed turn. A budget stop, even with a
        # bogus UI proof envelope, cannot be normalized to a verified success or gain a resume button.
        state=t/"budget";state.mkdir(mode=0o700)
        short=run("start","--provider","external","--worker","controls-qa","--spec",fixture,"--seconds",120,"--max-turns",1)
        op=run("claim","--worker","controls-qa")["request"]["operation_id"]
        limit=run("reply",op,"--worker","controls-qa","--result","-",data=bad)
        score=run("evidence")["rounds"];assert [r["passed"] for r in score]==[False]
        scope={**scope,"goal":short["goal_id"],"run":"budget-run"}
        js("q.scope="+j(scope)+";q.bind();true")
        assert put(limit,proof={**witness,"scope":scope}) and js(ph)=="已达预算" and js(m+".disabled")
        checks.append("exhausted goal cannot self-extend budget or display verified completion")
        report={"schema":"ieh.goal-controls-browser/v1","passed":True,"browser":"Chromium "+qWebEngineChromiumVersion(),"checks":checks,"real_cli_two_rounds":True,"production_write_authority":False,"native_dot_dispatch":False}
        if out:(out/"goal-controls-proof.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
        print(json.dumps(report,ensure_ascii=False,indent=2));view.close()
if __name__=="__main__":main()
