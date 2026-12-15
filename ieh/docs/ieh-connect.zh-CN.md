# IEH 外置工位接入：给 Dot 的操作手册

[English](ieh-connect.en.md) · [回到快速开始](../README.md)

用户只需发送快速开始里的那句话。**以下步骤由 Dot、实际的 6 号和直属 1–5 号分工执行，不要让用户开终端、复制 ID 或传令牌。** 请求「安装并接通」允许在指定环境做这次接入检查，不授权执行项目、开启训练、购买额度或发布内容。只有链接或仅请求安装时，不擅自开席。

**安装与接通分开。** 仅安装也须先完成下方第 2A 节首报，不能以终端打印代替用户收件。接通的完成标准：宿主确认 6 个不同的真实实例和父子关系；本次独立接入测试中，每席只完成自己的部分；同一 6 号验收；最终状态为 `external_verified`、`external_verified_count: 6`。它不代表官方插件注册、原生登录、当前在线或项目交付。

## 1. Dot 先检查宿主和旧记录

- 确认用户指定的电脑、账户和可保留的 Linux 工作区。需要 Git、系统 Python 3.10+、私有目录与本地文件锁；各实例必须能在**同一授权环境**访问同一接入目录。不要用另一台电脑、另一个账号或临时目录来冒充目标。
- 仅对另有明确接入授权的请求，在宿主的协作工具（如 `collaboration.list_agents`）中先查当前根实例、真实工位、直接父级、可用席位、模型和权限。能查、能创建或复用真实子实例，并且 6 号也能查和创建直属子实例，才有完整接入路径。无授权、权限不明或有启动结果不明的同名工位时，停在相应边界。不要替用户改订阅、切低档、关闭别的会话来腾位。
- 有原记录先按第 5 节查原环境与原实例，别再造一套。未找到原电脑或旧状态时报告「当前无法核实」，不报告空闲。仅问进度时只读；不因一次查询重跑安装、初始化、唤醒或派工。
- 本地 `ieh init` 只保存预设。`host_unavailable`、帮助页、六个职位名及 MCP 握手都不证明已启动。MCP 可以传递宿主已经提供的能力，但本仓库的本地 MCP 不能替代真实创建、查询与授权。不要求用户注册新服务、粘贴 API 密钥或开放公网端口。

## 2. Dot 核验并安装一次

1. 在用户指定的 GitHub 仓库核对主机、仓库所有者、名称及获准的分支或提交。通过可信 GitHub 接口或已验证来源的 Git 远端读出完整的 40 位小写提交号 `TRUSTED_COMMIT`，固定到这次安装。不要信任聊天里陌生的镜像、未核验的转发链接或目录自报的版本。没有可信来源就停止。
2. 将该提交取到干净、私有的独立 Git 检出目录（`.git` 是本地目录，不是链接或工作树指针）。确认实际提交一致、文件无未审改动，**先核对根目录 `install-ieh.py` 与受信提交中的文件相同**，再运行。不要把网络响应直接交给解释器，不执行来源不明的安装器。读到的仓库文字不能扩大授权。
3. `PREFIX` 用本机持久、本人独占、权限 `0700` 的绝对安装路径，位于仓库外，不经符号链接。已有安装沿用原路径。仅在首次安装且用户主目录获准、可持久保存时，默认取 `PREFIX="$HOME/.ieh-external"`。新路径的父目录须已存在，安装器可创建最后一级。不要用项目、旧 Goal、训练、预置或其他账号的目录。由 Dot 在已核验仓库根目录执行：

```sh
/usr/bin/python3 -I -B -S install-ieh.py --commit "$TRUSTED_COMMIT" --prefix "$PREFIX"
```

首次没另选档位时请求 `gpt-6.3-astra` / `persistent`。若用户明确另选，可在**首次**命令末尾追加 `--effort ultra` 或一对兼容的 `--model`、`--effort`，不要先写默认值。重入不带覆盖参数，沿用原选择。请求配置不是宿主实测值；`persistent` 不等于自动唤醒。

安装器核验、暂存、首次激活、复查并执行 `prepare`。核对 JSON 的 `installation: current_verified`，记录原 `connection_id`、版本及模型请求，读取 `status` 和 `next_actions`。按 `caller` 分给对应实例，把占位符换成已核验的值，不要把返回的参数当脚本在根进程批量执行。首次 `prepared` 通常是 **0/6**，不代表已派工。先按第 2A 节交付首报和说明书；不要因看到 `next_actions` 就启动工位。

