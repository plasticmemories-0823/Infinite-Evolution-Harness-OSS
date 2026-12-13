# 目标模式：一次设定，按验收结果自动续下一轮

此入口可以运行**自行定义的工件目标**，不限于历史版本内置的 Math / Format 任务。每轮交回一组文本文件（包括 JSON、Markdown 等）；IEH 按操作者在启动时冻结的规则检查真实文件。工位说“已完成”、请求发送成功或界面亮起都不能让目标通过。未达标时，**验收记录与下一轮请求在同一个持久事务中写入**；当前署名工位会拿到前次文件、公开失败项和新的操作 ID。达标、暂停、取消、等待输入/批准、时间或回合预算到限都会停止派新工作。

两条提供者路径：
- `local-reference`：随附的无网络、无模型参考进程。一次 `start` 能自动完成多轮，可复验续跑，但这不是 Dot 或真实 AI。
- `external`：真实可用的本机 JSONL 工位协议。已经获准的适配器接入后，发一次 `ready`；IEH 自动按结果向**同一连接**连续发后续请求。CLI 不创建、计费或猜测任何模型宿主。没有实际连接的 Dot、Codex 或 Work 工位，一律不要当成已接入。应用只依赖 Python 标准库和 Linux；不在关机后或没有提供者时自行工作。

## 一分钟跑通

在仓库根目录执行；`--state` 是一个新建的私有目录，每个目标用自己的目录。

```sh
umask 077
RUN=$(mktemp -d)
ieh/bin/ieh --state "$RUN" goal-loop start --provider local-reference \
  --spec qa/fixtures/ieh-provider-goal.json --seconds 60 --max-turns 8
ieh/bin/ieh --state "$RUN" goal-loop evidence
ieh/bin/ieh --state "$RUN" goal-loop result
```

样例需要一份双语说明和一份 JSON 状态表。说明第一次有标题、第二次补术语、第三次加字段；第一和第二次均**未通过**。最后 `result.artifacts` 是验收过的文件名和**实际正文**，`latest.artifact_sha256` 是整组规范 JSON 的 SHA-256。运行中的工件不作为验收结果导出。输出一直是数据，不会自动执行代码、命令或文件路径，也不覆盖现有项目。

## 设置自己的目标

任务格式如下。每次回复都提交**完整工件集**而非补丁；可以先交不完整的版本。这些是验收范围的明确条件，不是通用的代码质量、画面审美或自然语言证明器。

```json
{
  "goal": "让工位说明与机器可读状态一致",
  "context": "说明写上工作中；worker.json 的 active 应是布尔值 true。",
  "artifacts": ["guide.md", "worker.json"],
  "checks": [
    {"id":"status-word","artifact":"guide.md","kind":"text-contains","value":"工作中"},
    {"id":"active-flag","artifact":"worker.json","kind":"json-equals","pointer":"/active","value":true}
  ],
  "holdout": [
    {"id":"no-obsolete","artifact":"guide.md","kind":"text-excludes","value":"永久离线"}
  ]
}
```

为便于跨平台，此版工件名只接受字母、数字、下划线和短横线组成的路径段及文件扩展名。所有正文支持中文。可用检查为 `text-equals`、`text-contains`、`text-excludes`、`min-bytes` 和 `json-equals`。后者只接受受限路径和有类型的 JSON 标量；字符串 `"true"` 不是布尔值 `true`。所有公开要求满足后才执行保留规则；仅返回整体是否通过，不向提供者投递保留规则、值或失败数量。公开失败则 `holdout_passed` 为 null。私有状态目录和验收规格在本机操作者的信任范围内；它们不能对同一系统帐号下恶意运行的进程保密，不要写入凭证或私人会话。校验能力以规则为限，不等价于任意目标都能判对；需要更强测试的代码贡献可单独走既有冻结工件验证。

## 对接外部工位：一个握手，持续处理

```sh
RUN=$(mktemp -d)
ieh/bin/ieh --state "$RUN" goal-loop start --provider external --worker seat2 \
  --spec qa/fixtures/ieh-provider-goal.json --seconds 600 --max-turns 12
ieh/bin/ieh --state "$RUN" goal-loop channel --worker seat2
```

受信任工位用 stdio 启动或连接最后一条命令。使用 UTF-8、每行一个 JSON 对象；不得混入日志。协议示意（`…` 替换为收到的数据）：

1. 工位写 `{"type":"ready"}`。IEH 发 `{"type":"request","request":{…}}`。私有目录权限绑定操作者，`--worker` 只限定逻辑工位，**不是跨帐户身份认证**。
2. 工位处理后，写 `{"type":"result","operation_id":"…","result":{"reply":"工位原话","artifacts":{"intro.md":"…","states.json":"…"}}}`。没有该回合实际可显示回复时，不得编造；本协议不能替浏览器授予原话的显示权。
3. IEH 发 `{"type":"commit","number":1,"operation_id":"…","status":"queued"}` 并立即发新的 `request`（无需再次 ready）。若独立验收达标，最后发 `{"type":"stop","status":"completed"}` 并退出。程序暂停/取消时也会发 stop；该消息只表示 IEH 停止收取结果或派发下一轮，不能中断未实现取消的外部模型。
4. 可拆成 CLI：`goal-loop claim --worker seat2` 领取，`goal-loop reply ID --worker seat2 --result -` 从 stdin 接收一份结果；`receipt ID --worker seat2` 核对工件与回执摘要且永不派工。未收到结果不可写成已完成。

## 掉线、重启和暂停

- 一轮的唯一 operation ID 在请求交付前已持久化。连接掉线的 `waiting_reply` **并不证明工位仍在线或正在生成**，收到和完成应另有真实宿主证据。
- 正常 `ready` 看到已经在途的操作只返回 `in_flight`，不重发原任务。需要对账时，用新连接发 `{"type":"recover","operation_id":"…"}`。若结果未入账，只收到 `{"type":"reconcile","operation":{"action":"lookup_existing_result_only",…}}`，**没有原任务文本，不准再调用模型**。提供者只能查询其持久操作记录并交回已产生的结果。若已入账只返回独立收据，承认或补交完成后连接关闭，不会因对账而发下一个任务。没有外部收据时停在不可确认状态，不承诺外部的 exactly-once 或不重复计费。相同 ID 重交相同内容不重复入账，冲突内容拒收。
- `pause`/`resume`/`cancel` 为拥有者 CLI 控制。暂停时既不派新任务也不让迟到回复入账；恢复不增加预算或重发已领取操作。暂无人工决策时可 `block approval` 或 `block input`，批准后显式 `resume`。已取消、达标或预算到限不能靠重启恢复。
- 有状态的 UI 应提交 `--if-goal EXACT_GOAL_ID --if-revision REV`，从上一次真实状态读取二者；旧画面的暂停不应作用于新状态。此本机入口不赋予网页或只读查看者任何写权。
- 意外关闭本机参考提供者，可用 `goal-loop run` 从持久状态继续；已验收的轮次绝不重做。至多重算同一 ID 的**纯本机、无副作用**工件。对于外部工位只允许对账。截止时间按实际经过的墙钟/单调钟（较早者）判断；暂停不延长授权，主机换启动周期后失效。服务不是永久在线后台。

复验：

```sh
umask 077
PYTHONPATH="$PWD/ieh/server:$PWD" python3 -B -m unittest discover -s tests -p 'test_ieh_provider_loop.py' -v
```
