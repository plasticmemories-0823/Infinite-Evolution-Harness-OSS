# 同目标已有工位：精确接力与开工证据

目标处于 `ACTIVE`，只证明它可以继续。排队、宿主接受请求、工位领到任务和工位真正开工是四件事。没有当前新工件和可核开工，就不能显示工位工作中。用户输入、拥有者确认、正式材料以及授权也不能用假下一轮绕开。

## 可用：已有工位主动领确切新工件

此入口依赖外置 Goal 的真实 `Parent6SuccessorState`（原工件达标后，父级按明确授权给不同的新工件）。它不改写原有外置账本/训练基线，不替父级出新任务，不安装守护进程、启动模型、发消息或唤醒新/旧会话。

运行在**本已启动且同一 Goal 的授权工位**中的受信程序：
1. 用原本工位私有 grant、私有 claim 文件和当前 Goal HOME 调用 `ExistingWorker(...).status()`。只验证当前已保存目标、卷、工位/绑定代次、epoch、轮次、operation、新 `work_id`、规则及内容摘要。
2. 新工件是 `ready_for_exact_pull` 时，只有 `run_exact(reference, installed_handler)` 能在此适配器内领取。它使用后继状态库真原子 claim，和正常外置 worker 共用同一一次性 ticket。读状态不等于领取，旧 work、错误工位或轮次不被替换成当前任务。
3. 同一获准 handler 实际进入体后、做实质动作前调用 `invocation.started()`。已知当前 work / operation / worker 绑定及固定已获权 ticket 才能留下受信的 STARTED。没有 runner、提交 ACK、匹配失败、甚至已领到但 handler 没报实际开工都不是 STARTED。没有可核结果只对账；即使持久票据已写、SQL 尚未显示领取，也不重发原 operation。
4. 用户确实授权对应工作且产出实际工件后，原 handler 可调用 `invocation.checkpoint(check_id, {artifact_name: actual_text})`。它重新核定当前范围，按该新工件的冻结规则评估指定产物，只有一个此前未记过且实际通过的检查才追加同 operation 的可信 `PROGRESS`。检查没通过、空白、重复、跨进程或线程、调用已经退出、授权撤回或无原 STARTED 均不能续亮。只入库证据摘要，不复制产物正文、私聊、令牌或模型日志。这里没有定时心跳。
5. 原工位仍用既有 `ieh-parent6-external ... submit --operation OP --result -` 交付并独立验收。这个接力模块不自拟结果、不替验收、不替全局关闭 Goal。

```python
from ieh_parent6_worker_handoff import ExistingWorker

worker = ExistingWorker(state=owned_goal_path, token_file=own_existing_grant)
view = worker.status()
if view["phase"] == "ready_for_exact_pull":
    result = worker.run_exact(view["work"], already_installed_worker_handler)
```

这是装到已有程序 handler 的 Python 接口，不接受任意用户命令/代码或“正在运行”布尔值。工位身份来自当前同一 Goal 的受信本机运行和短期权限，操作系统同 UID 仍是可信边界，不是多租户隔离。

只读查询，不要用它触发调度：

```sh
./bin/ieh-parent6-worker-handoff --state "$STATE" --token-file "$OWN_GRANT" \
  status --expect-operation "$CURRENT_OPERATION" --expect-work-id "$CURRENT_WORK_ID"
```

`start_observed` 只说明精确回执已看到，不证明进程一直在线。只读 `active_work_confirmed` 仍受最后可信 STARTED/检查 PROGRESS 的 15 秒窗约束。过期/断线无新实测进展就是无法确认；不能靠钟点保持绿灯。普通外置工位运行的真收据由原状态板读；本模块不会把不同路径的外置 STARTED 冒充成本 handler 执行。

## 已经在线的工位：等下一项、连续领取

先通过外置入口完成首项。父 6 使用[前台守望](ieh-parent6-continuity-watch.zh-CN.md)核对计划并排入后继。原工位可在同一进程里调用 `follow`，不再等父 6 逐轮发提示。前提是这个工位已有受信任的处理函数，且知道**本席获准的工作摘要和顺序**。IEH 不加载外来脚本，也不把计划中的文字当命令执行。

父 6 在可信程序内只为本席计算连续获准的 `ready` 项，遇到待批、待材料或待宿主项就停。不要把全量清单、其他席的任务或父钥交给工位：

```python
from ieh_parent6_successor import work_identity

approved = []
for item in remaining_items_for_this_seat:
    if item["condition"] != "ready":
        break
    ref = work_identity(item["work"], goal_id=goal_id, project_id=project_id)
    approved.append(ref["work_sha256"])
```

这是含 Goal、项目、工作正文和验收规则的绑定摘要，不是清单文件的 SHA-256。工位从上一次已核对的外置提交回执取 `operation_id`、`round` 和 `goal_epoch`。在**已有程序**中只传本席尚未做完的摘要：

