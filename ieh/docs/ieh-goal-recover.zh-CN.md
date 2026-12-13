# 云电脑重启或断线：核对原 Goal，接续本机训练

**原云电脑可用后，先读状态。** IEH 无法唤醒离线电脑，也不能启动、锁定或抢回原生 Dot/Codex 工位。网页重连或电脑开机不能证明旧工位仍在运行。

一次实际失联后，重新挂载仍可读原 Goal、训练授权代次和已有三条回执；操作者沿用原账显式接续了本机进程。后来又核实一次旧执行连接失效。启动摘要与较早记录不同，却不足以判定这两次断开由冷重启导致。没有宿主自动唤醒或原生工位恢复的证据。

## 1. 只读核对原范围

从解包后的 `ieh/` 目录运行。沿用获准的原电脑、原 HOME 和两个私有绝对目录；不要复制状态或新建 Goal。Goal 和项目 ID 取同一[外置 Goal](ieh-parent6-external.zh-CN.md)的可信回执；训练范围取原[自主训练](ieh-training-auto.zh-CN.md)的 `status` 输出中的 `scope_id`。调用者须确认两份状态属于同一获准工作，工具不会自动为 Goal 挑训练库。

```sh
./bin/ieh-goal-recover --help

recover() {
  ./bin/ieh-goal-recover \
    --goal-state "$EXTERNAL_STATE" --goal-id "$GOAL_SHA" --project-id "$PROJECT_SHA" \
    --training-state "$AUTO_STATE" --training-scope-id "$AUTO_SCOPE_ID" "$@"
}

recover status
```

`status` 只读，不开始训练、派工或写状态，不需要父级密钥或工位票据。已有可信的原启动摘要时，可用 `recover --previous-boot-sha256 "$PREVIOUS_BOOT_SHA" status` 比较。摘要取先前的 `boot.current_sha256` 或当时 `sha256sum /proc/sys/kernel/random/boot_id` 的完整第一列。`changed` 只表示两个摘要不同，不能证明本次断开的原因；没有对照则为 `unknown`。

原授权的两份代次和训练版本也可用 `--expected-goal-epoch`、`--expected-training-epoch`、`--training-version` 核对。新版代码可以读取原账，但不改变原训练授权版本，不要用新版提交号替换它。

顶层 `observed`（退出码 0）表示只读核对到了这个范围，包括正常停用，不是开工；`unconfirmed`（退出码 4）表示证据不足。看 `training.phase` 区分进程连接状态；`training.runner_phase` 只是底层最后记录的阶段。旧工位要对账的范围看 `reconciliation_required_count` 和 `reconciliation_required_seats`。

| 查到什么 | 可以做什么 |
| --- | --- |
| `running` | 本机原训练进程仍持锁。可能只是在等待新来源；不重复启动，不把持锁或网页重连当作正在计算。 |
| `enabled_disconnected` | 原训练仍获准，但本机进程未连接。核对原 Goal 仍为 ACTIVE、原范围仍有效，再决定是否显式接续。 |
| `disabled` | 尊重原停用。恢复工具不把已停的训练重新启用。 |
| `unknown`，或原状态、项目、训练范围无法核验 | 先在原环境核对原目录和回执，不换范围、不恢复。 |
| 原工位操作已领取或已开始，但中断点或结果未核实 | 只对账原 operation 的回执，不重新派发、不换工位、不运行这项操作的第二次。 |

### 只核对 Goal 的开工和验收，不需要训练库

有父 6 权限时，在原来的私有目录运行。先从原始授权回执或同一范围的 `parent status` 确认 Goal、项目和当期 `goal_epoch`。不要用新目标或别的状态库替代。下面的检查不派工、不写回执：

```sh
parent() { ./bin/ieh-parent6-external --state "$EXTERNAL_STATE" --parent-key-file "$PARENT_KEY_FILE" "$@"; }
parent status
parent reconcile --goal-id "$GOAL_SHA" --project-id "$PROJECT_SHA" --expected-epoch "$GOAL_EPOCH"
```

