"""Read-only IEH help and manual, plus optional local denoise setup. No runner is loaded."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import stat
import sys

# Match the installed CLI's isolated import boundary. Do not import from cwd.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ieh_support import IEHError, ROOT, read, settings


SCHEMA = "ieh.help/v1"
GUIDE_PATH = "docs/ieh-help.zh-CN.md"
MANUAL_PATH = "docs/ieh-manual.zh-CN.md"
LANGUAGES = ("zh-CN", "en")
GUIDE_PATHS = {"zh-CN": GUIDE_PATH, "en": "docs/ieh-help.en.md"}
MANUAL_PATHS = {"zh-CN": MANUAL_PATH, "en": "docs/ieh-manual.en.md"}
MARKER = "ieh-onboarding.seen-v1"
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
FALLBACK_REQUEST = {
    "seats": 6, "model": "gpt-6.3-astra", "effort": "persistent",
    "source": "documented_default", "effective_verified": False,
}
# All listed commands are read-only navigation; they do not enroll a worker,
# open the board, start training, or route a native Dot message.
ENTRYPOINTS = (
    {"id":"goal", "label":"目标状态", "command":"./bin/ieh-goal --status",
     "guide_path":"docs/ieh-parent6-external.zh-CN.md"},
    {"id":"goal_recovery", "label":"断线与冷启动恢复帮助", "command":"./bin/ieh-goal-recover --help",
     "guide_path":"docs/ieh-goal-recover.zh-CN.md"},
    {"id":"plan", "label":"外置计划帮助", "command":"./bin/ieh-plan-work --help",
     "guide_path":"docs/ieh-plan-work.zh-CN.md"},
    {"id":"training", "label":"训练来源", "command":"./bin/ieh-training-mode preview",
     "guide_path":"docs/ieh-training-mode.zh-CN.md"},
    {"id":"frontend", "label":"本机工作台帮助", "command":"./bin/ieh-workspace --help",
     "guide_path":"docs/ieh-frontend-start.zh-CN.md"},
    {"id":"chat0", "label":"0 号进度", "command":"./bin/ieh-chat0 --text '0 进度' --plain",
     "guide_path":"docs/ieh-chat0.zh-CN.md"},
)
INTRO = {
    "title": "欢迎使用 IEH（原 Workbench）",
    "summary": "Infinite Evolution Harness 是 Workbench 的新名字。先看入口，再明确选择要启动的模式。",
    "entrypoints": ENTRYPOINTS,
    "chat0_boundary": "0 号只查授权状态，不联系或唤醒工位；没有证据就答无法确认。",
    "modes": [
        {
            "id": "goal", "label": "目标模式",
            "description": "目标可以先保存；已授权且上线的现有工位可自行领后续。本机与外置接续不等于原生 Dot 派工或冷启唤醒。",
            "verification": "verified_local",
        },
        {
            "id": "plan", "label": "计划模式",
            "description": "仓库计划须本人在原会话当前卡上点按钮，不能打字或代点。可信根核实后只交给原外置工位一次。批准不是开工；未核实原生接入。",
            "verification": "verified_local_scoped",
        },
        {
            "id": "training", "label": "训练模式",
            "description": "默认关闭。自主模式仅在固定来源通过独立复算时更新隔离建议库；无新料则等待，手动签验可选。不训练权重或改现用版本。",
            "verification": "verified_local_data_only",
        },
    ],
    "privacy": "帮助和手册不联网。可选的 start 只在本机记录去噪准备步骤，在线时可下载指定文件。它不负责 Dot 首装说明，不开工、不调用模型。",
    "image_binding": "生图：保存配置 ~asenvcfg_ 和运行时 ~cecfg_ 不是别名。可信宿主须核对任务、已选保存配置与当前运行实例的关联；无证据只预检、不发请求。",
}
REASONS = {
    "state_not_configured": "查看或记录可选的去噪准备步骤，需指定私有本机状态目录。仍可以随时打开帮助。",
    "private_state_unavailable": "无法安全使用本机状态目录；请检查目录是否为当前用户所有、未向他人开放、未使用链接。帮助仍可打开。",
    "configuration_invalid": "无法读取符合本机限制的配置；没有记录去噪准备步骤，也没有启动任务。帮助仍可打开。",
    "manual_unavailable": "完整手册文件不可读；仍可用 ieh-help help 查看简明引导。",
}


EN_REASONS = {
    "state_not_configured": "Choose a private local directory for the optional denoise step. Help is still available.",
    "private_state_unavailable": "The local state directory is unsafe or inaccessible. Use an owner-only directory, not a symlink. Help is still available.",
    "configuration_invalid": "The local configuration could not be read safely. Nothing was started or recorded. Help is still available.",
    "manual_unavailable": "The requested manual cannot be read. Try ieh-help quick for a short guide.",
}
EN_ENTRYPOINT_LABELS = ("Saved Goal status", "Goal recovery help", "External Plan help",
                         "Training source preview", "Local dashboard help", "Read-only Chat 0")
EN_INTRO = {
    **INTRO,
    "title": "Welcome to IEH (formerly Workbench)",
    "summary": "Infinite Evolution Harness is the same project under a new name. Choose a mode before starting it.",
    "entrypoints": tuple({**entry, "label": label} for entry, label in zip(ENTRYPOINTS, EN_ENTRYPOINT_LABELS)),
    "modes": [
        {**INTRO["modes"][0], "label": "Goal", "description": "Existing authorized, online workers can pull work for a saved Goal. This is not native dispatch or cold-boot wake-up."},
        {**INTRO["modes"][1], "label": "Plan", "description": "For repository work, only the owner can approve with the current card's button in the original room. A trusted relay verifies the event for the original external worker. Approval is not STARTED. No native integration is verified."},
        {**INTRO["modes"][2], "label": "Training", "description": "Off by default. Independent evaluation can update isolated advice; no new material means waiting. Manual review is optional. Model weights and the installed release do not change."},
    ],
    "chat0_boundary": "Chat 0 reads authorized status without contacting or waking a worker. Missing evidence stays unconfirmed.",
    "privacy": "Help and manuals are offline. The optional start command records a local denoise step and can download pinned files when online. It does not deliver Dot's first-install guide, start work or call a model.",
    "image_binding": "Image API calls require a trusted link between the selected saved Codex configuration and the current runtime. They are not interchangeable IDs; an unverified binding allows preflight only.",
}
TOPIC_IDS = ("goal", "plan", "training", "chat0", "frontend", "goal-recovery")
TOPIC_ALIASES = {"0": "chat0", "recovery": "goal-recovery"}
TOPIC_KEYS = TOPIC_IDS + tuple(TOPIC_ALIASES)
# These are fixed command strings, never constructed from chat, paths or flags supplied by a caller.
TOPIC_COMMANDS = {
    "goal": ("./bin/ieh-goal --status", "./bin/ieh-parent6-external --help"),
    "plan": ("./bin/ieh plan math", "./bin/ieh-plan-work --help", "./bin/ieh-plan-room-relay --help"),
    "training": ("./bin/ieh-training-mode preview", "./bin/ieh-training-auto --help"),
    "chat0": ("./bin/ieh-chat0 --text '0 进度' --plain",),
    "frontend": ("./bin/ieh-frontend --snapshot", "./bin/ieh-workspace open --help"),
    "goal-recovery": ("./bin/ieh-goal-recover --help",),
}
TOPIC_GUIDES = {
    "goal": "docs/ieh-parent6-external.zh-CN.md", "plan": "docs/ieh-plan-work.zh-CN.md",
    "training": "docs/ieh-training-auto.zh-CN.md", "chat0": "docs/ieh-chat0.zh-CN.md",
    "frontend": "docs/ieh-frontend-start.zh-CN.md", "goal-recovery": "docs/ieh-goal-recover.zh-CN.md",
}
TOPIC_COPY = {
    "zh-CN": {
        "goal": ("目标模式", "保存一个目标。同一项目里，原本在线且获权的外置工位可以自行领取下一项。",
                 "保存、排队、领取都不算开工；需要同一操作的有效 `STARTED` 回执。无已验证宿主，不声称原生派工、离线唤醒或自动恢复。"),
        "plan": ("计划模式", "先查看范围和验收。`ieh plan math` 只预览，不保存审批或执行。",
                 "仓库计划：送达后 10 分钟内，请本人在原会话当前卡点「实施这版（当前会话）」或「暂不实施」。文字、代点和旧卡无效。"
                 "点选后 5 分钟内，可信根须精确回读官方按钮事件并核实未撤回，完成交接。交接后另有 5 分钟，仅原工位可执行一次。"
                 "`verifying_owner_event` 只核实按时作出的选择，不能补点。\n\n"
                 "`worker-wait` 的 READY 只表示候命。批准、领取都不是开工，只认本计划的 `STARTED`；结果不明只对账，不重跑。"
                 "只写独立 Git 工作树，可用 `verify-worktree` 复查。外置入口不自动读取聊天，不代表原生接入。"),
        "training": ("训练模式", "先读固定来源。普通评测只出候选；自主训练需在专用私有目录明确启用并运行。",
                     "独立复算改善且零退步才更新隔离建议库。用 `evidence` 核对当前建议，不用旧回执证明仍生效。无新料就等；停用用 `ieh-training-auto stop`，退出进程不撤销许可。不会训练模型权重、改现用版本、上传或发布；不需要逐条真人审批，手动签验可选。"),
        "chat0": ("0 号只读查询", "0 不是工位；进度只看当前获授权状态，不联系或唤醒任何工位。",
                  "没有绑定或无法核实就答「无法确认」；旧回执不是实时开工。本机命令和可配置 MCP 都不代表原生 Dot 对话已接入。"),
        "frontend": ("本机工作台", "`ieh-frontend --snapshot` 在终端只读一次，不需要账号、不打开浏览器。",
                     "实际打开已有的 ACTIVE Goal 用 `./bin/ieh-workspace open --state \"$EXTERNAL_STATE\"`。看板不派工、不批准；排队或等待新料不算工作中。不把本机浏览器入口说成 Dot 自动弹窗。"),
        "goal-recovery": ("断线恢复", "用原目录、Goal／项目、训练范围和对应版本先读现场状态。",
                          "由父 6 用 `reconcile` 核对工位、操作和交付物；仅在原宿主仍可用且许可有效时显式恢复或前台监督。旧操作结果不清就按原操作对账，不重领、不重放。持久停用必须尊重，不能让离线电脑自行开机。"),
    },
    "en": {
        "goal": ("Goal mode", "Save one Goal. Existing, online, authorized external workers can pull the next work item in that project.",
                 "Saved, queued and claimed are not started. Active work requires a valid `STARTED` receipt for that operation. No verified host means no claim of native dispatch, offline wake-up, or automatic recovery."),
        "plan": ("Plan mode", "Review scope and acceptance first. `ieh plan math` is a preview; it neither saves approval nor runs a plan.",
                 "Repository work: the owner must click a button on the current card in the original room within 10 minutes of delivery. "
                 "Typed replies, proxies and old cards do not count. Within 5 minutes of the click, the trusted relay must check the exact "
                 "official event, verify it has not been withdrawn and hand it off. Only the original worker can run it once within "
                 "5 minutes of handoff. `verifying_owner_event` is for checking timely clicks only, not for new clicks.\n\n"
                 "READY from `worker-wait` means waiting. Neither approval nor a claim proves the Plan has `STARTED`. "
                 "Reconcile uncertain results without rerunning. Edits stay in a separate Git worktree; check with `verify-worktree`. "
                 "The external relay does not read chat automatically or prove native integration."),
        "training": ("Training mode", "Preview fixed sources. Regular evaluation produces candidates; enable and run autonomous Training in a dedicated private directory.",
                     "Independent improvement without regressions can update isolated advice. Use `evidence` to check current advice against prior receipts. With no new material it waits. `ieh-training-auto stop` revokes persistent permission; exiting the runner does not. It does not change weights, the installed release, or publish anything. Per-candidate manual approval is optional."),
        "chat0": ("Read-only Chat 0", "Chat 0 is not a worker. Progress queries read only the authorized current status, without contacting or waking anyone.",
                  "An unbound or unverifiable lookup stays unconfirmed. Historical receipts are not live work. A local command or configurable MCP tool does not register native Dot chat."),
        "frontend": ("Local dashboard", "`ieh-frontend --snapshot` reads one terminal snapshot without an account, browser, or service.",
                     "Open an existing ACTIVE Goal with `./bin/ieh-workspace open --state \"$EXTERNAL_STATE\"`. The dashboard cannot dispatch or approve. Queued work and waiting for material are not active work. Local browser launch does not prove an automatic panel in Dot."),
        "goal-recovery": ("Goal recovery", "Use the original directory, Goal/project, Training scope and release to check status first.",
                          "Parent 6 can check receipts and artifacts with `reconcile`. Resume or supervise explicitly only while the original host is available and permission is valid. Reconcile unknown operations by their original IDs instead of claiming or replaying them. A persistent stop must be respected; this cannot power on an offline computer."),
    },
}


def _navigation(action, topic, lang):
    is_topic = topic is not None
    en = lang == "en"
    rows = []
    if is_topic:
        title, summary, boundary = TOPIC_COPY[lang][topic]
        rows.extend((f"# {title}", "", summary, "", boundary, "",
                     "From the installed `ieh/` directory (these commands are read-only):" if en
                     else "在安装包的 `ieh/` 目录中运行（以下只读）：", "", "```sh"))
        rows.extend(TOPIC_COMMANDS[topic])
        rows.extend(("```", "", ("Detailed guide: " if en else "详细说明：") + f"`{TOPIC_GUIDES[topic]}`"))
    else:
        rows.extend(("# IEH quick help" if en else "# IEH 快速帮助", "",
                     "Run from the installed `ieh/` directory:" if en else "在安装包的 `ieh/` 目录中运行：", ""))
        for mode in TOPIC_IDS:
            title, summary, _ = TOPIC_COPY[lang][mode]
            code = f"./bin/ieh-help {'--lang en ' if en else ''}help {mode}"
            rows.append(f"- **{title}**: `{code}`. {summary}" if en else f"- **{title}**：`{code}`。{summary}")
        rows.extend(("", "Local help is offline. This package does not register a native `/help`." if en
                     else "本机帮助不联网。本包不注册原生 `/help`。"))
    rows.extend(("", "Full manual: `./bin/ieh-help --lang en manual`." if en else "全文：`./bin/ieh-help manual`。"))
    out = {"schema": SCHEMA, "action": action, "status": "topic" if is_topic else "quick", "language": lang,
           "guide_path": TOPIC_GUIDES[topic] if is_topic else GUIDE_PATHS[lang], "show_guide": True,
           "manual_markdown": "\n".join(rows), "work_started": False, "model_called": False, "network_used": False}
    if is_topic:
        out.update(topic=topic, commands=TOPIC_COMMANDS[topic])
    return out, 0


class HelpError(ValueError):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


def _verify_private(fd):
    mode = os.fstat(fd)
    if not stat.S_ISDIR(mode.st_mode) or mode.st_uid != os.geteuid() or mode.st_mode & 0o077:
        raise HelpError("private_state_unavailable")


@contextmanager
def _private_state(path, *, create=False):
    """Pin all path components. Read-only status never creates directories."""
    if path is None:
        raise HelpError("state_not_configured")
    path = Path(path)
    if not path.is_absolute() or path.anchor != "/" or len(path.parts) < 2 or ".." in path.parts:
        raise HelpError("private_state_unavailable")
    try:
        root = os.open("/", DIR_FLAGS)
    except OSError:
        raise HelpError("private_state_unavailable") from None
    try:
        for index, component in enumerate(path.parts[1:], 2):
            last = index == len(path.parts)
            try:
                next_dir = os.open(component, DIR_FLAGS, dir_fd=root)
            except FileNotFoundError:
                if not last:
                    raise HelpError("private_state_unavailable") from None
                if not create:
                    yield None
                    return
                try:
                    os.mkdir(component, mode=0o700, dir_fd=root)
                except FileExistsError:
                    # A simultaneous start may have created it; verify the actual inode.
                    pass
                next_dir = os.open(component, DIR_FLAGS, dir_fd=root)
            os.close(root)
            root = next_dir
        _verify_private(root)
        yield root
    except (OSError, ValueError) as exc:
        if isinstance(exc, HelpError):
            raise
        raise HelpError("private_state_unavailable") from None
    finally:
        os.close(root)


def _seen(root):
    try:
        marker = os.open(MARKER, DIR_FLAGS, dir_fd=root)
    except FileNotFoundError:
        return False
    try:
        _verify_private(marker)
    finally:
        os.close(marker)
    return True


def _claim_first(root):
    # One directory creation is an atomic claim even across independent IEH
    # help processes. It stores no account, user input, timestamp or command.
    try:
        os.mkdir(MARKER, mode=0o700, dir_fd=root)
    except FileExistsError:
        if _seen(root):
            return False
        raise HelpError("private_state_unavailable") from None
    try:
        os.fsync(root)
    except OSError:
        # Avoid suppressing the next explicit start if persistence failed.
        os.rmdir(MARKER, dir_fd=root)
        raise
    return True


def _model_request(config):
    try:
        effective = settings(config)
        return ({
            "seats": effective["seats"], "model": effective["requested_model"],
            "effort": effective["requested_effort"], "effective_verified": False,
            "source": "configured_request" if config is not None else "packaged_request",
        }, None)
    except (IEHError, OSError, ValueError, KeyError, TypeError):
        # Explicit help must remain available even with a broken installation or
        # disallowed operator configuration. Do not echo the config path or data.
        return (dict(FALLBACK_REQUEST), "configuration_invalid")


def _manual(path=GUIDE_PATH):
    try:
        return read(ROOT / path, 128 * 1024 if path in MANUAL_PATHS.values() else 32_768,"manual_unavailable").decode("utf-8")
    except (IEHError, UnicodeError):
        return None


def _offline():
    # Fail closed for any explicit policy value other than familiar false values.
    return os.getenv("IEH_OFFLINE","").strip().lower() not in {"","0","false","no","off"}


def _assets(root, first, offline):
    try:
        from ieh_optional_asset_init import cached_status, prepare_assets
        return prepare_assets(root,offline=offline) if first else cached_status(root)
    except (ImportError, OSError, RuntimeError, ValueError):
        return {"status":"preparation_failed","reason":"asset_preparation_unavailable",
                "assets_verified":False,"runtime":"not_checked","asset_fetch_attempts":0,
                "source_url":"https://github.com/CXP-2024/gpt-anime-denoise/tree/b05017f9131c72afc957d1d25ea82ded320295ff",
                "weight_release_url":"https://github.com/xinntao/Real-ESRGAN/releases/tag/v0.2.2.4"}


def response(action, state=None, config=None, *, offline=False, lang="zh-CN", topic=None):
    """Return (object, exit code). Only explicit start can write or prepare assets."""
    if action not in {"help", "status", "start", "manual", "quick"} or lang not in LANGUAGES:
        raise ValueError("Unknown help operation or language")
    if topic is not None:
        topic = TOPIC_ALIASES.get(topic, topic)
        if action != "help" or topic not in TOPIC_IDS:
            raise ValueError("Unknown help topic")
    if action == "quick" or topic is not None:
        return _navigation(action, topic, lang)
    if action == "manual":
        path = MANUAL_PATHS[lang]
        info={"schema":SCHEMA,"action":action,"guide_path":path,"status":"manual","show_guide":False,
              "work_started":False,"model_called":False,"network_used":False}
        body=_manual(path)
        if body is None:
            return {**info,"status":"blocked","reason":"manual_unavailable"},4
        return {**info,"manual_markdown":body},0
    guide_path = GUIDE_PATHS[lang]
    intro = EN_INTRO if lang == "en" else INTRO
    requested, warning = _model_request(config)
    data = {
        "schema": SCHEMA, "action": action, "guide_path": guide_path,
        "show_guide": False, "requested": requested,
        "work_started": False, "model_called": False, "network_used": False,
    }
    if warning:
        data.update(configuration_warning=warning)
    if action == "help":
        data.update(status="help", show_guide=True, intro=intro)
        manual = _manual(guide_path)
        if manual:
            data["manual_markdown"] = manual
        else:
            data.update(manual_warning="manual_unavailable")
        return data, 0
    if warning:
        data.update(status="blocked", reason=warning)
        return data, 4
    try:
        with _private_state(state, create=action == "start") as root:
            if action == "status":
                data.update(status="already_started" if root is not None and _seen(root) else "not_started")
            else:
                first = _claim_first(root)
                if first:
                    data.update(status="first_use", show_guide=True, intro=intro)
                else:
                    data.update(status="already_started")
                # First-use state exists before preparation. A timeout or denial cannot undo it.
                assets = _assets(root,first,offline or _offline())
                data.update(anime_denoise=assets,network_used=assets["asset_fetch_attempts"]>0)
    except HelpError as exc:
        data.update(status="blocked", reason=exc.reason)
        return data, 4
    return data, 0


def _human(data, *, lang="zh-CN"):
    if lang == "en":
        return _human_en(data)
    if data["status"] == "blocked":
        return REASONS[data["reason"]]
    if data["status"] in {"manual", "topic", "quick"}:
        return data["manual_markdown"]
    if data["status"] == "already_started":
        return "已记录开始使用本机去噪准备功能，重复 start 不会再次下载。这不是 Dot 首装说明的送达回执。用 ./bin/ieh-help manual 打开本机手册。"
    if data["status"] == "not_started":
        return "尚未记录可选的本机去噪准备步骤，不影响 Dot 首装说明。若只想离线记录，运行 ./bin/ieh-help --state 私有状态目录 --offline start。"
    if "manual_markdown" in data:
        manual = data["manual_markdown"].strip()
        if "configuration_warning" in data:
            return "未能读取本机配置。以下说明仍可查看；模型示例按默认请求展示。\n\n" + manual
        return manual
    guide = data["intro"]
    req = data["requested"]
    rows = [guide["title"], guide["summary"], ""]
    rows.extend(f'{mode["label"]}：{mode["description"]}' for mode in guide["modes"])
    rows.extend([
        "", f'计划配置请求：{req["seats"]} 个工位，{req["model"]} / {req["effort"]}，实际使用未验证。',
        "下面的入口只读；需要执行时另行授权。",
        guide["privacy"],
        guide["image_binding"],
    ])
    rows.extend(f'{item["label"]}：{item["command"]}' for item in guide["entrypoints"])
    rows.append(guide["chat0_boundary"])
    assets = data.get("anime_denoise", {})
    if assets.get("status") == "assets_verified":
        rows.append("去噪所需文件已缓存并通过校验；尚未检查程序依赖或能否运行。")
    elif assets.get("status") == "skipped_offline":
        rows.append("已遵守离线设置，未下载去噪文件。仅记录了本机去噪准备步骤。")
    elif assets.get("status") == "preparation_failed":
        rows.extend(["这次未能准备去噪文件。仅记录了本机去噪准备步骤。",
                     "官方源码：" + assets["source_url"], "官方权重发布：" + assets["weight_release_url"]])
    rows.append("用 ./bin/ieh-help manual 查看完整手册。")
    if "manual_warning" in data:
        rows.insert(0, REASONS["manual_unavailable"])
    if "configuration_warning" in data:
        rows.insert(0, "未能读取本机配置；以下模型显示的是默认请求。")
    return "\n".join(rows)


def _human_en(data):
    status = data["status"]
    if status == "blocked":
        return EN_REASONS[data["reason"]]
    if status in {"manual", "topic", "quick"}:
        return data["manual_markdown"]
    if status == "already_started":
        return "The optional local denoise step is already recorded. Repeating start will not fetch files again. This is not a receipt for Dot's first-install guide. Use ./bin/ieh-help --lang en manual."
    if status == "not_started":
        return 'The optional local denoise step has not been recorded. It is not required for the Dot guide. To record it offline: ./bin/ieh-help --lang en --state "$ONBOARDING_STATE" --offline start'
    warning = "The local configuration could not be read. Any model shown is just the default request."
    if "manual_markdown" in data:
        return (warning + "\n\n" if "configuration_warning" in data else "") + data["manual_markdown"].strip()
    guide = data["intro"]
    req = data["requested"]
    rows = [guide["title"], guide["summary"], ""]
    rows.extend(f'{mode["label"]}: {mode["description"]}' for mode in guide["modes"])
    rows.extend(("", f'Requested configuration: {req["seats"]} seats, {req["model"]} / {req["effort"]}; actual use is unverified.',
                 guide["privacy"], guide["image_binding"]))
    rows.extend(f'{item["label"]}: {item["command"]}' for item in guide["entrypoints"])
    rows.append(guide["chat0_boundary"])
    assets = data.get("anime_denoise", {})
    if assets.get("status") == "assets_verified":
        rows.append("The pinned denoise files are cached and verified. Runtime dependencies were not checked.")
    elif assets.get("status") == "skipped_offline":
        rows.append("Offline mode: no denoise files were downloaded. Only the local denoise step was recorded.")
    elif assets.get("status") == "preparation_failed":
        rows.append("Denoise files could not be prepared. Only the local denoise step was recorded.")
    rows.append("Full manual: ./bin/ieh-help --lang en manual")
    if "manual_warning" in data:
        rows.insert(0, EN_REASONS["manual_unavailable"])
    if "configuration_warning" in data:
        rows.insert(0, warning)
    return "\n".join(rows)


class _Parser(argparse.ArgumentParser):
    def error(self, _message):
        # Do not reflect malformed arguments that might contain paths or secrets.
        self.exit(2, "ieh-help: invalid arguments; see --help\n"
                     "快速入口 / Quick help: ieh-help quick | ieh-help help plan | ieh-help --lang en manual\n")


def add_help_navigation_arguments(parser):
    parser.add_argument("--lang", choices=LANGUAGES, default="zh-CN", help="help language / 说明语言")
    parser.add_argument("--json", action="store_true", help="stable JSON / 输出机器可读 JSON")


def emit(action, *, state=None, config=None, offline=False, lang="zh-CN", topic=None, as_json=False):
    data, code = response(action, state, config, offline=offline, lang=lang, topic=topic)
    message = json.dumps(data, ensure_ascii=False, sort_keys=True) if as_json else _human(data, lang=lang)
    exact_manual = action == "manual" and not as_json and code == 0
    sys.stdout.buffer.write((message if exact_manual else message + "\n").encode("utf-8"))
    return code


def main(argv=None):
    parser = _Parser(
        prog="ieh-help", allow_abbrev=False,
        description="Local IEH help, manual and optional denoise setup / IEH 本机帮助、手册与可选去噪准备。不启动任务或调用模型。",
        epilog="Quick / 速览: ieh-help quick. Topics / 专题: ieh-help help plan. Manual / 手册: ieh-help --lang en manual.",
    )
    parser.add_argument("--config", type=Path, default=os.getenv("IEH_CONFIG") or None,
                        help="private operator config / 私有操作员配置 (IEH_CONFIG)")
    parser.add_argument("--state", type=Path, default=os.getenv("IEH_STATE") or None,
                        help="private absolute state directory / 私有本机绝对目录 (IEH_STATE)")
    parser.add_argument("--offline", action="store_true", help="no downloads during start / 可选的 start 不下载文件 (IEH_OFFLINE=1)")
    add_help_navigation_arguments(parser)
    parser.add_argument("action", choices=("help", "status", "start", "manual", "quick"), nargs="?", default="help")
    parser.add_argument("topic", choices=TOPIC_KEYS, nargs="?", help="optional topic for help / 可选帮助专题")
    args = parser.parse_intermixed_args(argv)
    if args.topic is not None and args.action != "help":
        parser.error("topic requires help")
    old = os.umask(0o077)
    try:
        return emit(args.action, state=args.state, config=args.config, offline=args.offline,
                    lang=args.lang, topic=args.topic, as_json=args.json)
    finally:
        os.umask(old)


if __name__ == "__main__":
    raise SystemExit(main())
