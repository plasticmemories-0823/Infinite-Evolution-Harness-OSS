#!/usr/bin/env python3
"""Check allowlisted environment-variable names, not credential values."""

import json
import os
import sys
from collections.abc import Iterable, Sequence


IMAGE_ENV_NAMES = ("OPENAI_API_KEY", "VISUAL_DESIGN_IMAGE_KEY")
USAGE = "Usage: python3 -I -B ieh/server/ieh_check_image_env.py [--help]"
EXPLANATION = (
    "Checks names in this process only; no credential validation, config-file reads, or network requests."
)


def image_env_presence(names: Iterable[str]) -> dict[str, bool]:
    """Take an iterable of names. Never call mapping get/getitem or print other keys."""
    found = set()
    for name in names:
        if name in IMAGE_ENV_NAMES:
            found.add(name)
            if len(found) == len(IMAGE_ENV_NAMES):
                break
    return {name: name in found for name in IMAGE_ENV_NAMES}


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--help"] or args == ["-h"]:
        print(f"{USAGE}\n{EXPLANATION}")
        return 0
    if args:
        # Do not echo arguments: a mistaken paste should not be copied into output or error logs.
        print(f"No credential arguments are accepted. {USAGE}", file=sys.stderr)
        return 2
    # Iterating os.environ obtains key names. Using os.environ[k] (or get) would fetch values.
    present = image_env_presence(iter(os.environ))
    print(json.dumps({"schema_version": 1, "scope": "current_process",
                      "variable_present": present}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