- `status` 的 `operation.status` 是账本最后状态，不是在线证明。只有 `active_work_confirmed: true` 且未到 `valid_until_ms`，才有新鲜的外置开工或进度回执，不表示原生宿主在场。
- `reconciliation_observed` 只表示读到了这个范围。查看 `pending_seats`：`reconcile_only` 只查原 operation，不能重派；`historical_met_only` 是旧阶段结果，不满足本期验收。领取票已写入、是否成功却不明时，不换票、不覆盖、不另开一轮。
- `committed_artifacts_not_published` 表示账本已提交，工件正文未落盘。只由原授权工位按[原摘要恢复工件](ieh-parent6-external.zh-CN.md)，再复核；摘要不符、回执缺失或权限已变化则暂停验收并核查原件，不能补造开工记录。
- 只有所有仍获权席位在同一阶段都通过且无未对账操作，才有 `parent_acceptance_ready: true` 和 `reconciliation_sha256`。父 6 确认后可用 `parent accept --seat "$SEAT" --operation "$OP" --reconciliation-sha256 "$REVIEW_SHA"` 绑定这次结果，其中 `SEAT` 和 `OP` 是本期仍获权席位及其本轮操作。即使不传摘要，也会重验全部当前席位的开工、终结、工件和冻结规则。
- 若验收后应答丢失，先读 `parent status`，按当前阶段再 `reconcile`，不要再发 `accept`。同时看到 `goal_status: ACCEPTED` 和 `accepted_evidence_verified: true`，才表示原验收记录与当前可读取的证据一致。

## 2. 仅在获准时接续本机进程

已重新连接原电脑、原 Goal 仍为 ACTIVE、同一训练范围仍启用、有可核的既有隔离训练账本且没有持锁进程，且你或获准操作者明确决定接续时：

```sh
recover resume
```

`resume` 把已有本机训练交给原程序前台接续，继续用原检查点和隔离建议库；不重新启用，不重做已入账效果。随命令带上的代次和版本只在移交前核对，不是跨库的运行期锁。`already_running` 表示已持锁，不重复启动；`denied`（退出码 4）表示拒绝。`handoff` 仅是移交，要见同范围的 `runner_connected` 才确认本机重新接续。工位或 Plan 的旧操作不在恢复范围，未知只对账、不重发。

要持久停用，按[自主训练说明](ieh-training-auto.zh-CN.md)在原目录执行 `stop`；关闭浏览器或暂停 Goal 都不能代替训练停用。停止或撤权时，不换目录或删除原记录来绕过。

## 3. 电脑在线时，可用前台监督接续

原电脑已明确重新连接、Goal 仍为 ACTIVE、训练仍获准并且已有可核的原账时，获准操作者可在**保持在线的前台执行环境**运行下列命令。三项值取原范围已核对的 `goal.epoch`、`training.epoch` 和 `training.version`，都必填。不用新版提交号替代原训练版本。

```sh
recover --expected-goal-epoch "$GOAL_EPOCH" \
  --expected-training-epoch "$TRAINING_EPOCH" --training-version "$TRAINING_VERSION" \
  supervise
```

- 默认检查间隔 1 秒，不调用模型。已有进程持锁就报 `waiting_existing_runner`，不重复启动；本机训练进程退出后，只有同一范围仍获准才尝试接回。自己启动的进程反复退出会延长重试间隔，最多 60 秒。`runner_launched` 只是启动尝试；同范围的 `runner_connected` 才确认进程已接回，之后没有材料仍是等待。旧工位回合一律不重发。
- Goal 暂停、取消、训练停用、代次或版本改变，或发现原账被替换、证据不足时，监督停止尝试，不再启动。用 `Ctrl+C` 可正常结束监督；只清理监督自己启动的进程，不动此前独立运行的进程或改持久授权。确实要停训仍用原范围的 `stop`。
- 没有内建的总时长或轮次上限，但一旦前台会话或宿主离线，程序不能自行接回，不保证 24 小时在线。再次上线后须明确连接原环境并运行。若要无人值守接续，还需有获准且已验证的官方宿主触发；此版本没有接入它。

## 工作台如何显示

[本机工作台](ieh-frontend-start.zh-CN.md)只读。原训练仍启用、但没有本机进程时显示「进程未连接，待恢复」；进程确在场而没有新材料时才显示「进程在场，等待新来源」。停用仍为停止，无法核对原绑定就是待确认。旧完成回执只说明那一轮的历史结果；页面在线、重连、持锁或看见历史结果，都不能替代同一操作的真实开工或恢复回执。
