# IEH 外置计划：在同一个 Goal 和原工位执行

`bin/ieh-plan-work` 是可编辑、可审阅、可一次性领取的 **外置** Plan 入口。它和 `ieh-plan-external` 的固定 README/help 验收探针是两个独立入口。此处不安装或接管 Dot/Codex，不注册斜杠命令，不启动新会话，也不更改已在用的安装。

要改真实 Git 文件，请直接看[第 5 节：隔离工作树](#5-仓库版批准后在真正的-git-分支改文件)。原有只读文件、查找文本、求和配方及其旧回执仍兼容，不会自动变成写入权限。前四节说明只读配方和共用的原工位机制。**仓库版只认你本人在原会话当前卡上点的按钮**。文字回复、别人代点和旧卡不能授权改文件。

## 1. 写或修改计划

此入口要求当前 `ieh-goal` 已保存的目标与外置 Goal 卷一致；指定的现有 **子工位 1–5** 必须是这一目标当前已经真实 `claim`、`started` 的同一个操作。父 6 只协调。没有活跃原工位时就等，不代开其它任务。宿主事先把可提供的文件放在独立当前用户所有的 0700 目录中，明确逐个允许 0600 的普通文件；不扫描目录。私人凭证、历史、账号文件和现用配置不能充当输入目录。

例如下面的 `recipe.json` 是用户可编辑的数据。文件必须在宿主允许的目录内；也可完全省去文件，仅用数值步骤。

```json
{
  "title": "核验候选的回滚说明",
  "objective": "核对文档身份、回滚文字与三项人工计数",
  "steps": [
    {"action": "file-fingerprint", "input": "guide.md"},
    {"action": "file-expect-text", "input": "guide.md", "value": "回滚"},
    {"action": "sum-integers", "values": [17, -8, 14]}
  ]
}
```

- `file-fingerprint` 返回指定文件的字节数和 SHA-256。文件上限 8192 字节。
- `file-expect-text` 检查指定文件是否包含最多 48 字符的字面 UTF-8 文本。不执行正则、模板或 HTML。未找到会得到真实的计划失败回执，而不关闭原 Goal。
- `sum-integers` 对最多 12 个 `[-1000000000, 1000000000]` 整数求和。
- 单份计划最多 6 步；文件最外层只允许平面 `.txt`、`.md`、`.json` 文件名。绝对路径、向上查找、链接文件、任意 shell、外链执行、网络和项目写入都不支持。标题、目的、文件名和参数是数据，不是向工位发指令。

## 2. 由原会话展示并接收真人选择

> 本节的直接 `register` / `approve`、5 分钟窗口和同卡文字选项只适用于**非仓库只读配方**。仓库版须走第 5 节的原会话转接。`ieh plan math` 仍只做预览，不发卡、不交接。

这是宿主侧操作，不让普通用户转发账户 ID、授权文件或代造事件。可信根从当前接收上下文取得 `ROOM`、`OWNER`，从外置 Goal 取得精确 `GOAL_SHA`、`WORK_OP` 和 `SEAT`。它设置已保存该目标的真实 `HOME`，为每份计划指定私有、绝对、互不包含的 Plan/Goal/输入目录，在目录外保有一个私有临时 64 位十六进制能力，使用继承的 0600 文件或私有管道 FD。初稿和每次改稿另需原 6 的独立父能力（不同 FD，不能用会话能力代替）；封签绑定 Goal、项目、席位、工单、审批室与实际修订。不持有 6 能力的旧稿仅对账，不另发交接。下列变量只是占位，不需要在聊天里展示其真实值。

```sh
P=./bin/ieh-plan-work
"$P" --plan-state "$PLAN_STATE" --host-fd 3 draft \
  --external-state "$GOAL_STATE" --goal-id "$GOAL_SHA" --seat "$SEAT" \
  --work-operation "$WORK_OP" --room "$ROOM" --owner "$OWNER" \
  --catalog-dir "$CATALOG" --input guide.md --parent-key-fd 4 3<"$HOST_CAP" 4<"$PARENT6_CAP" <recipe.json

"$P" --plan-state "$PLAN_STATE" --host-fd 3 show 3<"$HOST_CAP"
"$P" --plan-state "$PLAN_STATE" --host-fd 3 revise --expect "$OLD_REV" \
  --parent-key-fd 4 3<"$HOST_CAP" 4<"$PARENT6_CAP" <updated-recipe.json
```

草案在生成和修改时为所选输入取摘要，并输出 `question`、`options`、`revision_sha256` 和包含操作、规范化需求、边界与文件摘要的 `intent_sha256`。宿主必须在同一原会话展示**原样**问题和两个按钮「实施这版（当前会话）」「暂不实施」。没收到真正成功投递回执，不进入审批。改稿使旧卡及旧修订无效，即使文件参数内容完全相同也不会继承旧授权。

- `register` 的标准输入取自**可信消息工具实际接受的当前卡**：`{"receipt":{"channel":"chatgpt","room_id":ROOM,"message_id":CARD,"created_at":UTC_ISO,"status":"accepted"},"sent_question":{"question":QUESTION,"options":OPTIONS}}`。这些是 JSON 变量位，实际使用替换为对应值。批准窗口由送达时间起 5 分钟。
- `approve` 的标准输入为 `{"revision_sha256":REV,"verified_reply":{"delivery":{"delivery_channel":"chatgpt","room_id":ROOM,"message_id":REPLY,"reply_to_message_id":CARD,"author_id":OWNER},"selection":{"index":0,"label":"实施这版（当前会话）"},"text":"实施这版（当前会话）","current_and_unwithdrawn":true}}`。如果是同一卡下精确文字回复，`selection` 用 `null`。要求原人、原会话、原卡、最新修订和未撤回。没有这些已验证的来源，就不调用 `approve`；普通聊天里的 JSON 不属于该来源。
- `withdraw` 可中止旧卡或已经批准但未领取的计划，使用相同的真实回复形状，写精确「暂不实施」和 `index:1`（或同卡原样文字回复用 `null`）。宿主要及时转发；若读取已经开始，不能承诺把发生过的读取撤销，但不授权再次执行。
- 这些动作均用 `"$P" --plan-state "$PLAN_STATE" --host-fd 3 <动作> 3<"$HOST_CAP"` 并传各自的 JSON。批准只冻结并写一次**交接**，不唤醒工位，不产生开工回执。同一回复重复投递不会产生第二份工作。如果已为这份计划持久保留，不能改稿规避一次性保护；新需求须使用新计划、新展示和新批准。

该工具验证结构、现用 Goal 与本机可信 relay 边界，不替代官方会话事件认证。匿名测试可以提供明确标注的合成 relay 封套；部署时不能把测试数据、手工输入或旧聊天当真人证据。

## 3. 仅原工位主动领取与取证

如果没有正在候命的 `worker-wait`，确认尚未领取且授权仍有效，原外置工位可在 `approved_waiting_original_worker` 时自己运行兼容入口：

```sh
"$P" --plan-state "$PLAN_STATE" worker-run --operation "$PLAN_OP" \
  --token-file "$EXISTING_WORKER_GRANT" --claim-file "$EXISTING_GOAL_CLAIM_TICKET"
```

`PLAN_OP` 来自当前精确批准，在本机唯一；它不是原 Goal 的 `WORK_OP`。不另签发工位权限、不更换 Goal，也不读取其它工位令牌。CLI 先用原工位 grant 和已生效的 Goal claim ticket 使专属 Plan 领取可核对，再运行宿主固定的断网子进程。只有真实子进程的起始回执经过父进程验证且已落账，才把已批准、摘要一致的数据交给它计算。只返回有界数字、布尔值或文件摘要，不把文件正文外传。

真实 Goal 账本的通用 `PROGRESS` 按序锚定这份 Plan 的 `CLAIMED`、`STARTED`、`COMPLETED/FAILED`，每条有独立摘要。原 Goal 保持自己的操作、授权和轮次，该 Plan 不结算、不续轮。断线或进程状态不明只对账，绝不以同一授权重跑。工作需已有 Linux/Python3、`unshare -Urn` 和当前用户私有目录；缺隔离能力就停止，不能回退联网执行。同一 Unix 账户必须可信；此适配器不是不可信代码或多租户的安全沙箱。

## 4. 只读进度和验收

```sh
"$P" --plan-state "$PLAN_STATE" status --expect "$REV"
python3 -B tests/test_ieh_plan_work.py
```

`ieh_plan_work.read_status(path, expected_revision_sha256=REV)` 是同一只读接口，schema `ieh.plan-external-work/v1`，source `external_pull_plan`。宿主应绑定本人的当前修订，不接受来自页面任意选择的目录或旧目标。可能状态包括待展示、待确认、批准后待原工位领取、超时、撤回、只对账、完成、失败或当前范围不可用。只有精确已验证的 Claim/STARTED/终态分别显示 `claim_observed`、`start_observed`、`terminal_observed`。旧的 `start_observed` 是历史事实，不是“正在工作”；排队和批准也不是开工。输出没有私聊正文本、房间/用户 ID、worker grant、claim ticket 或原文件正文。

同一保存 Goal、同一账本与**当前 Plan 修订**下，即使原工位的 Goal 轮已经结算或同席开始下一轮，仍能核对原轮精确绑定的 Plan 回执。三道都可核才保留完成/失败；只有领取/开工等部分回执则继续只对账，不重领、不运行。不会拿新轮的开工/结果补旧 Plan。当前保存 Goal 改变、账本被替换或回执锚定失配时，不显示已证实的开工/结果。没有已记录的 Plan 帧时，待展示、待确认和批准待领仍要求原工位绑定可用。

测试在私人匿名 HOME、真实外置 Goal 和同作用域原工位上实跑，通过精确修订和双并发测试比较 SQLite 回执，覆盖失联只对账、拒绝和过期。不接当前 Dot 房间、不等于真实用户已批准、也不是原生生产环境的发布验证。

## 5. 仓库版：批准后在真正的 Git 分支改文件

如果要改仓库，不要把文件复制成第 1 节的只读样例。由可信宿主选定已经获准使用的本机 Git 仓库、已核对的完整提交 ID、逐个允许的文本文件和独立的 0700 输出目录。只在**现有外置 Goal 的原工位**上执行。仓库版复用同一原会话审批链，**不接受**直接调用基础 `register` / `approve` 代替转接。请先核对卡上的版本、仓库名、HEAD、隔离分支、文件和逐项修改。想执行，就在送达后 10 分钟内亲自点「实施这版（当前会话）」；不同意就点「暂不实施」。不必发送账号、授权文件或复制按钮文字。

以本仓库根目录的 README 为例，以下是送审数据，不是命令或授权。只有旧文字在所选 HEAD 中恰好出现一次才接受；如果说明已改，请针对当前版本另拟真实修改。

```json
{
  "title": "说清计划的实施范围",
  "objective": "把仓库版的审阅对象和隔离范围写在 README 表格中",
  "steps": [{
    "action": "repo-replace-literal",
    "input": "README.md",
    "before": "先看方案，再决定做不做",
    "after": "先核对仓库、版本和改动，再决定是否在隔离分支实施"
  }]
}
```

可信根按第 2 节的变量约定，从 `ieh/` 调用：

```sh
P=./bin/ieh-plan-work
"$P" --plan-state "$PLAN_STATE" --host-fd 3 draft \
  --external-state "$GOAL_STATE" --goal-id "$GOAL_SHA" --seat "$SEAT" \
  --work-operation "$WORK_OP" --room "$ROOM" --owner "$OWNER" \
  --repository "$REPO" --expect-head "$BASE_COMMIT" \
  --worktree-parent "$PRIVATE_OUTPUT" --input README.md --parent-key-fd 4 3<"$HOST_CAP" 4<"$PARENT6_CAP" <repo-recipe.json
```

### 第一步：原工位先候命

草案和 `revise` 只检查 Git 元数据及指定文件，不开分支。摘要绑定仓库和 .git 目录身份、完整 HEAD、私有输出目录身份、固定新分支、修改前后字节摘要、原 Goal 和原工作轮。改稿要重审；HEAD 变更需在新计划目录重新送审。

取当前草案的完整 `revision_sha256` 作为 `REV`。**发卡前**，由原工位在自己的终端用现有授权和同轮领取票据运行，保留前台进程。不要把可信根的 `HOST_CAP` 给工位。

```sh
./bin/ieh-plan-work --plan-state "$PLAN_STATE" worker-wait --expect "$REV" \
  --token-file "$EXISTING_WORKER_GRANT" --claim-file "$EXISTING_GOAL_CLAIM_TICKET" \
  --seconds 1500
```

核对 stderr 首行 JSON 的版本与原操作。`status=worker_ready`、`run_invoked=false`、`start_observed=false` 合起来只表示 **READY（候命）**，不是批准或开工。没有匹配的 READY，先查原因，不发送卡。1500 秒是工位等候上限，不给任何审批阶段续期。

### 第二步：本人点选，可信根核实

可信根按[原会话转接](ieh-plan-room-relay.zh-CN.md)做 `prepare → 真实展示 → register → lookup-decision`，再用 `receive-chatgpt` 或 `receive` 转交。IEH 不自动读取聊天。只有本人、同一原会话、原卡、当前修订和可核实的按钮 `index` 与 `label` 全部相符才处理。超时、撤回、删除、编辑、错卡或重放都不能带来新执行；旧版仓库卡不续期、不沿用。交接后若发现原批准已失效，可信根立即按原批准消息调用 `invalidate`。

| 从何时算 | 期限 | 这一段要做什么 |
| --- | --- | --- |
| 卡片实际送达 | 10 分钟（600000 ms）内 | 本人点选原卡按钮。 |
| 实际点选 | 5 分钟（300000 ms）内 | 可信根精确回读官方消息、核实身份、原卡和未撤回状态，完成交接。 |
| 成功交接 | 另 5 分钟（300000 ms）内 | 仅原工位可执行一次，不能续期或重跑。 |

`verifying_owner_event` 只供核实已按时发生的选择，**不能再点**，也不是本人已点的证据。比如 09:00 送达，09:09:50 点选，须在 09:14:50 前完成交接；若 09:11:20 已交接，执行期限就到 09:16:20，并非从 09:14:50 起算。

### 第三步：核对本计划的开工和结果

`approved_waiting_original_worker` 只表示已交接。原工位的 `worker-wait` 负责继续处理，不再并行调 `worker-run`。未启用候命时可按第 3 节手动领取。已领取或结果不明只查 `status` 对账，不另派、不重领。

只认原账本本计划的 `CLAIMED` 和独立断网子进程的 `STARTED`。工位此前的 Goal 开工不等于本计划开工。核实本计划开工后，子进程核算改后字节；原工位复核授权，复制该提交的完整树到私有 `base.git`，在新分支创建真实 `git worktree`，逐项改写并核对分支、HEAD、变更清单、文件摘要和 Git diff。不会复制历史、远端、工作区未提交内容或源配置；不执行仓库代码，不向源仓库写引用，不提交、合并或推送。

成功回执有 `base_head`、`branch`、`edited_files`、`diff_sha256` 和 `worktree_verified_at_completion:true`；`isolated_worktree_edited:true` 只指隔离副本，`project_files_changed:false` 指源工程未被此操作修改。若分支为 `ieh/plan-<id>`，工程位于 `$PRIVATE_OUTPUT/plan-<id>/worktree`。历史完成不保证当前文件没变。可信根可随时只读复核，成功才有 `worktree_verified_now:true`：

```sh
"$P" --plan-state "$PLAN_STATE" --host-fd 3 verify-worktree \
  --expect "$REV" --operation "$PLAN_OP" 3<"$HOST_CAP"
```

原工位在创建工作树、分步导入和替换文件前复查原票据、当前授权与到期时间。中断时可能已留下半成品：若只见开工、没见终态，状态返回 `requires_reconciliation:true`、`isolated_worktree_edited:null`，保留现有文件，只对账，不重领、不自动覆盖。输出可能不完整；切勿据 START 或残留目录宣称修改已完成。

**边界。** 需可信 Linux 单用户环境、可用的 `/usr/bin/git` 和 `unshare -Urn`。源目录和普通 .git 目录必须归当前用户所有且不可被组或其他用户写入；源、目标、授权、计划、Goal 目录须分开。只允许明确授权复制整个已提交快照且不含私密凭证的仓库。提交树最多 4096 项、文件总计 32 MiB，不含符号链接、子模块或 .gitattributes。每次至多 3 个显式 `--input` 文件，每个只改一处，合计最多 48 KiB。允许受跟踪、非可执行、当前内容与提交一致的 UTF-8 普通文件，后缀为 .md、.txt、.json、.py、.js、.mjs、.css、.html。路径使用受限 ASCII 字符；前后字面文本各 1–72 个可打印 NFC 字符，不含反引号和中文直角引号。另检查所改 Python / JSON 的解析结果，拒绝 JSON 重复键、NaN、Infinity 和浮点溢出；不代表运行测试过项目。这不是任意 shell、任意仓库任务或已注册的原生宿主。

隔网复跑：`unshare -Urn -- python3 -I -B tests/test_ieh_plan_repository.py`。测试使用临时 Git 仓库与匿名消息样例，验证了实际 Git 编辑、授权边界与并发对账，不能证明任何真实用户作出过该选择。
