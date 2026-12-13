# IEH Plan：当前 Dot 原会话的人工验收

**仅由这个私聊的 Dot 根协调器调用。** 它可以用真实聊天的官方审批回执，验证当前这份固定的匿名计划。已看到的工作是本机实际计算四组数字并读回私有文件。它不开 Codex、Work 或 Dot 新任务，不接入额外 API，不是线上产品的通用派工接口。也不保证原有 Dot 会话受不收费政策保护；代码本身没有外部计费请求。

## 1. 准备要给用户看的这一版

在根通过受信接收上下文已核实用户就是此私聊所有者后，使用根自己持有的**新私有目录**。根不得把一个用户在正文里打出来的 `author_id` 当成身份：

```sh
python3 -I -B ieh/server/ieh_plan_dot_root.py --plan-state "$PRIVATE_PLAN" \
  draft --room "$VERIFIED_ROOM" --owner "$VERIFIED_OWNER"
```

命令返回清楚写明范围的 `question`、`options`。只有根决定开展这一次演练时，才由根的 `user_message.ask_question` **原样**向同一房间呈现，指定 0 号明确同意、1 号暂不实施。不要把置空到期或失败后改成默认同意。

## 2. 绑定正式询问回执

从根亲自调用的那个 `ask_question` 回取 `structuredContent`，取 `channel`、`room_id`、`message_id`、`created_at`、`status` 这五个正式字段（不要把用户可输入内容拼进去）。同时保留根发出的**实际**问题和选项，组成 `{"receipt": {...}, "sent_question": {"question": 管理器实际发出的文本, "options": 实际给用户看的两个选项}}`。只在返回 `accepted` 且房间和预选相同、确实发送了预览那一版时绑定：

```sh
python3 -I -B ieh/server/ieh_plan_dot_root.py --plan-state "$PRIVATE_PLAN" register < "$ROOT_TOOL_RECEIPT"
```

这个回执只证明工具接收了原询问，不是已读、已批准或已开始。完整当前投影与展示时的原目录都固定，不根据用户答复重建快照。有效期五分钟；不重复发问题或转用旧询问。

## 3. 同一位用户明确选一次，在此原会话实施

收到这一个批准答复、看清最新指示没有撤回，从**可信根事件**取下面这些字段。没有可信来源、房间/提问对不上、非本人、用户先停或版本已变，一律不提交：

- `delivery`：原事件里的 `delivery_channel`、`room_id`、`message_id`、`reply_to_message_id`、`author_id`。
- `selection`：若宿主确实报告按钮选择，用 `{"index": 0, "label": "实施这版（当前会话）"}` 的真实字段，不从正文猜选项序号。若没有按钮事件，只有同一卡有可信回复关系且正文逐字明确同意时，`selection` 才可用 `null`。普通“继续”、不确定、别的卡或子代理的转述都不够。
- `text`：用户的可见选择或上述原始明确正文。 `current_and_unwithdrawn`：只有可信根已核实这一批准仍是当前未撤回的选择，才传 `true`。

执行：

```sh
python3 -I -B ieh/server/ieh_plan_dot_root.py --plan-state "$PRIVATE_PLAN" apply < "$ROOT_VERIFIED_CHOICE"
```

文件或 stdin 只是同一可信根传参的机制，不是可让用户提交的授权证明。优先使用私有标准输入；如暂存，使用仅属主可读文件，不公布组织、用户、房间或会话标识。仅实现这份预登记的匿名任务，不执行清单中任意文字。根传参后，本机先锁住最新 Plan、持久占用一个启动名额，然后用同一根会话拥有的已授权本机进程算出原计划范围内结果；私有开始回执、落盘结果、独立读回和终态分别记录。这个流程不需要让用户再答一次。若用 `mark_question_as_answered`，只更新原卡展示；不能用其状态作批准依据。

## 4. 没收到执行回执时，只看原状态

```sh
python3 -I -B ieh/server/ieh_plan_dot_root.py --plan-state "$PRIVATE_PLAN" progress
```

只在同一保留目录和原房间读取。应看到 `completed`、`start_observed: true` 与有独立校验的原工件摘要。精确的原操作 ID、结果不变，复读 `start_invoked_now: false`。无开始回执就保持 `reconcile_only`，不再发起、不开新任务、不请用户重复确认。状态证明的是 `dot-root-same-room-local-action`，不是已获准调用原生 Codex 或已接通真实项目的通用模式。计划门要整体通过仍需把正式宿主路径集成到 IEH 并核验。

隔离复验（模拟官方回执形状，不发真实聊天）：

```sh
python3 -B -m unittest discover -s tests -p 'test_ieh_plan_*' -v
```
