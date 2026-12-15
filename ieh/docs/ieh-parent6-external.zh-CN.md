# 外置 IEH：按同一个目标继续

**保留现在的 Dot 对话和现有 1–6 号。** 外置版是一套可以在原 Dot 云电脑直接运行的文件，不需要新安装器，不改现用安装、模型设置或插件，也不要求 API Key。它只在你已有的授权、配额内工作，不提供无限账号额度。

## 平时只要这样说

- 「用外置 IEH 继续当前目标。」保留原目标，只在初次接入时把对应工作授权交给已存在的工位。6 负责 1–5，不再创建已经匹配的席位。
- 「0，做得怎么样了？」0 是 Dot Chat，不是第七个工位。只查当前目标获准的结构化回执；不联系、不唤醒、不取消、不重新派工，也不看工作聊天。证据不足就答「无法确认」。
- 「暂停这个目标。」停止后续领取，以当前授权和原操作的证据复核后再继续。暂停不代表正在进行的外部操作已经结束。

Dot 与 6 默认不私发聊天内容。只有你明确要求、并能在你的对话核对的转达和答复才可以发送；工作回执不能冒充用户可见消息。6 给获准的 1–5 交接同一目标的工作不受此限制。

## 从已经解包的目录运行

在当前获准的 Linux 云环境，用 Python 3 和同一个私有工作目录。将候选解包到**新目录**，保留旧版及原状态，不装依赖、不开公网服务。可先用 `tar -xzf "$bundle" -C "$new_dir"` 解包，在解包根目录运行 `sha256sum -c IEH-external-SHA256SUMS`，再从新的 `ieh/` 运行。旧环境依靠同一原 HOME 保存当前 Goal；别为真任务换成临时 HOME。

```sh
./bin/ieh-goal --status
```

只有还没有目标时，才执行一次 `./bin/ieh-goal '目标原话'`。已保存的目标不再录入。输出的 Goal SHA-256 应在外置接力中保持不变。这个命令的「已保存」不表示工位工作中，也不会替换其他未完目标。

初次仅在需要设定拓扑时，用你这次选好的模型和档位执行 `./bin/ieh --state "$init_state" init --model "$model" --effort "$effort"`。对现有工位不重新运行创建流程。若返回 `host_unavailable`，只能说本机计划已保存，并不影响已授权工位通过外置入口工作；不能声称原生宿主已接通。

## 一次接入，工位自己领后续

6 先核对同一目标、私有状态路径和你已经批准的验收规则。只给现有、可核验且获准的 1–5 匹配独立权限，同一席不重开、不重复分配，也不拿环境标签或聊天自报当身份。执行权限不交给 0；工作凭证不贴进对话、命令参数值或公开文件。

1–5 只用本席独立凭据读本席工单、登记本席实际开始和提交本席工件给原 6。禁止对子席互发成果、共享密钥、互派或替领；有依赖也由 6 按独立验收判断并重新签发给接收席。单席上传只结算原 operation，即便首次 UNMET 也不会创建下一轮。验收结果未通过且原 6 看过完整回执和已发布的原工件时，由原 6 按下文逐轮审核授权。单个工位交件合格还不能结束目标。所有仍获授权的工位须在同一有效阶段通过冻结规则且无待对账操作，再由父 6 明确验收。Goal 没有默认轮数上限；每一轮都需要正确的当前权限。

从包内的 `ieh/` 运行。命令里的变量由已授权的操作者设置，不把示例机械套到现用任务：

**父 6，仅初次或核对当前接入。** `$state` 是现有的、权限 0700 的绝对私有目录；必须位于可保留的云盘。父级在该目录外只生成一次独立 0600 凭证文件 `$parent_key`，内含随机 64 位小写十六进制字符；不需要 OpenAI API Key。已有凭证不覆盖。也可由可信运行器提供继承的 `--parent-key-fd`，不把值写进命令。

```sh
parent() { ./bin/ieh-parent6-external --state "$state" --parent-key-file "$parent_key" "$@"; }

parent setup --rules "$rules"
parent assign --seat "$seat" --worker "$worker_id" --binding "$binding_id" --token-out "$worker_token"
```

`$rules` 是用户认可的私有 0600 JSON，包含 `schema:"ieh.parent6-external-rules/v1"`、允许的 `artifacts` 和具体 `checks`。没有规则时保存在 `pending_owner_rules`，不可开工。绑定一席时使用该现有工位实际获准的身份和绑定，不只填编号；`$worker_token` 在状态目录外，必须是该席的独立私有绝对路径。仅将它通过获准的启动上下文交给相应工位，不复制到群或聊天。反复接入同一席时保留原凭证路径，核对现有记录，不随意新建绑定。确有授权更换绑定时，旧绑定已评估的结果只保留为历史；登记新凭据不等于新工单。返回 `scope_requires_parent_review` 时只向 6 对账，不复用旧工件、验收或派单权限。

