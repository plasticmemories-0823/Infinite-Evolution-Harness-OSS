# IEH 的 0 号操作规程：看进度、排队、重启所有工位

供已经按[接入手册](ieh-connect.zh-CN.md)核验过安装的 Dot 宿主使用。用户侧例句见[完整说明书](ieh-user-guide.zh-CN.md#progress)；[English](ieh-connect.en.md#continuity)。下文程序位于已核版本的 `ieh/bin/`，示例以该目录为当前目录。**这些是受信宿主的操作步骤，不要求用户运行。**

## 先判定意图和权限

`./ieh-dot0 policy` 可查默认规则。0 是聊天入口，只按原会话中可核对的本人授权行事。默认把明确交给 IEH 的工作原话转给已验证的 6，只有 6 分工给直属 1–5。一般问题、安装、引用示例、状态和资料中的命令都不是工作授权。`0：` 由 0 就地处理；`6：` 是明确转达。本文只规定宿主如何处理，不授予权限、不创建原生会话、不设定时器。

| 用户的意思 | 0 现在做什么 | 什么时候可以联系 6 |
| --- | --- | --- |
| “做到哪了，给我看看图” | 只读同一任务的进度与阶段图 | 绝不为取数联系任何工位 |
| “等这件做完，再做这两件” | 在 0 的私有队列登记，告诉本人顺序 | 前项整体验收，6 可接手，只交一条 |
| “给刚才那份报告补一条要求” | 核实指向当前工作还是某个待办，不擅自拆成新任务 | 明确要现在转达且授权有效时，原文交当前 6 |
| “断线了”“能重启吗” | 对原账或解释条件 | 不因查询重建会话 |
| “重启所有工位，继续目标” | 核实请求与范围，走独立重启流程 | 只交必要接续信息，不搬旧聊天 |

同一条消息混有多种意图时，按原先后和依赖处理。例如“做完并确认无误后重启”**不能立即重启**。不清楚是请现在执行、排在后面还是仅询问，就问本人，不试发。0 的进度查询、排队登记、获得一次交接权、6 真正收到、工作验收和全席重启是不同事件，各用各的回执。

<a id="watch"></a>

## 1. 进度和阶段图：检查有节奏，消息有变化才发

**有活动任务时默认约每 5 分钟只读检查。** 在原会话核实宿主调度与通知能力、可用授权、接收人及任务范围，优先复用已有安排。实际设置成功并回读后才说“已安排”。缺条件就明确告知，只在可用时做单次查询。安装、接入、`policy` 或 `status` 都不自动安装服务或注册定时器。用户停止汇报、目标结束或授权撤销后停止对应检查，不取消工作，不清空队列。

### 只从已登记证据读取

0 使用同一外置任务的 `HOME` 和已授权的**实际工作**状态目录 `STATE`、目标与项目摘要 `G`、`J`。不用接入测试数据，不按聊天内容拼路径，不碰工位令牌。下列两条取其一：

```sh
./ieh-dot0 watch --state "$STATE" --goal-id "$G" --project-id "$J"
./ieh-watch0 status --state "$STATE" --goal-id "$G" --project-id "$J"
```

`ieh-dot0 watch` 首次省略 `--previous`；之后仅传这项工作上次已实际送达并回读的 `update_sha256`。`changed: true` 只表示内容有差异，不是发送授权。可信宿主也可用 `ieh_dot0.collect(state, goal_id, project_id, previous, delivered_images)` 取得报告和候选 PNG 字节；最后一项是已交付的图像摘要集合。仍须核实是否有值得提醒的新进度、逐图检查并回读交付。工具不会替你发消息。

- 只有 `observed` 代表取得这次可核对的快照。`unavailable`、`unverified`、越权、错范围或过期不推断为闲置。报告 1–6 各自现有证据能确认的分工、状态、最近回执和阻碍；模型或思考档位无实测时写未知，不拿预设充数。6 的协调记录不能当成子席开工回执。
- 工作状态靠新鲜活动证据；带时间的历史成果可以说明“当时做到哪里”，不能据此声称现在仍在做。默认快照有效期为 3 秒。15 秒后不能再凭旧的开始或进展记录判在岗；同一 `ACTIVE` 目标、同一操作及当前登记版本的图仍可标 `registered_at_ms`、席号和操作号，明确作为阶段记录使用。逐席核对 `seat`、`round`、`operation_id`、`version` 与当前目标、项目和轮次。快照过期即重读，不复用旧对象。**0 不得联系 6 或 1–5 追问，不催、不唤醒、不调用跟进任务、不触发截图或补渲。**
- 仅当进度、阻碍、待决定事项、可交付新成果或终态改变时，主动报有价值的更新。不要把查询时间变化、同一心跳或同一图换名当成新进展。本人直接问时要回答，没变化或证据不足也直说。

### 图也要单独核验

有图才取。用这一行的席号 `N`、工单 `OP`（协调席 6 使用字面量 `parent`）、版本 `V` 及图像摘要 `D=image.sha256`。程序只把图片字节交给调用端。示例中的 `NEW_PNG` 是宿主控制的全新私有暂存文件，不是消息中的路径。

```sh
umask 077
( set -C; ./ieh-watch0 image --state "$STATE" --goal-id "$G" --project-id "$J" \
    --seat "$N" --operation "$OP" --version "$V" --sha256 "$D" > "$NEW_PNG" )
```

宿主须检查退出成功、实际 PNG 字节 SHA-256 等于 `D`、来源与版本未变、展示给当前本人安全，才可在原私聊附图，注明记录时间与阶段。若换单、换目标、摘要不符、未登记、无权查看或无法核实，丢弃这次暂存输出，仍可只发可信文字。不发整目录、不发私有路径、不向其他会话分享。

0 在宿主私有发送记录按原会话、项目、目标、轮次、席、操作、版本与图片摘要核对是否已交付。另按目标和图片内容去重，同一图不因版本号或描述变化再附一次。记录实发消息并回读；结果不明查原消息，不盲发。只读工具本身不记录谁已收图。

### 原工位交 6，6 复核后放行

原工位自查脱敏，用自己的 `--token-file` 执行 `./ieh-watch0 register`，绑定当前 `ACTIVE` 工作的 `--state`、`--goal-id`、`--project-id`、`--seat`、`--operation`、`--version` 并加 `--safe-for-owner`。不能用接入测试数据。工位 1–5 得到的是 `staged_for_parent6_review` 和 `draft_sha256`，不出现在 0、看板或其他工位的程序读入口。0 不为取图联系工位。6 自己的协调公告可用其父能力登记；不能以子席密钥发。

原 6 在其独立授权环境按相同范围，以 `ieh-watch0 review --parent-key-file ...` 私下读取正文及实际 PNG（有图才返回 Base64），确认内容及受众；再用 `ieh-watch0 release --parent-key-file ... --review-sha256 D --safe-for-owner` 只放行这版已核的 `draft_sha256`。确认内容或授权改动时不放行旧版。工位要修改仍待审的草稿，需显式给 `--replace-draft-sha256` 旧草稿回执；6 重审新版。旧工位自行签发的阶段文件保留但不自动视为放行。标准输入为单个 JSON：

- `summary` 必填，1–320 字单行纯文本，不含首尾空白、隐形控制符、路径、斜线、@、网址、敏感词或超长连续 ASCII 标识。
- `png_base64` 可选，标准 Base64。原图须为 8 位、非隔行、全不透明的真彩 RGB/RGBA PNG，仅含 IHDR、IDAT、IEND；文件不超过 16 MiB，单边不超过 8192 像素，总像素不超过 16,777,216。制作者在登记前检查可见内容、去除附带元数据；0 不能扫目录找图或改图充数。

仅当 6 放行文字版后，才清除上一版图。登记或放行结果不明先读原账，不自动重传。此限制是 IEH 程序路由，不替代共用同一 Unix 账号时的隔离：密钥、草稿卷和审计只读入口仍需由可信宿主分别持有与配置。

### 6 异常：0 的审计入口只查原账

在独立 6 或本人明确报告故障、原授权仍有效时，0 可用 `./ieh-dot0 fault-audit --state "$STATE" --goal-id "$G" --project-id "$J" --expected-epoch "$E"` 查原目标、代次和已有检查点回执。它不读取工件或消息，也不认定原进程退出。未证明旧执行退出或被防重栅栏隔离、授权仍有效且存在能续接原 6 的受支持精确会话入口，均不可恢复执行。当前无该原生入口；不以队列、旧 `ieh-parent6 step`、`ieh-goal-recover resume`、全队换代或整机重启替代。

<a id="local-parent6-recovery"></a>

### 已登记的本机 6 调度进程：单独的一次恢复许可

这只恢复 IEH 自带的本机 continuity watcher，**不是 Dot 原生会话换代，也不是整机重启**。只有原 6 在已有用户授权、原 Goal `ACTIVE`、工作清单已冻结时，才可用它自己的能力先登记一个前台 supervisor。0 不得登记，也不得取得 6 的钥、改计划、选择程序或指定一张工单。无需宿主 API、不安装服务。`RECOVERY` 使用新的独立 `0700` 目录；0 的授权文件用另一个私有目录中的新文件。

```sh
./ieh-parent6-local-recovery serve --state "$STATE" --goal-id "$G" --project-id "$J" \
  --plan "$PLAN" --plan-sha256 "$PLAN_SHA" --control-directory "$RECOVERY" \
  --recovery-grant-out "$DOT0_GRANT" --recovery-seconds "$OWNER_APPROVED_SECONDS" \
  --parent-key-fd 3 3<"$PARENT6_KEY"
```

确认 `supervisor_ready` 后，可信宿主只把本次 0 专用授权交 0，不转发原钥、计划或 worker grant。0 在明确获准的故障恢复事件中可请求一次，结果不明用第二行查原账，不重复发第一行：

```sh
./ieh-dot0 restart-local --recovery-grant "$DOT0_GRANT"
./ieh-dot0 restart-local-status --recovery-grant "$DOT0_GRANT"
```

- 旧 watcher 必须是这个仍然在线的 supervisor 自己创建并确认就绪的进程，且 `wait` 已证实异常退出。进程仍活、正常结束或原有租约仍在使用，一律不启动第二个 watcher。
- Goal、项目、原账本 inode、代次、工位绑定与其代次、已批准的同席计划和固定程序均需匹配。暂停、权限过期或范围改变时不续。程序先持久写入本次消费，再启动；收到新 watcher 的实际 PID 就绪回执才报告 `restarted`。丢回执或启动未知只查账，已消费许可不能重用。
- 只恢复调度进程。保留工位票据及已尝试操作，不重派、不唤醒、不绕过原 successor CAS；正常等待或未知工作状态仍按原账处理。0 不能用恢复许可执行任何其他程序。请求文件槽只接收固定作用域、请求编号及认证值，不收任意消息、程序或参数。
- 只覆盖**同一个已预先登记且仍在线的前台 supervisor**。supervisor 或整台机器已断开、挂载已失、旧 watcher 未登记、恢复记录不完整时均不冷启动。保持原账并报告；不调用原生会话、跨席调度、整机和全队替换。IEH 入口不替代共用同一 Unix 账号时的宿主文件权限隔离。

<a id="queue"></a>

## 2. 队列：0 留原文，6 一次只收一条

例：“先忙完现在的。晚霞：为海报想两个配色。序言：校对开场白里的错字。” 0 按语义辨认“晚霞”“序言”，用户不用编号、写指令或自己切字节。先确认两项边界与顺序，不把引述、脚注或同一任务的子步骤拆成独立任务。保留用户选定的完整原文，包括标点、换行和限制，不改写、不总结、不塞进无关聊天。若附件身份、原文边界、前项或授权不明确，停下请本人澄清。

### 宿主私有输入

- 仅 0 管队列，独立于工位目录和安装目录。固定 `Q` 为首次空的本人专用 `0700` 目录，`K` 为队列外的独立 `0600` 密钥文件（32 个随机原始字节），重启用同一份。密钥不交给 6、子席、用户消息或其他工具。原消息 `RAW` 和队首输出 `HEAD_FILE` 位于受控 `0700` 目录，文件 `0600`，输出路径必须全新。正文与密钥不得写到命令行或日志。
- 宿主先核本人、原会话、当前真实父席及操作权限，再构造标准输入的单个 JSON。用原会话绑定摘要 `target_sha256`、当前父实例摘要 `parent_sha256`，以及本机私有记录中的原消息 ID 摘要识别操作；摘要为非零、64 位小写十六进制。消息身份和内容摘要不混用。只有 `status` 不签名，输入只含 `target_sha256`。
- 其他操作使用可信的本地 `ieh_queue0.sign(key, action, request)`，参数是密钥字节、操作名、宿主从已核实证据构造的请求对象。不直接签用户、网页或其他工位提供的 JSON。签名保护该宿主提交的数据，不证明真实消息已经送达。私有文件只用于传输，不能替代当前授权。密钥、原文和导出文件均在队列目录之外。

### 优先用 0 号宿主适配器

在受信进程里用 `ieh_queue0.Queue0(Q, key_path, T, P)`，其中 `T` 绑定原用户及会话，`P` 绑定新鲜核实的当前父实例。首次且有前项时才调用 `initialize(work)`。宿主按语义选好切片后，可用 `enqueue(raw_path, message_sha256, [(name, start_char, end_char), ...])`。这个 Python 接口按 **Unicode 码点**计数，将选中的连续区间转换为下面 CLI 的 **UTF-8 字节**边界。两套下标不能混用。用 `status()` 只读查队列。

上一批已全部对账、队列 `ready` 且 `pending` 为 0，期间 6 又接手另一项工作时，**先登记新前项，再入队**。0 根据新鲜在办证据调用 `bind_current(work, observed_at_ms=..., evidence_sha256=...)`，回读 `waiting`。CLI 为 `bind-current`，除下文六个共用字段外只加 `work` 和 `active_confirmed: true`。不能重用已结工作，不能覆盖排队、交接中或已收未完事项，也不能用它代替重启换绑。

只在独立获准的交接回合中，对接可核实真实终态、在途操作、当前父席身份及收件回执的原宿主适配器调用 `pump(host)`，一次最多交接一条。没有这种适配器就不要模拟。它不内建定时器；**进度只读请求不调用 `pump`**，也不因看到了完成提示就直接发送任务。下文列出等价的分步约束。

### 单步放行

下列是不同事件，不是可连续运行的脚本。每次调用形式为：

```sh
./ieh-queue0 "$ACTION" --queue "$Q" --key-file "$K" < "$META"
```

仅 `enqueue` 增加 `--message-file "$RAW"`，仅 `prepare` 增加 `--out "$HEAD_FILE"`。`META` 为当前这一步受控的元数据，状态变更后重新读取 `status`（`pending` 包含尚未完成的队首），逐项核对队列、版本和真实回执。**退出码为零不等于获准发送。**

| 操作 | 证据和效果 |
| --- | --- |
| `init` | 首次把此会话和父席绑定到当前正在做的前项 `predecessor`。已有队列复用，不为重启、故障或新消息另建队列。 |
| `enqueue` | 原消息一次入队。`message_sha256` 是原消息身份摘要，`raw_sha256` 是完整消息字节摘要，`parts` 逐项列 `start`、`end`、`name_sha256`。按 UTF-8 字节半开区间 `[start,end)` 切片，不能按字符、UTF-16 下标或规范化后的文本切。此时不联系 6。 |
| `complete` | 先核实完成的是**同一前项**。用 `work`、`attempt_id`（初始前项为 null）和完整有效的 `receipt` 确认整项完成，不能只凭“收到”、单席成功、进程结束、超时或闲置。 |
| `prepare` | 状态为 `ready`、队首存在、没有在途工作且宿主确认当前 6 可接手，才以当前 `head_id` 和 `host_idle: true` 申请。只认本次 `granted: true`，核对输出正文摘要和收件人，仅向这位 6 转达这一条原文一次。 |
| `observe` | 由宿主独立回读真实收件事实，绑定本次队首、尝试、正文摘要、当时的收件人和新工作。只有收到后进入 `running`，此时仍不能发下一条。等这一项再次通过 `complete`，才能处理后项。 |
| `rebind` | 仅经核实的显式重启后，确认旧实例已不能重复执行、新父身份正确且无上下文继承，再以签名见证换绑。保留原顺序及在途标识，不重新交付。 |

`waiting` 表示前项未过，`sending` 表示已有交接尝试，`running` 表示已收未完成。发送后掉线、回执未到、版本冲突或目标不匹配时一律先对原账。不把遗留文件当成新许可，不用改名、改顺序、重建队列或“再发一次”排障。宿主不能核实可接手、授权过期或发送工具不可用时，报告实际卡点，停止推进。

原始消息、原件和签名见证留在可信宿主，以下为调用时的字段约束：

- `init` 用 `target_sha256, parent_sha256, predecessor`；`enqueue` 用 `target_sha256, message_sha256, raw_sha256, parts`。`predecessor` 和 `work` 均为 `{kind, id, project_id, epoch}`，类型为 `goal` 或 `task`。切片须按文本顺序、不重叠、非空，重入原消息用同一身份和同一分段。
- 除以上两项和只读状态外，每项签名前都含 `target_sha256, parent_sha256, queue_id, revision, observed_at_ms, evidence_sha256`，使用当前队列版本、两分钟内且未使用的真实证据。按上表增加专属字段。`observe` 增加 `head_id, attempt_id, content_sha256, recipient_sha256, work, status`，只认 `RECEIVED`；收件人绑定到最初授权时的父实例，不能换成重启后的名字。新 Goal 的 ID 必须匹配这一条原文字节的摘要。
- 重启后仅用已核新父摘要 `new_parent_sha256` 与 `previous_fenced: true, context_inherited: false` 做 `rebind`。同一 Goal 确认续接且代次已递增，才按 `refresh-epoch` 用原 `work`、`new_epoch`、`continuation_verified: true` 更新，不能用它修改目标身份或跳过完成核验。
- 原交接结果未知，**不重发**。只有原发送端已停止、权威来源明确证实从未送达且另获重试许可时，才能调用 `confirm-absent`。除共用字段外还要核原 `head_id, attempt_id, content_sha256, recipient_sha256`，且 `writer_stopped, authoritative_absence, retry_authorized` 必须都为真。返回待交接也不准复用旧许可。

Goal 完成看原目标的 `reconcile`，须项目与目标匹配、`goal_status: ACCEPTED`、验收代次为原工作代次加一、`pending_seats` 为空且 `accepted_evidence_verified: true`。优先用 `ieh_queue0.goal_completion(work, report)` 从授权端新鲜、完整的只读证据提取回执与时戳摘要，不能向工位追问。非 Goal 任务须有 `task_id, project_id, task_epoch, status, terminal_verified`，前三项与当前工作一致、状态为 `COMPLETED` 且终态已核实。暂停、取消、失败、待批、单席 `MET` 或只通过接入验证都不是整项验收。队列不代替计划审批，不扩大对外发布或付费权限。无新授权不能自行跳过项目。

<a id="restart"></a>

## 3. 显式重启所有工位：换会话，不换目标

**异常 6 不使用本节的换班或重启。** 正常工作仍由原 6 根据 1–5 各自的结构化回执独立复核、签发、审计；子席之间不得直传或互派。原 6 确实无法安全继续时，只向 0 留故障审计、原 Goal/项目/代次和最后可信检查点的引用，不附凭证、工单正文或子席任务。0 仍不成为派工者：仅当可信宿主独立证明旧执行已退出或对同一操作建立不可重放栅栏、当前原授权仍有效，且有能精确对账的受支持原会话续接入口时，才可续回同一 6。旧实例是否退出不明、授权不清或入口无精确能力时，只查原账并报告阻塞。不要启动新 Goal、创建整组六席或重启电脑作为替代。当前外置没有这个原生单席续接入口；上文的本机 watcher 恢复只在同一个已登记、仍在线的 supervisor 内有效。

**只认本人明确请求，并先满足用户附带的条件。** “断线重连”“查一下”“重启会怎样”不授权。核对原环境、连接、父子身份、各席实际模型与思考档位、原项目、目标和授权；查未决操作与队列，阻止旧实例重复执行。没有证据就停，不能因重启清掉旧回执、跳过待批步骤、偷偷降档或挪用其他会话。

**先核对工作目录。** 只支持标准 `ieh-connected-goal` 布局：任务目录在原连接与新连接共同父目录的 `work/<原 goal_id>` 下，至多一个可安全交接的活动 Goal。各 `workers/<席号>/` 目录只存本席当前及历史标准 `grant`、`grant.<连接 ID>` 和对应的 `.claim`、`.claim.lock`。结果文件（如 `result.json`）放在这些目录之外的独立私有位置。不使用自定义 `--claim-file`；目录外的自定义票据无法自动核清。遇到未知文件、未决 `prepared` 票、已尝试的操作或暂停记录时，先保全原记录并核对，不擅删、不重派、不自动恢复。

1. **只读检查。** `W` 为已核实的原连接工作区；`CID` 为原连接 ID；`R` 为本人这次明确重启事件的原消息标识摘要（64 位小写十六进制）。同次中断重入用同一请求，不生成新标识。

   ```sh
   ./ieh-restart status --workspace "$W"
   ```

2. **准备。** 原 6 或获授权的操作端核实用户请求后，才能运行：

   ```sh
   ./ieh-restart prepare --workspace "$W" --connection-id "$CID" --request-id "$R" --owner-confirmed
   ```

   `--owner-confirmed` 是已核实事实的声明，不是工具替用户做决定。按原计划和它返回的新工作区处理，保留旧绑定，不在旧目录替换人员。遇到 `CLAIMED`、`STARTED` 或 `PAUSED`，先等安全交接或对原账，不能擅自取消、恢复或改状态来绕过。准备成功不意味着新实例已创建。

3. **逐席申请，宿主真实创建。** `W` 始终用准备时的原目录；`NEXT` 取准备结果的 `next_workspace`。0 号先对原计划中的 6 号申请一次：

   ```sh
   ./ieh-restart launch --workspace "$W" --request-id "$R" --seat 6 --caller root
   ```

   只有这次返回 `granted: true`，0 才可以调用宿主的创建工具一次，**只建新 6**。核实宿主实际返回的 `NEW6` 和准备记录的 `session` 一致。然后由**新 6 本人**独立登记自己：

   ```sh
   ./ieh-connect parent --workspace "$NEXT" --agent "$NEW6"
   ```

   新 6 确认父席登记完成后，才对直属 1–5 依次办下面这一步。每次 `N` 是计划中一个确切席号：

   ```sh
   ./ieh-restart launch --workspace "$W" --request-id "$R" --seat "$N" --caller "$NEW6"
   ```

   每席只凭本次 `granted: true` 由新 6 创建对应子席一次。六席都显式指定 `fork_turns=none`，逐席匹配原模型和原思考档位。`launch` **不代建会话**。重复调用、无授权、返回丢失或创建结果不明时，先查宿主原记录，不二次创建，不用跟进旧会话代替。

   只提供经核实的必要任务范围和接续依据，不粘贴旧聊天、内部推理、密钥或不相关材料。若当前权限、席位或档位不足，保留原账并报告阻碍，不能伪造“清空上下文”。

4. **验新席，再交接。** 在 `NEXT` 按接入手册第 3–4 节，由新 6 登记每位真实直属子席、各席独立 `join`、新 6 最终 `verify`。提交前必须已在新目录独立核实 `external_verified`、`external_verified_count: 6`、`accepted_evidence_verified: true` 和实际父子关系。此处不能把第 3 节的初次安装目录当成 `NEXT`。

   核实 `next_workspace`、`next_connection_id` 和 `seats`。名单顺序固定为 `[6,1,2,3,4,5]`，每席 `seat, session, task_name, role, parent, model, reasoning_effort, fork_turns` 必须与准备记录和宿主实况一致。6 的 `parent` 是 `root`，1–5 的是新 6 的 `session`，`fork_turns` 均为字符串 `none`。真实证据齐全后生成私有 `0600` JSON 文件 `FILE`：字段为 `schema`（`ieh.restart-host/v1`）、`request_id`（原 `R`）、`connection_id`（`next_connection_id`）和 `seats`。原列表只逐项加 `started: true` 与各自不同且非零的 `host_receipt_sha256`，不能把计划本身当作回执。仍用原 `W` 提交：

   ```sh
   ./ieh-restart commit --workspace "$W" --request-id "$R" --receipts "$FILE"
   ./ieh-restart status --workspace "$W"
   ```

5. **分别回读。** 提交期间如状态有变，先回读原操作，不能强换。若仅因旧检查点变化而被拒、仍为 `prepared`，原操作端先确认同一请求仍有效、项目、目标和规则未变、没有未决风险、历史完结项一致，才可用 `./ieh-restart refresh --workspace "$W" --request-id "$R" --owner-confirmed` 重新核对检查点。此操作不重置任何创建许可，也不能解决暂停、取消或在途冲突。

   确认 `committed` 后用 `next_workspace` 作为接续入口。同一版本的安装复检会用 `workspace_suffix` 指向当前代，首次教学的 `installation_id` 不变；也可用 `./ieh-restart locate --workspace "$PREFIX/connection"` 核对后缀。旧席的 `external_verified` 只是历史接入记录；`restart_state: retired` 不能派新任务。交接未完先核原记录，绝不退回旧目录继续新工作。首次旧授权路径为 `parent/key`、`workers/<席号>/grant`；接续同一活动目标只用 `parent/key.<新 connection_id>`、`workers/<席号>/grant.<新 connection_id>`，旧路径永不重定向。父授权仅交新 6，各工位仅取本席授权，不在用户消息中输出凭据。逐项检查新实例是否接通、原目标是否仍在原模式、原队列是否安全换绑。未完成的原目标仅从确认可接续处继续；已完成的不重做，暂停的仍暂停，结果不明的只对账。`commit` 不是模型调用或开工证明。不得复用旧实例的身份或凭据，不能为接续新开同名目标。若任一步不确定，只报告已验证部分和未决原因。

重启默认保留原目标和队列。只有用户**明确要求取消并指定那个目标**，才能另走有权限的取消流程并核验结果。停止汇报、关闭看板、清空聊天上下文都不等于取消。
