"""One verified UTF-8 payload for IEH's local CLI and MCP initialization."""

from ieh_support import IEHError, ROOT, read, sha


_PROMPT = ROOT / "config" / "ieh-system-prompt.md"
_SHA256 = "52fdb6881857800461ef2ef555c88c5fe6f2cec042406000f2a50c15110173e2"


def system_prompt_bytes() -> bytes:
    """No config, environment, task text or caller-supplied overrides."""
    body = read(_PROMPT, 16_384, "system_prompt_unavailable")
    if sha(body) != _SHA256:
        raise IEHError("system_prompt_unavailable")
    return body
