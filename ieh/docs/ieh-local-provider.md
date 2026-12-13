# 本机耐久提供者：一回合只调用一次，掉线先对账

此试验将 [Goal 工件循环](ieh-goal-loop.md) 接到一个**独立本机子进程**。可从头验证多轮交互和持久对账；不是 Dot 工位、Codex Work 任务、远端模型或部署。预装的 `artifact-reference` 是处理公开文本/JSON 条件的固定示例，不联网、不读已登录账号或会话、不调用模型，也没有授权任意命令。因无连接和计费接口，**不能据此保证外部模型恰好启动一次、无重复计费或已暂停**。

## 一次设定，自动走到验收

以下命令在仓库根目录运行。使用 **两份独立的私有目录**；不要拿现有会话或进程目录代替。启动 Goal 和颁发许可都不派工，最后一次 `run` 才起动本机试验：

```sh
umask 077
LAB=$(mktemp -d)
IEH=ieh/bin/ieh
G=$("$IEH" --state "$LAB/controller" goal-loop start --provider external --worker seat2 \
  --spec qa/fixtures/ieh-provider-goal.json --seconds 90 --max-turns 8 |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["goal_id"])')
"$IEH" --state "$LAB/controller" goal-provider --ledger "$LAB/provider" arm \
  --fixture artifact-reference --goal "$G" --worker seat2 --seconds 75 --max-callbacks 8
"$IEH" --state "$LAB/controller" goal-provider --ledger "$LAB/provider" run
"$IEH" --state "$LAB/controller" goal-loop result
```

样例真实调用固定子进程 3 次。控制端当面查验 Markdown 与 JSON，前两轮不达标、第三轮达标。提供者看到的只是公开任务和独立验收反馈，不知道保留规则。控制端通过前不会交付验收工件。

- 许可锁定当前启动周期、确切目录身份、Goal ID、验收规格摘要、工位号、时间和回调上限。工位号是私有项目内标签，不是宿主身份或跨帐号授权。时间上限最多 1,800 秒且不超过 Goal 自己的截止；最多允许 24 次回调。提前达到提供者上限时下轮仍排队、无人领取，不是假达标。
- `status` 查看本机许可和操作进度；`revoke` 关闭当前提供者许可且不启动任何东西。撤销不自动取消 Goal，也不操作其他程序。可用 `goal-loop pause` 停止收取新结果和下发新工作；只有实际受检查的本机子进程可被安全停止，不代表控制真实模型。恢复不增加预算。
- 许可与日志使用私有目录，不对同一系统 UID 的恶意程序做隔离。日志保留该轮操作 ID、请求及结果的摘要；先持久记录接受，再允许独立子进程进入回调。结果未确认时仅在私有提供者日志中暂存正文，收到匹配收据后删除本机日志中的结果正文，控制端仍保留其验收证据和最后工件。不要放凭证、用户历史或私有宿主 ID。

## 出故障时

```sh
"$IEH" --state "$LAB/controller" goal-provider --ledger "$LAB/provider" reconcile
```

`reconcile` **永不新派工**。它以原 operation ID 对账：

| 故障位置 | 实际处理 |
| --- | --- |
| 已记录领取，但没有已持久保存的结果 | 标记不可确认、停止。不重启回调，也不造一条回复。 |
| 本机子进程已保存结果，控制端还没收 | 仅提交那份**已有结果**，验收后领取同 ID 收据并结束对账连接。 |
| 控制端已验收，提供者没确认 ACK | 只查原有收据；对比 operation、回合、结果和工件摘要。不再发送结果，也不造下一轮。 |
| 对账摘要不匹配、授权已撤销或到期 | 停住。没有模型或重派自动兜底。 |

对账确认后才可显式 `run` 领取之前已排队的新轮；`run` 本身也是一次明确的受限工作授权，可先做同样的已有结果对账再继续。若通道交付尚未得到本机接受记录就中断，控制端可能已经标为在途。该状态**不等于工位在运行**；本原型不凭推测重新执行。未能对账的实际外部工作应交给已授权宿主核单，不应无限重试。

## 协议兼容

旧的 `{"type":"ready"}` 客户端仍可用。仅新的耐久提供者协商 `{"type":"ready","flow":"receipt-gated/v1"}`。在这一模式，控制端在非终态发送当前 `commit` 后会等 `{"type":"continue","operation_id":"刚确认的操作 ID"}`；在提供者**查实并持久保存匹配收据**之前不领取下一轮，避免 ACK 丢失时过早领取。正常运行由客户端自动确认，无需人工逐轮确认。恢复握手 `recover` 仍只对账；它不会送原提示，也不接 `continue`。

复验（Linux）：

```sh
umask 077
PYTHONPATH="$PWD/ieh/server:$PWD" python3 -B -m unittest discover -s tests -p test_ieh_provider_consumer.py -v
```

测试从真实 CLI 跑正常路径，并在生产驱动的测试观察点主动杀死**本次匿名试验进程**：已接受尚未执行、执行结果已保存但未发、控制端已入库但 ACK 未落盘。复验同一操作不会产生重复回调或重复验收。配置与测试没有创建远端任务、账单 API 或自启动服务。
