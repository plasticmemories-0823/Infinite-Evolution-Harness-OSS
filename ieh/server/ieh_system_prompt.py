"""One verified UTF-8 payload for IEH's local CLI and MCP initialization."""

from ieh_support import IEHError, ROOT, read, sha


_PROMPT = ROOT / "config" / "ieh-system-prompt.md"
_SHA256 = "250b024deee5d43e77161f653d92d031824f6e3b8a58b36096a19114f1b26155"


def system_prompt_bytes() -> bytes:
    """No config, environment, task text or caller-supplied overrides."""
    body = read(_PROMPT, 16_384, "system_prompt_unavailable")
    if sha(body) != _SHA256:
        raise IEHError("system_prompt_unavailable")
    return body
