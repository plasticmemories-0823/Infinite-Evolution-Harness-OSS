# IEH 中文手册：Codex 内置生图、API 赠款与云环境密钥

API 资料核对日期：2026-12-09。以下是公开产品说明和本机排障方法，**没有查看个人账单、领取额度、读取密钥或发起生图请求**。

## 首次生图与去噪诊断

- **用 IEH 生图。** 只有对应的生成和交付组件已安装、实际运行环境已配置、同任务归属已核对且本次调用获准，才使用 IEH 自己的 API 请求。官方 [Responses 图像工具](https://developers.openai.com/api/docs/guides/tools-image-generation) 返回的是该 API 的结果，不是 Dot 原生交付回执。Codex Cloud 的保存配置与运行时仍按[Codex Cloud 环境说明](ieh-manual.zh-CN.md#codex-cloud-api-生图配置)分开核对。
- **处理已有图片。** 仅在该版本有选图/导入入口时，把本次明确授权的文件交给 IEH；不会读取其他图片或重生成。使用支持的插件时，[官方文件接口](https://developers.openai.com/plugins/reference#file-apis)只能拿被授权给它的文件。这仍是显式导入。
- **在 Dot 原生对话出图。** 不会因安装 IEH 就自动去噪。当前未确认同任务原生回执读取或交付前替换入口。没有可核原图时显示「未核实」；有可核原图、`original_fallback` 且原图与交付 SHA-256 一致，才显示「保留原图，未去噪」，同时说明原因。

**English quick check.** Use the IEH API route only with installed generation and delivery components, a configured environment, verified task scope, and approval for this call. For an existing image, explicitly select the one file IEH may process. IEH attempts denoising by default only on files it receives and delivers; native Dot output does not automatically enter this route. For `original_fallback`, show “original retained, not denoised” only when the same original is verified and the two SHA-256 digests match. Without a verified original, report “not verified.”

## 本机交付：去噪与原图

这是 IEH 接入后的**交付后处理**，不负责生图、不重绘角色或构图，也不花新的图片 API 额度。仅在图像经过 IEH 的图像交付入口时适用；ChatGPT、Codex 或 Dot 原生生图输出不会因为安装了 IEH 自动进入这条路径。

- **默认尝试去噪。** IEH 生成和用户本次明确交来的图片，只有进入 IEH 交付入口后才默认尝试本机去噪。兼容的静态位图用本机 `esrgan60_l0`（60% 缩放后复原，轻度 L0 平滑）减轻密集鱼鳞纹和碎片阴影。成功时交付另存的清洁图，不覆盖原图。细线、纸纹或淡阴影很重要时，建议用原尺寸对照原图；不保证每张图的视觉效果都会更好。
- **要原图就明确跳过。** 对这次交付选「只给原图，不去噪」，走原图出口；这是逐次覆盖，不改以后默认。不把图像导入本地管线，就不存在自动去噪。
- **不支持或失败就交原图。** 仅尝试兼容的静态 PNG、JPEG、WebP；SVG、GIF 或动画图片等不支持的输入不会被栅格化、抽一帧或改格式。权重未缓存、缺运行依赖、图片不支持或算法失败时，保留并交付原始文件，说明未去噪及其原因；不能把回退报成成功。去噪过程在本地，不上传图片。

### 交付入口与状态

如果当前候选包含 `ieh-image-deliver`，从项目根目录把 `IEH_STATE` 设为首启所用的同一个私有绝对路径。先初始化交付范围，从输出读取 `producer_file` **路径**（不读取或分享凭据值）；再由有权限的操作者明确接收 Workbench 生成器交来的 PNG 和该次真实的 `.png.source.json` 回执。不要把任意上传图或自己编出的回执标成模型成品。

```sh
./ieh/bin/ieh-image-deliver --state "$IEH_STATE" init
./ieh/bin/ieh-image-deliver --state "$IEH_STATE" accept-workbench \
  --image "$generated_png" --receipt "$generator_receipt" \
  --producer-file "$IEH_STATE/ieh-image-delivery-v1/producer.grant"
```

`generated_png`、`generator_receipt` 由获准的生成器提供。`accept-workbench` 直接按默认策略给出交付结果；如果这次只要原图，在这条命令末尾加 `--raw`，这样一开始就不进行去噪。要重取已登记的作品才用 `./ieh/bin/ieh-image-deliver --state "$IEH_STATE" deliver "$output_id"`（只要原图也带 `--raw`）。`accept-workbench` 只接 Workbench 明确交接的 PNG；它不是用户选图入口，不要编造生成回执。其他生成器须显式接入。

- `processed`：完成了本地去噪，交付文件是清洁副本。
- `raw_requested`：显式跳过去噪，交原图。
- `original_fallback`：原图可核且两份 SHA-256 相同，才可显示「保留原图，未去噪」。看 `reason` 判断是否缺缓存、依赖、不支持或校验未通过；没有可核原图则显示「未核实」。

核对结果里的 `original` 与 `deliver`，及对应的 `original_sha256`、`deliver_sha256`；本地文件路径和哈希仅供核对，不是授权分享的凭据。

### 源码、权重与运行环境

[首启说明](ieh-help.zh-CN.md#首启会准备什么anime-denoise)区分了文件准备和实际运行。固定使用 CXP-2024 的 [`gpt-anime-denoise` 源码版本 `b05017f9131c72afc957d1d25ea82ded320295ff`](https://github.com/CXP-2024/gpt-anime-denoise/tree/b05017f9131c72afc957d1d25ea82ded320295ff)，保留 [MIT LICENSE](https://github.com/CXP-2024/gpt-anime-denoise/blob/b05017f9131c72afc957d1d25ea82ded320295ff/LICENSE) 和原版权说明 `Copyright (c) 2026 CXP-2024`。IEH 不随包分发上游示例图，也不把此源码的 MIT 许可当作任何权重或图片的再分发许可。

当次首启用 `ieh-help --state 私有目录 --json start` 的话，`anime_denoise.status` 分别用 `assets_verified`、`skipped_offline`、`preparation_failed` 表示文件校验通过、显式离线、准备失败。已完成首启后再次调用只读校验；仍无有效缓存时显示 `not_attempted`，不是自动补下。普通 `status` 只检查首启记录。

首启文件保留在同一私有状态目录下的 `anime-denoise-b05017f9131c72afc957d1d25ea82ded320295ff/`：`denoise.py`、`requirements.txt`、`LICENSE` 与 `models/RealESRGAN_x4plus_anime_6B.pth`。

只取 [Real-ESRGAN 官方 v0.2.2.4 的 `RealESRGAN_x4plus_anime_6B.pth`](https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.2.4/RealESRGAN_x4plus_anime_6B.pth)，17,938,799 字节（约 18 MB）；[固定版源码](https://github.com/CXP-2024/gpt-anime-denoise/blob/b05017f9131c72afc957d1d25ea82ded320295ff/denoise.py) 给出的 SHA-256 为 `f872d837d3c90ed2e05227bed711af5671a6fd1c9f7d7e91c911a61f155e99da`。权重直接取自上游而非 IEH 发布包；我们没有确认该权重的独立再分发许可。文件缓存只说明校验通过，要实际处理图片还需已授权配置的本地 Python 依赖；不在首启装依赖，不为回退另建付费生图任务。


## 1. 先选对入口，别混用名称和额度

| 你要做什么 | 用哪个入口 | 不代表什么 |
|---|---|---|
| 在 ChatGPT 或 Codex 里直接出图 | 在支持生图的客户端发图片任务。OpenAI 已宣布 **Images 2.6** 上线 ChatGPT、Codex 和 API。[官方发布](https://openai.com/index/introducing-images-2-6/) | 这是产品层名称。看到内置生图功能，不证明某一轮用了哪个 API 变体、调用了你自己的密钥，或能在客户端强制选某个 API ID。 |
| 让自己的程序用 API 出图 | 官方 [Images API](https://developers.openai.com/api/reference/resources/images/methods/generate) 的实际 ID：[`gpt-image-2.6-flare`](https://developers.openai.com/api/docs/models/gpt-image-2.6-flare) 适合快速迭代；[`gpt-image-2.6-sunburst`](https://developers.openai.com/api/docs/models/gpt-image-2.6-sunburst) 适合偏重精细编辑。按 [API 计价](https://developers.openai.com/api/docs/pricing) 与组织／项目的权限使用。 | `image2`、`image2.6` 不是这两个 API 的完整 ID；旧 `gpt-image-2` 是另一个官方模型。参照 [退役公告](https://developers.openai.com/api/docs/models/chatgpt-image-latest)，不要以仍出现在类型清单里的 `chatgpt-image-latest` 推定它仍可用。 |
| 在外部工具、代理网关看到类似名字 | 先核对供应商、正式模型 ID 和它的计费页。 | 第三方别名不证明连的是 OpenAI 官方模型或使用 OpenAI 额度，也不要把 OpenAI 密钥交给未经核实的服务。 |

若接的是带 `image_generation` 工具的 Responses API，调用的外层模型和图片工具所选模型是两层，按 [Responses API 参考](https://developers.openai.com/api/reference/resources/responses/methods/create) 区分，不照搬 Images API 的请求形状。

### “Pro 有免费百刀，能调 Image 2.6”怎么理解

**有这个赠款政策，但不是所有 Pro 都自动有固定 $100，也不是 Codex 额度。** 按 [OpenAI API 赠款说明](https://help.openai.com/en/articles/20001626-api-credits-benefit-for-eligible-chatgpt-subscriptions)：合资格、已付费至少 7 天的 Pro 100／200／500，每完整月计费周期分别提供 $100／$200／$500 的 API 赠款。订阅所有者需使用同一邮箱的 API 账户领取，并绑定自己拥有的 **一个 API 组织**；首期按剩余时间折算，符合条件续费才续发。月度赠款在当前计费周期结束时到期，未用完不结转。赠款支持在绑定组织计费的 **Images API**，但不适用于**用 API Key 方式使用 Codex 本身**，也不增加登录版 Codex 或 ChatGPT 的用量。

- 先在 [ChatGPT → 设置 → Billing](https://chatgpt.com/settings/billing) 看是否有领取入口；再在正确 API 组织的 [Credit grants](https://platform.openai.com/settings/organization/billing/credit-grants) 看实际余额和到期日。页面没有显示到账，就不要按“有额度”预算。绑定组织的余额不等于每个项目都可调用每个模型。
- [ChatGPT／Codex 用量](https://help.openai.com/en/articles/20001625-understanding-chatgpt-and-codex-usage-limits) 与 [聊天内用量 credits](https://help.openai.com/en/articles/12642688-using-credits-for-flexible-usage-in-chatgpt-personal-plans) 在各自 Usage 页看，不等于 API Credit grants。[账单是两套系统](https://help.openai.com/en/articles/9039756-managing-billing-for-chatgpt-and-the-api-platform)。
- API 赠款先于购买的 API 余额消耗。若已有购买余额或打开自动充值，请勿把“有赠款”当作“整次调用一定无额外现金支出”。不为测试额度而调用 API，不用重启、身份切换或反复领取规避限额。[开发者赠款覆盖及使用说明](https://developers.openai.com/api/docs/guides/chatgpt-api-credits)。

## 2. 云环境已填密钥，为什么终端可能看不到

先确认运行位置。**Windows 本机进程、Dot 的 Linux 云电脑、Codex Cloud 任务选择的已发布环境，不自动共享密钥或变量。** 下列步骤适用于 Codex Cloud 的 [Environments / Personal vault](https://learn.chatgpt.com/docs/environments/cloud-environments#configure-environment-variables-and-network-secrets)，不能推断另一台机器已配置。

| 设置类型 | 程序能看到什么 | 适用情况 |
|---|---|---|
| Environment variable（环境变量） | 请求的值直接传入任务进程，能被进程读取。 | 例如 `APP_MODE` 等普通配置。不要为排障把密钥改成这种可直接读取的变量。 |
| Network secret（网络秘密信息／HTTP secret） | 程序拿占位符；真实值只会在满足 allowed domains 的 HTTPS（443）请求经过受管代理时被代入。适用 setup 和运行任务阶段，真实值不会因此成为本机明文变量或文件。 | 需要向明确 HTTPS 服务发送的凭据；不能靠回显、格式检查、复制占位符或绕过代理来验证。 |

1. 在所选环境确认请求的 **Key、Type 和 Allowed domains**。使用官方 OpenAI SDK 的示例变量名是 [`OPENAI_API_KEY`](https://developers.openai.com/api/docs/quickstart)；对官方服务按需要只允许 `api.openai.com`，不为密钥开通全网。其他应用自己的名字（如 `VISUAL_DESIGN_IMAGE_KEY`）要对照该应用文档，不默认等价，不把一个名字同时用作 direct variable 和 network secret。
2. 在 **Settings → Codex Cloud → Personal vault** 用同名同类型的条目供值，在界面内输入，不要贴进聊天、命令参数、日志、Git、工作产物或截图。“所有环境”不等于随处自动注入；**环境先请求该 Key** 才能收到，专门指定某环境的值优先于通用默认值。个人 Vault 的网络 secret 采用环境允许的目标域，不会自动为任务添加网络目的地。
3. 配置变动按客户端提供的保存/应用/发布流程操作。发布更新后用该环境启动一条隔离任务验配置；现有任务通常保留自己的状态，不要用反复重启旧会话替代核对。只查存在性，别打印或验证凭据。若误发过真实密钥，在它的发放方撤销并换新。[API 密钥安全](https://help.openai.com/en/articles/5112595-best-practices-for-api-key-safety)。

### 免费的本地自检（不联网）

从 **实际运行目标程序的环境**、本仓库根执行：

```sh
python3 -I -B ieh/server/ieh_check_image_env.py
```

只输出两个已知名称是否出现在**该进程**中，例如：

```json
{"schema_version":1,"scope":"current_process","variable_present":{"OPENAI_API_KEY":true,"VISUAL_DESIGN_IMAGE_KEY":false}}
```

- `true`：仅表示有名字，值可能为空、过期、错误、是占位符或不具备模型权限。本工具不取值、不中转网络、不访问 Vault 或 SDK、不查余额。
- `false`：此进程没这个名字。先核对运行位置、环境请求项、scope、配置是否已用于这条任务；不能断定密钥没存、工具不可用。不要遍历其他进程或私有会话找值。
- 退出码 0 是检查成功运行，即使两项皆缺；未知参数返回 2，不回显参数。离线验收只用假值：`python3 -I -B -m unittest discover -s tests -p 'test_ieh_check_image_env.py'`。

## 3. 宿主排障：知道 Fable 5 不等于模型身份证

**回答是否正确、答得多快、重复多少次，都不能认证模型。** Claude Fable 5 属于 [Anthropic Claude](https://www.anthropic.com/claude/fable)，不是 OpenAI 的图像模型。相同问题的回答会受上下文、配置、时间和随机性影响；回答文本、自我报告和第三方“指纹”只能当行为观测，不能当宿主路由证据。这里不运行该题、不记录答案或历史摘要。

1. **先看宿主确实显示什么。** 记录公开界面／CLI 的版本、环境、当前选择的模型和有显示时的思考档。终端版可以用 `codex --version` 看客户端版本，已打开的 Codex CLI 会话用 [`/status`](https://learn.chatgpt.com/docs/developer-commands?surface=cli#inspect-the-session-with-status) 看会话状态。客户端版本、请求模型、界面标签、宿主报告的执行模型、Goal 状态是不同证据。没有字段就写“未显示”，不要靠问题答案猜。
2. **只比对已授权的同一轮证据。** 例如已有官方 Responses API 返回时，仅比对非敏感的请求模型和响应 `model`；不把请求参数、[可能是本地缓存的 App Server 模型列表](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference) 或同名别名当实际执行回执。[Responses 返回字段说明](https://developers.openai.com/api/reference/resources/responses/methods/retrieve)。如果请求和返回不同，先按官方别名／能力说明核对；仍解释不了，只记录“不匹配”或“无法核实”，交由支持凭脱敏时间、版本和错误信息核查。无权限时不读取原生历史、私人日志或凭据。
3. **用有界健康探针，而非重启轮询。** 一个新隔离环境、一次本地版本核对和一次无网络的工具/文件读回测试；区分“环境在线”“命令退出 0”“产物可读”。单步例如最多 10 秒；仅对明确临时故障、没有副作用的检查补一次，仍失败就停。成功就结束，不排队反复问知识题、不触发生图。若另有显式只读权限，可以对**指定测试线程**读官方 [App Server `thread/read` 的摘要状态](https://learn.chatgpt.com/docs/app-server#read-a-stored-thread-without-resuming)，不加载历史、不启动模型；没有接入就写“未验证”，不能说宿主 Goal 已在线。
4. **先留检查点再判断是否重开隔离任务。** 保存私有项目的 Git 提交／分支、作品和核验报告、尚未完成的步骤；不要把 API token、私人日志或无摘要测试答案装进去。遇到死循环，暂停目标或停止单个测试进程；按检查点继续。不是删 Dot、清空会话或重置账号来“验身份”。
