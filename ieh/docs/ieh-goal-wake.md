# Goal：一次外部接力，多工作单元

这是一份**有边界的宿主输入协议候选**，不安装调度器、系统服务或云端接口，不新建或唤醒 Dot、Codex Work、账户或模型。它适用于操作者已经批准的一条外部调度路径和已经存在的工位。没有经过配置和实测的受信宿主，状态应保持「外部接力未接入」。

官方通知字段、账号与原工位的严格输入适配见 [官方 Dot 根通知](ieh-goal-dot-root.md)。

## 操作者登记

1. 在预计会保留的私有卷上，用自己的验收规格运行 `ieh goal-loop start --provider external --worker <工位> --require-wake --spec <规格> --seconds <上限> --max-turns <总上限>`。命令前要指定 `--state <此 Goal 的专用目录>`。仍可按原样使用不依赖外部通知的旧 `goal-loop`；只有选择了此协议，普通领取才会被拦在受信回执外。
2. 若总体目标包含多个工作单元，可再传 `--work-units <计划.json>`，它隐含 `--require-wake`。计划为 `{"schema":"ieh.goal-work-units/v1","goal":"总体目标","first_unit":"首单元代号","additional_units":[{"name":"第二单元代号","spec":{…}}]}`。总目标最多 16 个单元；各单元的 `spec` 均是 [工件验收规格](ieh-goal-loop.md)，其公开规则和保留规则在启动时冻结。不同单元可使用不同验收和工件；单元代号使用小写英文字母、数字、下划线或短横线并以字母开头。开始前要给所有单元安排足够的总回合。
3. 操作者授权一项明确的外部通知与一位本机验证者。验证者使用**与该 Goal 绑定的独立、随机 32 字节验证密钥**，不得给工位或放入仓库、聊天、命令参数、环境变量、目标目录。使用 Goal 返回的准确 ID、版本和当前 operation 执行：

```sh
ieh --state "$RUN" goal-loop wake-bind \
  --goal "$GOAL_ID" --if-revision "$REV" --operation-id "$OP_ID" \
  --schedule-id "$SCHEDULE_ID" --context-version "$CONTEXT_VERSION" \
  --scheduled-utc-ms "$SOURCE_PLANNED_MS" --authority-id "$ATTESTOR_ID" \
  --key-sha256 "$ATTESTOR_KEY_SHA256"
```

登记只产生本机 `dispatch_id` 并等待，不设置计划、不证明通知已到。调度 ID、版本和事件 ID 使用来源的稳定标识（版本用字符串）；绑定只对这一个原始 Goal、目标操作、工位、预算和原物理状态目录有效。

## 外部通知确实送达后

**真实宿主必须先确认授权的调度服务已发出当前通知**，核对身份、调度 ID 和版本；不要以「任务已经设好」、时钟到点、网页内容或模型文字代替到达证据。宿主捕获其主机的收到时间后，再把下面一份确认包送入 `ieh --state "$RUN" goal-loop wake-ack --key-fd 3` 的 stdin。文件描述符 3 是宿主预先打开的本人私有、常规 32 字节密钥文件（0400/0600）；其他继承文件描述符编号也可显式指定。密钥只在运算时读取，状态不保存密钥或 HMAC 标签。

```json
{
  "ack": {
    "schema": "ieh.goal-wake-notification/v1",
    "authority_id": "<授权验证者>",
    "dispatch_id": "<本机登记 ID>",
    "goal_id": "<原目标>",
    "worker": "<指定工位>",
    "operation_id": "<初始操作>",
    "schedule_id": "<来源调度 ID>",
    "context_version": "<来源版本>",
    "delivery_id": "<真实送达事件 ID>",
    "scheduled_utc_ms": 1796871988000,
    "observed_host_utc_ms": 1796871906000
  },
  "hmac_sha256": "<以指定密钥对规范 ack 计算的 HMAC-SHA-256，小写十六进制>"
}
```

规范正文是 Python `json.dumps(ack, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii")`，不含外层对象或换行。示例日期仅说明两个时钟可以有偏差；`source_scheduled_utc_ms`、`attestor_observed_host_utc_ms` 和本机真正写入回执的 `journal_recorded_host_utc_ms` 会分开记录，**不推断准点、早晚或时钟已同步**。Goal 是否超过授权只依据它原有的主机时间与单调钟上限。