```python
from ieh_parent6_worker_handoff import ExistingWorker

worker = ExistingWorker(state=owned_goal_path, token_file=own_existing_grant)
if approved:
    report = worker.follow(
        already_installed_worker_handler,
        after_operation=previous["operation_id"],
        after_round=previous["round"],
        expected_epoch=previous["goal_epoch"],
        approved_sha256=approved,
    )
```

处理函数与 `run_exact` 相同：实际进入时调用 `invocation.started()`，完成时用该次 `operation_id` 通过原 `submit` 提交。函数须在提交后返回，不能仅把任务转给另一个进程就返回。程序只核对回执，不替工位补开工或生成答案。

- 同一工件第一次验收未过时，只有原账本已明确给出同工件、下一轮、不同操作号的后续授权，才继续；重复失败证据转 `needs_parent_review`。不重跑旧操作。
- `approved_work_exhausted` 表示本席清单已走完，**不表示 Goal 验收通过**。全局验收仍由父 6 执行。`last_settled_work` 仅指本次接续确实核到的最后一项，不是原生宿主在线证明。
- 工位或进程重连后，先对账。若上一次已有确切结算、工件仍在，且下一项尚未领取，可从该收据和剩余摘要继续。已领未开工、已开工无结果、预留票据没有确认、授权被替换或旧账被替换时，不会再执行原项。看到 `reconcile_only` 请按原操作号查 `result`，不要删票据、换工位或重复执行。
- 可传 `stop=threading.Event()`，调用其 `set()` 结束等待；这不会中断已进入的处理函数。每次等候默认无超时，`timeout_seconds` 可限制每次等候，`poll_seconds` 默认 1 秒。父 6 的守望停止不等于工位撤权；要阻止新的领取，应暂停 Goal 或撤销工位授权。

只需查看**确切下一项**是否就绪，可以用只读等待。下面是一次最多等 30 秒的检查；设为 0 即查即退。没有这些原始回执或摘要，不猜下一轮。

```sh
./bin/ieh-parent6-worker-handoff --state "$STATE" --token-file "$OWN_GRANT" \
  wait-next --after "$PREVIOUS_OP" --round "$PREVIOUS_ROUND" --expected-epoch "$EPOCH" \
  --work-sha256 "$APPROVED_WORK_SHA" --timeout-seconds 30
```

`waiting_for_successor` 表示尚未排入，`ready_for_exact_pull` 只表示可领取。二者不写库、不领取，也不证明工作已开始。运行 `python3 -I -B tests/test_ieh_parent6_worker_follow.py` 可用临时匿名 Goal 验证五个原进程连续处理各自的工作、断点恢复、双重领取竞争和暂停，不会连接原生宿主。

## 未核实：自动接回现有五个原生 Dot 工位

本机实际自检过官方 `codex-cli 0.172.0-alpha.2`：
- 在临时空 HOME/CODEX_HOME、断网、无账户/密钥的环境运行官方 `app-server generate-json-schema`，真实 stdio `initialize`、`initialized`、`thread/list` 成功，空白范围没有线程。
- 本机该版本的 `thread/resume` 需要宿主自己的 `threadId`。`turn/start` 和 `turn/started` 的线程/turn 也属于该宿主；`thread/status/changed` 是线程/状态。没有本项目已有五个 Dot 子工位与其用户权限、同 Goal/project/work/operation 的绑定或正在运行证明。没有尝试把真实 Dot ID 填进匿名 Codex 或创建另一线程。
- [官方 Codex App Server 文档](https://learn.chatgpt.com/docs/app-server) 说明的是嵌入自己的 Codex 客户端、恢复其 Codex 线程并接收事件。不能由协议可握手推出拥有当前 Dot 子工位的原生权限。仓库旧 `ieh_goal_host_adapter` 明示 synthetic，仅适用于匿名测试适配，不是合法正式宿主。
- 当前对话能手工给已有工作单元续发，并不证明一个可安装在 IEH 的、跨断线/重启、可签真实工位回执的公开端点。尚未核得这种入口；不假承诺 24 小时，不连未知端点、不查历史/凭证、不装唤醒服务。没有合法原生权限时，只有仍在运行且已经授权的本机 worker 可用上述外置接力。该 worker 停止后，等待主人真实可用入口或对账，而不是造工位。

## 独立复验

合入后继 API 后，在候选包根目录：

```sh
unshare -Urn -- python3 -B -W error::ResourceWarning tests/test_ieh_parent6_worker_handoff.py
```

测试在私有匿名 HOME/Goal/工位授权内，用一个早已运行的本地 worker PID 完成原项、领不同新 work、记录 STARTED 与有证据的 PROGRESS、交真实 MET。另测并发只调用一次、未知投递只对账、缺 handler/错 scope/旧 work 拒绝、旧 STARTED 过期、错误检查/重复/跨线程/非运行期不能写进展，CLI 只读前后字节不变。它证明本机外置接力，不证明线上现役 Dot 已安装/已续跑。
