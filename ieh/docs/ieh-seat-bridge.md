# 把同一项目的真实工位接到 IEH（本机）

这条桥是一个**受信根操作员主动推送**的入口。它把明确登记的真实运行回执和单独获准向用户发布的原话推给 [私有工位看板](ieh-seat-feed.md)。它不是宿主订阅插件：不会自动找 Dot、读取聊天或模型思考、扫日志、接入未授权账号、上传内容或发起任何任务。如果当前宿主没有可靠的公开状态回执或接入权限，工位就保持“未知”，不是“已暂停”“已完成”或“后台可能在跑”。

## 1. 为一个项目开一个独立本机看板

需要 Linux、Python 3.10+，不需要登录/API Key。先在一次性本机范围验收，不要指向正在使用的正式/预览目录、已有 Goal 工作目录、真实聊天数据目录，也不需要改云映射。

```sh
scope="$(mktemp -d)"
feed="$scope/view"
bridge="$scope/bridge"

ieh/bin/ieh-seat-feed --state-dir "$feed" init
ieh/bin/ieh-seat-bridge init --bridge-dir "$bridge" --feed-dir "$feed" \
  --project local/ieh-demo
ieh/bin/ieh-seat-bridge bind --bridge-dir "$bridge" 5 \
  --source verified-producer-5 --mode local-runner --allow-goal --allow-replies
```

- `--project owner/repo` 由根操作员明确选为这一份工作台的同一仓库，不会被 IP、模型回复、其他人的写入或远端用户名自动修改。它是本机范围标记，**不是远端身份认证**。一个 feed 只可绑定一个桥；不会混用第二个项目或已有映射。另开项目或更换 feed 存储用新专属私有目录。
- `--source` 用本机匿名别名而不是实际宿主会话 ID。按 1–6 席逐个明确登记。任务更换要先撤销再登记，生成新的任务绑定，旧回执不自动接过去；不会覆盖已登记的其他任务。
- `--mode local-runner` 仅交给这个任务真实执行端或控制进程；`--mode verified-host` 仅交给拥有**真实宿主结构化任务状态**的受信根适配器。自动轮询宿主或假定存在的接口，不是本版能力。
- 文字默认不接入：`--allow-replies` 和 `--allow-goal` 是独立批准开关。回复默认只保留最新一条，只有同一受众明确需要有限历史才加 `--history`。这条桥不采用户发言。
- `$bridge/seat-5/runtime.grant` 与 `$bridge/seat-5/publisher.grant` 是两种本机凭据；文字无授权时不生成后者。只交给实际对应的运行源或获准签发成品的根发布方。在私有目录本地使用，不发聊天、放环境变量、传浏览器或提交仓库。同一 OS 帐号能改自己拥有的文件，因此签封证明“这份收据来自受授权根或发行角色”，**不能替代数据真实性、权限判断或宿主远程背书**。

## 2. 根操作员如何推一条经过核实的状态

只从明确对应上面这个任务绑定的**可信结构化回执**提取固定事实：如执行端真正进入计算、实际观测到它还在工作、真的在等输入/批准或暂停、真实的进程退出码。以 `verified-host` 接线时，只在所用官方工具或宿主明确给出已登记任务的直接状态，且用户允许显示该状态时做转换；没有接口时不写猜测的 API，不订阅代理事件正文。会话存在、代理活跃标签、计划形成、心跳、看到上一条回复或猜测的模型不算工作。

将已经核实的单个 **JSON** 事件从本机私有 stdin 送入签发器和应用器。固定形状如下，只有 `seq`、`at`、`kind` 和 `proof`，时间由可信执行方在观测时获取，不是重新派单或回放时临时重写：

```text
{
  "seq": <当前绑定下一个整数，自 1 开始>,
  "at": "<可信执行方的 UTC ISO 时间，毫秒与 Z，例如格式 YYYY-MM-DDTHH:mm:ss.sssZ>",
  "kind": "state",
  "proof": { "authority": "local-runner", "event": "<某个真实工作事件>" }
}
```

可接受的真实事件：

- `work-started / work-observed / work-resumed` → 工作中；必须是真实任务操作或重新确认仍在做，不是盲续期。
- `waiting-for-input / waiting-for-approval` → 等待；`work-paused` → 暂停；`evidence-lost` → 无法确认。没有足够把握时可不推，已活跃状态会按看板租期失鲜。
- 本机 `proof.event = "process-exit"` 另加真实 `exit_code`：0 → 完成，正数 → 失败，负信号 → 停止。它必须来自这个确切已登记进程的直接 `wait()` 或等价核实。
- 选了 `verified-host`，则 `proof.authority` 也必须是 `verified-host`。只有该宿主对确切任务明确证实 `work-completed / work-failed / work-stopped` 才可转换为终态；禁止把整个聊天空闲、收到一条 Done 或回复、自报思考档位当闭环。
- 状态证明超 3 秒或来自未来（>250 ms 偏差）拒收，避免把缓存中的工作重报为正在做。源保持真实顺序；没有状态时不补造。此版看板以收到已授权回执的本机刻度显示，不能回填真实宿主的旧时间。

