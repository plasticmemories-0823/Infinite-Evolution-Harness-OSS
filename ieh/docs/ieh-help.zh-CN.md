# 开始使用 IEH（原 Workbench）

**第一次用？** 先看[完整中文使用说明书](ieh-user-guide.zh-CN.md)。把[首页的安装句](../README.md)发给能访问目标 Linux 环境的 Dot。按[接入手册](ieh-connect.zh-CN.md#before-install)，Dot 先在原对话告知模型请求和实际路由的限制，再自动安装或初始化。首次安装成功后，Dot 应在原对话主动介绍用法，获准时把完整手册存入你的库并随消息附上。没有权限时应指出未完成的部分和本机手册位置。本机安装器不派工、不唤醒工位、不调用模型。另行要求接通后才逐席检查，不启动你的项目。

在授权给 IEH 的任务中，0 号是聊天入口，默认把你的工作原话交 6 号，再由 6 号分给直属 1–5 号。「6：」明确转达；「0：进度」只读、不打扰工位。工作期间，0 默认约每 5 分钟只查原目标六席回执和已准许展示的阶段图，有新进展才回原对话；只有宿主获准并已核实调度才报定时已开启。说「把甲、乙排队」就由 0 暂存，等前一项整体验收再逐件原文交接。明确说「重启所有工位」才换新会话，保留档位、父子关系与目标，先对账再续做。[查看进度、排队和重启规程](ieh-dot-continuity.zh-CN.md)。

**IEH 是 Workbench 改名后的同一个外置项目。** 看帮助不会启动 Goal、调用模型或创建工位。先在安装包的 `ieh/` 目录找入口：

```sh
./bin/ieh-help quick
./bin/ieh help plan
./bin/ieh-help manual
./bin/ieh-help --lang en manual
```

`quick` 是一屏导览。`ieh help` 也能查 `goal`、`training`、`chat0`、`frontend`、`goal-recovery`。命令拼错时用 `ieh-help quick` 找回入口。可以请有权限的 Dot 读取这份文件，但本包没有注册原生 `/help`。

| 模式 | 什么时候用 | 实际入口与边界 |
| --- | --- | --- |
| **目标模式** | 按同一个目标继续做，保留证据 | `./bin/ieh-goal --status` 只看已保存目标；[外置续轮](ieh-parent6-external.zh-CN.md)可让已启动且获权的工位自领。保存不等于开始；无原生触发时不承诺冷启自动续接。 |
| **计划模式** | 开工前先审范围和验收 | `./bin/ieh plan math` 只预览。[外置 Plan](ieh-plan-work.zh-CN.md)只把支持的本机动作交给原获准工位一次；真人原会话审批须由可信宿主核验同一用户、同卡和当前修订，本包未核实端到端接入。批准不等于开工。 |
| **训练模式** | 确认规则改善且没有退步 | `./bin/ieh-training-mode preview` 先看来源；[训练手册](ieh-training-mode.zh-CN.md)说明自主模式何时通过、等待、停用。独立复算通过才写隔离建议库；不训练权重或改现用规则，也可选[手动签验](ieh-training-review.zh-CN.md)。 |
| **0 号** | 查当前项目，不打扰工位 | `./bin/ieh-chat0 --text '0 进度' --plain` 只用获准证据；0 不是工位。未接或未核答「无法确认」，不联系或唤醒 1–6。 |
| **前端** | 看本机工作台，区分排队与开工 | `./bin/ieh-frontend --snapshot` 只读一次；[打开工作台](ieh-frontend-start.zh-CN.md)要在同一台电脑。看到界面不等于原生 Dot 自动打开或已经接通该来源。 |

## 六席怎么初始化

把 `$init_state` 设为新的专用私有目录的绝对路径。运行 `./bin/ieh --state "$init_state" init`，默认给每席显式请求 `gpt-6.3-astra` / `persistent`。首次运行时可用 `init --effort ultra` 等明确指定其他受支持档位。`persistent` 是思考档位，不会自动唤醒工位。已有目录沿用原选择，冲突不覆盖。[参数优先级和回执](ieh-init-parent6.zh-CN.md)

6 号总指挥负责拆解、派工和最终验收。直属 1 号架构、2 号后端与数据、3 号前端与交互、4 号测试与独立验证、5 号集成与交付。非软件任务按职责分配。分工是预设，配置是请求；`host_unavailable`（退出码 4）不表示工位已启动。启动和本轮实际使用分别看宿主回执。

## 可选：本机首启与去噪准备

本机前端右上角「使用说明」随时可读，不登记首启。只有想单独登记本机引导时才运行下面的首启命令；不用它来触发 Dot 交付说明。此处的首启状态不是安装、库文件或消息送达回执。查看帮助或状态不会触网。明确开始使用不会启动目标、调用模型或处理图片；包含去噪准备功能的版本会在这一步按下面说明准备本地文件。

从安装包的 `ieh/` 目录，在 Linux 的当前用户私有目录中运行：

```sh
state="$HOME/.ieh-onboarding"
./bin/ieh-help --state "$state" status  # 查看首启记录；不创建目录
./bin/ieh-help --state "$state" --offline start  # 明确开始：显示一次引导，不联网
./bin/ieh-help help                    # 一直可用，跟首启或目标状态无关
./bin/ieh-help manual                  # 此版本内置的本机命令手册
```

用同一个私有目录再次 `start`，不会再弹同样的引导或自行重试下载。要全文，请已有本机文件访问权的 Dot 读取[本机命令手册](ieh-manual.zh-CN.md)，或运行 `./bin/ieh-help manual`。用 `--json` 可读机器状态。若路径未配置、链接不安全或本机配置不符合限制，`start` 会停止；独立的 `help` 仍然可用。操作员配置若通过 `--config` 或 `IEH_CONFIG` 提供，须是当前用户独占、不可被其他人读写的本机 JSON；不要把密码或令牌放进去。

### 首启会准备什么：anime-denoise

IEH 是 Dot 的外置工具，不需要新增安装器、勾选项或主界面。**包含这项功能的版本**在你明确执行**非离线的首次** `start`、且本机配置和私有目录校验通过后，默认准备固定版去噪源码、依赖清单及其 LICENSE，并从 Real-ESRGAN 官方发布获取默认算法唯一需要的约 **18 MB** 权重。已有校验通过的私有缓存就复用。IEH 安装包不带上游示例图或权重，也不下载额外模型；18 MB 仅指权重，不含 Python、PyTorch 等运行依赖。

这一步只取和校验文件，不运行下载的代码，不装依赖、驱动或全局包，不处理或上传图片。只使用固定的上游地址；有受系统管理的本机 HTTPS 出口时，也保留证书与文件哈希校验。下载失败或网络受限不阻断引导；缓存有了也不等于能运行去噪。不希望联网时用 `./bin/ieh-help --state "$state" --offline start`，或在该次命令前设置 `IEH_OFFLINE=1`。`help`、`manual`、`status` 和 `./bin/ieh plan math` 仍不会触发下载。需要机器可读的准备结果时，可在当次首启命令加 `--json`；查看引导是否已开始用 `status`，不会触发准备。

**首用只准备文件，不生图。** 有对应组件时，已配置且本次获准的 IEH 生图，或你明确选来处理的现成文件，才由 IEH 在交付前默认尝试去噪，不用勾选。直接在 Dot 原生对话出图不会自动接入。首启或缓存就绪不能证明已去噪。

看交付时，只有本次原图可核对且原图与交付的 SHA-256 一致，`original_fallback` 才表示「保留原图，未去噪」。找不到可核原图就写「未核实」，不要为了回退重生图。

[选择图片入口、区分出图与留原](ieh-image-guide.zh-CN.md#首次生图与去噪诊断) · [本机交付和权重来源](ieh-image-guide.zh-CN.md#本机交付去噪与原图)

需要用 API 生图时，另看[说明书的 Codex Cloud 环境配置](ieh-manual.zh-CN.md#codex-cloud-api-生图配置)。本机首启、读手册和本机去噪都不用这个网络密钥。

Codex 保存配置（`~asenvcfg_`）与任务运行时（`~cecfg_`）不是同类 ID。只有可信宿主能核对同一任务、已批准的保存配置和当前运行实例的归属；不可换前缀、用 `dot-workbench` 显示名替代或切环境。无完整关联时只做[零费用预检](ieh-codex-cloud-image.zh-CN.md#当前控制面的不透明选择器)，不出图。


## 看计划与当前进度

- `./bin/ieh-plan-work --help` 查看当前外置 Plan 命令；`./bin/ieh plan math` 或 `./bin/ieh plan format` 仍只预览。模型名与思考档是配置请求。只有当前宿主的实际回执才能说明工位用过什么；核不到不补造。
- `./bin/ieh-goal --status` 只检查已保存目标。实际外置工位按 [父 6 的外置续轮](ieh-parent6-external.zh-CN.md)继续；无已授权的回执不判断开工或完成。
- `./bin/ieh-goal-recover --help` 查看[断线恢复与在线监督](ieh-goal-recover.zh-CN.md)。先用原范围 `status` 只读核对；明确连接后才可用前台 `supervise`。离线不能唤醒，旧工位回合不明只对账。
- `./bin/ieh-training-mode preview` 只预览固定来源；`./bin/ieh-training-mode manual` 离线读训练专册，`./bin/ieh-training-auto --help` 看自主入口选项；`./bin/ieh-training-review --help` 是可选手动签验，不生成审批或应用结果。
- `./bin/ieh-workspace --help` 查启动选项。已有外置 Goal，用 `./bin/ieh-workspace open --state "$EXTERNAL_STATE"`；未配置可用 `./bin/ieh-frontend --snapshot` 只读看空态。[绑定同一 Goal 及已授权来源](ieh-frontend-start.zh-CN.md)后才展示真实进度。0 号另用[只读入口](ieh-chat0.zh-CN.md)查对应 Goal，或查[已绑定训练](ieh-training-chat0-status.zh-CN.md)。没有来源就报告「无法确认」，不去问工位。

## 暂停、导出证据、继续

确定要试跑匿名目标时，用一个**不同于首启目录**的新私有目录。以下测试不会调用模型；环境不支持所需隔离时停止。`--pending` 只保存匿名样例，让你先演练暂停和核对；最后明确恢复才运行：

```sh
goal_state="$(mktemp -d)"
./bin/ieh --state "$goal_state" goal-start math --seconds 25 --pending
./bin/ieh --state "$goal_state" goal-pause
./bin/ieh --state "$goal_state" goal-evidence
# 在私有目录新建导出文件；如果同名文件存在就不覆盖
(umask 077; set -C; ./bin/ieh --state "$goal_state" goal-evidence > "$goal_state/evidence.json")
./bin/ieh --state "$goal_state" goal-resume
```

- 暂停会收回继续执行的许可；保存的检查点仍在。暂停不会把任务变成「完成」，授权时间也不会重置。
- 如果目标还在等你给资料或审批，请先处理所需事项。确实允许继续再用 `goal-wait clear`；它不会自动授权其他行为。
- 许可仍有效、没有待办闸门时，暂停后才用 `goal-resume`。若只是本机监督命令退出、目标仍可运行，可以显式 `goal-run` 从保存处继续。取消、到期或用完预算不是验收通过；不要反复重启或期望离线机器自动续跑。
- 上面导出的是本机目标证据，不是工位面板的对话备份。导出后只会写入你指定的本机文件；分享前核对内容和收件人。只读面板不替你发消息、导出审计记录或删除宿主会话。

**隐私。** 首启标记不存姓名、聊天、令牌、时间或操作历史。去噪准备仅在获准的本机私有范围存公开来源文件和校验状态，不读取原图。看帮助、读手册、看状态、看计划和上述匿名 Goal 样例仍然不联网、不调用模型、不变更部署。各入口只使用你指定的本机配置或已登记的数据；请不要公开带访问凭证的面板地址。

[English quick guide](ieh-help.en.md) · [返回 IEH 主说明](../README.md)
