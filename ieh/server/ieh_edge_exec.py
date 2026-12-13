"""Registered edge executor emits only scan measurements, not acceptance."""
import argparse
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ieh_edge import EDGE_IDS, LIMIT
from ieh_edge_rules import unpack
from ieh_support import canonical, sha


def main():
    p = argparse.ArgumentParser()
    p.add_argument("phase", choices=("diagnose", "repair", "holdout"))
    p.add_argument("method", choices=("owner-baseline", "owner-candidate"))
    p.add_argument("task", choices=EDGE_IDS)
    a = p.parse_args()
    raw = sys.stdin.buffer.read(LIMIT+1)
    commit, _, files = unpack(a.phase, a.task, raw)
    measured = {path: 0 if text is None else len(text.encode("utf-8")) for path, text in files.items()}
    sys.stdout.buffer.write(canonical({"commit": commit, "snapshot_sha256": sha(raw), "measured": measured}) + b"\n")


if __name__ == "__main__":
    main()