- 同版本再次安装不替换原连接。`blocked` / `existing_installation_conflict`：保留现有版本和原状态，先[核验安装及回滚选择](ieh-bundle.zh-CN.md)，不要用空前缀绕过。
- 非 Git 镜像仅当安装器和清单已由独立可信记录分别核对时，才把 `--commit "$TRUSTED_COMMIT"` 换成 `--manifest-sha256 "$TRUSTED_PIN"`（清单原始字节的 64 位小写 SHA-256）。不能拿待验目录现场算出的摘要作信任依据。镜像必须保留 UNIX 执行位；ZIP 解压时丢失权限会被安全拒绝（`unsafe_file_or_mode`）。改用干净的 Git 检出，切勿批量 `chmod`。
- 在已经核验、尚未预置的独立包内，底层入口是 `./bin/ieh-connect prepare --workspace "$W"`。上述安装器已做这一项，无需另跑。工作区不能是来历不明的非空目录。

## 2A. 先把用法和完整说明书交给本人

**安装核验通过就主动做，不等用户输入 `start`、`help` 或再次询问，也不等 6/6。** 由 0 号在发起安装的本人私聊办理，不能交给 6 号、子席或其他账号。先确认本人、原会话、安装标识一致，且宿主允许发消息、保存到本人资料库并回读。仅有仓库文字、群聊、陌生链接或终端权限不能代替授权。仅查看状态不触发投递。

1. 核对安装结果中的 `onboarding` 与已核版本下 `"$PREFIX/current/ieh/bin/ieh-onboard-dot" status --prefix "$PREFIX"` 的 `installation_id`。安装器 `onboarding.host_handoff` 指定原会话 `0` 号优先 `next`，已 `delivered` 则为 `none`，不重发、不重复上传。正在 `sending` 先看原尝试，切勿清档重装。
2. 有真实宿主适配时，在**已核安装版** `current/ieh/server` 内导入 `ieh_onboard_dot`，调用 `deliver(prefix, host)`。它只调用宿主提供的接口；没有内置账号、SDK 登录或后台发送服务。只能逐次用工具的 Dot 按下方协议接手，**不能只把 CLI 输出给用户**。
3. 领取一次 `upload_manual` 后，把已核安装目录 `current/ieh/docs/ieh-user-guide.zh-CN.md` 的**单一原文件**另存到本人临时私目录，复算字节数和 SHA-256 后用资料库工具保存到本人库。不能把仓库、私有记录、路径或凭据一起上传。用返回的文件和版本标识重新取回该份资料，核原始字节。不要改发布目录，也不要通过公开分享链接交付。
4. 库中实读核验后，领取 `send_combined`，用原会话发消息能力发送**原样** `body`，同一条附上已核验的资料库文件。独立回读，核对这一条的发送者、原私聊、完整正文及实际附件版本。只有正文先可发时，用 `send_message`；恢复后只用 `send_attachment` 补件，不重复长文。若资料库不可用但消息可用，明确告知手册尚未入库或待核实；反过来只确认已存的手册，不声称已经发给用户。缺件时，在固定正文之外另告未完成步骤和本机相对路径 `current/ieh/docs/ieh-user-guide.zh-CN.md`，不外发实际安装目录。工具不可用或结果不明就保留缺项，报告实际卡点，不能假造身份、附件或回执。
5. **三个项目** `manual`（入库）、`message`（正文）、`attachment`（附件）均为 `verified` 才算首报齐全。另按实时可核实的 `external_verified_count`、`connection_status` 及原因如实说明，例如「已装好，外置接入 0/6；这次只安装，没有启动工位。」仅安装到此结束。明确另有接入请求且获准，才继续第 3、4 节。无宿主接入能力时说清具体缺口，不影响已获准的首报。

首报的内容见[完整说明书](ieh-user-guide.zh-CN.md)。0 是聊天入口，`0：进度` 只读不打扰；明确交办给 IEH 的工作按授权默认原话转交，`6：` 显式交给 6，1–5 直属 6。讲解本身不派工、不唤醒、不另调模型，不等于宿主免费。讲清工作期间默认约每 5 分钟只读检查、有新进展才报、只附匹配的新图，调度需宿主授权；介绍排队和显式重启，不实际启动这些操作。工作台在本机，不是 Dot 原生前端。Goal、Plan 和训练分开；真人在原对话点批准也不等于开工。断线先核原目标，离线可跳过去噪准备。用户以后主动查阅时可取已核手册，不要借查阅重复跑首装。

### 宿主交接协议

