# 官方 Dot 根通知的受信接力入口

**本文件描述可对接的入口，不代表已接入或可开机唤醒。** 只处理已经获得授权的一次单次调度和已经存在的工位。只有 Dot 根通过受支持的运行时实际收到官方消息、核实此次动作权限并有足够证据时，才签发一份接力申请。命令不创建调度器、不启动工位、不发起 API 或模型请求、不向第三方发送内容。

## 验证边界和准确字段

| 来源 | 核对项 | 不能据此推断 |
| --- | --- | --- |
| 根线程官方触发通知 | `kind=automationTriggered`、`id`、`automationId`、`activityId`、`contextVersion`、带偏移的 `scheduledFor`。`instruction` 只是输入中的文字，不执行。通知没有 `runId` / `deliveryId` 的现场，以真的通知 ID 派生脱敏幂等键，不拿活动 ID 代替。 | 用户贴出的 JSON、保存任务成功，或同名普通聊天话术，不是收件证据。 |
| 根对同一 ID 的 `automations.get` 查询 | `automation.id` 和顶层 `contextVersion` 精确匹配；`is_self_owned_automation` 必须明确为 true，且没有团队范围；以登记时批准的保存说明为准。保存单次 `VEVENT` 的 UTC `DTSTART` 与 `scheduledFor` 同一瞬间。UTC 用 Z 或明确 UTC 的 DTSTART；重复、模糊时区、暂停均停发，已完成的获准单次计划不因正常耗尽而被误判为用户暂停。 | 无 self-owned 字段、null 或未确定不是 true。 `last_run_time`、平台状态或 `run_details.delivery_status:unknown` 不表示根实际收到。 |
| 根当前执行环境记录和本机 Goal | 原已登记机器必须在该轮实际 `selected_for_turn:true` 且 `status:attached`，与计划主环境和预先绑定的环境一致。原物理 Goal 状态卷仍可打开，且原 operation、版本、截止与总预算一致。 | 配置写着 `inherited`、仅在线，或目录里有一个同名副本，都不表示原状态可写。 |
| 根查到的现有工位与实际写读 | 原 runtime 工位实例必须仍存在（不能只用可复用的任务名或编号匹配），工具的状态是 `{completed: …}`，而非 `running`、`pending_init` 或 IEH 的 `queued`。根应已核验此工位对原目标状态范围实际写后读回的短期证明，并确实有获准的既有工位接力入口。 | IEH 的 `waiting_reply`、完成字样或根自己的写权限，不证明工位空闲、可写或开始生成。 |

根实际收到通知时读取主机 UTC，保留源计划时间与主机收到时间，不比较两个来源来声称准点。仅以同一主机的时间衡量本机观察/工位写读证明的新鲜度，并以目标原预算判断是否能接力。

## 对接步骤

1. 在根已获得授权的真实入口里，先从官方可验证的来源取**本次获准绑定**：根身份、原环境、既有工位实例、任务 ID 和版本、已获准的保存说明、计划时刻、逻辑工位。同时准备独立、仅信任根持有的本机 32 字节密钥，不放到仓库、聊天或工位目录。使用 `ieh_goal_dot_root.binding_fields` 生成 `authority_id, schedule_id, context_version, scheduled_utc_ms, root_scope_sha256`，连同密钥指纹、原 Goal/operation/版本置入 [wake-bind](ieh-goal-wake.md)（附 `--root-scope-sha256`）。该设置只登记本地身份和权限范围。**不能用一次未核验的入站文档临时替自己登记**；普通 `wake-ack` 对这个绑定不再可用。
2. 正式接收时，只从系统通知来源取 `event`，从根官方查询读取 `lookup`（保留顶层 `contextVersion` 与 `automation` 的相关字段），把经根证实的观察放入 `observation`。其最小去敏结构为：

```text
{
  schema: "ieh.dot-root-notification-observation/v1",
  source: "official_dot_root_tool_event",
  event: 原七个通知字段,
  lookup: {contextVersion, automation: {id, schedule, prompt,
            is_self_owned_automation, team_id?, is_enabled, schedule_status?,
            environments: [{environmentId, ...}, ...]}},
  observation: {
    root_ref,
    existing_worker_route: "authorized_existing_collaboration_followup",
    observed_host_utc_ms, checked_host_utc_ms,
    environment: {environment_id, selected_for_turn, status},
    worker: {runtime_ref, logical_worker, status: {completed: ""}},
    worker_write_probe: {goal_id, operation_id, goal_revision, runtime_ref,
      volume_scope_sha256, checked_host_utc_ms, method: "worker_private_write_readback"}
  }
}
```

环境、实例和根身份采用受信来源上的稳定标识，仅在私有过程处理，不写入结果；`completed` 原话不需要复制进确认包，根核对确实是此类型后可留空串。状态范围摘要取原 Goal 的 `wake-status.original_volume_scope_sha256` 并核查真实工位写读；普通可写路径探针、用户给出的摘要、工具文档或纯签名样例不构成这份确认。不读取旧会话或把旧工位替换成另一个实例。至少有一项未知时停发。

3. 已受信配置的根程序对包含上述字段的 observation 做 HMAC-SHA256：输入是 UTF-8/ASCII 的 `b"ieh/dot-root-observation/v1\x00" + canonical(observation)`，其中 canonical 规则同通用唤醒协议；节点从密钥的已打开私有文件描述符读取密钥。将 `{"observation": observation, "root_hmac_sha256": "..."}` 通过 stdin 交给 `ieh --state "$RUN" goal-loop wake-root-ack --key-fd 3`。这是指定根的来源核验声明，不是调度服务的签名，也不是凡有私钥的人发送的任意文件就能称为官方收件。
4. 接口在原状态日志上先核对再原子记账。仅首个合规回执能返回一次 `handoff_permitted_once:true`；它仍不表示工位跑了。根只在同一确定授权作用域内、再检查当前工位确实空闲，交给这个已存在工位处理一次。若根缺乏正式宿主入口、回执不明确或执行断线，只对账，不用同一事件开始第二次。完成时间、版本或主机名称改变不能重置原预算。

过去一次真实通知的脱敏回放证明，匹配 ID/版本和正确的单次时刻仍不足以通过正式入口：那个结果未提供明确的 self-owned 字段。回放适用于诊断，不应重新签成实际活跃通知。当前没有部署可自动采集完整证据并签名的官方桥；宿主入口没有给出受信来源/权限或原状态证据时，候选不能开始正式接力。没有原生自动唤醒或真实重启续接的已完成凭据。

## 无副作用检查

```sh
python3 -I -B ieh/server/ieh_goal_dot_root.py < 已脱敏的观察.json
python3 -B -m unittest discover -s tests -p 'test_ieh_goal_dot_root.py' -v
```

只读检查不接受密钥、无 `--live` 开关，不读取目标状态或使用任何主机控制工具。即使输入形状完全正确也不会授权接力。契约测试只用内存输入验证类型、关联/时间、拒绝规则和幂等映射，不运行新 Goal、不访问外部服务。
