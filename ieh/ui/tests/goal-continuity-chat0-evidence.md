# 0 号只读续做证据

以 exact `goal-continuity-core-final` 叠已冻工作台为底。现有 `ieh-chat0` 和 MCP `ieh_chat0_status {}` 签名、作用域配置和动作集合不变。0 只读固定的当前 Goal、原项目、真实外置结构化账本；不传 Plan、父钥、工位授权或内容，也不发送消息、触发执行、中断或新派工。普通聊天及混合执行请求仍不调用读取器。

只添加有来源的短句：

- 现成已授权轮次在真实队列里，但没有开工，显示「第 N 轮已排队但未开工（续做故障）」；不说工作中。
- 领取、发送或结果尚未对账，显示「等待原操作对账，当前未确认运行」。
- 工作中仍只走原有的真实同轮新鲜开工/进展回执，不用列表、启动配置、文字、旧终态或渠道在线推断。
- 过期的可信开工回执另作历史，当前不可确认；明确无后续时只说尚无获准下一轮。错 Goal/项目、无库或断开不猜也不退旧库。
- 没有进入结构化安全证据的卡点不猜。0 不打开包含计划正文的文件；工作台可在宿主明确钉住计划时另显示计划标记。

## 断网匿名验收

~~~sh
python3 -I -B -m unittest discover -s tests -p 'test_ieh_chat0_continuity.py' -v
python3 -I -B -m unittest discover -s tests -p 'test_parent6_chat0*.py' -v
python3 -I -B -m unittest discover -s tests -p 'test_parent6_external_status.py' -v
python3 -I -B -m unittest discover -s tests -p 'test_parent6_external_integration.py' -v
~~~

四组实际通过 **3+14+9+10 = 36 项**。真实匿名 CLI 原轮 MET→程序 tick 发不同任务→实际队列→真领取→原工位进程 STARTED→按真实 receipt 的过期时钟投影→可信终态。实际 MCP 与 CLI 输出一致，工具僅接空参数，唤醒参数拒绝。读取前后台账内容/时间/布局未变；错 scope 和物理源失踪不走其它账本。测试不生成数据库证据而只走产品许可接口。

原主目标另经明确授权做过真实同项目 R2 只读对账：队列、领取未开工、真 STARTED 和自然过期皆实际观察。过期时运行中的旧 0 不报假运行，但缺明确过期句；未部署候选同一授权源只读能明确「第 2 轮开工回执已过期」。本席 live R2 另已真实结算、读回 MET；这不是此隔离补丁已经部署或总目标验收的证据。未领取 Watch 的下一项。
