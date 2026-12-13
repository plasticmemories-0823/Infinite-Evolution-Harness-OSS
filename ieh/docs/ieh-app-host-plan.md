# Codex App Server：现有指定线程的只读预检

这是 IEH 的**离线计划**，不是已经接通的派工接口。它只从操作者指定的本机私有文件检验一份明确授权范围，再输出脱敏的协议步骤。不会启动 App Server、读取帐号或历史，不会建立连接、发 RPC、调用模型、生成费用，也不会打开或重启 Codex 或 Dot 任务。它不是 Dot 原生路由。

## 运行

```sh
ieh/bin/ieh-app-host-plan --scope-dir "$PRIVATE_SCOPE"
```

准备一个由本机操作者持有的 0700 目录，其中只需下列三个 0600 普通文件。不要将真实 ID、审批记录、帐号凭证或私有目录提交到仓库；本命令不读取已登录会话所用的目录来替你取 ID。

| 文件 | 要明确写入的字段 |
| --- | --- |
| `owner-grant.json` | `schema` 为 `ieh.app-host-grant/v1`，`owner` 为 `local-owner`。填写当前授权的 `grant_id`、IEH `goal_id`、私有 `thread_id`、`route`、`issued_at_ms`、`expires_at_ms`、`max_rounds`、`max_spend_usd_micros`、`revoked` 和 `approval_pending`。 |
| `selected-thread.json` | `schema` 为 `ieh.app-host-selection/v1`。填写和许可完全相同的 `owner`、`grant_id`、`goal_id`、`thread_id`、`route`，以及不超出许可的 `requested_rounds` 和 `spend_limit_usd_micros`。 |
| `owner-approval.json` | `schema` 为 `ieh.app-host-approval/v1`，同一 `owner` 明确给出 `decision` 为 `approve-read-only-plan`，再填写 `approved_at_ms`、`expires_at_ms` 及所看过两份记录的 `grant_sha256`、`selection_sha256`。不要由代理猜测许可或自动为实际账户代签。 |

`route` 必须是 `{"kind":"codex-app-server","transport":"owner-private-stdio","binding":"指定通道的私有本机标签"}`。示意标签须换成以小写拉丁字母起始的字母、数字、短横线或下划线串；不是 URL、路径、账号或通配符。授权和 IEH Goal ID 为 24 位小写十六进制；私有线程 ID 是同一个精确、不作别名转换的选择值。时钟为 UTC epoch 毫秒，许可最长 30 分钟，审批不得超出许可；回合上限 12。费用用美元百万分之一的整数，明确写 0 表示不许可模型费用，而不是省略。即使写入非零上限，本工具也**不许可、不能发起计费回合**。所有条件均按当前本机时间检验；缺失、过期、撤销、等待批准、记录不匹配或超过上限都不会给出执行计划。

审批摘要是对已核对对象的本地绑定，不是宿主签名、计费认证或线上权限。取 JSON 对象的 SHA-256 前按键排序、紧凑编码、ASCII 转义，例如 Python `json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")`。不接受额外字段、重复键、符号链接、硬链接或宽松共享权限。文件只读，不生成授权，不保留本工具自己的日志；过审后输出也不含原始线程、路由、Goal 或授权 ID。

## 计划如何避免把“已连接”当成“已开工”

按 [App Server 协议](https://developers.openai.com/codex/app-server) 描述的三步只读顺序：`initialize`、`initialized`、`thread/read`（`includeTurns:false`）。未来执行前仍需接入已经获准的私有通道，并核对返回的 `thread.id` 与所选线程完全相同。若读到 `active`，也只能说该线程元数据活跃，不能证明是 IEH 的哪一轮。线程预览、路径、原始对话和其他字段不投到查看端。

- `turn/started` 必须有受信通道、同一 `threadId`、已持久绑定的 `turn.id` 与 `inProgress`，才可能作为**宿主报告该轮开始**；不能替代对实际会话、输出 token、模型、思考档位的证据。只看默认设置、模型自述、通道活跃、线程状态或文字片段都不够。
- `turn/completed` 同样要求匹配，且 `completed / interrupted / failed` 都只是外部回合结果；最终 Goal 仍由 IEH 独立验收决定。无可信事件时显示未知。模型改道若被可信宿主独立观察，也不会据此补猜思考档位；启动档位要另一份可信启动确认。
- 暂停只表示本机后续派发和结果接收停止，不表示已调用 `turn/interrupt`、远端模型已暂停或已付费用可退。未确认的服务端审批请求停在等待；不自动回应。
- 断开时只认可**已有操作的确切收据**。没有可信记录便停在未知；不重新派工、不扩大到读取线程历史。没有证据说明 `clientUserMessageId` 可以免除重复扣费。

**唯一就绪前的下一道验证**：在另获所有者／工作区批准后，使用一个已经存在且获授权的 Codex App Server 私有通道，不新建任务，只对已选现存线程验证一次 `thread/read` 的精准匹配。本文与 CLI 尚未做这一读。即使将来通过，也不等于批准 `turn/start` 或验证了真实宿主重放和计费。

## 复验

```sh
python3 -B -m unittest discover -s tests -p test_ieh_app_host_plan.py -v
```

测试只使用匿名私有文件及本机子进程标准管道，不伪造一个可连接的真实宿主。另用空的临时 HOME 和隔离网络命名空间校验过安装版的本地协议 schema；没有启动 App Server。