通过管道传的是所选的**最小投影**，不是宿主事件、任务日志、模型历史或环境变量：

```sh
# produce_verified_state_json 表示你已接好的、获准提供活动证据的本地适配器，
# 不是本包命令；不要用 tail、cat 聊天导出或代理事件流替代。
produce_verified_state_json |
  ieh/bin/ieh-seat-bridge seal --grant-file "$bridge/seat-5/runtime.grant" |
  ieh/bin/ieh-seat-bridge apply --bridge-dir "$bridge"
```

不同角色共用**一份每绑定的连续序号**，由化简后的根适配器按实际提交顺序分配。不从自然语言中猜事件；宿主不能提供可核实序号时，不把缓冲原始事件当回放。收到 `accepted` 才是新发布，`duplicate` 不续租也不插入第二条；短窗口内同序号不同已投影内容报冲突，已有更旧序号不复活。`apply` 每次只读标准输入、顺序处理至多 64 条签封 JSONL；失败前已明确接受的内容不自动回滚，建议首次每条单独确认。缺失原收据不编造历史：由根确认未接受的新事件再填该位置，否则保留未知或重新登记。

## 3. 如何转发单独批准的真正用户更新

先让真实负责的工作源产出独立的对用户成品或已核实进展，由其或根操作员在正确的一对一受众上明确标记 **可公开给用户**。只有这段确已通过批准的用户可见渠道发出并得到相应确认时，才取原文投影。此桥**不负责发送 ChatGPT、邮件、Slack 或 GitHub 消息**。不得从代理回传的内部事件、聊天、控制台、工具原始输出、文件、测试问答、记忆、环境变量或未登记工位中摘录改写成“对用户原话”。

使用 `publisher.grant` 的投影精确如下（`text` 只放单独批准的原话；示例形状不是运行结果）：

```text
{"seq": <下一个序号>, "at": "<实际发布确认时间，UTC 毫秒>",
 "kind": "reply",
 "proof": {"approval": "可公开给用户",
           "release": "already-visible-user-update",
           "text": "<确实公开给该用户的原话>"}}
```

把这一条交给上面的 `seal` + `apply`，改用 `publisher.grant`。不可把其密钥、讨论内容或签封 JSON 输向第三方。若内容包含私密信息、内部推理、测试问答、密钥或不属于选定受众，**不要签封**；看板附加的常见密钥拒收判断不是通用脱敏。

目标可以单独批准：`kind:"goal"`，`proof.release:"approved-visible-goal"`。中途接入只写这段可显示目标，不会伪造计时。确有新目标真实起点时，受信执行端在该边界调用 `witness-start --grant-file "$bridge/seat-5/runtime.grant"`，stdin 为严格的 `{seq,at,text}`（同一个已批准目标，序号与将要发布的目标一致）。执行端返回的 `{at,tag}` 可由发布方作为 `proof.anchor` 附上；签封和应用需在 2 秒内完成，否则应以未知时长发布目标文字。双角色必须对同一项目、同一任务绑定、同一序号和同一原始目标文字匹配。不能用发布位置、已工作多久的估算、历史页面时间或模型自述代替起点。

## 4. 打开、撤下或复验

```sh
ieh/bin/ieh-seat-feed --state-dir "$feed" serve --port 18765
# 在另一个本机终端取得它生成的私有查看链接；不要贴进截图或发给第三方。
ieh/bin/ieh-seat-feed --state-dir "$feed" view-link --port 18765
```

撤下前先核对所选 5 席仍是此任务。根先停桥，再通过 feed 的既有明确操作撤下**这一个**展示数据；不停止宿主任务，也不会从客户端已保存的截图中抹掉文字：

```sh
ieh/bin/ieh-seat-bridge detach --bridge-dir "$bridge" 5
ieh/bin/ieh-seat-feed --state-dir "$feed" withdraw 5
```

`detach` 本身只撤这条桥的旧授予、拒收旧签封；不能冒充已清理前端。不要绕过桥直接往其席位发信、改绑或换 feed 数据库；不手工删除映射去变更它的项目归属。浏览器仍只有回环只读 API，未登记或已撤回的工位显示未知；看不到宿主事件不是错误完成。

独立验收：

```sh
python3 -B -m unittest discover -s tests -p test_ieh_seat_bridge.py -v
python3 -B qa/ieh_seat_bridge_acceptance.py
```

验收以一次性的 0700 目录和独立回环端口，运行一个真实匿名本机计算子进程。其专用成品通道与 stdout/stderr 分开，只有有权限的根发布方能把核对后原话转发到看板。检查真实工作状态和退出、授权外拒收、过期拒收、重复不刷活跃时间、撤下与重新登记后旧回执不复活。验收不访问用户宿主、私有对话、模型额度、GitHub 或线上预览。

已接入可信回合来源时，可选[直接显示本轮阶段、配置与宿主所报参数](ieh-turn-view.md)。配置与实际回执始终分开。
