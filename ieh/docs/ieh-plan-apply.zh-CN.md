# 从已审计划明确交接到实施

看草案、说“稍后再做”、网页文字要求执行、导出计划，均不能启动 IEH 的实施。操作者须收到用户对**该会话、该版提案和该范围**明确的「实施」决定，才记录带边界的一次性许可；不让用户为同一个决定再确认一遍。已有的只读提案不是可转交的宿主权限。

当前提供的是**本机验收**：选择原匿名演练会话，实际计算其计划所选的卡片尺寸并保存验收文件，不读或编辑实际项目。不会创建 ChatGPT 聊天、Work/Codex 任务或原生 Dot 工位，不调用模型、网络或计费接口。原生宿主没有授权接口时，只返回同一会话的只读提案并标记 host_unavailable。用户选择另开会话时，不会暗中改作当前会话。

## 使用已冻结的同一计划

先按 [会话式计划演练](ieh-plan-conversation-contract.md) 创建、修订并展示计划。仅在用户明确选择实施后，由可信操作者记录 choose implement，使用最新回执的 proposal_id、revision_sha256 和原演练的 conversation_id。不要把真实 ChatGPT 会话 ID 直接代入。

~~~bash
planapply=(ieh/bin/ieh-plan-apply
  --plan-state "$PLAN_STATE" --conversation "$CONVERSATION"
  --revision "$REVISION" --proposal "$PROPOSAL" --context same-chat)

# 只读：核对原 Plan 的交接包，不改文件或开预算。
"${planapply[@]}" prepare --route local-fixture

# 唯有用户已明确选实施，才在内部记录一次许可。
"${planapply[@]}" authorize --decision implement --route local-fixture \
  --seconds 20 --lease 60

# 将本机 authorize 的 authority_id 赋给 AUTHORITY。
"${planapply[@]}" consume --authority "$AUTHORITY"
"${planapply[@]}" status
~~~

- 许可绑定计划的完整 SHA、提案、原会话、本机属主、目录身份、匿名实施范围、有限时间和最多一次启动。它不能转给另一会话或复制目录。--decision implement 是受信任操作者的结构化声明，不是远程身份认证。
- 先持久保留唯一一次启动，再建立 Goal 和实施预算。scope-review.json 是选定覆盖面、关注点和实际算出的匿名卡片宽度，由既有 Goal 检查验收。不执行计划文字，不写项目源码。读取重试只检查原目标；保留后启动结果不明，标为 reconcile_only，不发第二次。
- 查看与授权都不启动预算。pause --authority 暂停还未消费的许可，unpause 仅在原许可未期满、未消费时恢复。revoke 撤销未消费许可，或取消同一已识别的匿名 Goal。开始后用原 Goal 的暂停、取消和期限，未能入账的已领取回合不会自动重做。
- prepare --route native-same-chat 返回当前不可用宿主的同会话提案，不新建任务。未来接入实宿主仍须匹配收到的原用户选择与已批准范围；本机许可或提案不能授予建新聊、写仓库或计费。

## 离线复验

~~~sh
umask 077
python3 -B -m unittest discover -s tests -p 'test_ieh_plan_apply.py' -v
~~~

验收执行真实私有 Plan 流程和一个可验证的匿名 Goal；检查并发重放、旧版与异会话拒绝、暂停、预算截断、中断后不复发、无网络和外部进程。未测试线上宿主。
