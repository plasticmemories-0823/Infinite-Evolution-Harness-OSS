# 让已经运行的 Dot 工位做完一个目标

这个例子适用于包含 `goal-loop` 的 IEH 源码版。操作者只创建一次目标，再给同一台 Linux 电脑上**已经启动且获准使用这份工作区**的 Dot 子代理派一次任务。工位自己领取工作、提交工件、读验收反馈。第一轮没达标时，IEH 会在保存回执的同时排下一轮；不用操作者再给它发一条提示。

这条路径已由一个实际运行的 Dot 子代理验证：它在一次分派内领取两轮、完成验收，第三次领取为空。IEH 不会替操作者创建或唤醒 Dot 工位、接管现有会话或打开新的 Work/Codex 任务。CLI 本身不调用模型；工位的实际使用仍按它所在的平台规则计量。子代理退出、电脑休眠或授权到期后，不保证后台继续。

## 1. 操作者只设一次目标

在**仓库根目录**运行。样例需要 Python 3.10+ 和仓库里的 [匿名双语说明目标](../../qa/fixtures/ieh-provider-goal.json)，不需要账号密钥。

```sh
umask 077
BIN="$PWD/ieh/bin/ieh"
RUN="$(mktemp -d "${TMPDIR:-/tmp}/ieh-dot-goal.XXXXXXXX")"
worker=seat1

"$BIN" --state "$RUN" goal-loop start --provider external --worker "$worker" \
  --spec qa/fixtures/ieh-provider-goal.json --seconds 900 --max-turns 4
printf 'BIN=%s\nRUN=%s\n' "$BIN" "$RUN"
```

输出应为 `queued`：有待领取的工作，还不能说工位正在做。把命令打印的两个路径和工位别名只交给选定工位。工位须能在同一电脑访问该目录；多开终端时使用同一条实际路径。不要把目标状态和其他工位、项目或正式看板共用。`seat1` 只是本机逻辑别名，不能认证宿主身份或模型。目录权限依赖本机账户；同一系统帐号下能读状态的进程并不能靠这条命令隔离。

给工位的**一次性指派**可以这样写：

> 用我给你的 `BIN`、`RUN` 和别名 `seat1`，自己领取并提交 IEH 的这个目标。第一轮有意只交 `intro.md`。如果 IEH 排了下一轮，读公开反馈并保留说明、补齐 `states.json`，自行提交；不要等我再给一条提示。看到 `completed`、暂停、阻塞、取消或预算到限就停。掉线只对账，绝不重做已经领取的操作。只提交这个匿名样例的工件，不读取其他任务、历史或凭证。

## 2. 工位领取并提交两轮

下列命令可由工位在终端执行。要在同一终端试跑，你也可手动扮演工位；那只验证本机命令，不算实际 Dot 测试。在新终端执行时，先设置为上面打印的实际 `BIN`、`RUN`，并设 `worker=seat1`。

第一轮只交说明。领取必须得到 `claimed`；否则不要写一份新回复，见下文。

```sh
umask 077
"$BIN" --state "$RUN" goal-loop claim --worker "$worker" > "$RUN/claim-1.json"
cat "$RUN/claim-1.json"
op1=$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); assert d["status"]=="claimed", d["status"]; print(d["request"]["operation_id"])' "$RUN/claim-1.json")

"$BIN" --state "$RUN" goal-loop reply "$op1" --worker "$worker" --result - <<'JSON'
{"reply":"已写好双语状态说明，暂未提交状态清单。","artifacts":{"intro.md":"# 工位\n\nworking：工作中。The seat is working.\n"}}
JSON
```

回执应显示 `queued`，`latest.passed` 为 `false`，失败项为 `active`，缺少 `states.json`。工位从新的请求里读取同一目标下的新 `operation_id`、`previous` 和 `feedback`，无需新建目标或等待操作者派工。

```sh
"$BIN" --state "$RUN" goal-loop claim --worker "$worker" > "$RUN/claim-2.json"
cat "$RUN/claim-2.json"
op2=$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); assert d["status"]=="claimed", d["status"]; print(d["request"]["operation_id"])' "$RUN/claim-2.json")

"$BIN" --state "$RUN" goal-loop reply "$op2" --worker "$worker" --result - <<'JSON'
{"reply":"已保留说明并补齐状态清单，active 为布尔值 true。","artifacts":{"intro.md":"# 工位\n\nworking：工作中。The seat is working.\n","states.json":"{\"state\":\"working\",\"active\":true}\n"}}
JSON
```

`reply` 是工位实际可交付的简短更新，不是模型思考、日志或聊天历史。`artifacts` 是从目标清单中选取的文本文件：每轮交的是当前工件全集，不是补丁；例如第二轮要把第一轮的说明一起带回。不要写密钥、私有对话、账号资料或未经允许分享的原文。IEH 把正文当作数据验收，不会执行文件、命令或路径，也不会替你发布。显示给用户还要由原 6 复核并单独放行，见 [只读审计与阶段图](ieh-dot-continuity.zh-CN.md#watch)。旧工位桥不是此外置工作流的备用渠道。

## 3. 从证据确认已经做完

```sh
"$BIN" --state "$RUN" goal-loop evidence
"$BIN" --state "$RUN" goal-loop result
"$BIN" --state "$RUN" goal-loop claim --worker "$worker"
```

应看到 `completed`、`verified_turns: 2`、两轮 `passed` 依次为 `false`、`true`。交付在 `result.artifacts`；`states.json` 的 `active` 必须是 JSON 布尔值 `true`，不是字符串 `"true"`。第三次领取应只返回 `{"request":null,"status":"completed"}`。未达标、预算耗尽、只收到一句「完成了」，都不能替代验收。

工位请求不会带上留出规则、答案或失败数量；公开要求都通过时，只看到留出检查的整体结果。仓库匿名样例是可读的演练材料，不构成隔离盲测。实际使用时把私有验收规格和状态留在受信任范围，不能靠同一系统帐号下的文件权限向该帐号的其他进程保密。

## 断线、暂停和结束

```sh
"$BIN" --state "$RUN" goal-loop status
"$BIN" --state "$RUN" goal-loop receipt "$op1" --worker "$worker"
```

- **连接断了或没有回执：** `waiting_reply` 只表示领取已登记、结果未收到，不证明任务已送到、对方在线或仍在干活。普通领取若返回 `in_flight`，不会拿到第二份任务。用 `receipt OP_ID --worker seat1` 查已入账回执；`claim --recover OP_ID --worker seat1` 只给对账索引或原收据，不给原提示，不派下一轮。只有已核实原操作确有结果时，才用同一 ID 补交该结果。相同回复只记一次；查不到时保留未知，操作者可用 `goal-loop block provider_unavailable` 阻塞目标，不自行重新生成。
- **需要暂停：** 操作者用 `goal-loop pause`；等待信息或审批用 `goal-loop block input` 或 `goal-loop block approval`。解除后在授权仍有效时用 `goal-loop resume`。这些命令都沿用同一 `"$BIN" --state "$RUN"` 前缀。暂停只阻止 IEH 派新轮或收新结果，不能远程中断工位已开始的计算。
- **不再继续：** 用 `goal-loop cancel` 明确取消。暂停不增加时间或回合预算；完成、取消或过期后不会重开。这个路径没有真实宿主的后台调度、取消接口或外部计费去重保证。

更多细节见 [工件目标和 JSONL 协议](ieh-goal-loop.md)。
