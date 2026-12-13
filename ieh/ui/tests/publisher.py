"""Anonymous test-only producer: check generated, non-private pages in a separate real process.

Nothing from ordinary logs is scraped. Only deliberately constructed, consented envelopes
are published; stdout carries a constant test control acknowledgment and nothing else.
"""
from __future__ import annotations
import hashlib, json, sys, threading, time
from pathlib import Path

def main():
    server, state_dir, permit_file = sys.argv[1:]
    sys.path.insert(0,server)
    from ieh_seat_feed import SeatFeed
    feed=SeatFeed(state_dir);permit=Path(permit_file).read_text("ascii"); seq=0
    lock=threading.Lock();halt=threading.Event()
    total=0;latest=None;worker=None
    def emit(kind,**fields):
        nonlocal seq
        seq+=1
        if feed.emit(1,permit,dict(seq=seq,kind=kind,**fields))!="accepted":raise ValueError("unpublished demo receipt")
    def state(s):emit("state",state=s,evidence="work-lifecycle")
    def calc():
        nonlocal total,latest
        while not halt.is_set():
            with lock:i=total+1
            # The generated non-private page is the actual test input; bytes/hash/count are measured.
            paras=["标题：样稿 "+str(i)]+["段落 "+str(n)+"。测试排版与字符换行。" for n in range(1,4+i%4)]
            page="\n\n".join(paras);digest=hashlib.sha256(page.encode()).hexdigest()[:8]
            with lock:latest=(i,len(paras),len(page.encode()),digest);total=i
            halt.wait(.08)
    emit("goal",text="复核匿名样稿的段落、字节数和校验摘要，分批发布核对结果。",visibility="user-visible/goal",timing="begin");state("waiting")
    print("ready",flush=True)
    for line in sys.stdin:
        request=json.loads(line);cmd=request["command"]
        if cmd=="start":
            halt.clear();worker=threading.Thread(target=calc,daemon=True);worker.start();state("working")
        elif cmd=="pause":
            halt.set();worker.join();state("paused")
        elif cmd=="describe":
            # An observer attaches to an already running batch: publish what is known, not an invented start.
            emit("goal",text="接入已开始的匿名样稿复核；起始时间未获确认。",visibility="user-visible/goal")
        elif cmd=="turn":
            # This is the actual, explicitly visible operator input given to this anonymous scenario.
            emit("user_turn",text=request["text"],visibility="user-visible/authorized-user-turn")
        elif cmd=="report":
            with lock:r=latest
            if not r:raise RuntimeError("no page checked")
            i,paras,b,digest=r
            text=f"已核对样稿第 {i} 页：共 {paras} 段，UTF-8 编码 {b} 字节。\n本页校验摘要：{digest}。"
            emit("reply",text=text,visibility="user-visible/work-output")
        elif cmd=="finish":
            halt.set()
            if worker:worker.join()
            print("done",flush=True);return
        else:raise ValueError("unknown control")
        print("ok",flush=True)
    halt.set()
    if worker:worker.join()
if __name__=="__main__":main()
