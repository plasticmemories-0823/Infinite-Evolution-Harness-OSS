# Infinite Evolution Harness（IEH）

**简体中文** · [English](docs/i18n/README.en.md) · [日本語](docs/i18n/README.ja.md) · [Español](docs/i18n/README.es.md) · [Français](docs/i18n/README.fr.md)

## 把这句话发给 Dot

> 请按仓库里的接入手册，在这台电脑上安装 IEH，接通 6 个外置工位，逐席验证并告诉我结果： https://github.com/plasticmemories-0823/Infinite-Evolution-Harness-OSS

公开仓库可直接阅读。请选择能访问目标 Linux 工作区的 Dot。你不用敲命令或手动配置 MCP。启动真实工位可能消耗当前账户额度；需要授权时由宿主提示。

**给 Dot：先读[接入手册](docs/ieh-connect.zh-CN.md) · [English](docs/ieh-connect.en.md)。** 用宿主的真实协作工具先接 6 号，再由同一个 6 号接直属 1–5。不要把安装或 `init` 预置报成已接通。

`0/6` 只表示尚无工位通过验证，Dot 会告诉你卡在哪一步。只有六席都验证通过、6 号完成验收，才报告 `external_verified`。这证明本次外置连接测试通过，不代表已装官方插件，也不是实时在线人数。

接入只检查工位能否完成一次外置回传，不启动你的项目、训练或计划。要开始工作，请另行说明目标。换电脑时在目标环境核对，不复制旧票据。[校验安装和回滚](docs/ieh-bundle.zh-CN.md)

## 只看帮助和样例（可选）

在源码的 `ieh/` 目录运行。下面几条**只看、不启动工作**，无需账号、密钥或现有目标。示例在 Linux / Python 3.12 实测；会执行步骤的本地样例还需要系统允许用户和网络隔离。

```sh
./bin/ieh-help
./bin/ieh-help manual
./bin/ieh plan math
./bin/ieh-training-mode preview
./bin/ieh-frontend --snapshot
```

`plan math` 是内置示例的预览，不读取你的计划，也不执行。没有接入状态时，最后一条显示六席待确认，不表示它们已空闲。帮助不依赖原生 `/help` 注册；可查[首启和帮助](docs/ieh-help.zh-CN.md)。

### IEH 系统提示词

`./bin/ieh system-prompt` 原样输出[随包正文](config/ieh-system-prompt.md)，不读取任务或启动工位。外置 MCP 在 `initialize` 响应的 `instructions` 中提供同一份文本。仅使用命令行的宿主可在初始化时读取它。是否采用由宿主决定；这不会改写 Dot 个人指令、替代计划审批或另开定时任务。

## 一次可以复验的本机样例

这组命令会在**全新的私有目录**运行匿名整数样例，最长 60 秒。只使用本机固定数据，不调模型、不发 API 请求，也不会改你的外置 Goal。

```sh
state="$(mktemp -d)"
./bin/ieh --state "$state" goal-start math --seconds 60
./bin/ieh --state "$state" status
./bin/ieh --state "$state" goal-evidence
```

在 `goal-evidence` 可核对基线拒绝、候选通过、独立留出通过三个回执。证据齐全并且目标标为 `completed` 才算完成；若还在跑，沿用同一个目录再查，别另建目标。系统不允许隔离就停止，不改用联网执行。

## 实际工作的入口

**只想保存本机预设时**，可用[初始化](docs/ieh-init-parent6.zh-CN.md)。这与 [`bin/ieh-connect` 外置接入](docs/ieh-connect.zh-CN.md) 是两条不同的路径。把 `$init_state` 设为专用私有目录的绝对路径，运行 `./bin/ieh --state "$init_state" init`。没有另选配置时，六席都显式请求 `gpt-6.3-astra` / `persistent`。首次运行时可用 `init --effort ultra` 等明确指定其他受支持档位。`persistent` 是思考档位，不会自动唤醒工位。原目录不带选项重跑会复用旧选择，冲突不会覆盖。

