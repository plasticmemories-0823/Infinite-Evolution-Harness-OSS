# 计划模式：原会话验收

这个验收区分三件事：用户看到了哪一版、本人是否批准这版、原工位是否真的开工。批准只允许**当前计划执行一次**。没有可信回执就报无法确认，不用上一轮的状态补上。

## 可以先复跑的本机验收

从解包后的 `ieh/` 运行以下命令。需要 Linux、Python 3 和可用的用户／网络命名空间 `unshare -Urn`。测试自己建匿名 HOME、Goal 和钥票，不读取你的记录，不连接网络、不发送消息：

```sh
outer="$(readlink /proc/self/ns/net)"
unshare -Urn env -i PATH=/usr/bin:/bin LANG=C.UTF-8 \
  IEH_QA_OUTER_NETNS="$outer" /usr/bin/python3 -I -B \
  tests/test_ieh_plan_retained_room_acceptance.py
```

验收走实际 `ieh-plan-room-relay`、`ieh-plan-work` 和 `ieh-parent6-external`。它让匿名原工位领取并开工，批准改稿后的当前版，再验证三次并发领取只有一次执行。结果由隔网子进程实际算出；同一原 Goal 操作仅追加该 Plan 的 `CLAIMED`、`STARTED`、终态三个摘要，原 Goal 不结算、不续轮。另验错人、错会话、错卡、旧版本、缺一条可信核对、用别的工位领取，以及领取前明确撤回。这些都不能启动该计划。

其中房间、卡片和入站选择是匿名测试数据。真实的本机执行和回执不证明实际 Dot 用户批准过，也不证明已接入原生 Dot/Codex。

## 真实原会话只需要一次决定

具体命令见[原会话薄桥](ieh-plan-room-relay.zh-CN.md)与[外置计划入口](ieh-plan-work.zh-CN.md)。真实验收全程走薄桥，不拿底层旧批准代替本次回执。根需要核实这是本人的原私聊、现有外置 Goal 的确切项目，以及同一活跃原工位和原操作。有一项对不上就等待，不开新工位。以下步骤由能够核实消息来源的根宿主执行，普通用户不需要拿钥匙、读 ID 或运行审批命令：

1. `prepare` 绑定当前修订并给出完整问题、选项和确切房间，**没有发送**。允许开展这次验收时，根才原样用官方询问工具展示；收到实际成功受理回执后用 `register` 落账。受理不是已读，更不是已批准。发送状态不明时不重复发卡。
2. **现在才轮到用户决定**：在同一张当前卡上选择「实施这版（当前会话）」或「暂不实施」。一般的「继续」、另一个会话的回复、旧卡、仅已读或助手转述，都不算。这一步不能用匿名测试或之前的批准代替。
3. 根从可信当前来件取确切消息 ID，按 `lookup-decision` 给出的范围只读那一条。ChatGPT 原会话走 `receive-chatgpt`：宿主须在 `register` 绑定官方证明的那张卡及其回复引用，不能把卡片 ID 当成回复引用。缺这个绑定，只能等待核实。已验证并规范化的宿主封套走 `receive`。若本人、房间、卡片、当前版本、明确选择或未撤回有一项不能核实，就不授权。换稿后只接受新卡上的新决定。
4. 批准后状态为 `approved_waiting_original_worker`；这时尚未领取或开工。由原外置工位用自己的已授权 grant 和原轮 claim ticket 执行 `ieh-plan-work worker-run`。只有同操作可信 `start_observed` 才报「曾开工」，还要有 `terminal_observed` 才报结果；未见终态只对账，不重跑。核实计划结果时，另对照原 Goal 仍在原轮，没有新任务或唤醒。

```sh
./bin/ieh-plan-room-relay --plan-state "$PLAN_STATE" --expect "$REV" status
```

`status` 是只读。准备、展示、批准、领取、真实开始和终态各自有证据；旧的开始回执不能显示成现在还在工作。匿名验收之外，真实用户的当前卡和同操作原工位回执仍需由被授权的原会话现场核实。
