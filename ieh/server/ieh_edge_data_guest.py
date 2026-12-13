"""In-jail independent deterministic data-store holdout. No server or connection."""
import importlib.util
import json
from pathlib import Path
import sys


def main():
    source = Path("/work/ieh_seat_feed.py")
    source.write_bytes(Path("/work/schema.json").read_bytes())
    spec = importlib.util.spec_from_file_location("ieh_seat_feed_frozen", source)
    backend = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(backend)
    now = [1000.0]
    feed = backend.SeatFeed(Path("/work/ieh-projection"), create=True, lease=2, clock=lambda: now[0])
    view = feed.viewer()
    initial = feed.snapshot(view)
    cases = [len(initial["seats"]) == 6 and all(
        item["state"] == "unknown" and not item["conversation"] for item in initial["seats"])]
    producer = feed.register(5, share_goal=True)
    feed.emit(5, producer, {"kind": "goal","seq":1,"visibility":backend.PUBLIC_GOAL,"text":"Verify two ordinary sums.","timing":"begin"})
    feed.emit(5, producer, {"kind":"state","seq":2,"evidence":backend.WORK_STATE,"state":"working"})
    live = feed.snapshot(view)["seats"][4]
    cases.append(live["state"]=="working" and live["goal"]["text"]=="Verify two ordinary sums."
                 and live["work_time"]["running_since"] is not None)

    def refused(action):
        try:
            action()
        except backend.FeedError:
            return True
        return False

    cases.append(refused(lambda:feed.emit(5, producer, {"kind":"user_turn","seq":3,
                                                      "visibility":backend.PUBLIC_TURN,"text":"Not shared."})))
    now[0] += 1.4
    feed.emit(5, producer, {"kind":"state","seq":3,"evidence":backend.WORK_STATE,"state":"paused"})
    sample = "First result\n<b>literal.</b>"
    emit = {"kind":"reply","seq":4,"visibility":backend.PUBLIC_REPLY,"text":sample}
    feed.emit(5, producer, emit)
    paused = feed.snapshot(view)["seats"][4]
    cases.append(paused["state"]=="paused" and paused["work_time"]["confirmed_ms"]==1400
                 and paused["work_time"]["running_since"] is None)
    cases.append([turn["text"] for turn in paused["conversation"]]==[sample]
                 and [turn["role"] for turn in paused["conversation"]]==["assistant"])
    cases.append(feed.emit(5, producer, emit)=="duplicate"
                 and refused(lambda:feed.emit(5, producer, {**emit,"text":"conflicting result"})))
    now[0] += 2.1
    stale = feed.snapshot(view)["seats"][4]
    cases.append(stale["state"]=="unknown" and stale["work_time"]["confirmed_ms"] is None and
                 stale["work_time"]["complete"] is False)
    cases.append(feed.withdraw(5) and not feed.snapshot(view)["seats"][4]["conversation"]
                 and refused(lambda:feed.emit(5, producer, emit)))
    late = feed.register(2, share_goal=True)
    feed.emit(2, late, {"kind":"goal","seq":1,"visibility":backend.PUBLIC_GOAL,"text":"Already underway."})
    feed.emit(2, late, {"kind":"state","seq":2,"evidence":backend.WORK_STATE,"state":"working"})
    midstream = feed.snapshot(view)["seats"][1]
    cases.append(midstream["state"]=="working" and midstream["work_time"]["confirmed_ms"] is None
                 and midstream["work_time"]["complete"] is False)
    feed.rotate_viewer()
    cases.append(refused(lambda:feed.snapshot(view)) and len(feed.snapshot(feed.viewer())["seats"])==6)
    sys.stdout.write(json.dumps({"checks":cases},sort_keys=True,separators=(",",":"))+"\n")


if __name__ == "__main__":
    main()