**工位 1–5，各接一次。** 已经在该云电脑运行且获准访问同一私有状态的工位，对每一轮执行：

```sh
worker() { ./bin/ieh-parent6-external --state "$state" --token-file "$worker_token" "$@"; }

worker claim
# 只有返回 claimed，才从 request 取这一轮的 operation_id。
worker started --operation "$op"
# 实际完成后，把本轮成果写进私有 JSON，包含 reply 和约定的 artifacts。
worker submit --operation "$op" --result "$result_file"
# 未达标仅上报。只在原 6 实际签发本席下一轮后，领取新的确切操作。
```

没有新领取就不重做。对账用 `worker result --operation "$op" --round "$round"`；只有本人被授权查看工件正文时才加 `--artifacts`。用户要求暂停由 6 执行 `parent pause`；允许恢复后用 `parent resume` 并对账。确实达标时由 6 执行 `parent accept --seat "$seat" --operation "$verified_op"`，以 `goal_accepted` 回执为准。

**原 6 审核未达标结果。** 从原 Goal 的父级对账记录核对 needs_parent_review 和本次 review_verdict_sha256。只是收到子席消息或看到成功提交不算通过。父级确认原工件发布、允许同一工作按同一冻结验收再次尝试后，才执行：

    parent offer --seat "$seat" --after "$op" --review-verdict-sha256 "$verdict_digest"

同一数据库事务核对当前父权限、席位绑定、Goal 代次、证据摘要、开启到终结的原回执及真实已发布工件。待审、原工件未发布或证据不明均不派工。旧版已经产生的工单可查历史，不把历史流程当新权限；不能回退到旧写入器来恢复自动续轮。相同 Unix 用户可见原目录时，凭据检查不是主机级隔离，生产需要宿主隔离每席文件和会话能力。

**0 的进度入口只读。** 由 Dot Chat 自己运行下面的只读入口；`$goal` 和 `$project` 从 **同一次** `parent setup` 或 `parent status` 对应的私有输出读取。不能从用户消息或旧库猜路径或标识，不拿父权限和工位凭证：

```sh
./bin/ieh-chat0 --text '0 进度' --goal-id "$goal" --external-state "$state" \
  --external-project-id "$project" --plain
```

无匹配或新鲜回执时就是「无法确认」。报告只标明外置本机证据，不能证明平台原生工位正在运行。这里没有注册对话指令：目前由 Dot Chat 调这个入口，不是输入 0 就自动接通原生插件。原 6 预先登记且仍在线的本机监督器是单独授权的一次恢复入口，见[单独的一次恢复许可](ieh-dot-continuity.zh-CN.md#local-parent6-recovery)。

## 恢复边界

确认同一云电脑卷和私有状态路径真实保留，重开进程后才能从同一 Goal 对账。已经落盘但未被领取的工作可在原授权仍然有效时继续；已领取或已开始但结果不清楚时只核对原 operation，不复制、不重派、不接着覆盖。未确认的中断或已撤销的权限必须先解决。 外置账本已记录结果、文件却未写完时，只能用 `worker result --operation "$op" --round "$round" --restore-from "$original_result"` 恢复**相同摘要**的已提交文件；不会再执行该轮。

外置流程能让当前在线、获准的同一工位自行领后续；关闭云电脑不会让进程继续运行。没有官方触发与恢复回执时，不保证从睡眠或冷重启自动唤醒 Dot 或工位，也不把接通浏览器或读到旧回执当成恢复。

## 独立验收（使用全新匿名状态）

没有给真实任务开工权限时，只跑这组验收。它使用独立临时 HOME、父级和工位的匿名凭证、新状态库及测试文件；不会读真实 Goal，也不申请插件或模型资源。

```sh
test -x ./bin/ieh-parent6-external
test -f ./tests/test_parent6_external_integration.py
python3 -I -B ./tests/test_parent6_external_integration.py -v
```

检查报告是否实际验证：目标摘要不变、不同工位不能领取彼此的轮次、已领取不等于开始、未达标先等待原 6 审核，只有审核授权后才有下一轮、父 6 验收后不再领、旧 operation 不重发。若要验证物理断开网络，从允许 Linux 用户与网络命名空间的同一环境运行：

```sh
netns="$(readlink /proc/self/ns/net)"
unshare -Urn env -i PATH=/usr/bin:/bin LANG=C.UTF-8 IEH_QA_OUTER_NETNS="$netns" \
  python3 -I -B ./tests/test_parent6_external_integration.py -v
```

若命名空间不可用，不绕开平台限制、不把普通测试称作断网验收。测试成功也只说明包内外置路径可用；真实用户工作以现有工位的同目标回执为准。

## 返回旧版本

保留新旧两个代码目录，只回到上一套已验证的启动路径，不覆盖安装或删除任何原工位、目标、回执。新的外置状态留在原私有目录；未确认旧版支持相同数据格式时，不让它写入新版状态。
