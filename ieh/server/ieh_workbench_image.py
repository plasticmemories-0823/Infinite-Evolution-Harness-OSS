"""Explicit IEH registration for one existing Workbench concept generation and its private delivery."""
from __future__ import annotations

import argparse
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import fcntl
import hmac
import io
import json
import os
from pathlib import Path
import re
import secrets
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ieh_anime_postprocess import MAX_BYTES, owned_dir, read_one
from ieh_image_delivery import ImageDelivery, atomic, decode, encoded, exclusive, sha

SCHEMA = "ieh.workbench-image-session/v1"
ROOT = "ieh-workbench-image-sessions-v1"
WORKBENCH_SHA256 = "951cdaa52b3f2ea3f890974eb1bc406005a84546990188047844c28a8706679c"
WORKBENCH_SOURCE = "6a0d4ac234e79a4ddfac990bbfc8e879edfa6574"
MAX_PROMPT = 64 * 1024
SESSION = re.compile(r"[0-9a-f]{32}")
ENVIRONMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,119}")
SIZES = ("auto", "1024x1024", "1536x1024", "1024x1536")
PHASES = {"ready", "reserved", "unconfirmed", "pair_ready", "pair_rejected", "delivered", "revoked"}


class SessionError(ValueError):
    pass


def require(condition, code):
    if not condition:
        raise SessionError(code)


def boot_id():
    text = Path("/proc/sys/kernel/random/boot_id").read_text("ascii").strip()
    require(re.fullmatch(r"[0-9a-f-]{36}", text) is not None, "host_boot_not_available")
    return text


def inode(path):
    st = owned_dir(path).stat()
    return [st.st_dev, st.st_ino]


@contextmanager
def bound_output_dir(path, identity):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        st = os.fstat(fd)
        require([st.st_dev, st.st_ino] == identity, "image_session_scope_changed")
        yield Path("/proc/self/fd", str(fd))
    finally:
        os.close(fd)


def program(path):
    blob = read_one(Path(path).absolute(), 64 * 1024)
    require(hmac.compare_digest(sha(blob), WORKBENCH_SHA256), "workbench_generator_not_registered_build")
    return blob


def approved_prompt(path):
    raw = read_one(Path(path).absolute(), MAX_PROMPT)
    try:
        text = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n").strip()
    except UnicodeError:
        raise SessionError("prompt_must_be_utf8") from None
    require(bool(text) and "\0" not in text, "nonempty_workbench_prompt_required")
    return raw, sha(text.encode("utf-8"))


