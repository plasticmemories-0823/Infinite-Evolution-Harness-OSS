# 外置 Plan：原会话转接说明

**改仓库时，你只需审阅当前卡，在送达后 10 分钟内亲自点「实施这版（当前会话）」或「暂不实施」。** 要用原会话里的原卡。复制按钮文字、发 JSON、转述、代点、截图和表情都不能批准。没有可核实的按钮事件就停下，不拿文字补证。

`bin/ieh-plan-room-relay` 只在本机验证并转交事件，不发送卡片、不自动读取聊天、不叫醒工位，也不是原生 Dot/Codex 宿主。下文的**可信根**指能在用户授权范围内核实官方投递、本人身份、原卡和撤回状态的调用方。它必须看到真实证据；不让用户手抄身份、工位操作或凭证。

| 新版仓库卡 | 从这一刻开始 | 期限 |
| --- | --- | --- |
| 本人点选 | 官方接受送达卡片 | 10 分钟（600000 ms）内 |
| 精确回读并完成交接 | 本人实际点选时间，不是根读到的时间 | 5 分钟（300000 ms）内 |
| 原工位只执行一次 | 成功交接时间 | 另 5 分钟（300000 ms）内 |

三个时限分别计算。`verifying_owner_event` 只等待核实在首段期限内已作出的选择，不说明有人点过，也不允许补点。超时、错卡、错人、错会话、错版本或重放一律不能发起新执行。旧版仓库卡不续期、不用于新执行；要再审，须重新制作并展示新版卡。已领取或结果不明先只对账。

**非仓库例外**：原只读配方仍沿用原 5 分钟窗口，并允许本人在同一卡下精确回复原文（归一后 `selection:null`）。该例外不适用于仓库。`ieh plan math` 仍只预览，不走审批。

## 准备和证实卡片展示