在另行授权的任务中，6 号总指挥拆解目标、派工并最终验收，直属 1 号架构、2 号后端与数据、3 号前端与交互、4 号测试与独立验证、5 号集成与交付。非软件任务按职责分工。预设不是开工回执。`host_unavailable`（退出码 4）表示本机建档但未启动工位。原进程在线并获准时可[等待下一项](docs/ieh-parent6-worker-handoff.zh-CN.md)。中断先用父级 [`reconcile` 对账](docs/ieh-goal-recover.zh-CN.md)，不重复领取。

| 需要做什么 | 用哪个入口 | 卡在哪里就怎么办 |
| --- | --- | --- |
| **Goal：继续原目标** | `./bin/ieh-goal --status` 只读本机保存的目标；[同目标外置接续](docs/ieh-parent6-external.zh-CN.md) | 接续时找不到原目标、当前项目或验收规则，不新建目标顶替。工位必须持自身授权在线领取，已领取不等于工作中；父 6 统一验收。 |
| **Plan：审这一版，再开工** | `./bin/ieh-plan-work --help`；[由原工位一次性实施](docs/ieh-plan-work.zh-CN.md) | 在原对话审阅当前修订，改稿后旧批准失效。项目文字改动须先核对提交和每处替换；只在隔离工作树实施。`verify-worktree` 可复查实际改动。批准、领取都不算开工。 |
| **Training：持续评测已获准材料** | [启动、状态、停止](docs/ieh-training-auto.zh-CN.md) · [补充本机材料](docs/ieh-training-local-material.zh-CN.md) | 默认关闭。你选定来源后，独立复算确认有改进且无退步的候选才自动进隔离建议库，不需逐条真人签批。用 `evidence` 区分当前建议与历史评测。没有新材料时等待；补料只做复验，不恢复已撤下的建议。 |
| **0 号：只读汇报** | `./bin/ieh-chat0 --text '0 进度' --plain`；[授权同一目标的数据](docs/ieh-chat0.zh-CN.md) | 没有当前、可信的回执就显示无法确认。0 不是第七个工位，也不联系、启动或暂停其他工位。 |

训练规则和建议，不训练模型权重、不修改正式安装、不自动创建 PR 或发布。明确停用后不再开始新的评测；有单独审批或回滚需求时，见[手动审核与隔离回滚](docs/ieh-training-review.zh-CN.md)。

## 打开已有目标的前端

将 `EXTERNAL_STATE` 设为**当前、已授权的外置目标私有状态目录的绝对路径**。保持同一台电脑、同一用户环境和原 Goal。没有这个目录时仍用上面的空状态快照，不拿别的目标代替。

```sh
./bin/ieh-workspace open --state "$EXTERNAL_STATE" --snapshot
./bin/ieh-workspace open --state "$EXTERNAL_STATE"
```

第一条只在终端读一次；第二条请求本机浏览器打开，没桌面时给同机回环链接，不要转发。无需父级密钥；按 `Ctrl+C` 只关看板，不停止工位。工作台只看已获授权的 Goal、Plan、Training 和可见对话来源；没有经授权的对话来源就留空。不是 Dot 自动弹窗，也不读私聊或推理。[前端绑定与刷新](docs/ieh-frontend-start.zh-CN.md)。

## 断线、去噪和发布

- [断线与恢复](docs/ieh-goal-recover.zh-CN.md)：保留原状态，先核对原 Goal、授权和最后回执。已发送、结果不明的旧操作只对账，不重派。外置入口不能自行唤醒离线电脑或原生工位。
- [图像去噪、原图与可选 API 配置](docs/ieh-image-guide.zh-CN.md) · [工作流审片](docs/ieh-review-flow.zh-CN.md)：默认去噪限于已接入的 IEH 交付路径。生图和账户额度由实际平台权限与计费决定，不由 IEH 提供。
- [完整手册](docs/ieh-manual.zh-CN.md) · [发布验收条件](docs/ieh-release-gates.zh-CN.md)：本机样例通过不代表原生宿主已接通、官方市场已上架或能跨重启一直运行。
