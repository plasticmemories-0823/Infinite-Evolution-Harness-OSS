# 父 6 × 官方 Codex App Server：接收桥（只读）

候选命令：

~~~sh
ieh/bin/ieh-parent6-app-server probe
ieh/bin/ieh-parent6-app-server probe --enable-goals
IEH_CHECK_REAL_APP_SERVER=1 python3 -B ieh/server/tests/test_ieh_parent6_app_server.py -v
~~~

可执行检查使用环境自带的官方 Codex CLI、独立 Linux 网络命名空间、干净 HOME/CODEX_HOME、空工作目录和 JSONL 标准管道。没有继承账户/API 环境，没有新建会话、模型回合、审批、后台服务或公开监听；不会读取现用会话。备用程序必须由部署方独立验证来源并传确切二进制摘要。撤销时不干涉任何实际工位，只移除候选文件即可。

已经由**真实官方进程**确认：initialize 和 initialized 后仍可收发；匿名进程无加载线程；对一次性合成 UUID 的 thread/read (includeTurns=false) 与 thread/goal/get 都返回不存在，不读历史；收到真实 remoteControl/status/changed 通知。进程内 Goals 开关有/无两次均通过。匿名握手和非会话通知不表示现役工位已绑定，也不表示原生 Goal 已设置或自动运行。

## 若有受权原生接收器

AuthorizedTurnObserver 是原接收器的事件分发挂钩，不接管它的管道或创建第二个读者。将既有有效绑定的 Operation 与**同一官方接收连接上该实际 turn/start 原请求的精确 ACK**交由部署方验证；记录 Goal、席位/绑定、轮次、epoch、operation request、官方 thread/turn、连接代和原 RPC ID。只有匹配的实际 turn/started，然后同一 turn 的 turn/completed，才产生不含正文的结构观察；ACK、列表、用户文字、子工位人工回执都不是原生开始信号。若事件早于 ACK，原接收器可临时保留其受权的实时通知，ACK 对上 turn 后用原顺序提交，不允许拿历史补撰。断线撤销旧代，不能把旧回执变成新运行。Codex turn 完成不是 IEH Goal 已达成。

当前现役 IEH collaboration 工位没有这种可验证官方绑定。普通 thread/read 不订阅线程；没有许可不得 resume 扫旧线程。当前实际安装版的官方通知只带 thread/turn，并没有 IEH operation ID。仅有 clientUserMessageId 不证明持久幂等、operation 查找、旧请求栅栏或原生暂停与 IEH epoch 原子一致。因此此模块只观察，不满足旧 HostPort.submit 合同，不能拿它去领取调度。发模型烟测、署名宿主绑定、现用替换、自动唤醒和发布均不在本次范围。

依据：[官方 App Server 协议](https://learn.chatgpt.com/docs/app-server)、[OpenAI Codex Goals 指南](https://developers.openai.com/cookbook/examples/codex/using_goals_in_codex)；字段以本机实际 CLI 生成的版本协议为准。
