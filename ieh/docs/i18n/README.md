# IEH 文档翻译 / Documentation translations

[简体中文（主文）](../../README.md) · [English](README.en.md) · [日本語](README.ja.md) · [Español](README.es.md) · [Français](README.fr.md)

新增语种使用 `README.<BCP-47>.md`，保留全语言导航，并在同一改动中更新中文主文、现有各语言及本页的互链。使用 UTF-8；语言可本地化，命令、参数、JSON 字段、错误码和证据名保持原样。第一优先是把用法、停机行为和需要的授权表达准确，不逐字翻译产品名或夸大已实现的能力。

[完整中文使用说明书 / User guide in Simplified Chinese](../ieh-user-guide.zh-CN.md) · [给 Dot 的接入手册](../ieh-connect.zh-CN.md) · [Host instructions in English](../ieh-connect.en.md)

## 同步检查 / Keep the same release facts

| 每一种语言都要保留 | In every language |
| --- | --- |
| IEH 是原 Workbench，同一个项目；本机预览不替换正式版本数据。 | Same project, new name; the local preview does not replace the installed product or data. |
| 自愿加入，只用自己的可用额度和明确批准的预算；不能捐/转/合并，不承诺闲置额度可以免费后台运行。 | Explicit opt-in within one's own allowance and approved budget; no donated, transferred, pooled, or guaranteed free background usage. |
| 分开写明外置 Goal、只读 Plan 预览与精确批准后的有限本机实施、默认关闭的三个固定训练来源与本机自主／可选手签、前端和 0 号；配置请求不当作实际模型。 | Distinguish external Goal, Plan preview and scoped local execution after exact approval, three opt-in fixed Training sources with local autonomous or optional signed review, the frontend and 0. Model requests are not execution receipts. |
| 保留 [安装前告知](../ieh-connect.zh-CN.md#before-install)：Dot 先向本人说明请求≠实际路由、不保证不降档、无可信平台回执标未知，之后才可自动安装或初始化。 | Retain the [pre-install notice](../ieh-connect.en.md#before-install): requests do not prove actual routing, there is no downgrade guarantee, and missing trusted receipts mean unknown. Dot must notify the owner before automated installation or initialization. |
| 启动、暂停、恢复、停止，保留状态和检查点，核对完成证据；故障恢复不靠删 Dot 或自动重开。 | Preserve state and checkpoints; cover start, pause, resume, stop and acceptance evidence. Do not delete the Dot or auto-reopen conversations. |
| 看板与本机插件只读，工位未知不等于空闲，不读私聊/推理/密钥。 | Dashboard and local plugin are read-only; unknown seats are not necessarily idle. No private chat, reasoning, or keys. |
| Fable5 仅是手动自愿离线知识诊断，不识别模型、不记录答案、不承诺无推理或平台摘要；别把诊断限制套给已授权的开发。 | Voluntary manual offline Fable5 knowledge check only. No model attribution or answer retention, no promise about reasoning or platform summaries, no spillover to authorized development. |

### 交付前检查 / Before publishing

1. 在**和目标文档同一个版本的解包副本**中逐段执行公共示例：`plan` 不启动任务，Goal 和本机宿主通过验收；训练只在明确启用的私有状态中验证已登记数据并暂存签名证据。检查真实状态和证据，不以退出码或在线图标代替结论。 / Run the same-version Goal, resume, and opt-in local Training examples and inspect evidence, not just exit codes or connectivity. Run help, the frontend snapshot, and the original-scope 0 read-only entry as well.
2. 新入口尚未合包、缺依赖或未验证时标清楚，不将已规划或待验证描述成已部署。 / Mark planned, unbundled, or unverified behavior explicitly.
3. 检查全部相对链接可达，包括 [首启与帮助](../ieh-help.zh-CN.md)、[生图设置](../ieh-image-guide.zh-CN.md) 和反向链接。仅有中文的文档标明语言。 / Check relative links in both directions and label guides that are Chinese-only.
4. 五个版本必须共享同一套可运行的命令；更换状态目录、模型请求字段或发布边界时更新所有版本。不要把私有工作区路径、密钥、用户资料或诊断答案放进文档。 / Keep runnable blocks and release boundaries synchronized. Never include workstation paths, keys, private records, or diagnostic answers.
