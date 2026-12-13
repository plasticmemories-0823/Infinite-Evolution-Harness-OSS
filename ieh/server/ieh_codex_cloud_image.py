"""Request an existing Codex cloud image configuration and deliver verified existing output.

The CLI cannot start a task or send anything; only a separately approved live
host can supply the in-process selection and permit a bounded generation.
Selecting a saved configuration does not prove the running cloud instance.
"""
from __future__ import annotations

import argparse
import hmac
import json
import os
from pathlib import Path
import re
import struct
import sys
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ieh_anime_postprocess import MAX_BYTES, owned_dir, read_one
from ieh_image_delivery import ImageDelivery, MAX_PIXELS, MAX_SIDE, QualityFailure, _inspect, atomic, decode, encoded, exclusive, sha
import ieh_workbench_image as wb

SCHEMA = "ieh.codex-cloud-image-profile/v1"
UNLINKED_PROFILE_SCHEMA = "ieh.codex-cloud-image-verified-selection/v2"
LINKED_PROFILE_SCHEMA = "ieh.codex-cloud-image-linked-runtime/v3"
LINKED_REQUEST_SCHEMA = "ieh.codex-cloud-image-linked-request/v3"
FILE = "ieh-codex-cloud-image.json"
RECEIPT = "ieh-codex-cloud-approved.json"
HOST_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:~-]{7,159}")
DISPLAY = "dot-workbench"
MODEL = "gpt-image-2.6-sunburst"
ROUTE = "codex-cloud-existing-binding"
BINDING = "VISUAL_DESIGN_IMAGE_KEY"
CLOUD_HOST = "api.openai.com"
PRESET = {"width": 640, "height": 1024, "quality": "low"}
# Keep the published legacy contract. For the newer control plane, only
# the literal marker has been observed here. It is not an ID grammar.
CONFIG_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}~asenvcfg_[a-f0-9]{8,64}")
OPAQUE_SELECTOR_MARKER = "~cecfg_"
HEX = re.compile(r"[a-f0-9]{64}")