先按[外置计划第 5 节](ieh-plan-work.zh-CN.md#5-仓库版批准后在真正的-git-分支改文件)起草仓库计划。发卡前，原工位用 `worker-wait --expect "$REV"` 和自己的现有票据候命。核对 stderr 首行 JSON 的修订和原操作；`status=worker_ready`、`run_invoked=false`、`start_observed=false` 只表示 READY，不是 STARTED。

可信宿主有同一用户原私聊的已核身份、Plan 私有目录和现有短期能力 FD。每步传当前完整修订 SHA-256 和唯一私有目录，不能从聊天文本选择 Plan 路径或旧修订。所有控制命令由该宿主调用：

```sh
./bin/ieh-plan-room-relay --plan-state "$PLAN_STATE" --expect "$REV" \
  --host-fd 3 prepare 3<"$HOST_CAP" <verified-room.json
```

`prepare` 输入 `{channel:"chatgpt",room_id,owner_id,direct_owner_room:true}`，来自可信的原会话接收上下文，不是普通消息。它只会为当前修订保留一份展示编号，返回 `question_args`（原房间、完整题目、选项）和 `presentation_sha256`。此时状态是 `prepared_not_displayed`，不算展示。只有用户要求且宿主能使用真实的原会话消息工具时，才在本工具之外发送这份原题。这里未调用真实发送工具；`question_args` 是逐字段交接值，宿主应按自己实际可用工具的输入 Schema 传递。

`register` 需要三项：原 `presentation_sha256`、确实传给消息工具的原样 `submitted_question`（`question_args`），以及宿主核实为**实际接受送达**的 `receipt:{channel:"chatgpt",room_id,message_id,created_at,status:"accepted"}`。不要把超时、不确定、被拒、模拟结果或用户声称“已经发了”转换成 accepted。缺少精确成功回执时只能说「送达未证实」，先对账，不自动重发。新修订须另行展示。内部先校验和绑定正确卡，再保存 ACK 和当前会话转接封签。同一卡同内容成功回执可幂等补记，旧卡无法占据新版。补记不重置任何时限。

如真实当前卡的官方上下文还能核实同一卡的 **canonical reply reference**，`register` 可同时带
`verified_card_context:{accepted_card_message_id,canonical_reply_reference}`。它必须来自当前已接受卡的可信上下文（或精确核对的同一张卡），不能用裸 `message_id` 猜，也不能等到批准来件才拿来件的父引用反推。程序将引用摘要绑定到当前展示和卡片，只存 SHA-256。走 `receive-chatgpt` 的仓库卡必须在发送登记时完成这项可信映射，已绑定的映射不可被换掉。缺映射时，只有可信根能独立核实原卡和真实按钮事件才可用 `receive`。

## 核对当前来件并处理明确选择

只在有可信的**当下**来件引用时，调用 `lookup-decision`，输入 `{delivery_channel:"chatgpt",room_id,message_id}`。输出的 `read_args` 固定查询一个确切消息：`room_id`、该 `message_id`、`before:0` 和 `after:0`。与可用 `user_message_read.read_messages` 的精确查询参数一致，但本地工具不会代查。不查最近一条、不搜索历史、不读邻接消息、不跨房间。由实际可信根按聊天工具权限调用，验证返回内容后构建下述最小事实；不能把一段普通聊天 JSON 当事实。

### 路径 A：`receive` 接受已核实的完整按钮事件

```text
receive 输入（结构示意，不能拿示例充当真人事件）
{
  "delivery": 当前可信来件的三个字段,
  "lookup_sha256": lookup-decision 返回摘要,
  "observed": {
    "before": [], "after": [], "partial": false,
    "message": {
      "channel": "chatgpt",
      "room_id": 已核原房间, "message_id": 已核当前来件,
      "author_id": 已核同一真实所有者,
      "reply_to_message_id": 已核原审批卡,
      "created_at": 选项实际送达的带时区时间,
      "text": "实施这版（当前会话）",
      "selection": {"index": 0, "label": "实施这版（当前会话）"},
      "unchanged_and_visible": true
    }
  },
  "current_and_unwithdrawn": true
}
```

仓库卡的 `observed.message.selection` 必须同时有真实按钮整数 `index` 和精确 `label`，`text` 与所选标签完全相同。批准是 `0` 和「实施这版（当前会话）」，拒绝是 `1` 和「暂不实施」。不得根据文字推测索引、从收到的回复反推原卡，或用读取时间代替 `created_at`。

### 路径 B：`receive-chatgpt` 接受精确回读结果

已在发送时核实 canonical 映射时，可直接转交：

```text
{delivery,lookup_sha256,read_result,verified_context:{unchanged_and_visible:true,current_and_unwithdrawn:true}}
```

`read_result` 原样取自官方精确回读的数据对象，含 `room_id,message,before,after,partial`。核对 `message` 内的 `channel,author,author_id,message_id,sent_at`；`reply_to_id` 必须等于此前绑定的 canonical 原卡引用，`deleted_at` 必须为 `null`。仓库卡的 `read_result.message.selection` 要用官方返回的**整数** `0` 或 `1`，`content` 必须与对应选项原文一致。与路径 A 的对象不同；缺整数索引、只有同卡文字或无法确认是否已编辑，都不能补填字段或转成另一条路径放行。

两条路径的 `unchanged_and_visible` 和 `current_and_unwithdrawn` 都须由可信根分别核实为 `true`，不是官方工具保证提供的字段。不能因为没看到撤回、只见已读或字段缺失就默认未撤。身份、父引用、时间、完整性、可见性或未撤回状态无法确认时，保留未核实，不说用户拒绝，也不交接。

### 交接和失效

`register`、`lookup-decision`、`receive`、`receive-chatgpt` 和 `invalidate` 使用与 `prepare` 相同的 `--plan-state`、`--expect`、`--host-fd`，各自从标准输入取对应数据。两条接收路径择一，不重复投递。只有成功交接才进入 `approved_waiting_original_worker`。此时只由原工位的候命进程继续；未用候命且确认未领、授权有效时，原工位也可使用 `ieh-plan-work worker-run`。不要同时运行两个领取命令。

如果交接后可信根确认**原批准消息**被删除、撤回、编辑或取代，立即将对应事实传给 `invalidate`：

```text
{delivery: 原批准消息的来件引用, lookup_sha256: 原批准消息的查询摘要, reason: 已核实的失效原因}
```

`reason` 分别是 `deleted`、`withdrawn`、`edited`、`superseded`。不是新消息的引用，也不拿卡片 ID 代替批准消息 ID。失效不是撤销已发生的修改；已经开工或已领取但结果不明时只对账，禁止重放、补发或换工位重试。

## 独立状态，不扰动任何工位

```sh
./bin/ieh-plan-room-relay --plan-state "$PLAN_STATE" --expect "$REV" status
```

| 阶段 | 可以确认的事实 |
| --- | --- |
| `not_prepared` / `prepared_not_displayed` | 尚无已核实的送达。 |
| `displayed_waiting_owner` | 已展示，等待本人。 |
| `verifying_owner_event` | 点选期已结束，仅核实按时作出的选择。 |
| `approved_waiting_original_worker` | 已交接，不证明已领或已开工。 |
| `claimed_start_unconfirmed` | 已领，尚无可核实的 Plan 开工回执。只对账。 |
| `started_terminal_unconfirmed` | 已核实 Plan 开工，终态不明。只对账。 |
| `expired` / `withdrawn` | 已超时或撤回，不可继续执行。 |
| `reconcile_only` | 证据不全，只按原操作对账。 |
| `completed` / `failed` | 已核实本次结果，不表示仍在线。 |

缺精确展示封签、主动撤回、过期或范围不匹配不算开工。批准标志反映当前 Plan 已持久的交接，不是独立的官方真实性证明；不能用基础手工入口代替原会话的真人核验。旧或缺结果只对账，不重发旧卡、不重领。Plan 的 `STARTED` 只能从原工位同操作已验证 Plan 回执得到，不能从该工位之前的 Goal STARTED 推出，也不代表工位现在在线。这个状态没有用户、房间、消息正文或凭证。平时问 “0 做的怎么样了” 仍走原只读 Chat0，与转接无关。

当外置 Goal 原轮已结束或同席续到新一轮，此入口仍可在同一保存 Goal 和原账本中核对当前 Plan 修订**原轮已发生**的精确回执。已完成不表示工位仍在线；缺开工或终态仍只对账。新轮回执不能填入旧 Plan，也不能重复接受旧决定或消耗旧工位票据。换保存 Goal、换账本或证据不匹配就不回显原开工或终态。这是只读 CLI 的记录可见性，不授予执行权限。

## 验证边界

`python3 -B -W error::ResourceWarning tests/test_ieh_plan_room_relay.py` 在临时匿名 Goal 上使用实际 CLI、真实外置 grant/claim 和断网本地进程；测试用的会话身份、发送接受和回复本身明确是匿名转接样例。不能据此说真实账号收到审批卡或用户点了批准。只有同一修订的真实送达回执、官方本人按钮事件、核验交接和原工位的 Plan `STARTED` 都能对应，才可报告「真人点批准 → 原工位开工」。匿名样例和本机帮助不提供这项证明。
