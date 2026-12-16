# IEH 使用说明书

**只想在 Dot 里用？** 请读[完整中文使用说明书](ieh-user-guide.zh-CN.md)，可按“0：进度”“6：”“每 5 分钟”“批准”“断线”查找。本页保留本机命令与操作示例。

Infinite Evolution Harness（IEH）是 **Workbench 改名后的同一项目**，用作 Dot 的外置工具。你可以在原对话告诉有仓库访问权的 Dot 想用哪种模式，不用另装聊天应用。实际接入以同一宿主的回执为准。第一次是短引导；以后可说「IEH 帮助」或「把 IEH 说明书发给我」。支持本机手册的 Dot 可以把随 IEH 打包的这份 Markdown 整份发给你。你也能离线运行 `./ieh/bin/ieh-help manual` 查看全文。本包没有注册原生 `/help`；在本机使用 `ieh-help`。在安装包 `ieh/` 目录里，`./bin/ieh-help quick` 一屏看入口，`./bin/ieh help plan` 查一个主题，`./bin/ieh-help --lang en manual` 读[英文手册](ieh-manual.en.md)。命令拼错时返回错误，不会猜测执行。

## 安装 IEH

把 [Infinite Evolution Harness 仓库链接](https://github.com/plasticmemories-0823/Infinite-Evolution-Harness-OSS) 发给 Dot，说明“请先向我说明 IEH 不能锁定实际路由或保证不降档，缺少平台回执就标未知，再为我安装 IEH”。Dot 必须在任何自动安装或初始化动作前，在原对话发出[安装前告知](ieh-connect.zh-CN.md#before-install)。按同一接入手册，Dot 在首次安装成功后应主动在原会话说明用法，获准时把完整中文使用说明书存入你的库并随消息附上。交付不全时报告缺项和本机手册位置。本机安装及显示说明不派工、不唤醒工位、不调用模型。另行要求接通后才核验外置工位。这是在获准电脑上使用外置源码，不注册官方插件，不替换现用 Dot。

## 1. 第一次使用

下方是可选的本机引导演练。`ieh-help start` 不负责聊天和库交付，首装收教程无需运行它。`ieh-help status` 只表示本机引导是否登记，不能据此判断 Dot 是否发过消息。

从解包的项目根目录运行（目录下有 `ieh/`）；如果你已进入 `ieh/`，下列命令里的 `./ieh/bin/` 改为 `./bin/`。需要可信 Linux 环境和系统 Python 3.10 或更新版本。下面用临时目录演练。日常使用选固定的专属私有目录（例如本机自己的 `$HOME/.ieh-local`）；保留实际路径，不要每次新建：

```sh
umask 077
ieh_state="$(mktemp -d "${TMPDIR:-/tmp}/ieh-use.XXXXXXXX")"
./ieh/bin/ieh-help --state "$ieh_state" status
./ieh/bin/ieh-help --state "$ieh_state" --offline start
./ieh/bin/ieh-help manual
```

`status`、`help`（简明用法）和 `manual`（全文）只读、不联网、不启动目标。明确选择 `start` 才记首启；不会开工、生成图像或调用模型。

若获准下载并且希望在首启时准备去噪文件，第一次运行去掉 `--offline`。含去噪准备的版本会在**正常首次** `start` 校验本机配置后准备固定的 anime-denoise 源码、许可证、依赖清单和唯一默认权重。有效缓存复用；权重约 18 MB，不是 PyTorch 等依赖的总大小。首启不装依赖、不执行下载的源码、不处理或上传图像。下载失败不会阻断引导。同一目录再次 `start` 不重复弹引导或自动重试。只离线使用时，在首次运行前选 `./ieh/bin/ieh-help --state "$ieh_state" --offline start`，或为该命令设置 `IEH_OFFLINE=1`。在当次首启命令加 `--json` 可看到 `anime_denoise.status`；即便文件已校验，运行环境仍需另行检查。

## 2. 三种模式怎么选

| 我想…… | 第一步 | 这一步不会做什么 |
| --- | --- | --- |
| **目标：按一个目标继续做** | `./ieh/bin/ieh-goal --status`；[让已有工位自行续轮](ieh-parent6-external.zh-CN.md) | 读状态不启动工作；外置依赖授权且已上线的现有工位。 |
| **计划：先定范围，确认后再实施** | `./ieh/bin/ieh plan math`；[外置审批和实施](ieh-plan-work.zh-CN.md) | 预览不执行。改方案要重新批准；只执行由原获准工位支持的有限本机动作。 |
| **训练：只学习可复用的 IEH 规则** | `./ieh/bin/ieh-training-mode preview`，再看[专册](ieh-training-mode.zh-CN.md) | 预览不启用。自主模式只在独立复算通过后改隔离建议库，手动路径才逐条留待批准。两者都不训练权重或自动发布。 |
| **看进度或前端** | [本机工作台](ieh-frontend-start.zh-CN.md) · [0 号](ieh-chat0.zh-CN.md) | 0 不派活、不取消、不打扰工位。看板只呈现经授权、仍有效的证据。 |

### Plan：改了方案，要批准新的一版

`./ieh/bin/ieh plan math` 是匿名预览，不执行。实际有受信宿主时，在原对话核对当前范围、版本、输入和验收；改过的修订须重新确认。只有可信转接确认同一用户对当前卡明确选「实施这版（当前会话）」，**原来已经在线且获准的外置工位**才能执行一次。已发卡、别的房间的同意、批准登记或仅领取都不能当作开工。

`ieh-plan-work` 的只读配方可以计算文件摘要、查文本或求和。要改仓库，选择[隔离工作树配方](ieh-plan-work.zh-CN.md#5-仓库版批准后在真正的-git-分支改文件)：先审完整提交号、新分支和每处替换，获批后由原工位在独立快照修改最多三个指定文件。用 `verify-worktree` 复核当前内容，不能拿历史回执证明文件仍未变。不会运行项目代码、改源仓库、提交、合并、推送或唤醒工位。已有自己的 Plan 目录和当前修订 SHA 后，可直接核对：

```sh
./ieh/bin/ieh-plan-work --plan-state "$PLAN_STATE" status --expect "$PLAN_REVISION_SHA"
```

查看同一修订的可信实际回执才报开工和终态。找不到或对不上就先对账，不再次提交。见[外置 Plan 完整说明](ieh-plan-work.zh-CN.md)。先前的[固定文档探针](ieh-plan-external.zh-CN.md)只检查两份文档，不能用它证明通用工作或原生 Dot/Codex 启动。隔离测试的匿名批准不代表真实用户已同意这一版。真实原会话的卡、同人同修订和工位开工尚未由本包端到端核实；缺其中之一就先停在相应状态。

### 新建六席和复用旧工位

把 `$init_state` 设为工位专用私有目录的绝对路径，在仓库根目录运行 `./ieh/bin/ieh --state "$init_state" init`。首次未另选配置时，每席显式请求 `gpt-6.3-astra` / `persistent`。要用 `ultra` 档，首次改用 `./ieh/bin/ieh --state "$init_state" init --effort ultra`，也可指定其他受支持档位。只写 `--model` 会被拒绝。完整的命令行模型和档位优先；用私有配置初始化须写齐两项。原目录不带选项重跑复用已存选择，冲突不覆盖。详见[初始化、优先级与兼容](ieh-init-parent6.zh-CN.md)。

6 号总指挥拆解目标、按职责派工并最终验收。直属 1 号架构、2 号后端与数据、3 号前端与交互、4 号测试与独立验证、5 号集成与交付。非软件任务按职责分配。`persistent` 是思考档位，不会自动唤醒工位。预设分工不表示实际开工；`local_initialized:true` 和 `host_unavailable`（退出码 4）一起出现，表示本机已建档，本次未启动工位。

### 工位旁的模型和状态怎么看

- **配置**只代表请求，不证明宿主已启动六席或本轮实际参数。
- **启动**来自获准宿主对同一工作绑定的启动确认，可保留为启动记录。**本轮报告**只根据同一运行、本轮的可信回执；没有报告的字段不显示、不拿启动记录补。断开连接后不把旧报告当作当前。
- 「已领取」「有回复」和「正在做」不同。只有直接确认实际活动才算工作中；不知道就不标。原话只在明确批准后交给当前受众；只读看板不能派工。不要靠知识问答猜模型，也不要通过重启或删 Dot 验身份。

## 3. 跑一个本机目标，再学会暂停

下例自己创建匿名验收文件，不用账号、密钥或付费任务。在项目根目录运行：

```sh
umask 077
demo="$(mktemp -d "${TMPDIR:-/tmp}/ieh-goal-demo.XXXXXXXX")"
cat > "$demo/spec.json" <<'JSON'
{"goal":"制作一份工作状态清单","context":"让状态字段和工作标记一致。","artifacts":["status.json"],"checks":[{"id":"state","artifact":"status.json","kind":"json-equals","pointer":"/state","value":"working"},{"id":"active","artifact":"status.json","kind":"json-equals","pointer":"/active","value":true}],"holdout":[{"id":"clear-label","artifact":"status.json","kind":"text-excludes","value":"finished"}]}
JSON
./ieh/bin/ieh --state "$demo/goal" goal-loop start --provider local-reference \
  --spec "$demo/spec.json" --seconds 60 --max-turns 4
./ieh/bin/ieh --state "$demo/goal" goal-loop status
./ieh/bin/ieh --state "$demo/goal" goal-loop evidence
./ieh/bin/ieh --state "$demo/goal" goal-loop result
```

第一轮故意只满足一个公开条件；IEH 排第二轮，独立验证通过才显示 `completed`。查看 `evidence` 的真实检查结果和 `result.artifacts`，不要把工作报告的一句「好了」当证据。这个本机参考程序不调用模型；自带留出规则的示例不等于盲测。

**暂停、恢复、停止。** 对实际在跑的同一目标，沿用同一 `./ieh/bin/ieh --state 路径`，选 `goal-loop pause`、`goal-loop resume` 或 `goal-loop cancel`。等你回答时可 `goal-loop block input`，等你批准时可 `goal-loop block approval`，解决后明确恢复。暂停不增加期限；已取消或到限的任务不自动重活。该控制只约束 IEH 的派工和验收；没有获准的宿主停止入口就不能假装远端也停了。

**已启动的工位。** 只给一个获准工位一次任务，让它从本机 `external` Goal 用 `goal-loop claim --worker 工位别名` 领取，并用 `goal-loop reply 操作ID --worker 工位别名 --result 私有结果文件` 提交。下一次未达标就继续领取；想查看详细操作见[工位领任务手册](ieh-native-worker-pull.zh-CN.md)。断连时，先用 `./ieh/bin/ieh --state "<原状态目录的绝对路径>" goal-loop auto-status` 只读核对原操作与最后一条入账摘要。原目录、范围或权限证据不明，或找不到原回执，就停在对账；不重发、不换宿主。`goal-loop receipt` 在预算变化时可能写账，只供已有写权的原范围，不用于只读检查。

外置 Goal 由父 6 在[对账入口](ieh-goal-recover.zh-CN.md)核对目标、项目、代次和工位回执，缺证据就只查原操作。已上线的原工位可[等待后继任务](ieh-parent6-worker-handoff.zh-CN.md)，有新的获准事项再领，不把等待算作运行。

**重新开始和恢复。** 从零试用可另建匿名样例；恢复真正的工作必须用原来明确授权的状态、工作范围和有效许可，不能把复制的目录当成原来的授权。云电脑重新可用后，先按[冷启动与断线恢复](ieh-goal-recover.zh-CN.md)核对原 Goal、项目和训练范围。只在条件满足时显式接续本机自主训练；持久停用不重开，旧工位回合不明先对账，已入账结果不重做。原生工位不会随本机进程一并恢复，也没有后台自动开机或冷启触发的回执。不要删 Dot、会话、缓存或旧检查点来恢复。

## 4. 只在确实想用时开启训练

用 `./ieh/bin/ieh-training-mode manual` 读训练专册，`preview` 先查固定来源。要评测才在专用私有目录明确开启并选公历日期、外置中断恢复或 SemVer 版本优先级，按[训练手册](ieh-training-mode.zh-CN.md)运行、查看待审证据并停用。

要让 IEH 自主训练，单独开启[自主训练](ieh-training-auto.zh-CN.md)并保留获准的本机运行进程。只复算已接纳的固定来源，独立用例改善且零退步才自动更新本机隔离建议库，无需逐条真人审批。新材料不够就等待；一项来源不合格，只拒绝该候选，仍可验证的其他来源继续。公共证据对不上则留在对账，不把重试当新训练。没有总轮数上限不是断开电脑后仍在跑：宿主不可用时要在原环境显式恢复，主动停用后不再训练。

要核对训练是否真正留下建议，按[训练专册](ieh-training-auto.zh-CN.md)使用 `evidence` 核对原范围、版本和来源。只有 `verified_active` 能证明建议当前仍在隔离库。过去的评测分数不是新版重测成绩；补料复验不恢复已经撤回的建议。

若想逐条审核，另有[手动签验、隔离应用和回滚](ieh-training-review.zh-CN.md)。这两条路径都不改现用版本、模型权重，不自动建 PR、上传或发布；Plan 模式的当版真人批准不改变。

## 5. 生图交付：默认尝试去噪，可明确要原图

### Codex Cloud API 生图配置

只有要从 **Codex Cloud** 调用 Images API 时，才需要这一步。本机目标、计划、训练、手册和去噪都不需要这把密钥。配置在 Codex Cloud，不是在 Windows 或 Dot 的普通 Linux 终端里。

1. 打开「设置 → Codex Cloud → 环境」，找到或新建 `dot-workbench`。在这份环境的「HTTP secrets / 网络密钥」里声明同名密钥 **`VISUAL_DESIGN_IMAGE_KEY`**，该密钥的允许域只填 **`api.openai.com`**，保存环境；若界面要求发布，完成后再选它。已有正确配置就直接复用，不需要重新输入密钥，也不需要为这条路线设置 Windows 的 `OPENAI_API_KEY`。仅在「个人保险库」有条目，不能代替环境的同名声明和允许域。[Codex Cloud 官方配置说明](https://learn.chatgpt.com/docs/environments/cloud-environments#configure-environment-variables-and-network-secrets)
2. 在实际任务的界面或可信任务信息里确认它选择的是同一个已保存环境，不凭变量名或自己填的标签推断。现有任务已确认绑定并能通过下方检查，就用原任务，不必新开。若保存了更新，不假设旧任务自动换用新配置；若当前绑定无法核实且仍需试验，另经你明确同意，在新建 Codex Cloud 任务前选中这份环境。未确认时停止，不在 Dot 或 Windows 终端补密钥、反复重试。
3. 只在那条实际云任务里，从含 `ieh/` 的项目根目录做存在性检查：

   ```sh
   python3 -I -B ieh/server/ieh_check_image_env.py
   ```

   看输出的 `variable_present.VISUAL_DESIGN_IMAGE_KEY`：`true` 只表示该进程有这个名字，不能证明绑定、密钥有效、模型权限或额度；`false` 时先核对任务和环境设置，不发 API 请求。网络密钥在进程里是占位符，由 Codex 的代理仅在获准的 HTTPS 请求中代入真实值。检查命令不会读取其值、查账单或联网；不要回显、复制占位符或把真实密钥写进聊天、命令、文件和截图。

**实测边界。** 一次在已核验环境中、由 Codex Cloud 任务发出的 `gpt-image-2.6-sunburst` Images API 请求返回 HTTP 200 和一张图。把同一张图另行交给 IEH 后，默认去噪成功并保留原图。两步分别核验，不能据此认定 IEH 会自动发起 API 请求或接管原生附件。真正生成前需单独批准，可能产生费用；配置和存在性检查不生图。

**保存配置与运行时不是同一种 ID。** 保存列表的完整 `~asenvcfg_` 仍受原规则校验；它只说明选中了哪个保存配置。对 `~cecfg_`，可信宿主须从当前任务和运行时取完整关联：任务所选的保存配置须与已授权相同；任务当前运行时及实例须与归属回执相同，且原绑定名 `VISUAL_DESIGN_IMAGE_KEY`、模型与 `api.openai.com` 都一致。只凭可见列表、同名、前缀或一个旧运行时不可发图；不互换两类 ID。详见[IEH 生图接法](ieh-codex-cloud-image.zh-CN.md#当前控制面的不透明选择器)。

### 默认去噪与原图

只有确实装有相应生图与交付组件、实际运行环境已配置、同任务归属已核对且本次调用获准，才走 **IEH API 生图**。**已有图片**只通过该版本支持的选图或导入入口明确交给 IEH 本次处理，不扫描其他图，不触发生图。经 IEH 自己交付的图默认尝试本机去噪，无须勾选；处理不重新调用图像 API。直接在 Dot／ChatGPT／Codex 原生对话出图不自动接入。见[选择入口和核对结果](ieh-image-guide.zh-CN.md#首次生图与去噪诊断)。

| 情形 | 交付 |
| --- | --- |
| 兼容静态位图，去噪成功 | 留住原件，另存并交付清洁图；不覆盖原图。不重绘角色或构图。 |
| 这次明确说「只给原图，不去噪」 | 跳过去噪，交原文件；不改变下次的默认规则。 |
| 有可核原图，但格式不支持、缺文件依赖或去噪失败 | `original_fallback`：原图和交付 SHA-256 一致才标「保留原图，未去噪」，注明原因，不转格式或重生图。 |
| 没有本次可核对的原图 | 写「未核实」，回原入口核对，不称已交原图或已去噪。 |

下列命令只接获准 Workbench 生成器交来的 PNG 和匹配的真实回执；选来的图不走 `accept-workbench`，也不用编造生成回执。在含该命令的版本中可用同一首启私有状态：

```sh
./ieh/bin/ieh-image-deliver --state "$ieh_state" init
./ieh/bin/ieh-image-deliver --state "$ieh_state" accept-workbench \
  --image "$generated_png" --receipt "$generator_receipt" \
  --producer-file "$ieh_state/ieh-image-delivery-v1/producer.grant"
# 如果这次只要原图，在 accept-workbench 命令末尾加 --raw。
```

使用真实生成 PNG 和匹配的 `.png.source.json`，不要自己编造回执或分享生成器授权文件。上面的命令直接返回交付；之后按返回的 `output_id` 用 `deliver` 重取，明确要原图时带 `--raw`。根据 `outcome` 和原因区分去噪成功、显式原图、回退原图。原图文件留在私有范围；分享前确认对象和权限。上游是 CXP-2024 固定版 MIT 源码，权重直接来自 Real-ESRGAN 的正式发布，不由 IEH 打包。去噪算法、原图和上游来源的细节见[生图与去噪说明](ieh-image-guide.zh-CN.md#本机交付去噪与原图)。

---

保存这一份 Markdown 即可离线阅读。IEH 不因读手册、查看状态或计划而启动任务、下载权重、改变已有工作区或发布内容。

## 6. 前端与 0 号：用证据说进度

从项目根目录读一次[本机前端](ieh-frontend-start.zh-CN.md)或问一次 0 号：

```sh
./ieh/bin/ieh-frontend --snapshot
./ieh/bin/ieh-chat0 --text '0 进度' --plain
```

已有外置 Goal，使用 `./ieh/bin/ieh-workspace open --state "$EXTERNAL_STATE"` 打开本机工作台，不需要父级或工位凭证。存在本机桌面会请求打开浏览器；没有桌面用同机回环链接或在终端加 `--watch`。工作台每秒查证据，不是每秒派工。已领取不算开工，同一工作范围的可信回执仍有效才可显示「工作中」；没有授权、撤回或回执失鲜，显示「待确认」，不虚构对话或时间。只有受信发布端为同一 Goal 明确发布的可见消息才显示，不抓私聊。关前端不取消任务。已获准的 Plan 只显示同一工作范围和修订的实际状态。训练面板要绑定原私有评测范围或原自主范围；自主待料就显示等待，不把持锁当作正在计算，也不把隔离建议当作现用更新。

0 是 Dot Chat，本机命令不代表在现用 Dot 对话已注册新入口。命令输出「已接入但没有新鲜回执」表示授权状态可读，旧的开工或已结轮只能作历史，不等于工位还在跑。若未配置新的授权状态源，直接答「无法确认」，不联系 1–6。查看真实外置任务时只绑定[同一 Goal 与同一私有外置目录](ieh-parent6-external.zh-CN.md#一次接入工位自己领后续)；查看训练时只绑定[当前经授权的训练范围](ieh-training-chat0-status.zh-CN.md)。进度查询不会执行、取消、派工或醒来任何工位。
