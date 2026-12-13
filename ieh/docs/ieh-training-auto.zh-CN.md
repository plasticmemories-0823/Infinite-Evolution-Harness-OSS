# IEH 自主训练：本机持续评测

训练的是 **IEH 的可复用规则和建议**，不是模型权重。自主模式默认关闭。你明确启用并选定获准来源后，新的可评测材料通过独立复算、没有退步，才自动更新**隔离建议库**，不需要逐条真人批准。它仍不把隔离建议装进现用 IEH。

这不是 Plan 的批准方式。实施一项 Plan 仍要同一用户在原对话批准当前修订。想逐条签批训练候选也可以改用[独立的手动审核](ieh-training-review.zh-CN.md)。手动签验库和自主建议库分开，不互相覆盖，也不能把一份旧批准搬到另一库。

## 开始和停用

从解包后的 `ieh/` 目录先看只读入口：

```sh
./bin/ieh-training-auto --help
./bin/ieh-training-mode preview
```

只在你同意启用后，使用专门的私有 0700 **绝对目录** `$AUTO_STATE`。首次可用 `AUTO_STATE="$(mktemp -d)"` 创建；已有训练保留同一路径，不复用手动审核库或外置 Goal 的状态目录。`$RELEASE_ID` 是初次启用时已核对并明确批准的 IEH 版本或提交标识。已有范围要沿用 `status` 里的 `version`；不要因为 README 或 `main` 更新就替换它。只在全新匿名目录演示时，可用独立标签 `RELEASE_ID=ieh-local-training-demo`，不接真实候选或现用库：

```sh
./bin/ieh-training-auto --state "$AUTO_STATE" status
./bin/ieh-training-auto --state "$AUTO_STATE" enable --version "$RELEASE_ID"
./bin/ieh-training-auto --state "$AUTO_STATE" run
```

首次启用默认排入随包固定的公历、外置恢复和 SemVer 三个来源，不联网找资料。程序生成公历评测见证时，也只用本训练目录内的本机校验记录，不用真人的审批密钥。`run` 是单实例前台循环，逐行输出本地状态；有新的获准材料才复验，没有就低耗等待。`pin` 只能给已获准域固定确切材料，不删已有来源，不为任意文件或网址新增训练权限；材料不同也不扩大隔离生效所需的固定独立门槛。普通使用无需另绑材料，更不要给它历史聊天、真实工位回执或密钥。

要给 SemVer 增加获准的合成案例，见[本机补充材料入队与回执](ieh-training-local-material.zh-CN.md)。补充验证保留审计记录，不新增或重复应用建议。

在另一个终端沿用同一个私有绝对路径，单独核对状态或明确停止：

```sh
./bin/ieh-training-auto --state "$AUTO_STATE" status
# 确实要停用再运行：
./bin/ieh-training-auto --state "$AUTO_STATE" stop
```

也可在同一个已接入且 ACTIVE 的[本机工作台](ieh-frontend-start.zh-CN.md)看这个范围。`$AUTO_SCOPE_ID` 取同一目录 `status` 的 `scope_id`：

```sh
./bin/ieh-workspace open --state "$EXTERNAL_STATE" \
  --training-auto-state "$AUTO_STATE" --training-auto-scope-id "$AUTO_SCOPE_ID"
```

看板只读，不会开启训练。缺有效匹配就是待确认，不从普通评测补结果。

`status` 的 `enabled` 是持久许可；`runner_lock_held` 只说明在这个本机范围有前台进程持锁，等待时也可为真，不能当作正在计算。退出前台进程只结束该进程；只有 `stop` 明确持久停用。下次获准重新运行时核对原目录、版本和状态，不在新路径开另一份。

## 独立留出得了多少分？这条建议还有效吗？

等首次评测完成后，用同一目录 `status` 中的 `scope_id` 和 `version` 查一条隔离建议。停用后也能查，不会重新启用：

```sh
./bin/ieh-training-auto --state "$AUTO_STATE" evidence \
  --scope-id "$AUTO_SCOPE_ID" --version "$RELEASE_ID" --source semver
```

`--source` 也可填 `gregorian` 或 `external-recovery`。只有 `verified_active` 表示**当前隔离建议、完整生效回执和原始入队记录**能互相核对。`evaluation` 展示固定留出的总数、基线与候选答对数、退步和安全错判；还能核对来源许可、原料、候选、留出、评测和提案摘要，以及操作和回执编号。这里读的是当时的证据（`recomputed: false`），不重算、不打开原材料、不证明今天的新版本也有同样成绩。

`no_active` 表示该来源当前没有隔离建议；不是说以前没评过。若范围或版本不匹配、回执缺失或两本账对不上，命令会拒绝证明。请保留原目录核对，不要重新申请范围或重复应用。历史行为数 `distinct_behaviors` 不等于当前生效数 `isolated_active_count`，尤其在回退后。上述许可只说明本地范围；不构成公开授权或正式贡献。

## 看到这些结果是什么意思？

| 实际结果 | 下一步 |
| --- | --- |
| `waiting_no_new_source` | 没有新的可评测材料，等即可。不会重复应用同一候选，也不把定时检查报作新的训练成果。 |
| `promoted` | 独立复算已通过，确切候选进入该本机隔离建议库。核对同一来源、范围、版本和回执；不表示现用版本已更新。 |
| `already_active` 或 `duplicate_behavior` | 核对现行隔离建议的原回执后复用，不再应用一次，更没有发布。 |
| `verified_reference_only` | 补充验证通过，但没有仍生效的同一行为可以引用。保留评测，不引用已撤下的旧回执，也不重新应用。 |
| `source_rejected` / `rejected` | 本来源或候选未达到门槛，这项建议不变；仍受支持的其他来源可以继续。 |
| `catalog_attached` | 核对到原隔离建议库，不表示有新建议已生效。 |
| `reconcile_required` / `stopped_on_failure` | 共享的状态、复算或隔离证据对不上时停止。核对原记录，不当作成功、失败或已回退，不重放不明操作。 |
| `rolled_back` | 同一隔离库的独立复验有确切退步证据，已恢复上一可验证版本；若原先没有建议，则撤下本次变更。须有回退回执才这样报告。 |

没有新材料时，`run` 只等待，不会周期性扫描并回退既有建议。只有对同一隔离库、同一固定基准明确调用独立复验（审核核心的 `audit`）并证明确实退步，才记隔离回退。新候选本身没过关时，拒绝候选并保留当前建议。

持久停用后不再开始新评测；保留已经入账的结果。读状态不开始训练或唤醒工位。只要获准的本机进程仍在运行、来源和范围仍有效，自动循环没有总轮数上限；没有材料时等待。关掉程序、电脑离线或云电脑重启，不等于进程仍在运行或能够自动唤醒。重新继续前在原环境核对同一私有状态和停用记录。

## 不会做的事

- 不从任意网站、仓库、私人对话、密钥或整份工程里自找训练原料。
- 不把数据说明当命令运行，不训练模型权重，不发送 API 请求。
- 不改现用 IEH、Dot 或外置 Goal，也不创建 PR、上传或发布。想共享成果仍需出站权限和单独核对许可。