class ProfileError(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise ProfileError(reason)


def _bounded_exact(value, max_bytes):
    # A local storage/diagnostic safety bound, not a provider identity rule.
    # Never normalize, split, casefold, trim, or reconstruct these values.
    if (type(value) is not str or not value or len(value) > max_bytes or not value.isprintable() or
            any(char.isspace() for char in value)):
        return False
    try:
        return len(value.encode("utf-8")) <= max_bytes
    except UnicodeEncodeError:
        return False


def _opaque_selector(value):
    return (_bounded_exact(value, 512) and value.count(OPAQUE_SELECTOR_MARKER) == 1 and
            not value.startswith(OPAQUE_SELECTOR_MARKER) and not value.endswith(OPAQUE_SELECTOR_MARKER))


def _host_identity(value, *other_identities):
    return _bounded_exact(value, 256) and value not in (DISPLAY, *other_identities)


def _same(value, exact):
    return type(value) is str and type(exact) is str and value == exact


def _profile(config_id, schema):
    return {"schema": schema, "route": ROUTE, "environment_config_id": config_id,
            "display_name": DISPLAY, "model": MODEL, "binding_name": BINDING,
            "observed_preset": dict(PRESET)}


def profile(config_id):
    if type(config_id) is str and OPAQUE_SELECTOR_MARKER in config_id:
        raise ProfileError("opaque_configuration_requires_trusted_live_codex_selection")
    require(type(config_id) is str and CONFIG_ID.fullmatch(config_id), "exact_saved_configuration_id_required")
    return _profile(config_id, SCHEMA)


def _linked_profile(saved_profile_id, task_id, runtime_id, instance_id):
    # The saved-profile and runtime namespaces name different things. Never
    # compare one to the other, infer a mapping, or replace their prefixes.
    require(type(saved_profile_id) is str and CONFIG_ID.fullmatch(saved_profile_id) and
            _opaque_selector(runtime_id) and _host_identity(task_id, saved_profile_id, runtime_id) and
            _host_identity(instance_id, saved_profile_id, runtime_id), "invalid_linked_codex_runtime_scope")
    return {**_profile(saved_profile_id, LINKED_PROFILE_SCHEMA), "verified_task_id": task_id,
            "verified_runtime_id": runtime_id, "verified_instance_id": instance_id, "endpoint_host": CLOUD_HOST}


def _read_profile(state):
    p = decode(read_one(state / FILE, 4096, private=True))
    require(type(p) is dict, "invalid_private_cloud_profile")
    config_id = p.get("environment_config_id")
    if p.get("schema") == LINKED_PROFILE_SCHEMA:
        expected = _linked_profile(config_id, p.get("verified_task_id"), p.get("verified_runtime_id"),
                                   p.get("verified_instance_id"))
    else:
        require(p.get("schema") != UNLINKED_PROFILE_SCHEMA, "unlinked_runtime_profile_not_authority")
        expected = profile(config_id)
    require(p == expected, "invalid_private_cloud_profile")
    return p


def _register_profile(state, request):
    state = owned_dir(Path(state).absolute())
    with exclusive(state):
        if os.path.lexists(state / FILE):
            require(_read_profile(state) == request, "existing_profile_differs_no_overwrite")
        else:
            atomic(state / FILE, encoded(request))
    return diagnose(state)


def register_existing(state, config_id, confirmed):
    require(confirmed is True, "explicit_existing_configuration_selection_required")
    return _register_profile(state, profile(config_id))


def _fields(row, keys):
    return type(row) is dict and set(row) == keys


def _profile_from_related_host_observations(facts):
    """Validate a typed join, not user JSON or a guess about an ID namespace."""
    require(_fields(facts, {"approved_selection", "actual_task", "actual_runtime"}),
            "trusted_task_saved_profile_runtime_association_missing")
    selected, task, runtime = (facts[name] for name in ("approved_selection", "actual_task", "actual_runtime"))
    require(_fields(selected, {"task_id", "saved_profile_id"}) and
            _fields(task, {"task_id", "saved_profile_id", "current_runtime_id", "current_instance_id", "active"}) and
            _fields(runtime, {"runtime_id", "origin_task_id", "origin_saved_profile_id", "instance_id",
                                "active", "binding_name", "model", "endpoint_host"}),
            "trusted_task_saved_profile_runtime_association_missing")
    p = _linked_profile(selected["saved_profile_id"], selected["task_id"], runtime["runtime_id"], runtime["instance_id"])
    require(task["active"] is True and runtime["active"] is True and
            _same(task["task_id"], p["verified_task_id"]) and _same(runtime["origin_task_id"], p["verified_task_id"]) and
            _same(task["saved_profile_id"], p["environment_config_id"]) and
            _same(runtime["origin_saved_profile_id"], p["environment_config_id"]) and
            _same(task["current_runtime_id"], p["verified_runtime_id"]) and
            _same(task["current_instance_id"], p["verified_instance_id"]) and
            _same(runtime["binding_name"], BINDING) and _same(runtime["model"], MODEL) and
            _same(runtime["endpoint_host"], CLOUD_HOST),
            "trusted_task_saved_profile_runtime_association_mismatch")
    return p


def register_runtime_binding_on_verified_host(state, *, read_verified_selection=None):
    """Record one existing task's typed saved-profile/runtime association.

    Only a trusted in-process adapter may supply these observations. Read the
    independently approved selection, actual task's current pointers and active
    runtime record from its own fresh authenticated control-plane reads. This
    function takes no caller-supplied IDs to forward/echo. It is not a CLI JSON
    format and does not start a task, reserve a request, or call an API.
    """
    require(callable(read_verified_selection), "trusted_live_codex_host_unavailable")
    return _register_profile(state, _profile_from_related_host_observations(read_verified_selection()))


def diagnose(state, env_names=None):
    # Only iterate names. Neither getenv nor any mapping lookup of a token.
    if env_names is None:
        env_names = iter(os.environ)
    binding = any(name == BINDING for name in env_names)
    try:
        p = _read_profile(owned_dir(Path(state).absolute()))
    except FileNotFoundError:
        p = None
    return {"schema": SCHEMA, "route": ROUTE, "configured": p is not None,
            "requested_configuration": p, "binding_name_present_in_this_process": binding,
            "native_instance_verified": False, "generation_permitted": False,
            "reason": "trusted_live_cloud_instance_not_connected" if p else "no_existing_profile_registered",
            "existing_result_intake_available": p is not None and p["schema"] == SCHEMA, "network_used": False,
            "alternate_route_used": False}


def workbench_environment_ref(config_id):
    # Preserve the frozen legacy handoff for saved IDs. An opaque runtime ID
    # alone is not enough to make a launchable wrapper label.
    require(type(config_id) is str and CONFIG_ID.fullmatch(config_id),
            "exact_saved_configuration_id_required")
    return "codex-config-" + sha(config_id.encode("ascii"))


def _environment_ref_for_profile(p):
    if p["schema"] != LINKED_PROFILE_SCHEMA:
        return workbench_environment_ref(p["environment_config_id"])
    # Domain separated, complete linked identity rather than an alias for
    # either input. Changing one task, saved profile, runtime, or instance
    # changes this label and cannot consume a legacy session.
    return "codex-runtime-binding-" + sha(encoded([
        LINKED_PROFILE_SCHEMA, p["verified_task_id"], p["environment_config_id"],
        p["verified_runtime_id"], p["verified_instance_id"],
    ]))


def generation_plan(state, *, size, raw=False):
    """A non-running request for an actual operator-selected Codex Cloud task."""
    require(size in wb.SIZES and type(raw) is bool, "supported_workbench_size_required")
    p = _read_profile(owned_dir(Path(state).absolute()))
    return {"schema": SCHEMA, "route": ROUTE,
            "required_existing_cloud_configuration": {"environmentConfigId": p["environment_config_id"],
                                                      "strict_match": True},
            "entry": "ieh/bin/ieh-workbench-image", "expected_workbench_source": wb.WORKBENCH_SOURCE,
            "workbench_environment_ref": _environment_ref_for_profile(p),
            "requires_current_task_saved_profile_runtime_association": p["schema"] == LINKED_PROFILE_SCHEMA,
            "model": MODEL, "binding_name": BINDING, "output_count": 1, "request_retries": 0,
            "size": size, "quality": "existing_generator_default", "raw": raw,
            "observed_compatibility_example": dict(PRESET), "native_instance_verified": False,
            "generation_permitted": False, "requires_trusted_live_host_selection": True,
            "new_task_authorized": False, "network_used": False}


def _check_host(read_approved_host, profile, request):
    """read_approved_host is supplied in-process by the authorized host, NOT by CLI/user JSON.

    It must retrieve the actual current task and a still-live single-image approval
    for exactly this operation from its own trusted control surface. No native
    adapter is installed by this module. Do not inject a caller's asserted IDs.
    """
    require(callable(read_approved_host), "trusted_live_codex_host_unavailable")
    context = read_approved_host(request.copy())
    if profile["schema"] == LINKED_PROFILE_SCHEMA:
        require(_fields(context, {"association", "approval_id", "approved_request_sha256"}),
                "trusted_task_saved_profile_runtime_association_missing")
        current = _profile_from_related_host_observations(context["association"])
        scoped = (current == profile and _host_identity(
            context["approval_id"], profile["environment_config_id"], profile["verified_task_id"],
            profile["verified_runtime_id"], profile["verified_instance_id"]))
    else:
        fields = {"environment_config_id", "instance_id", "approval_id", "approved_request_sha256"}
        scoped = (_fields(context, fields) and _same(context["environment_config_id"], profile["environment_config_id"]) and
                  all(type(context[k]) is str and HOST_ID.fullmatch(context[k]) for k in ("instance_id", "approval_id")) and
                  context["instance_id"] not in {DISPLAY, profile["environment_config_id"]})
    require(scoped and _same(context["approved_request_sha256"], sha(encoded(request))),
            "no_authorized_live_codex_selection_for_this_exact_request")
    require(any(name == BINDING for name in os.environ), "cloud_binding_name_absent_in_selected_process")
    if profile["schema"] == LINKED_PROFILE_SCHEMA:
        # Save only the checked tuple's reference, not full control-plane
        # reply bodies. The live adapter must provide observations again.
        return {"approval_id": context["approval_id"], "approved_request_sha256": context["approved_request_sha256"],
                "checked_binding_ref": _environment_ref_for_profile(profile)}
    return {**context}


def _approval_request(p, prompt_sha256, size, raw):
    request = {"schema": SCHEMA, "route": ROUTE, "configuration_id": p["environment_config_id"],
               "script_sha256": wb.WORKBENCH_SHA256, "prompt_sha256": prompt_sha256,
               "model": MODEL, "size": size, "raw": raw, "image_count": 1, "api_retries": 0}
    if p["schema"] == LINKED_PROFILE_SCHEMA:
        request.update({"schema": LINKED_REQUEST_SCHEMA, "required_task_id": p["verified_task_id"],
                        "required_runtime_id": p["verified_runtime_id"], "required_instance_id": p["verified_instance_id"],
                        "required_binding_name": BINDING, "required_endpoint_host": CLOUD_HOST})
    return request


def register_on_verified_host(state, *, script, prompt, size, read_approved_host=None, raw=False):
    """Reserve one Plan-independent workbench generation only on an authenticated live host."""
    state = owned_dir(Path(state).absolute())
    p = _read_profile(state)
    require(callable(read_approved_host), "trusted_live_codex_host_unavailable")
    require(size in wb.SIZES and type(raw) is bool, "supported_workbench_size_required")
    wb.program(script)
    prompt_bytes, _ = wb.approved_prompt(prompt)
    request = _approval_request(p, sha(prompt_bytes), size, raw)
    proof = _check_host(read_approved_host, p, request)
    images = wb.WorkbenchImages(state)

    # The trusted approval ID is enough to bind once per selected configuration.
    # A durable reservation survives interruption; it is not reusable on failure.
    approval_path = state / ("ieh-cloud-approval-" + sha(encoded(
        [SCHEMA, p["environment_config_id"], proof["approval_id"]])) + ".json")
    with exclusive(state):
        require(not os.path.lexists(approval_path), "same_image_approval_already_reserved_do_not_resend")
        atomic(approval_path, encoded({"schema": SCHEMA, "status": "reserved"}))
        result = images.register(script=script, prompt=prompt, environment=_environment_ref_for_profile(p),
                                 size=size, lease=300, raw=raw)
        ident = result["session_id"]
        with images._scope(ident) as (where, record):
            require(record["prompt_blob_sha256"] == request["prompt_sha256"] and
                    record["size"] == size and record["raw"] is raw, "approved_input_changed_during_registration")
            atomic(where / RECEIPT, encoded({"schema": SCHEMA, "scope": proof, "request": request}))
        atomic(approval_path, encoded({"schema": SCHEMA, "status": "bound", "session_id": ident}))
    return {**result, "schema": SCHEMA, "route": ROUTE, "network_used": False,
            "live_host_approval_registered": True, "new_task_created": False}


def run_on_verified_host(state, session_id, *, script, prompt, read_approved_host=None):
    """Consume the same authorization once; delegates generation and delivery."""
    state = owned_dir(Path(state).absolute())
    p = _read_profile(state)
    require(callable(read_approved_host), "trusted_live_codex_host_unavailable")
    images = wb.WorkbenchImages(state)
    with images._scope(session_id) as (where, record):
        receipt = decode(read_one(where / RECEIPT, 4096, private=True))
        require(type(receipt) is dict and set(receipt) == {"schema", "scope", "request"} and
                receipt["schema"] == SCHEMA, "host_approval_receipt_unavailable")
        require(record["phase"] == "ready", "generation_already_reserved_or_closed")
        require(receipt["request"] == _approval_request(p, record.get("prompt_blob_sha256"), record.get("size"), record.get("raw")),
                "single_image_approval_no_longer_matches_local_session")
        proof = _check_host(read_approved_host, p, receipt["request"])
        require(proof == receipt["scope"], "live_instance_or_image_approval_changed")
    # The pinned generator defaults to this same model. A conflicting model
    # binding must be changed by the operator for this process, never silently.
    require(os.environ.get("VISUAL_DESIGN_IMAGE_MODEL", MODEL) == MODEL,
            "selected_cloud_process_model_is_not_the_approved_model")
    return images.run(session_id, script=script, prompt=prompt,
                      actual_environment=_environment_ref_for_profile(p))


def _png_scan_bytes(w, h, depth, color, interlace):
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    depths = (1, 2, 4, 8) if color == 3 else (1, 2, 4, 8, 16) if color == 0 else (8, 16)
    require(color in channels and depth in depths and interlace in (0, 1), "invalid_complete_cloud_png")
    passes = ((0, 0, 1, 1),) if interlace == 0 else (
        (0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
        (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2),
    )
    count = 0
    for x, y, sx, sy in passes:
        if x < w and y < h:
            cols = (w - x + sx - 1) // sx
            rows = (h - y + sy - 1) // sy
            count += rows * (1 + (cols * depth * channels[color] + 7) // 8)
    return count


def _check_png_selection(raw):
    """Validate complete bounded PNG bytes before either raw or default delivery."""
    require(type(raw) is bytes and 45 <= len(raw) <= MAX_BYTES and
            raw[:16] == b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR", "select_the_exact_original_cloud_png")
    w, h, depth, color, compression, filters, interlace = struct.unpack_from(">IIBBBBB", raw, 16)
    require(0 < w <= MAX_SIDE and 0 < h <= MAX_SIDE and w * h <= MAX_PIXELS,
            "cloud_original_dimensions_unavailable")
    require(compression == filters == 0, "invalid_complete_cloud_png")
    remaining = _png_scan_bytes(w, h, depth, color, interlace)
    decoder = zlib.decompressobj()
    block_size = 64 * 1024

    def absorb(data):
        nonlocal remaining
        while True:
            # Bound intermediate allocations and reject one extra decoded byte.
            pixels = decoder.decompress(data, min(block_size, remaining + 1))
            remaining -= len(pixels)
            tail = decoder.unconsumed_tail
            require(remaining >= 0 and not decoder.unused_data and
                    (not tail or len(tail) < len(data) or bool(pixels)), "invalid_complete_cloud_png")
            if not tail:
                return bool(pixels)
            data = tail

    view, offset, has_idat, idat_closed, palette = memoryview(raw), 8, False, False, False
    try:
        for index in range(16_384):
            require(offset + 12 <= len(raw), "invalid_complete_cloud_png")
            length, tag = struct.unpack_from(">I4s", raw, offset)
            end = offset + 12 + length
            require(end <= len(raw) and re.fullmatch(rb"[A-Za-z]{2}[A-Z][A-Za-z]", tag),
                    "invalid_complete_cloud_png")
            body = view[offset + 8:end - 4]
            crc, = struct.unpack_from(">I", raw, end - 4)
            require(crc == zlib.crc32(body, zlib.crc32(tag)), "invalid_complete_cloud_png")
            offset = end
            if index == 0:
                continue  # The fixed IHDR structure was checked before reading dimensions.
            if tag == b"IDAT":
                require(not idat_closed and (color != 3 or palette), "invalid_complete_cloud_png")
                has_idat = True
                for pos in range(0, length, block_size):
                    absorb(body[pos:pos + block_size])
            elif tag == b"IEND":
                require(length == 0 and offset == len(raw) and has_idat, "invalid_complete_cloud_png")
                while not decoder.eof and absorb(b""):
                    pass
                require(remaining == 0 and decoder.eof, "invalid_complete_cloud_png")
                break
            else:
                require(tag not in {b"acTL", b"fcTL", b"fdAT"} and (tag[:1].islower() or tag == b"PLTE"),
                        "invalid_complete_cloud_png")
                if tag == b"PLTE":
                    limit = 1 << depth if color == 3 else 256
                    require(not palette and not has_idat and color not in (0, 4) and
                            0 < length <= 3 * limit and length % 3 == 0, "invalid_complete_cloud_png")
                    palette = True
                idat_closed = has_idat
        else:
            raise ProfileError("invalid_complete_cloud_png")
    except zlib.error:
        raise ProfileError("invalid_complete_cloud_png") from None

    # A structurally complete stream is not enough (e.g. an illegal row filter).
    # Fully decode the same bounded in-memory bytes with the existing raster guard.
    try:
        image = _inspect(raw, ".png")
    except QualityFailure as err:
        code = ("cloud_png_validation_unavailable" if str(err) == "image_validation_unavailable"
                else "cloud_png_not_decodable")
        raise ProfileError(code) from None
    except (SyntaxError, OverflowError, struct.error):
        raise ProfileError("cloud_png_not_decodable") from None
    try:
        require(image.size == (w, h), "cloud_png_not_decodable")
        return image.size
    finally:
        image.close()


def accept_existing(state, *, image, expected_sha256, source_config_id, source_model, confirmed, raw=False):
    """Admit an already observed output selected by a trusted local operator.

    The declared config/model are compared to the selected compatibility
    profile. This is not remote attestation and grants no future send.
    """
    require(confirmed is True and type(raw) is bool, "explicit_existing_original_approval_required")
    require(type(expected_sha256) is str and HEX.fullmatch(expected_sha256),
            "independently_observed_original_sha256_required")
    state = owned_dir(Path(state).absolute())
    p = _read_profile(state)
    require(p["schema"] == SCHEMA, "opaque_cloud_result_requires_verified_host_receipt")
    require(source_config_id == p["environment_config_id"] and source_model == p["model"],
            "existing_original_outside_selected_cloud_profile")
    image = Path(image).absolute()
    require(image.suffix.lower() == ".png", "select_the_exact_original_cloud_png")
    data = read_one(image, MAX_BYTES)
    require(hmac.compare_digest(sha(data), expected_sha256), "cloud_original_sha256_mismatch")
    width, height = _check_png_selection(data)

    gate = ImageDelivery(state)
    producer = read_one(gate.producer_file, 64, private=True)
    ref = "codex-cloud-" + sha(encoded([SCHEMA, source_config_id, source_model, expected_sha256]))
    selected = gate.publish_generated(producer, output_ref=ref, media_type="image/png",
                                      data=data, operation="generate", raw=raw)
    return {"schema": SCHEMA, "route": ROUTE, "registered_source_model": source_model,
            "source_scope": "owner_selected_existing_cloud_result_not_host_attestation",
            "width": width, "height": height, "generation_requested": False,
            "generation_permitted": False, "network_used": False, "delivery": selected}


class Parser(argparse.ArgumentParser):
    def error(self, _):
        self.exit(2, "IEH Codex cloud image: invalid arguments; see --help\n")


def main(argv=None):
    os.umask(0o077)
    p = Parser(prog="ieh-codex-cloud-image", description=__doc__, allow_abbrev=False)
    p.add_argument("--state", required=True, type=Path)
    sub = p.add_subparsers(dest="action", required=True)
    r = sub.add_parser("register-existing", allow_abbrev=False)
    r.add_argument("--environment-config-id", required=True)
    r.add_argument("--confirm-existing-configuration", action="store_true")
    sub.add_parser("diagnose", allow_abbrev=False)
    q = sub.add_parser("prepare-generation", allow_abbrev=False)
    q.add_argument("--size", choices=wb.SIZES, default="auto")
    q.add_argument("--raw", action="store_true")
    a = sub.add_parser("accept-existing", allow_abbrev=False)
    a.add_argument("--image", required=True, type=Path)
    a.add_argument("--expected-sha256", required=True)
    a.add_argument("--source-config-id", required=True)
    a.add_argument("--source-model", required=True)
    a.add_argument("--confirm-existing-result", action="store_true")
    a.add_argument("--raw", action="store_true")
    arg = p.parse_args(argv)
    try:
        if arg.action == "register-existing":
            result = register_existing(arg.state, arg.environment_config_id, arg.confirm_existing_configuration)
        elif arg.action == "diagnose":
            result = diagnose(arg.state)
        elif arg.action == "prepare-generation":
            result = generation_plan(arg.state, size=arg.size, raw=arg.raw)
        else:
            result = accept_existing(arg.state, image=arg.image, expected_sha256=arg.expected_sha256,
                                     source_config_id=arg.source_config_id, source_model=arg.source_model,
                                     confirmed=arg.confirm_existing_result, raw=arg.raw)
        print(json.dumps(result, sort_keys=True))
        return 0
    except ProfileError as e:
        code = str(e)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        code = "private_profile_or_delivery_unavailable"
    print(json.dumps({"schema": SCHEMA, "outcome": "denied", "reason": code,
                      "generation_permitted": False, "network_used": False}, sort_keys=True), file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
