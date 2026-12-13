"""Trusted fixed executor for the anonymous ordinary JSON formatting goal."""

import argparse
import json
import sys


PHASES = ("diagnose", "repair", "holdout")
METHODS = ("insertion", "canonical")

# Anonymous fixture inputs only. The executor never reads verifier expectations.
_CALIBRATION = (
    ("layout_rules", '{"zebra":true,"columns":[{"width":42,"name":"summary"}],"accent":"纸白"}'),
    ("export_settings", '{"suffix":null,"retries":2,"options":{"zipped":false,"color":"slate"}}'),
)
_HOLDOUT = (
    ("inventory_config", '{"regions":[{"zone":"西区","enabled":true},{"zone":"east","enabled":false}],"owner":null,"defaults":{"ports":[80,443],"note":"引号：\\"样本\\""}}'),
    ("reading_preferences", '{"theme":"light","tabWidth":2,"quick":{"wrap":true,"min":0,"max":9},"empty":{}}'),
)


def _produce(source, method):
    value = json.loads(source)
    if method == "insertion":
        # Real existing behavior: preserve insertion order and compact spacing.
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase", choices=PHASES)
    p.add_argument("method", choices=METHODS)
    args = p.parse_args()
    fixtures = _HOLDOUT if args.phase == "holdout" else _CALIBRATION
    samples = []
    for key, source in fixtures:
        text = _produce(source, args.method)
        samples.append({"id": key, "text": text, "utf8_bytes": len(text.encode("utf-8"))})
    evidence = {"schema": "ieh.format-exec/v1", "phase": args.phase, "method": args.method,
                "sample_count": len(samples), "samples": samples}
    sys.stdout.write(json.dumps(evidence, ensure_ascii=True, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