只有首个匹配签名、目标仍可领取、原状态卷仍绑定的确认会在写盘后返回 `handoff_permitted_once: true`。操作者的**现有、已授权调度桥**可据此接力一次给指定工位，不能从历史回执重新派发。重复包只返回已有回执；同绑定收到不同正文则拒绝。暂停、等待批准、到期后收到的真通知可记录，但不授权派发。如果第一次通知在暂停时已被记录，恢复并重播该通知不会触发派发。当前单次绑定无重置或补发入口。

如果回执提交后宿主断开或输出丢了，先用 `goal-loop auto-status` 在原状态目录只读核对同一 operation 和最后一条入账摘要。只有核对原范围、原操作及原有写权限后，才可用可能保存状态的 `wake-status` 查询 `reserved_worker_claim_unconfirmed`；它不是「工位已启动」。不要重送确认或重新发起任务。协议保的是本机日志上的一次准入和同操作不会被重新领取，不承诺第三方从未重复接收或执行。

## 工位与后续工作单元

- 绑定工位仍使用原 `claim --worker <工位>`、`reply <operation_id> --worker <工位> --result -`，两者额外带准确的 `--dispatch-id <绑定 ID>`。工位只收到交接 ID，不接触验证者密钥。此版本托管接力走 CLI；未传绑定 ID 的旧流式 `channel` 不能为它领取新回合。
- 一次领取与其 operation 在同一持久事务归档，`wake-status` 才记录 `worker_claim_acknowledged` 及主机时间。它不是远端工位在线证明，也不是模型执行、交付或付费证明。
- 同单元验收不通过，工位可在原 Goal 内主动领取下一轮。已被领取但回复未知时，先用 `goal-loop auto-status` 只读核对原状态，不重新派发。仅在原 operation 和写授权都已核对后，才可用既有 `receipt` 或 `claim --recover` 做对账；已知结果才可用原 operation 补交。`receipt`、`claim --recover` 和 `wake-status` 可能在预算或启动代变化时保存状态，不当只读命令。
- 单元验收通过但总体尚未结束时，状态是 `awaiting_work_unit`，下一次普通领取为空；没有自动创建任务。受信运行时从 `wake-status.next_work_unit_offer` 获得确切的下一单元、当前版本与上一份独立验收回执。确认总体仍需继续后，向 `wake-next --key-fd 3` 交同一签名包格式：`ack.schema` 用 `ieh.goal-work-unit-request/v1`，带原 `authority_id,dispatch_id,goal_id,worker,observed_host_utc_ms`，再加唯一 `request_id` 与当前 offer 提供的 `work_unit,unit_spec_sha256,if_revision,after_operation_id,after_response_sha256`。不是由工位给自己签发。成功只为同一 Goal 排下一 operation，**不启动外部任务，也不重置时间/回合数**。重复请求、过去的验收、暂停后过期的版本均不能产生另一轮。
- 达标、暂停、取消、超限、缺失/错误挂载时不给新工作；恢复只针对仍在原预算的获准 Goal。无法打开原物理目录或打开了另一个卷的复制件，就拒绝接力、不给回执或伪造工作，不在兜底路径重建状态。重挂回同一卷后仍依原操作记录对账。进程重启可复用保留日志；本协议不在操作系统换启动标识后沿用旧接力授权，也没有真实云开机/重连部署。旧 [boot/watch 本机钩子](ieh-goal-watch.md) 不与该外部接力权混用。
- `completed` 仅表示这个 Goal 冻结的各单元，按各自规则验收通过。中间通过的单元只留独立验收摘要；真实程序及其他交付件仍应由对应工具保存。匿名复验通过不表示任何人的 Plan、Training、原生 Goal、降噪/说明书或公开发布已经达标。

这些检查依赖指定验证者诚实确认来源、作者正确设置规则、以及保留卷和本机操作者仍可信。使用本机私有状态，不是给同一账户中的恶意进程隔离；签名是该验证者的收件声明，不是对调度服务历史或远端模型的独立认证。适配器未安装时只能运行匿名验收，不可把测试签名调度写成真实激活。

## 复验

```sh
python3 -B -m unittest discover -s tests -p 'test_ieh_goal_wake.py' -v
```

复验使用匿名且仅本机的密钥和进程。它覆盖真实的本机并发/持久写入、假造/冲突回执被拒、回执响应丢失后不重派、同操作只领取一次、阶段挂起与原时间和回合预算、丢卷/替换拒绝及恢复原卷。在五个匿名单元中，第一轮不通过后同单元重试；其后四次由测试宿主发签名请求。其他计划或训练模式没有因此改动。
