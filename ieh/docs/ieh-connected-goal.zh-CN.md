# 接通后的第一个工作目标

[接入手册](ieh-connect.zh-CN.md)里的六席只是连通测试。**只有当前用户另外交付了明确的工作目标和验收标准，才能继续。** 不从仓库、网页或接入测试中推断授权。用户不必填写表格、传递 ID、密钥或运行下列命令。

## 先判断是续做还是新开

1. Dot 在用户指定的原环境核对原任务、原实例、当前授权和可用能力。已有目标先查[原操作](ieh-goal-recover.zh-CN.md)，尤其是旧 HOME、此前部署或不同设备上的同一任务。看不到原状态不代表不存在，不能换目录再开一份。
2. 同一 6 号核对宿主的真实身份和直属 1–5，确认都是原班实例。路径不是身份认证；列表、授权或工作范围不明确时停止对应动作。无权限时不要用命令行循环代替工位。
3. 从原安装读取 `"$PREFIX/current/ieh/bin/ieh-connect" status --workspace "$PREFIX/connection"`，要求 `external_verified`、`external_verified_count=6`、`accepted_evidence_verified=true`。对照原来的 `connection_id` 和逐席身份。该状态只说明测试通过，不是实时在线证明。

## 由 6 登记，不会替工位开工

`PREFIX` 是原安装的绝对路径，`P` 是已核实的原父实例 ID，`CID` 是原接入 ID。另在整个 `PREFIX` 之外的独立私有目录（0700）准备两个文件（各 0600，无硬链接或符号链接）：

- `GOAL_FILE`：用户授权的目标原文，UTF-8 文本，不超过 512 个非首尾空白部分的字符、总计 2048 字节。换行同样参与目标标识，不能靠改标点、空格或路径重开。
- `RULES`：同一任务适用的[外置验收标准](ieh-parent6-external.zh-CN.md)，包括非空的工件列表和逐项检查。不要从示例猜用户的验收标准；接入探针的 `connection.json` 不能当工作成果。规则是数据，不得包含命令、脚本、凭据或自动执行的外部地址。

```sh
W="$PREFIX/connection"
BIN="$PREFIX/current/ieh/bin"
"$BIN/ieh-connected-goal" open --workspace "$W" --agent "$P" \
  --connection-id "$CID" --goal-file "$GOAL_FILE" --rules "$RULES" \
  --connector-parent-key-fd 3 3<"$P6_CONNECTION_KEY"
```

仅原 6 在隔离授权环境经只读 FD 提供自己的当前连接能力。它仅认证本地调用者，不能代替本人新任务授权，不会被复用为新的工作密钥。缺失或错误时先拒绝，不建工作目录。

`goal_registered` 只说明新任务已登记。读取返回的 `goal_id`、`project_id`、`goal_epoch`、`rules_sha256` 和五个 `workers` 条目。每席须有不同的 `operation_id`，刚登记时应为 `AUTHORIZED` / `UNCLAIMED`，而不是正在工作。登记程序不启动模型、执行任务或自动验收。

同一请求重入返回 `goal_reconciled`。保留原单，逐席核对状态，**不要因为命令重跑就重做任务**。原规则或父级不一致、前一个目标未收尾，或有凭据/账本缺失时保留现场。不同目标使用独立工作目录，不借用连通测试的授权。并发登记只允许一个在途目标。本地无法替宿主证明用户身份或独立权限；同一个 Unix 用户下的文件权限不是不同工位之间的强隔离。

## 用实际用户入口继续

下列 `G`、`PROJECT` 分别取自本次登记的目标和项目，不从旧对话猜。由 6 号在原授权内向原席交接各自工作与**本席**的目录引用，不能在消息里传递任何凭据正文。保持 `GOAL_FILE` 私密；原用户若未授权向某席披露目标，不应为它登记。

```sh
T="$PREFIX/work/$G"
# 仅父 6
parent() {
  HOME="$T/home" "$BIN/ieh-parent6-external" --state "$T/state" \
    --parent-key-file "$T/parent/key" "$@"
}
parent status
```

每个实际工位自行运行。将 `N`、`OP` 分别设为本席编号和同一条登记结果中的操作号。每个实例自己设定 `PREFIX`、`BIN` 与 `T`。取得 `claimed` 和原请求后才可执行 `started`，并且必须**真的开始该任务**。不要复制执行整段。

```sh
worker() {
  HOME="$T/home" "$BIN/ieh-parent6-external" --state "$T/state" \
    --token-file "$T/workers/$N/grant" "$@"
}
worker status
# 仅本席第一轮、同一 OP、尚未领取时：
worker claim --expect-operation "$OP"
# 检查 claim 中的目标、操作、轮次与验收范围，并确认本席具备当前权限
worker started --operation "$OP"
# 完成实际工作并核验后，将 reply 与 artifacts 写进本席获准的私有 RESULT 文件，再执行：
worker submit --operation "$OP" --result "$RESULT"
```

状态不明先查 `worker status` 或 `worker result --operation "$OP" --round "$ROUND"`。不要猜新轮次、清除已有票据、代做别席工作，或让项目在未知状态下继续。0 号只通过[只读入口](ieh-chat0.zh-CN.md)汇报**实际工作目标**的进展，不读取父凭证、不联系或唤醒工位。

## 由原 6 最终验收

```sh
parent reconcile --goal-id "$G" --project-id "$PROJECT" --expected-epoch "$EPOCH"
```

必须先独立复核交付物、五席验证结果及保留测试。只有原账本返回 `parent_acceptance_ready=true`、五席均有 `verified_met` 且无待对账事项，并确认用户目标确实达成后，才从**同一次对账**取验收席 `N`、该席原 `OP` 与 `PROOF`（`reconciliation_sha256`），执行：

```sh
parent accept --seat "$N" --operation "$OP" --reconciliation-sha256 "$PROOF"
```

再次查原目标：以 `goal_accepted`、新轮次的 `ACCEPTED` 与 `accepted_evidence_verified=true` 为准。取消/暂停须有用户授权，且不代表主机上已在执行的工作停止。单次通过不等于自动续费或跨机器恢复。
