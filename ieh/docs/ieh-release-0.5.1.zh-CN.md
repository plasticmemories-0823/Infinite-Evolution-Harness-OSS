# IEH 0.5.1 本机预览：改了什么，怎样试

**先看「本轮报告」，再看「启动」和「配置」。** 「配置」是请求值；「启动」需有可信宿主对这次运行的明确确认，可以在随后的回合继续作为启动记录；「本轮报告」只显示这轮宿主实际提供的值。缺哪一项就不显示哪一项。因此「启动：max」不等于本轮用了 max；只报告了模型时，不从启动或配置补思考档，也不沿用上一轮。断线时隐藏。细节见[配置、启动与本轮报告](ieh-launch-confirmation.md)。

**单独接入一个私有 Goal。** 新连接器只展示操作者明确选中的本机目标和工位，受众是同机私有看板的当前获准查看者。回复默认关闭；即使允许显示回复，每条也必须是已交付该查看者、另行批准且核对无误的原话。撤销只撤展示，不会停止或删除目标。按[私有 Goal 连接器手册](ieh-goal-view-connector.md)操作。

**训练不把重复行为算成进步。** 仍只在有来源的本机公历数据样例中工作。不同参数哈希若在 1–9999 年给出相同结果，验证过的重复投稿不重新收录，也不占新的训练尝试。新收录的规则须带来可核验的改善且不能让原本正确的年份出错。旧凭据保留，升级信任需明确确认。见[训练、去重与迁移](ieh-training-intake.zh-CN.md)。

## 一分钟本机演示

从**新解包的独立目录**运行；当前目录应含 `ieh/` 和 `qa/fixtures/`。不用账号或密钥，不替换正在用的版本。首启、计划和目标状态各自独立。

```sh
umask 077
demo="$(mktemp -d "${TMPDIR:-/tmp}/ieh-051-demo.XXXXXXXX")"
./ieh/bin/ieh-help --state "$demo/first-use" start
./ieh/bin/ieh-help help
./ieh/bin/ieh plan math
./ieh/bin/ieh --state "$demo/goal" goal-loop start --provider local-reference \
  --spec qa/fixtures/ieh-provider-goal.json --seconds 60 --max-turns 8
./ieh/bin/ieh --state "$demo/goal" goal-loop evidence
```

帮助不启动工作，计划不派工。本机参考程序逐项补齐样例，证据应显示两轮未通过、第三轮通过，最后为 `completed`。这是无模型的本机演示；要让已启动的 Dot 自己领下一轮，另见[工位领任务手册](ieh-native-worker-pull.zh-CN.md)。

**仍未接通：** IEH 不会自行启动真实 Dot/Codex 会话、调用付费模型、创建远端 PR 或合并。需要尝试真实宿主时，按[私有试用清单](ieh-pilot-checklist.zh-CN.md)另行确认。
