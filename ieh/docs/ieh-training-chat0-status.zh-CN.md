# 用 0 号查本轮训练

例如在候选环境问「0 训练进度」。0 不是工位，只查询宿主已明确绑定的本轮匿名训练状态，不联系、唤醒或派工给 1–6。普通聊天、把进度和批准/应用/重跑混在一起的指令，都不调用训练读端。训练绑定缺失或不相符时回答「当前轮训练进度无法确认」，不搜索旧训练或旧 Goal。

## 候选使用

从明确选定的本轮 Training 收据取得准确的 scope ID，使用同一个专属私有状态目录：

~~~sh
bin/ieh-chat0 --text '0 训练进度' \
  --training-state "$TRAINING_STATE_DIR" --training-scope-id "$TRAINING_SCOPE_ID" --plain
python3 -I -B server/ieh_training_mode_status.py \
  --state "$TRAINING_STATE_DIR" --scope-id "$TRAINING_SCOPE_ID"
~~~

要使用候选 stdio MCP，在进程启动时由宿主固定 IEH_CHAT0_TRAINING_STATE 和 IEH_CHAT0_TRAINING_SCOPE_ID。工具清单此时可见 ieh_chat0_training_status；工具参数只能是空对象，不接受新目录、scope、原文、批准或授权。现有 Goal 进度工具和默认工具清单不因这些新增代码而改成训练状态。

## 为什么这样显示

- 选源或候选留档只显示其已知阶段，不推断已验证改进。
- 评估留档不能证明工位当前还在执行。待对账直接显示无法确认。
- 独立验证已过且待批准，必须有同轮候选和独立证据各自的可核对摘要；这不代表已应用到现用。
- 已拒绝就说已拒绝，不透传底层日志或候选正文。
- 框内只保留语言白名单和阶段，不返回 scope、密钥、种子、证据摘要、其他源结果或文件路径。状态源异常、观测过期或 scope 不符时，不读任何候补来源。

训练读端调用本轮状态的只读快照，不执行评估、签名、审批、应用、发布或联网。本件仍是隔离候选，不声称现用 Dot 已挂载。