@contextmanager
def in_memory_prompt(blob):
    # Freeze exactly the bytes selected at preflight. No prompt file or SDK
    # credential is copied into the private session, even on process interruption.
    require(sys.platform.startswith("linux") and hasattr(os, "memfd_create"), "private_prompt_transport_unavailable")
    fd = os.memfd_create("ieh-workbench-approved-brief", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(os.dup(fd), "wb") as f:
            f.write(blob)
        # Linux UAPI: older builds of Python may omit the named constants.
        fcntl.fcntl(fd, getattr(fcntl, "F_ADD_SEALS", 1033), 0x000f)
        require(Path("/proc/self/fd", str(fd)).is_file(), "private_prompt_transport_unavailable")
        yield Path("/proc/self/fd", str(fd))
    finally:
        os.close(fd)


def invoke_workbench(blob, argv):
    """Only the verified original generator ever executes; no shell or arbitrary command."""
    name = "approved_workbench_concept_image.py"
    namespace = {"__name__": "ieh_approved_workbench_concept", "__file__": name}
    obj = compile(blob, name, "exec", dont_inherit=True)
    original_argv = sys.argv
    try:
        sys.argv = [name, *map(str, argv)]
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            exec(obj, namespace)
            namespace["main"]()
    finally:
        sys.argv = original_argv


class WorkbenchImages:
    def __init__(self, state):
        self.state = owned_dir(Path(state).absolute())
        self.gateway = ImageDelivery(self.state)
        self.sessions = self.state / ROOT

    def _grant(self):
        present = ImageDelivery(self.state)
        require(hmac.compare_digest(present.producer_sha256, self.gateway.producer_sha256), "producer_scope_changed")
        grant = read_one(present.producer_file, 64, private=True)
        present._allow(grant)
        return grant

    def register(self, *, script, prompt, environment, size, lease, raw):
        require(type(environment) is str and ENVIRONMENT.fullmatch(environment) is not None,
                "explicit_cloud_environment_required")
        require(size in SIZES and type(lease) is int and 1 <= lease <= 900 and type(raw) is bool,
                "invalid_generation_scope")
        program(script)
        prompt_blob, prompt_text_sha = approved_prompt(prompt)
        self._grant()
        host = boot_id()
        self.sessions.mkdir(mode=0o700, exist_ok=True)
        owned_dir(self.sessions)
        ident = secrets.token_hex(16)
        directory = self.sessions / ident
        directory.mkdir(mode=0o700)
        rec = {
            "schema": SCHEMA, "session_id": ident, "state_inode": inode(self.state),
            "delivery_inode": inode(self.gateway.dir), "producer_sha256": self.gateway.producer_sha256,
            "session_inode": inode(directory), "boot_id": host, "phase": "ready",
            "valid_until_ns": time.monotonic_ns() + lease * 1_000_000_000,
            "environment_sha256": sha(environment.encode("ascii")),
            "prompt_blob_sha256": sha(prompt_blob), "prompt_text_sha256": prompt_text_sha,
            "script_sha256": WORKBENCH_SHA256, "size": size, "raw": raw,
        }
        self._write(directory, rec)
        return self._status(rec)

    @staticmethod
    def _write(directory, rec):
        atomic(directory / "session.json", encoded(rec))

    @contextmanager
    def _scope(self, ident):
        require(type(ident) is str and SESSION.fullmatch(ident) is not None, "unknown_image_session")
        owned_dir(self.sessions)
        directory = self.sessions / ident
        with exclusive(directory):
            rec = decode(read_one(directory / "session.json", 4096, private=True))
            require(type(rec) is dict and rec.get("schema") == SCHEMA and rec.get("session_id") == ident and
                    rec.get("state_inode") == inode(self.state) and rec.get("session_inode") == inode(directory) and
                    rec.get("delivery_inode") == inode(self.gateway.dir) and
                    rec.get("producer_sha256") == self.gateway.producer_sha256 and
                    rec.get("phase") in PHASES and rec.get("script_sha256") == WORKBENCH_SHA256,
                    "image_session_scope_changed")
            yield directory, rec

    @staticmethod
    def _status(rec):
        facts = {
            "schema": SCHEMA, "session_id": rec["session_id"], "phase": rec["phase"],
            "raw_requested": rec["raw"], "generation_retry_allowed": False, "external_task_created": False,
        }
        if "reason" in rec:
            facts["reason"] = rec["reason"]
        if "output_id" in rec and rec["phase"] == "delivered":
            facts["output_id"] = rec["output_id"]
        return facts

    @staticmethod
    def _paths(directory):
        return directory / "raw.png", directory / "raw.png.source.json"

    @classmethod
    def _fresh(cls, directory):
        return not any(os.path.lexists(p) for p in (*cls._paths(directory), directory / "raw.png.partial"))

    @staticmethod
    def _pair_claim(directory, rec):
        image, receipt = WorkbenchImages._paths(directory)
        data, receipt_bytes = read_one(image, MAX_BYTES, private=True), read_one(receipt, 16 * 1024, private=True)
        meta = decode(receipt_bytes)
        environment = meta.get("environment") if type(meta) is dict else None
        require(type(environment) is str and ENVIRONMENT.fullmatch(environment) is not None and
                sha(environment.encode("ascii")) == rec["environment_sha256"] and
                meta.get("route") == "cloud_binding" and meta.get("operation") == "generate" and
                meta.get("size") == rec["size"] and meta.get("prompt_sha256") == rec["prompt_text_sha256"] and
                meta.get("references_sha256") == [] and type(meta.get("attempts")) is int and meta["attempts"] == 1 and
                meta.get("sha256") == sha(data),
                "workbench_result_outside_approved_generation")
        return [sha(data), sha(receipt_bytes)]

    def _finish(self, directory, rec):
        require(rec["phase"] == "pair_ready", "verified_generated_pair_required")
        try:
            require(self._pair_claim(directory, rec) == rec["pair"], "workbench_result_changed")
            image, receipt = self._paths(directory)
            # Exactly the same producer admission and default processing as the
            # ieh-image-deliver accept-workbench CLI, not an alternative denoiser.
            selected = self.gateway.accept_workbench(self._grant(), image=image, receipt=receipt, raw=rec["raw"])
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            rec.update(phase="pair_rejected", reason="verified_delivery_not_available")
            self._write(directory, rec)
            return self._status(rec)
        rec.update(phase="delivered", output_id=selected["output_id"])
        self._write(directory, rec)
        return {**self._status(rec), "delivery": selected}

    def run(self, ident, *, script, prompt, actual_environment):
        require(type(actual_environment) is str and ENVIRONMENT.fullmatch(actual_environment) is not None,
                "explicit_actual_cloud_environment_required")
        with self._scope(ident) as (directory, rec):
            require(rec["phase"] == "ready", "generation_already_reserved_or_closed")
            require(rec["boot_id"] == boot_id() and time.monotonic_ns() < rec["valid_until_ns"],
                    "generation_approval_expired")
            require(sha(actual_environment.encode("ascii")) == rec["environment_sha256"],
                    "wrong_cloud_environment")
            code = program(script)
            brief, _ = approved_prompt(prompt)
            require(hmac.compare_digest(sha(brief), rec["prompt_blob_sha256"]), "approved_prompt_changed")
            self._grant()
            require(self._fresh(directory), "fresh_registered_output_required")
            scope_inode = inode(directory)

        with in_memory_prompt(brief) as safe_prompt, bound_output_dir(directory, scope_inode) as bound:
            with self._scope(ident) as (current, rec):
                # Recheck immediately before reserving across prompt preparation.
                require(current == directory and inode(current) == scope_inode and
                        rec["phase"] == "ready", "generation_already_reserved_or_closed")
                require(rec["boot_id"] == boot_id() and time.monotonic_ns() < rec["valid_until_ns"],
                        "generation_approval_expired")
                require(self._fresh(current), "fresh_registered_output_required")
                self._grant()
                rec["phase"] = "reserved"
                self._write(directory, rec)
            try:
                invoke_workbench(code, ["--expected-cloud-env", actual_environment,
                    "--actual-cloud-env", actual_environment, "--require-api", "--max-retries", "0",
                    "--prompt-file", safe_prompt, "--size", rec["size"], "--out", self._paths(bound)[0]])
            except (Exception, SystemExit):
                # A failure may already have incurred generation. Never permit
                # resubmit based on missing images, errors or transport loss.
                with self._scope(ident) as (where, active):
                    if active["phase"] == "reserved":
                        active.update(phase="unconfirmed", reason="no_verified_generator_completion_no_retry")
                        self._write(where, active)
                    return self._status(active)

        with self._scope(ident) as (where, active):
            if active["phase"] == "revoked":
                return self._status(active)
            require(active["phase"] == "reserved", "generation_already_reserved_or_closed")
            try:
                pair = self._pair_claim(where, active)
            except (OSError, ValueError, TypeError, KeyError):
                active.update(phase="pair_rejected", reason="generator_completion_pair_not_verified")
                self._write(where, active)
                return self._status(active)
            active.update(phase="pair_ready", pair=pair)
            self._write(where, active)
            return self._finish(where, active)

    def reconcile(self, ident):
        """Finish only a durably recorded actual pair; never start a provider."""
        with self._scope(ident) as (directory, rec):
            if rec["phase"] == "pair_ready":
                return self._finish(directory, rec)
            if rec["phase"] == "delivered":
                # Re-read and verify selected bytes. Established gateway marks
                # processing durably; repeated reconciliation never starts it again.
                selected = self.gateway.deliver(rec["output_id"], raw=rec["raw"])
                return {**self._status(rec), "delivery": selected}
            return self._status(rec)

    def status(self, ident):
        with self._scope(ident) as (_, rec):
            return self._status(rec)

    def revoke(self, ident):
        with self._scope(ident) as (where, rec):
            if rec["phase"] not in {"delivered", "revoked"}:
                sent = rec["phase"] in {"reserved", "unconfirmed", "pair_rejected", "pair_ready"}
                rec.update(phase="revoked", reason="launch_or_delivery_revoked_request_cannot_be_recalled"
                           if sent else "undispatched_approval_revoked")
                self._write(where, rec)
            return self._status(rec)


class Parser(argparse.ArgumentParser):
    def error(self, _):
        self.exit(2, "IEH Workbench image: invalid arguments; see --help\n")


def main():
    os.umask(0o077)
    p = Parser(prog="ieh-workbench-image", description=__doc__, allow_abbrev=False)
    p.add_argument("--state", type=Path, required=True)
    sub = p.add_subparsers(dest="command", required=True)
    reg = sub.add_parser("register", help="authorize one specified generation; no HTTP or denoise", allow_abbrev=False)
    run = sub.add_parser("run", help="explicitly run one approved Workbench request, then deliver locally", allow_abbrev=False)
    for q in (reg, run):
        q.add_argument("--workbench-script", type=Path, required=True)
        q.add_argument("--prompt-file", type=Path, required=True)
    reg.add_argument("--expected-cloud-env", required=True)
    reg.add_argument("--size", choices=SIZES, default="auto")
    reg.add_argument("--lease", type=int, default=300, help="seconds to start this exact generation; 1–900")
    reg.add_argument("--raw", action="store_true", help="exact user request for untouched image")
    run.add_argument("session_id")
    run.add_argument("--actual-cloud-env", required=True)
    for command in ("status", "reconcile", "revoke"):
        sub.add_parser(command, allow_abbrev=False).add_argument("session_id")
    args = p.parse_args()
    try:
        images = WorkbenchImages(args.state)
        if args.command == "register":
            result = images.register(script=args.workbench_script, prompt=args.prompt_file,
                                     environment=args.expected_cloud_env, size=args.size, lease=args.lease, raw=args.raw)
        elif args.command == "run":
            result = images.run(args.session_id, script=args.workbench_script, prompt=args.prompt_file,
                                actual_environment=args.actual_cloud_env)
        else:
            result = getattr(images, args.command)(args.session_id)
        print(json.dumps(result, sort_keys=True))
        return 0 if result["phase"] not in {"unconfirmed", "pair_rejected"} else 3
    except SessionError as exc:
        print(json.dumps({"schema": SCHEMA, "phase": "denied", "reason": str(exc)}, sort_keys=True), file=sys.stderr)
        return 2
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        print(json.dumps({"schema": SCHEMA, "phase": "denied", "reason": "private_image_session_not_available"},
                         sort_keys=True), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