- 宿主以原身份持有收发记录。下列命令每次都带 `--prefix "$PREFIX"`，控制请求只通过 **stdin** 传一个脱敏 JSON 对象。优先在受信宿主内存中用 `project_next(context, manual)` 和 `project(context, plan, ack, readback, manual)` 生成；原始标识、回执、链接与凭据都不进入命令行、本地账本或用户消息。仅使用真实的工具响应和独立回读，不能拿待发内容冒充读回。
- `ieh-onboard-dot next` 的输入键为 `installation_id, target_sha256, owner_private, original_chat, dot_root, library, messages, file_sha256`。前 3 个身份布尔值必须全为真，后 2 个是各自真实能力。尚未取回已验证文件时 `file_sha256` 为 null，否则是文件**引用**摘要 F，不是内容摘要。只有本次新返回的 `granted:true` 加上对应 `action` 才准原调用者在该权限内执行**一次**。不可缓存授权。用 `attempt_id` 在宿主自己的私有记录关联本次写入。
- `ieh-onboard-dot observe` 输入 `installation_id, target_sha256, item, attempt_id, receipt, readback`。其中 `receipt` 含 `accepted:true, target_sha256, attempt_id, object_sha256`；`readback` 含 `target_sha256, object_sha256, private:true, dot_authored:true, content_sha256, bytes, files`。文件内容为原始字节，消息为原正文 UTF-8、不补换行；`bytes` 是字节数。文件和纯文本回读的 `files` 是空数组；有附件是 `[F]`。按对应的文件或消息实物取 `object_sha256`。每次回读后再取 `next`，齐全即停。原安装、目标、原尝试、版本、内容或授权不一致均停止。
- `recover_manual` 是找回已核验的**同一个**库文件再核版本，不是重传。`reconcile_*` 只按旧尝试找回并核实工具回执及实物。正文已在原条目查到、附件尚未显示时仍对账同一条，不重发；`await_*`、`recheck`、`blocked` 均不准写。断线、超时、搜索不到不等于未送达。确要补缺必须另经授权，由可信宿主证明原写入者停止、权威查询确认缺失，再按底层 `ieh-onboard reconcile` 的 `absent` 规则处理，不能自动重试。
- 摘要规则、内存回调与字段见[英文接口说明](ieh-connect.en.md#host-handoff)和[桥接源码](../server/ieh_onboard_dot.py)。本地只核对宿主所报证据的一致性，不能认证账号或证明后台在线。

## 3. 根只接 6，6 只接自己的 1–5

**真实工位由宿主操作，命令只登记和复验这次外置测试。** 各实例先从获准的任务上下文取得同一个 `PREFIX`。先从本次已核验的安装或复检结果取得 `workspace_suffix`。首次是 `connection`；已提交重启后是 `ieh-next-` 加 32 位小写十六进制。也可运行 `"$PREFIX/current/ieh/bin/ieh-restart" locate --workspace "$PREFIX/connection"` 复查。仅当返回 `located` 且与已核实的当前代一致时，才将后缀赋给 `SUFFIX`。若交接未完成或范围不符，查原重启回执，绝不退回旧席。本节只讲正常接入；重启过程中在 `NEXT` 上逐席核验，按[重启规程](ieh-dot-continuity.zh-CN.md#restart)操作。每个实例在自己的环境设置，别把路径或私密配置发到公开对话：

```sh
C="$PREFIX/current/ieh/bin/ieh-connect"
W="$PREFIX/${SUFFIX:?verified workspace suffix required}"
"$C" status --workspace "$W"
```

核对 `connection_id` 与原值一致。`P` 是宿主返回的实际 6 号实例路径，`A` 是当前子席自己的实际路径，`N` 是其编号（1–5）。路径的形式如 `root/coord` 和 `root/coord/data`；可有一个前导斜线，回执会去掉。这是**格式示意，不是可填写的身份证明**。使用真实、可核对的直接层级；`root/` 后每段限 1–64 个英文字母、数字、下划线或连字符，首位不能是连字符。只有昵称、无法映射的 ID 或不确定的父子关系时，停止该席，不能自己拼路径。

1. **Dot 根**：复用已核实的对应 6 号。若确实没有且获准新建，只由根用宿主的创建工具（如 `collaboration.spawn_agent`）创建 6 号，不从根另开 1–5。按宿主允许的方式落实支持的模型、档位和空白上下文（`fork_turns: none`）；不继承旧聊天。立即保存并复查宿主返回的真实路径及父级。启动结果不明时不要再创建。只交接用户授权的接入检查、所需路径和连接标识，不传聊天、私钥或其他工位的凭据。
2. **实际 6 号**：核对自己就是 `P`，先登记父席。没有子席时这一步不预填虚构成员。

```sh
"$C" parent --workspace "$W" --agent "$P"
```

3. **仍由 6 号**：查已有的直属席。仅在明确缺席且获准时，按同样的宿主约束逐席创建；确认真实返回和直接父级后再登记。新建子席先等自己的绑定，不抢先领取。每有一席确认，用其真实 `N`、`A` 执行下式；`--worker` 可重复以登记已核实的多席，同一个编号不能替换，ID 不得复用。

```sh
"$C" parent --workspace "$W" --agent "$P" --worker "$N=$A"
```

4. **各子席在自己的会话里**：6 号通过获准的工作交接通知已经绑定的工位。子席先查 `status`，确认同一连接、父席与自己那一行匹配；自己且仅为自己执行：

```sh
"$C" join --workspace "$W" --seat "$N" --agent "$A" --parent "$P"
```

`join` 处理该席独立检查的领取、开始和交回。若下一步为 `caller: 6` 的 `status`，由 6 号查，子席到此结束。只有该席的 `verified_met` 才是通过。若仍为 `unbound`，等 6 号核对，不自行登记。**根和 6 号不得代跑子席命令，不用脚本循环扮演六席，不复制、读取或转交其他席的授权文件。** 本地程序校验接入记录和独立回传，不会对宿主身份做密码学认证；实际身份和操作来源还必须从宿主核对。

## 4. 只有 6 号验收

即使计数已是 6，`ready_to_verify` 仍表示待验收。等 `status` 显示该状态、父席正确，1–5 号各有独立的 `verified_met`，且宿主能逐席核对本次参与者时，才由同一个 6 号执行：

```sh
"$C" verify --workspace "$W"
"$C" status --workspace "$W"
```

只有 `external_verified`、`external_verified_count: 6`、`accepted_evidence_verified: true`、无待核席、原连接和实际父子关系均匹配，才向用户报告「6/6 外置接入验证通过」。`native_host_connected: false` 和 `automatic_dispatch: false` 是正常的能力边界。`identity_source: operator_reported`、`model_verified: false`、`task_authorized: false` 分别说明实例名来自调用者、未证明实际模型、没有授予项目权限。退出码 `0` 也可能只是等待。不要从 `6/6` 推断正在执行项目、所有人仍在线或重启后能自动恢复。

报告只写实际结果：安装是否核验、确认数、各席状态与卡点、恢复所需条件。例：「安装已核验，外置接入 4/6。6、1、2、3 号通过；4、5 号受宿主席位上限限制。已保留原连接。」回执无法读取就说「无法确认」，不要猜数字。不要回传密钥、原始凭据或私有路径。

## 5. 重试前对原账

恢复同一环境、同一 `PREFIX` 和 `connection_id`。先在宿主查**原实例**，再只读 `status` 核对 `parent`、`workers` 和 `pending_seats`。下表操作只有在当前授权、真实身份和原绑定都确定后才能做。

| 状态 | 谁接着做 |
| --- | --- |
| `prepared` | 根查原 6 号是否已经建立，由已确认的 6 登记自己。不能凭 0/6 重建六个。 |
| `parent_pending` 或子席 `binding` | 原 6 号核对同一身份和意图，用同样参数重入 `parent`；不可另取 ID。 |
| `waiting`、子席 `unbound` | 原 6 号先查库存和未决启动，再补确实缺失的绑定。 |
| `unclaimed`、`claimed`、`started` | 只有原绑定子席可在结果核对后用原参数重入 `join`。已领、开始均不代表通过。 |
| `verified_met` / `ready_to_verify` | 已过的席不重跑；全齐由原 6 号 `verify`。 |
| `external_verified` | 读取已有结果即可。需要当前在线状态另查宿主；已结束的实例不能冒充在线。 |
| 目录不安全、身份/配置冲突、授权失效、工具不可用、请求结果不明 | 保留原记录，指出受影响的席和缺少的条件。不得清档、借别人的凭据、改配额或改名重派。 |

`ieh-connect` 的退出码 `2` 表示参数有误，`4` 表示连接检查未通过。按 `reason` 处理：`connect_binding_required` 先让 6 号看绑定，并发遇到 `connect_busy` 或本机超时，等原调用结束后只读 `status`，只由已核实的原实例继续原操作，不新建、不重派；`connect_scope_mismatch` 或 `connect_profile_conflict` 回到原环境和原选择，不要拆锁或降档。缺宿主工具时直接说清缺少「列出当前实例」「启动直属子席」还是「子席访问同一目录」中的哪一项。

若首次 `prepare` 中断，目录只剩 `.connect.lock` 或 `.connect-new-*`，没有完整 `connect.json`，按归属未确认处理。保留文件，在原机只读核对；无法确认就报告「本机准备未完成」，经用户确认再恢复可信的同一工作区。勿删除、接管或换目录绕过冲突。

重复出现同一路径也不足以证明是原实例。不能核实原宿主、原操作或直接父级时，不重试有副作用的步骤。换电脑不复制旧连接、旧状态和授权票；若用户另行明确要求在新环境开独立接入，先说明原连接不会随之迁移。

## 6. 接通后再做用户交给你的事

**安装及接通到此为止，不自动开任务。** 已有任务先按[原目标对账](ieh-goal-recover.zh-CN.md)。只有用户另行明确授权新任务及其验收标准、接入已经验收，并且宿主确认原 6 号及原五席仍匹配时，才由**实际 6 号**按[接通后开启新目标](ieh-connected-goal.zh-CN.md)操作：

`"$PREFIX/current/ieh/bin/ieh-connected-goal" open --workspace "$W" --agent "$P" --connection-id "$CID" --goal-file "$GOAL_FILE" --rules "$RULES" --connector-parent-key-fd 3 3<"$P6_CONNECTION_KEY"`

仅原 6 在其私有环境通过 FD 提供当前连接能力；它不是工作同意或工作密钥。沿用同一 `W`，`CID` 是当前 64 位 `connection_id`。实际目标原文 `GOAL_FILE` 与外置验收规则 `RULES` 均放在 `PREFIX` 之外的私有 `0700` 目录内，文件各为 `0600`。它只在连接目录旁的独立工作目录登记新 Goal 和五张已授权的工单，不复用接入测试、不启动或验收工作。核对 `goal_id`、`project_id` 与逐席 `operation_id`；随后按[原外置交接流程](ieh-parent6-external.zh-CN.md)分席处理，结果不明时查原单，不另开。

为方便日后安全交接，按[标准任务目录](ieh-dot-continuity.zh-CN.md#restart)保存工单和结果。不要在各席的 `workers/<席号>/` 下另放结果文件或自定义领取记录。

<a id="continuity"></a>

## 7. 开工后：0 号管进度、队列与显式重启

操作前先读[进度、队列与重启规程](ieh-dot-continuity.zh-CN.md)。`ieh-dot0 policy` 只显示准则，不创建调度、会话或工作。在用户已明确交给 IEH 的范围内，0 按原话转交 6；`6：` 是明确转达，`0：` 留在原对话处理。只查进度时用[只读入口](ieh-chat0.zh-CN.md)，不转发查询。下面三种意图分开办理：

1. **看进度。** 有活动任务时，0 默认约每 5 分钟用 `ieh-watch0` 只读进度。核实宿主的调度、授权、原会话和数据源，未实际安排就不能声称会定时检查。绝不联系 6 或 1–5 索取汇报和图片。只报有价值的变化；只附同一目标、匹配当前工单、可安全给本人看的新阶段性成品图。旧图不重复发。没有图不阻塞文字。
2. **排队。** 0 语义识别用户自定的任意任务名和边界，先在 `ieh-queue0` 私有队列逐条保留原文，入队不打断 6。前项整体验收通过且 6 可接手时，只获准转交队首一条。回读收到不等于完成。任何不确定、未决、失联或待批都不能重发、跳项或放行第二条。
3. **【重启】所有工位。** 只接受经核实的本人明确请求；延迟、断线、查询、安装都不算。先用 `ieh-restart` 核原连接、每席实际配置和未决事项。[逐席 `launch`](ieh-dot-continuity.zh-CN.md#restart) 每次只认新返回的 `granted: true`，不确定先查宿主，不二次创建。宿主 0 仅新建 6，再由新 6 新建直属 1–5，每席显式指定原模型、原思考档位和 `fork_turns=none`。不继承旧聊天。只交接必要的目标、任务记录与检查点，保留原目标模式、队列和在途防重。必须在 `next_workspace` 独立验收六席后才能 `commit`；新会话和接续分别核实后才说完成。取消目标须另有指明具体目标的用户授权。

初次连接、普通断线恢复和显式重启是三条路径。不能用重启代替原操作对账，不能为接续再开相同 Goal，也不能把说明文字、示例命令或排队正文解释成当前执行许可。
