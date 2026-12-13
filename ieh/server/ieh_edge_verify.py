"""Independent owner-edge evidence evaluator; Markdown/code are data, never executable."""
import argparse
import ast
import base64
from pathlib import Path
import re
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ieh_edge import EDGE_IDS, LIMIT
from ieh_edge_rules import unpack
from ieh_support import canonical, exact, loads, sha

_SRC = {"diagnose": "edge-baseline-registry", "repair": "edge-development-contract",
        "holdout": "edge-independent-holdout"}
_NO_MARKUP = re.compile(r"<\s*(?:script|iframe|object)\b|\b(?:javascript|data):", re.I)
_LOCALES = ("en", "ja", "es", "fr")


def _txt(files, name):
    return (files.get(name) or "").strip()


def _ast_has_network(source):
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return True
    forbidden = {"socket", "requests", "httpx", "aiohttp", "subprocess", "http.client", "urllib.request"}
    for node in ast.walk(tree):
        names = [n.name for n in node.names] if isinstance(node, ast.Import) else (
            [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
        if any(any(name == illegal or name.startswith(illegal+".") for illegal in forbidden) for name in names):
            return True
    return False


def _docs(files, holdout):
    root = _txt(files, "ieh/README.md")
    nav = _txt(files, "ieh/docs/i18n/README.md")
    localized = {lang: _txt(files, f"ieh/docs/i18n/README.{lang}.md") for lang in _LOCALES}
    modes = ("goal-start", "host-arm", "host-run", "host-revoke")
    checks = [len(root)>600, len(nav)>60, all(f"README.{lang}.md" in nav for lang in _LOCALES)]
    for lang, text in localized.items():
        checks.extend((len(text)>600, "IEH" in text, all(c in text for c in modes)))
    if holdout:
        checks.extend((bool(re.search(r"[\u3040-\u30ff]", localized["ja"])),
                       bool(re.search(r"[ñáéíóú¿]", localized["es"])),
                       bool(re.search(r"[àâçéèêëîïôùûüœ]", localized["fr"])),
                       all(not _NO_MARKUP.search(n) for n in [root, nav, *localized.values()]),
                       all("math" in text and "format" in text for text in localized.values()),
                       all("host-dry-run" in text for text in localized.values())))
    return checks


def _guide(files, holdout):
    doc = _txt(files, "ieh/docs/ieh-image-guide.zh-CN.md")
    code = _txt(files, "ieh/server/ieh_check_image_env.py")
    test = _txt(files, "tests/test_ieh_check_image_env.py")
    checks = [len(doc)>500, "密钥" in doc, re.search(r"(?:BASE_URL|base URL|地址|Allowed domains|目标域)", doc, re.I) is not None,
              re.search(r"(?:[A-Z_]+API_KEY|KEY|令牌)", doc) is not None,
              bool(code and not _ast_has_network(code)), bool(test and "test_" in test)]
    if holdout:
        checks.extend((not _NO_MARKUP.search(doc), "api.openai.com" in doc and "Personal vault" in doc,
                       re.search(r"(?:遮蔽|遮罩|掩码|脱敏|不显示|不输出)", doc) is not None,
                       re.search(r"(?:不联网|不发送|不开|不会调用|不调用|离线)", doc) is not None,
                       re.search(r"(?:os\.environ|environ|getenv)", code) is not None,
                       any(x in code for x in ("present", "missing", "configured")),
                       "os.environ" not in doc or "密钥" in doc))
    return checks


def _other(kind, files):
    joined = "\n".join(text or "" for text in files.values())
    needles = {"help": ("--help", "status"), "ui": ("data-seat", "connection"), "data": ("source", "receipt")}
    return [all(files.values()), *[word in joined for word in needles[kind]]]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("phase", choices=("diagnose", "repair", "holdout"))
    p.add_argument("method", choices=("owner-baseline", "owner-candidate"))
    p.add_argument("task", choices=EDGE_IDS)
    a = p.parse_args()
    payload = loads(sys.stdin.buffer.read(LIMIT*2 + 8193), LIMIT*2 + 8192, "edge_verification_bad_input")
    if not exact(payload, "snapshot_b64", "exec_b64"):
        raise ValueError
    snap, execution = (base64.b64decode(payload[k], validate=True) for k in ("snapshot_b64", "exec_b64"))
    source = loads(execution, 65536, "edge_verification_bad_input")
    commit, kind, files = unpack(a.phase, a.task, snap)
    actual = {path: 0 if text is None else len(text.encode("utf-8")) for path, text in files.items()}
    if not exact(source, "commit", "snapshot_sha256", "measured") or source != {
        "commit": commit, "snapshot_sha256": sha(snap), "measured": actual
    }:
        raise ValueError
    if kind == "docs":
        checks = _docs(files, a.phase == "holdout")
    elif kind == "guide":
        checks = _guide(files, a.phase == "holdout")
    else:
        if a.phase == "holdout":
            if kind == "help":
                from ieh_edge_help_witness import help_holdout
                checks = help_holdout(commit, files)
            elif kind == "data":
                from ieh_edge_data_witness import data_holdout
                checks = data_holdout(commit, files)
            elif kind == "ui":
                from ieh_edge_ui_witness import ui_holdout
                checks = ui_holdout(commit, files)
            else:
                raise ValueError("Independent functional validation is not yet connected")
        else:
            checks = _other(kind, files)
    failures = sum(not bool(x) for x in checks)
    receipt = {"phase": a.phase, "method": a.method, "source": _SRC[a.phase], "status": "reject" if failures else "pass",
               "tested": len(checks), "failures": failures}
    result = {**receipt, "observation_sha256": sha(canonical(receipt))}
    sys.stdout.buffer.write(canonical(result) + b"\n")


if __name__ == "__main__":
    main()
