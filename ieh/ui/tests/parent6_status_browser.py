"""Loopback-only Chromium QA for parent-6 status against a fresh SQLite ledger.

Uses the cloud image's existing Slicer QtWebEngine, no extra package installation.
Only a disposable profile, newly created test data, and two private dummy Goals.
"""
import argparse
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
import traceback
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve()
IEH = HERE.parents[2]
UI = IEH / "ui"
sys.path.insert(0, str(IEH / "tests"))
from test_parent6_status import BINDING, GOAL, OTHER_GOAL, RAW_RECEIPT, SENSITIVE_TEXT, Ledger
from ieh_parent6_status import read_state_file

HTML = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>匿名父工位状态验收</title><link rel="stylesheet" href="/style.css">
<p id="conversation">保持原会话节点</p><div id="view"></div>
<script type="module" src="/test.mjs"></script></html>"""

SCRIPT = """
import {mountParent6Status} from "/widget.mjs";
const state = window.probe = {nav: performance.timeOrigin, late: false};
async function read({goalId, signal}) {
  const r = await fetch("/status?goal=" + goalId, {signal, cache: "no-store"});
  if (!r.ok) throw Error("offline");
  return r.json();
}
const root = document.querySelector("#view");
state.sibling = document.querySelector("#conversation");
state.view = mountParent6Status(root, {goalId: GOAL, loadStatus: read});
state.lateRead = () => {
  state.view.attach({goalId: GOAL, loadStatus: async (opts) => {
    const data = await read(opts);
    state.inFlight = true;
    await new Promise(resolve => setTimeout(resolve, 450));
    state.late = true;
    return data; // Test deliberate late delivery despite the disconnected generation.
  }});
};
state.attachOther = () => state.view.attach({goalId: OTHER_GOAL, loadStatus: read});
state.ready = true;
""".replace("OTHER_GOAL", json.dumps(OTHER_GOAL)).replace("GOAL", json.dumps(GOAL))


def now():
    return time.time_ns() // 1_000_000


def open_server(ledger, stack):
    controls = {"mode": "read", "reads": []}
    assets = {
        "/": ("text/html; charset=utf-8", HTML.encode()),
        "/test.mjs": ("text/javascript; charset=utf-8", SCRIPT.encode()),
        "/widget.mjs": ("text/javascript; charset=utf-8", (UI / "ieh-parent6-status.mjs").read_bytes()),
        "/style.css": ("text/css; charset=utf-8", (UI / "ieh-parent6-status.css").read_bytes()),
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            url = urlsplit(self.path)
            if url.path in assets and not url.query:
                content_type, body = assets[url.path]
                self.reply(200, content_type, body)
                return
            if url.path == "/status":
                ids = parse_qs(url.query).get("goal", [])
                if len(ids) == 1 and ids[0] in (GOAL, OTHER_GOAL):
                    controls["reads"].append((ids[0], time.monotonic()))
                    if controls["mode"] == "offline":
                        self.reply(503, "text/plain", b"Anonymous source disconnected")
                        return
                    key = OTHER_GOAL if controls["mode"] == "wrong_scope" else ids[0]
                    # Same real read-only entry point the authenticated host would use.
                    data = read_state_file(ledger.path, key)
                    self.reply(200, "application/json", json.dumps(data).encode())
                    return
            self.reply(404, "text/plain", b"Not found")

        def reply(self, code, kind, body):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    stack.callback(http.server_close)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    stack.callback(http.shutdown)
    return f"http://127.0.0.1:{http.server_port}/", controls


def run_qt():
    import qt
    import slicer
    checks = []
    with TemporaryDirectory(prefix="ieh-p6-browser-data-") as tmp, ExitStack() as cleanup:
        ledger = Ledger(Path(tmp) / "fresh.sqlite", clock=now)
        ledger.state.initialize(OTHER_GOAL, "anonymous different goal", parent_authority=ledger.authority)
        parent = ledger.round(6, claim=False)
        child = ledger.round(4, claim=False)
        url, controls = open_server(ledger, cleanup)
        widget = slicer.qSlicerWebWidget()
        widget.size = qt.QSize(375, 780)
        widget.show()
        widget.url = url
        cleanup.callback(widget.close)
        output = []
        def received(_expression, result):
            output.append(result)
        widget.connect("evalResult(QString,QString)", received)
        cleanup.callback(widget.disconnect, "evalResult(QString,QString)", received)

        def tick():
            slicer.app.processEvents()
            time.sleep(.01)

        def js(expression):
            output.clear()
            widget.evalJS(f"JSON.stringify(({expression}) ?? null)")
            until = time.monotonic() + 4
            while not output and time.monotonic() < until:
                tick()
            if not output:
                raise AssertionError("Chromium JS callback did not return")
            return json.loads(output[0]) if output[0] else None

        def wait(expression, seconds=4):
            until = time.monotonic() + seconds
            while time.monotonic() < until:
                if js(expression):
                    return
                tick()
            raise AssertionError("DOM predicate timed out: " + expression)

        def status(seat, state):
            return f"document.querySelector('[data-seat=\"{seat}\"]')?.dataset.status === {json.dumps(state)}"

        sel = "document.querySelector('[data-seat=\"4\"]')"
        ref = f"{sel}.querySelector('code').textContent"
        note = f"{sel}.querySelector('.ieh-p6-note').textContent"
        wait("window.probe?.ready")
        wait(f"{note} === '未收到本轮开工回执'")
        assert js("[...document.querySelectorAll('.ieh-p6-row')].map(n=>n.dataset.seat)") == ["6", "1", "2", "3", "4", "5"]
        assert js("document.querySelector('[data-seat=\"6\"]').dataset.role") == "parent"
        assert js(status(4, "unknown"))
        checks.append("roster-and-queued")

        ledger.claim(child)
        wait(f"{note} === '等待确认上次派发'")
        assert js(status(4, "unknown"))
        assert not js(ref)
        checks.append("claim-is-not-working")

        ledger.claim(parent)
        fixture = ledger.round(1)
        ledger.emit(fixture, "STARTED", 1, source="fixture")
        ledger.emit(parent, "STARTED", 1)
        ledger.emit(child, "STARTED", 1)
        wait(f"{status(6, 'working')} && {status(4, 'working')}")
        assert js(status(1, "unknown"))
        start_ref = js(ref)
        assert start_ref and js(f"{sel}.querySelector('code').title").startswith("6 号验证转达")
        checks.append("verified-start-and-fixture-rejected")

        ledger.emit(child, "PROGRESS", 2)
        wait(f"{ref} && {ref} !== {json.dumps(start_ref)} && {note}.includes('已更新')")
        assert js(status(4, "working"))
        assert all(x not in js("document.querySelector('#view').outerHTML") for x in
                   (SENSITIVE_TEXT, RAW_RECEIPT, BINDING, ledger.authority))
        checks.append("fresh-progress-changes-minimal-receipt")

        ledger.emit(child, "SUCCEEDED", 3)
        wait(status(4, "idle"))
        assert js(f"{note}.includes('已完成')")
        checks.append("trusted-terminal-idle")
        next_round = ledger.round(4, number=2, bind=False)
        wait(f"{status(4, 'unknown')} && !{ref}")
        ledger.emit(next_round, "STARTED", 1)
        wait(f"{status(4, 'working')} && {note}.startsWith('第 2 轮')")
        checks.append("new-round-cannot-reuse-old-receipt")

        controls["mode"] = "offline"
        wait(f"{status(4, 'unknown')} && !{ref} && {note} === '状态源未连接'")
        controls["mode"] = "read"
        wait(status(4, "working"))
        checks.append("failed-poll-clears-and-reconnects")

        controls["mode"] = "wrong_scope"
        wait(f"{status(4, 'unknown')} && !{ref} && {note} === '回执范围不匹配'")
        controls["mode"] = "read"
        wait(status(4, "working"))
        checks.append("wrong-goal-frame-clears")

        wait(status(6, "unknown"), seconds=17)
        assert js("!document.querySelector('[data-seat=\"6\"] code').textContent")
        checks.append("observation-expiry-without-reload")

        ledger.emit(next_round, "PROGRESS", 2)
        wait(status(4, "working"))
        js("(probe.lateRead(), true)")
        wait("probe.inFlight === true")
        js("(probe.attachOther(), true)")
        wait("probe.late === true")
        assert js(status(4, "unknown")) and not js(ref)
        assert js("probe.nav === performance.timeOrigin && probe.sibling === document.querySelector('#conversation')")
        viewport = js("[window.innerWidth, document.documentElement.scrollWidth]")
        assert 320 <= viewport[0] <= 420 and viewport[1] <= viewport[0] + 1, viewport
        checks.append("late-frame-after-switch-ignored-and-sibling-preserved")

        initial = [instant for goal, instant in controls["reads"] if goal == GOAL][:7]
        assert len(initial) == 7, initial
        intervals = [round((current - previous) * 1000) for previous, current in zip(initial, initial[1:])]
        assert all(650 <= ms <= 1450 for ms in intervals), intervals
        checks.append("roughly-1000-ms-same-page-poll")

        js("(probe.view.destroy(), true)")
        assert js("!document.querySelector('.ieh-p6-status')")
        checks.append("destroy-removes-only-widget")
        ua = js("navigator.userAgent")
        print(json.dumps({"engine_user_agent": ua, "checks": checks, "poll_intervals_ms": intervals},
                         ensure_ascii=False), flush=True)


def launch():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--slicer", default="/opt/slicer/5.12.4/Slicer")
    cli = p.parse_args()
    with TemporaryDirectory(prefix="ieh-p6-browser-profile-") as profile:
        env = {k: os.environ[k] for k in ("PATH", "LANG") if k in os.environ}
        env.update(HOME=profile, XDG_CONFIG_HOME=profile, XDG_DATA_HOME=profile, XDG_CACHE_HOME=profile,
                   XDG_RUNTIME_DIR=profile, QT_QPA_PLATFORM="offscreen", QT_OPENGL="software",
                   QT_QUICK_BACKEND="software", LIBGL_ALWAYS_SOFTWARE="1",
                   QT_QPA_PLATFORM_PLUGIN_PATH="/usr/lib/x86_64-linux-gnu/qt5/plugins/platforms",
                   QTWEBENGINE_CHROMIUM_FLAGS="--disable-background-networking --no-proxy-server --disable-dev-shm-usage --disable-gpu --disable-gpu-compositing",
                   PYTHONDONTWRITEBYTECODE="1")
        if os.geteuid() == 0:
            env["QTWEBENGINE_DISABLE_SANDBOX"] = "1"  # Only this temporary profile and authored loopback HTML.
        code = "import runpy; runpy.run_path(" + repr(str(HERE)) + ", run_name='__ieh_qt_child__')"
        return subprocess.run([cli.slicer, "--launcher-no-splash", "--no-splash", "--no-main-window",
                               "--disable-settings", "--disable-cli-modules", "--disable-loadable-modules",
                               "--disable-scripted-loadable-modules", "--python-code", code],
                              env=env, cwd=profile, timeout=55).returncode


if __name__ == "__ieh_qt_child__":
    import slicer
    try:
        run_qt()
    except BaseException:
        traceback.print_exc()
        slicer.util.exit(1)
    else:
        slicer.util.exit(0)
elif __name__ == "__main__":
    raise SystemExit(launch())
