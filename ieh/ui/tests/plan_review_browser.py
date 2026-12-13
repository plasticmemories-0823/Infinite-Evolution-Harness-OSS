#!/usr/bin/env python3
"""Actual desktop/mobile Chromium and local file chooser. No posts or dispatch."""
import argparse
from contextlib import ExitStack
from hashlib import sha256
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json,os,subprocess,tempfile,threading,time
from pathlib import Path
UI=Path(__file__).resolve().parents[1]
ROOT=UI.parents[1]
def need(ok,what):
    if not ok:raise AssertionError(what)
def j(obj):return json.dumps(obj,ensure_ascii=False,sort_keys=True)
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--draft-root",type=Path,help="optional local checkout with the actual ieh-plan-draft CLI")
    p.add_argument("--artifacts",type=Path,help="new directory for screenshots from anonymous copies only")
    a=p.parse_args();out=a.artifacts
    if out and (out.exists() or out.is_symlink()):p.error("artifact directory must be new")
    os.umask(0o077);checks=[];images={}
    with tempfile.TemporaryDirectory(prefix="ieh-plan-reader-") as t,ExitStack() as done:
        base=Path(t);profile=base/"profile";profile.mkdir()
        os.environ.update(QT_QPA_PLATFORM="offscreen",QT_OPENGL="software",
            QTWEBENGINE_CHROMIUM_FLAGS="--disable-dev-shm-usage --disable-gpu --disable-background-networking",
            XDG_RUNTIME_DIR=str(profile),XDG_CONFIG_HOME=str(profile),XDG_CACHE_HOME=str(profile),XDG_DATA_HOME=str(profile))
        from PyQt6.QtCore import QCoreApplication,QEvent,QUrl,Qt
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtWebEngineCore import QWebEnginePage,QWebEngineProfile,QWebEngineUrlRequestInterceptor,qWebEngineChromiumVersion
        from PyQt6.QtWebEngineWidgets import QWebEngineView
        copies={}
        def sample(name,content):
            dest=base/(name+".json")
            dest.write_bytes(content if isinstance(content,bytes) else j(content).encode("utf-8"));copies[name]=dest
        def run(cli,*args,payload=None):
            r=subprocess.run([str(cli),*map(str,args)],cwd=base,input=b"" if payload is None else j(payload).encode("utf-8"),
                             capture_output=True,timeout=8)
            need(r.returncode==0,"test Plan CLI did not complete");return json.loads(r.stdout)
        template=run(ROOT/"ieh/bin/ieh","--state",base/"template-state","plan","math")
        need(template["work_or_codex_tasks_started"] is False and not (base/"template-state").exists(),
             "plan preview wrote state or claimed to dispatch")
        sample("template",template)
        doc={"title":"复核匿名样稿","goal":"先读样稿再核对排版，完成后记录差异。",
             "steps":[{"text":"记录第一步 <b>原文</b>。","seat":2},{"text":"一个尚未分配的步骤"}]}
        latest={**doc,"title":"审阅修订版：复核匿名样稿","steps":[{"text":"由工位 3 先盘点样稿。","seat":3},
           {"text":"长说明：为本机测试边界添加文本。"+"LocalAnonymousTokenText"*8,"seat":1},{"text":"保留最后一步由拥有者安排。"}]}
        state=base/"draft-state";real=bool(a.draft_root)
        if real:
            cli=a.draft_root.resolve(strict=True)/"ieh/bin/ieh-plan-draft"
            def call(*argv,payload=None):return run(cli,"--state",state,*argv,payload=payload)
            x=call("create",payload=doc);v1=x["revision_sha256"];sample("draft",x)
            rv=call("revise","--expect",v1,payload=latest)["revision_sha256"]
            sample("review",call("request-review","--expect",rv));sample("confirmed",call("confirm","--expect",rv))
            sample("historical",call("show","--revision",v1));prop=call("export","--expect",rv)
            need(prop["goal_created"] is False and prop["goal_started"] is False and prop["dispatched"] is False,"proposal ran work")
            sample("proposal",prop);state_before={f.name:sha256(f.read_bytes()).hexdigest() for f in state.iterdir()}
        else:
            # Explicit anonymous contract fixture if the versioned CLI is not installed.
            v1="a"*64;rv="b"*64
            def shape(version,current,old,status,d):
                return {**d,"schema":"ieh.plan-draft.view/v1","plan_id":"a"*32,"version":version,"revision_sha256":old,
                    "current_revision_sha256":current,"current":current==old,"status":status,"seat_count":6,
                    "steps":[{"id":f"step-{i}","seat":None,**s} for i,s in enumerate(d["steps"],1)],"goal_started":False,"dispatched":False}
            sample("draft",shape(1,v1,v1,"draft",doc));sample("historical",shape(1,rv,v1,"draft",doc))
            sample("review",shape(2,rv,rv,"awaiting_confirmation",latest));x=shape(2,rv,rv,"confirmed",latest);sample("confirmed",x)
            sample("proposal",{**x,"schema":"ieh.plan-draft.goal-proposal/v1","objective":latest["goal"],"status":"not_running",
                   "requires_explicit_goal_start":True,"is_execution_authority":False,"goal_created":False,"budget_started":False,"new_chat_created":False})
        sample("invalid",b'{"schema":"unrecognized.load/v1","deliberate-marker":"do not display"}')
        sample("oversized",b" "*(128*1024+2))
        before={n:sha256(f.read_bytes()).hexdigest() for n,f in copies.items()}
        media={"/ieh-plan-review.html":"text/html; charset=utf-8","/ieh-plan-review.css":"text/css",
               "/ieh-plan-review.mjs":"text/javascript","/ieh-plan-review-entry.mjs":"text/javascript"}
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path not in media:self.send_error(404);return
                data=(UI/self.path[1:]).read_bytes()
                self.send_response(200);self.send_header("Content-Type",media[self.path]);self.send_header("Cache-Control","no-store")
                self.send_header("Content-Length",str(len(data)));self.end_headers();self.wfile.write(data)
            def log_message(self,*unused):pass
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        threading.Thread(target=server.serve_forever,kwargs={"poll_interval":.08},daemon=True).start()
        done.callback(server.server_close);done.callback(server.shutdown);port=server.server_port
        app=QApplication(["ieh-plan-review-test"])
        class Gate(QWebEngineUrlRequestInterceptor):
            wrong=0;requests=0
            def interceptRequest(self,i):
                u=i.requestUrl()
                if u.scheme()=="about":return
                good=u.scheme()=="http" and u.host()=="127.0.0.1" and u.port()==port and not u.hasQuery() and bytes(i.requestMethod())==b"GET"
                if good and u.path()=="/favicon.ico":i.block(True);return
                if not good or u.path() not in media:self.wrong+=1;i.block(True);return
                self.requests+=1
        gate=Gate();qt_profile=QWebEngineProfile();qt_profile.setUrlRequestInterceptor(gate)
        class FilePage(QWebEnginePage):
            selection=None;selected=0
            def chooseFiles(self,mode,oldFiles,acceptedMimeTypes):
                if not self.selection:return []
                self.selected+=1;return [str(self.selection)]
        page=FilePage(qt_profile)
        view=QWebEngineView();view.setPage(page);view.resize(1060,760);view.show()
        def pump(dt=.02):
            end=time.monotonic()+dt
            while time.monotonic()<end:app.processEvents();time.sleep(.003)
        def js(expr):
            got=[];page.runJavaScript(expr,lambda x:got.append(x));end=time.monotonic()+4
            while not got:
                need(time.monotonic()<end,"browser did not answer");pump()
            return got[0]
        def wait(expr,cause):
            end=time.monotonic()+6
            while not js(expr):
                need(time.monotonic()<end,cause);pump()
        def key(k):QTest.keyClick(view.focusProxy(),k);pump(.09)
        sel=lambda x:"document.querySelector("+j(x)+")"
        txt=lambda x:sel(x)+"?.textContent"
        eq=lambda q,x:txt(q)+"==="+j(x)
        op=sel(".pr-open");cl=sel(".pr-clear")
        def cap(name):
            if not out:return
            out.mkdir(mode=0o700,parents=True,exist_ok=True);pump(.09);fn=out/(name+".png")
            need(view.grab().save(str(fn)),"anonymous screenshot failed");images[fn.name]=sha256(fn.read_bytes()).hexdigest()
        def copy(name,k=Qt.Key.Key_Return):
            page.selection=copies[name];called=page.selected
            js(op+".focus()");key(k)
            need(page.selected==called+1,"keyboard did not open actual Chromium file picker")
        fit="""(() => document.documentElement.scrollWidth<=innerWidth &&
           [...document.querySelectorAll('main button,.pr-output,.pr-title,.pr-step-row,.pr-seat')].filter(n=>!n.hidden)
           .every(n=>{const r=n.getBoundingClientRect();return r.left>=-1&&r.right<=innerWidth+1;}))()"""
        page.load(QUrl(f"http://127.0.0.1:{port}/ieh-plan-review.html"))
        wait(eq(".pr-empty h2","还没有可查看的计划"),"reader did not start empty")
        need(js(cl+".hidden && !document.querySelector('.pr-card') && !document.querySelector('form')"),"empty view implied a plan/action")
        cap("desktop-empty");checks.append("standalone empty mode: no plan or write form")
        copy("template")
        wait(eq(".pr-chip","计划模板"),"actual math CLI template did not open")
        need(js("document.querySelectorAll('.pr-list li').length===3 && document.querySelectorAll('.pr-seat').length===6 && "
                "!document.querySelector('.pr-assignment') && document.activeElement.className==='pr-title'") and js(fit),
             "template incorrectly assigns a seat, loses focus, or overflows")
        cap("desktop-template");checks.append("real legacy template has three ordered checks and six requested, not assigned seats")
        copy("draft",Qt.Key.Key_Space)
        wait(eq(".pr-chip","计划草稿"),"draft state absent")
        need(js("Array.from(document.querySelectorAll('.pr-step-text'),x=>x.textContent)")==[x["text"] for x in doc["steps"]] and
             js("Array.from(document.querySelectorAll('.pr-assignment'),x=>x.textContent)")==["工位 2","未分配"] and
             js("!document.querySelector('.pr-step-text b')"),"order, seat or literal prose changed")
        checks.append("keyboard Enter and Space, exact inert draft order and assigned/unassigned seats")
        view.resize(320,650);pump(.12);copy("review")
        wait(eq(".pr-chip","待确认"),"review state absent")
        need(js(eq(".pr-version","v2")+" && "+fit) and js(op+".getBoundingClientRect().height>=44") and
             js("Array.from(document.querySelectorAll('.pr-assignment'),x=>x.textContent)")==["工位 3","工位 1","未分配"],"320px overflow or reordered seats")
        cap("mobile-review");copy("confirmed");wait(eq(".pr-chip","已确认的版本"),"confirmed state absent")
        need(js(eq(".pr-title",latest["title"])+" && "+fit) and
             js("document.querySelector('.pr-source').textContent.includes('不是启动工位') && !document.querySelector('.pr-card button')"),
             "confirmation presented as execution")
        cap("mobile-confirmed");checks.append("320px line wrap and separate pending and confirmed states; no action to implement")
        copy("proposal")
        wait("document.querySelector('.pr-source').textContent.startsWith('本机提案副本')","proposal inconsistent")
        copy("historical");wait(eq(".pr-version","v1 · 历史版本"),"historical revision not explicit")
        need(js(eq(".pr-title",doc["title"])),"historical snapshot overwritten by newer revision")
        checks.append("inert proposal and explicitly historical version don't imply live approval")
        copy("invalid");wait(eq(".pr-empty h2","不能读取这份计划"),"unsupported file failed open")
        need(js(cl+".hidden && !document.querySelector('.pr-card') && !document.body.innerText.includes('deliberate-marker')"),
             "invalid replacement left old or raw data visible")
        copy("oversized");wait(eq(".pr-empty h2","不能读取这份计划"),"oversized file failed open")
        copy("draft");wait(eq(".pr-chip","计划草稿"),"could not open a new copy")
        js(cl+".focus()");key(Qt.Key.Key_Return);wait(eq(".pr-empty h2","还没有可查看的计划"),"close failed")
        need(js("document.activeElement==="+op+" && !localStorage.length && !sessionStorage.length"),"close lost focus or retained data")
        checks.append("invalid and oversized replacement clear old display; closing returns keyboard focus")
        copy("draft");wait(eq(".pr-chip","计划草稿"),"pagehide fixture absent")
        js("dispatchEvent(new Event('pagehide'));true");wait(eq(".pr-empty h2","还没有可查看的计划"),"pagehide retained copy")
        need(gate.wrong==0 and gate.requests==len(media) and page.selected==10 and
             before=={n:sha256(f.read_bytes()).hexdigest() for n,f in copies.items()},"network, storage, chooser or file integrity failure")
        if real:
            need(state_before=={f.name:sha256(f.read_bytes()).hexdigest() for f in state.iterdir()},"browser changed real Plan ledger")
        checks.append("only four static GETs; zero outside requests, browser writes, file edits or dispatch")
        report={"schema":"ieh.plan-review.browser/v1","passed":True,"anonymous_only":True,"actual_legacy_plan_cli":True,
                "actual_draft_cli":real,"desktop_px":1060,"mobile_px":320,"native_file_chooser_count":page.selected,"checks":checks,
                "chromium":qWebEngineChromiumVersion(),"static_get_requests":gate.requests,"goal_started":False,"dispatched":False,
                "main_viewer_changed":False,"screenshots_sha256":images}
        if out:(out/"verification.json").write_text(j(report)+"\n","utf-8")
        print(j(report));view.close();page.deleteLater()
        QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete);app.processEvents()
if __name__=="__main__":main()
