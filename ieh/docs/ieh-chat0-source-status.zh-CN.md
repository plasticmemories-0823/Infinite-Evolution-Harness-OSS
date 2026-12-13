# 0 号只读工位状态源核查

0 在当前 Dot Chat 里读取本人已授权目标的可信结构化回执。0 不创建新 turn、联系 1–6 或读取旧消息。没有已核验的源、同目标可信回执或新鲜观测，就答「无法确认」，而不是叫工位出来回复。

## 已核实的能力

| 接口 | 可证实的范围 | 为什么不能直接接入现役 0 |
| --- | --- | --- |
| 候选 IEH MCP | 实跑 initialize、tools/list。保留 ieh_goal_status、ieh_goal_evidence、ieh_host_status、ieh_plan_preview，并新增 ieh_chat0_status；resources/list 和 resources/templates/list 均返回 -32601，未声明资源订阅。 | 0 的状态工具可挂载，但默认不附可信工位源，不等于现役 Dot 工位登记。 |
| 当前 Dot 线程工具的公开参数 | 读线程会带消息页；缺少只取生命周期的字段投影。附着任务是显示任务卡。启动子任务返回后有尽力投递的完成、失败、中断或环境断开通知。 | 读页不合规；任务卡不是订阅；新建子任务会启动工作，已有通知也不是供 0 附着现役 1–6 的验签源。 |
| 所装官方 Codex App Server 0.172.0-alpha.2 | 从空白临时 HOME 生成稳定/实验 schema；有 thread/status/changed（threadId、status），turn/started 和 turn/completed（threadId、turn），也有环境连断通知。未发现无唤醒的 thread/subscribe。 | 线程状态没有当前 Dot 工作目标、工位绑定、操作轮和授权上下文。Turn 对象含 items；不能交给 0 读取。订阅所属宿主、是否无唤醒及用户可见作用域均未验证。 |
| Codex 元数据读和认证选项 | thread/read 的 includeTurns=false 仍返回必需 preview，说明通常是首条用户消息；thread/goal/get 返回的对象可含 objective。WS signed bearer 是连接认证；attestation/generate 字段是 opaque client attestation token。 | 不能把消息预览、目标原文或整条 turn 当作去内容状态接口。连接令牌和客户端 attestation 不会替本 Goal 的回执签名，也不证明现有 Dot 子工位可用。 |

这些结论只限本次可见工具和这版生成的接口架构，未连接真实宿主、未读取任何工位现状。读本地库或看到已开始的旧记录，不等于实时工作。

## 唯一关键动作

由**现役 Dot 工作宿主**为本人当前 Goal 注册一个无唤醒、仅状态的证据源，并给到它的实际注册回执。这不是重新安装候选或打开任务卡。若宿主没有提供这个绑定入口，就不能把别的事件或手工消息伪装成正式接入。

该登记要绑定本人可见的原会话、当前 Goal 与 epoch、6 父/1–5 子、每个确切绑定和授权操作/轮；仅输出回执类型、顺序、证据引用和受信观察时间，不输出聊天、原始 turn.items、绑定令牌等；使用可核验的宿主签名或带可验证宿主身份的受信通道校验准确帧和权限。登记本身不得开始、继续、打断或发送消息。Chat 0 不持有能派工的控制对象，只收到已筛选的只读投影。

验收用已经运行且已登记的工位自然产生的一条同目标同轮 STARTED/PROGRESS：宿主验签、写入结构化台账后，0 的状态查询应显示新鲜回执，且不引入任何工位 turn 或消息。撤销、过期和绑定不符立即归「无法确认」。只有这一步真的过了才称接入。

## 可运行入口（候选根目录）

~~~sh
python3 -I -B ieh/server/ieh_parent6_source_status.py
ieh/bin/ieh-chat0 --text '0 进度' --plain
~~~

前者只探测候选 MCP 的接口清单，不调用任何 MCP 工具、不传状态路径、不订阅；后者无受信库参数时只显示「无法确认」。两者都不是现役注册工具。MCP 的实际挂载方式和默认无源行为见 ieh-chat0.zh-CN.md。
