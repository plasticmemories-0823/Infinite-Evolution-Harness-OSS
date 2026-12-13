"""Owner-selected IEH training catalog, signing and local receipt operations."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ieh_modes import State, ModeError
from ieh_support import IEHError, canonical, issha, loads, read
from ieh_training import (SOURCE, SOURCE_SHA, create_authority, export_staged, from_catalog,
                          receive, sign, trust)


def main(argv=None):
    p = argparse.ArgumentParser(prog="ieh-training", description=__doc__, allow_abbrev=False)
    sub = p.add_subparsers(dest="action", required=True)
    sub.add_parser("source-card", help="Show locally pinned source, revision, license and normalized fact digest")
    sub.add_parser("sample", help="Print only a valid source-linked, numeric contribution")
    auth = sub.add_parser("authority-init", help="Create a new private local signing identity, never remote credentials")
    auth.add_argument("new_directory", type=Path)
    pin = sub.add_parser("trust-local", help="Owner pins a public issuer for one private recipient state")
    pin.add_argument("--state", type=Path, required=True)
    pin.add_argument("--public-record", type=Path, required=True)
    signing = sub.add_parser("sign", help="Evaluate an explicitly chosen local data-only submission")
    signing.add_argument("--authority", type=Path, required=True)
    signing.add_argument("--receiver", required=True)
    signing.add_argument("--candidate", type=Path, required=True)
    intake = sub.add_parser("receive", help="Validate a signed contribution with separate holdouts before local staging")
    intake.add_argument("--state", type=Path, required=True)
    intake.add_argument("--envelope", type=Path, required=True)
    learn = sub.add_parser("learn-once", help="Evaluate one local licensed catalog fact card, without networking or uploads")
    learn.add_argument("--state", type=Path, required=True)
    learn.add_argument("--authority", type=Path, required=True)
    lookup = sub.add_parser("staged", help="Show one accepted local receipt, addressed by its candidate SHA-256")
    lookup.add_argument("--state", type=Path, required=True)
    lookup.add_argument("candidate_sha256")
    exp = sub.add_parser("export", help="Read back the exact signed envelope from an admitted local receipt")
    exp.add_argument("--state", type=Path, required=True)
    exp.add_argument("candidate_sha256")
    batch = sub.add_parser("batch-plan", help="Freeze 1–16 expressly selected, distinct local offer SHA-256s; no scan")
    batch.add_argument("--state", type=Path, required=True)
    batch.add_argument("digests", nargs="+")
    batrun = sub.add_parser("batch-run", help="Continue a finite local validation window; stop on uncertain write or exhausted budget")
    batrun.add_argument("--state", type=Path, required=True)
    batrun.add_argument("--one", action="store_true")
    batshow = sub.add_parser("batch-status", help="Inspect the saved bounded training queue")
    batshow.add_argument("--state", type=Path, required=True)
    abandon = sub.add_parser("batch-abandon", help="Retire an unfinished batch after stopping Training; preserve accepted receipts")
    abandon.add_argument("--state", type=Path, required=True)
    know = sub.add_parser("knowledge-status", help="Audit signed past outcomes and Gregorian behavioral coverage; write nothing")
    know.add_argument("--state", type=Path, required=True)
    update = sub.add_parser("trust-new-release", help="Owner-only stopped-state migration; archives old public trust, never re-signs")
    update.add_argument("--state", type=Path, required=True)
    update.add_argument("--previous-release", required=True)
    update.add_argument("--public-record", type=Path, required=True)
    args = p.parse_args(argv)
    old = os.umask(0o077)
    try:
        if args.action == "source-card":
            result = {"card": SOURCE, "fact_card_sha256": SOURCE_SHA}
        elif args.action == "sample":
            result = from_catalog()
        elif args.action == "authority-init":
            result = create_authority(args.new_directory)
        elif args.action == "trust-local":
            result = trust(State(args.state),args.public_record)
        elif args.action == "sign":
            result = sign(args.authority,args.receiver,loads(read(args.candidate, 2048,
                          "training_profile_invalid"), 2048, "training_profile_invalid"))
        elif args.action == "receive":
            result = receive(State(args.state),args.envelope)
        elif args.action == "learn-once":
            from ieh_training import learn_once
            result = learn_once(State(args.state),args.authority)
        elif args.action == "knowledge-status":
            from ieh_training_history import audit
            result = audit(State(args.state))
        elif args.action == "trust-new-release":
            from ieh_training_history import migrate
            result = migrate(State(args.state), args.previous_release, args.public_record)
        elif args.action.startswith("batch-"):
            from ieh_training_batch import abandon, create, run, status
            handle = State(args.state)
            if args.action == "batch-plan":
                result = create(handle, args.digests)
            elif args.action == "batch-run":
                result = run(handle, args.one)
            elif args.action == "batch-abandon":
                result = abandon(handle)
            else:
                result = status(handle)
        elif args.action == "export":
            result = export_staged(State(args.state),args.candidate_sha256)
        else:
            if not issha(args.candidate_sha256):
                raise IEHError("training_candidate_digest_invalid")
            result = State(args.state).stored(args.candidate_sha256)
            if result is None:
                raise IEHError("training_not_staged")
        sys.stdout.buffer.write(canonical(result)+b"\n")
        return 4 if args.action == "batch-run" and result.get("status") == "waiting" else 0
    except IEHError as e:
        sys.stdout.buffer.write(canonical({"status":"rejected","reason":e.code})+b"\n")
        return 4
    except (OSError, ValueError, ModeError, KeyError, RuntimeError):
        sys.stdout.buffer.write(b'{"status":"rejected","reason":"training_environment_invalid"}\n')
        return 4
    finally:
        os.umask(old)


if __name__ == "__main__":
    raise SystemExit(main())
