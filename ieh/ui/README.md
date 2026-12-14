# IEH 工位对话 / Seat conversations

IEH 的只读本机前端。左侧六个工位各显示一条最近**明确发给看板**的回复及状态；点击工位可读同一工位获准保留的对话全文。没有用户发言就不会补画“用户”气泡。没有已授权适配器的工位是**未接入 / 状态未知**，不是正在工作，也不是已停止。

底部固定显示 **目标模式：【当前可见目标】（工作时间 HH:MM:SS）**。消息通过服务器推送，到达就更新；每秒变化的是当前工位的工作时钟，不是虚构的新消息。这个页面没有发送框，不代替 Dot 或 Codex 启动、授权、续跑或终止任务。它不能自行读取原生会话，也不证明某个工位实际使用了指定模型。

## 打开当前 IEH 工作台

在已经保存当前 Goal 的 IEH 插件目录运行。查看已有、规则已冻结的外置目标，只需选本机私有目录，不必手动找 Goal ID、项目 ID 或工位口令：

~~~sh
./bin/ieh-workspace open --state "$IEH_EXTERNAL_STATE"
~~~

明确要启动本机外置目标并打开看板时：

~~~sh
(
  exec 3< "$IEH_PRIVATE_PARENT_CAPABILITY_FILE"
  ./bin/ieh-workspace start --state "$IEH_EXTERNAL_STATE" \
    --parent-key-fd 3 --rules "$IEH_PRIVATE_GOAL_RULES"
)
~~~

目录须已存在且归当前拥有者私有。启动只检查当前保存的 Goal、项目归属及冻结规则；确认真正 ACTIVE 才打开。`open` 不写或初始化状态，也不需要父能力。可加 `--expect-goal "$IEH_GOAL_ID"` 严格钉住当前保存的目标。看板进程不会继承父 FD 或接收父钥。已启用 Goal 不等于任何工位已开工，入口不代工位领取、不派发或唤醒。只保存目标、查看 `--help`、使用 0、预览、原机器命令不自动打开。

有桌面时请求在本机浏览器打开。无桌面时只输出同机可用的私有回环链接；也可选择 `--watch` 每秒在终端看，或 `--snapshot` 读取一次（两者不打开浏览器、不监听），`--no-open` 则只关闭自动打开。退出看板不暂停或停止工位。高层入口不使用模型或外部网络。仍保留 `./bin/ieh-frontend --state ABS --goal-id SHA --project-id SHA` 供明确绑定的只读工具使用。

- 目标：核对本机当前保存的目标和选定项目。只从同目标同轮的有效外置回执显示“工作中”。已领而没开工是“等待回执”；本席通过不等于目标完成。连续性优先读实际外置调度状态：有确切已授权任务但工位未开工，另外标「续做故障」，不把 ACTIVE、排队、配置或领取当运行。只保存且未明确绑定运行来源时显示「仅保存，未接运行」；掉线与过期不是仅保存，也不显示绿色运行。结算回执过期后，当前状态待确认，仍能另看一条“最后一次已验收”等精确历史。目标换绑、撤回或源不再可读时不保留这些证据。
- 六席进度：左栏逐席显示待领取、已领等开工回执、工作中、回执已过期、阻塞待对账、本轮通过或待续派。未接来源、工位未授权、父级身份分别显示；不把对话、模型设置、短暂连线或入队当作开工。小屏亦显示简写。计划等待仅是已绑定续做提示，不代替真实批准或开工。
- 工位时间：底部在源可靠时显示「入队已过」「领取已过」或「开工已过」。这是同轮回执后的墙钟经过，不是模型耗时或一直工作的证明。回执失鲜、阻塞、换范围或断开时不会继续计时。目标经过时间另列；本轮成功也不等于目标已完成。
- 连续性：如宿主已经明确绑定某份本机续做计划，可附 `--continuity-plan PATH --continuity-plan-sha256 SHA`。看板只读校验，分别展示计划标记的待批准、待材料或待平台；此标记不代表父级授权或后台接通。没有父级能力，也不能发布、续派或执行。
- 计划：附加 `--plan-state "$IEH_PLAN_STATE" --plan-id "$IEH_PLAN_REVISION"`。状态只来自通用 `ieh-plan-work` 的确切项目、目标、修订及原工位轮次。从待在原会话展示、等你在原会话确认，到已批准等原工位领取，均不是开工。真实领取和开工分别显示，只有三道可信回执才显示完成。“已见原工位开工，等终态回执”不是当前还在线的证明。同一项目与仍有效的原工位在后续轮次工作时，三道已核终态可显示为「原轮已完成」或「原轮未通过」，不会给新轮补批准、开工或结果。其他 Goal、错修订、缺锚或原授权已撤销时不显示旧结果。看板不批准也不执行计划。
- 训练：旧的 `--training-state "$IEH_TRAINING_STATE" --training-scope-id "$IEH_TRAINING_SCOPE"` 仍显示本机评测，候选待复核不表示已应用。要查看自主训练，明确加 `--training-auto-state "$IEH_AUTO_STATE" --training-auto-scope-id "$IEH_AUTO_SCOPE"` 绑定真实现存状态。自主训练无法确认时绝不回退旧评测。“进程在场，等待新来源”不表示在计算；自主训练仍启用但进程已退出时，会另显示“进程未连接，待恢复”。目标自己的“已启用”不变。看板只读，不能从中恢复训练，也不把进程在场当开工回执。“隔离建议 N 条”单独按同作用域独立本机账本展示，不代表现用已改、模型已训练或已发布；账本无法确认时不显示旧数。看板不会运行、停止或改写训练。以上来源未绑定、失效或来源不匹配，只显示待确认。
- 审片：只读区分待补证、发现缺陷只返工受影响部分、待对账、待父 6 整体验收、收到可核终验。缺证不是失败，工位完成或自报通过不是整体验收。可信宿主可以选定 `--review-scope-sha256 SHA`，它只绑定当前 Goal、项目、轮次、操作、候选和冻结标准，不是授权。没有可信接入时，界面和明确的 `0 审片进度` 都答无法确认，不读取素材、触发渲染、批准或唤醒工位。普通 `0 进度` 不读取审片源。
- 对话：只显示生产者明确给该受众发布的原话。已完成私有本机接入的宿主可以加 `--conversation-binding "$IEH_APPROVED_FEED_BINDING"`，不需要每次重新授权。没有绑定、生产者没有发布、旧目标或授权失效，不使用原生 Dot 会话、私信、推理或日志来填空。查看口令只在当前页内存，不分享或转发回环链接。
- 0 是 Dot 自己的聊天入口，不是第七个工位。浏览、切换工位、看说明和重连都不会联系、唤醒或改派工位。

### 审片仅显示获准的证据（宿主侧）

已审查的宿主通过本机 Python 入口 `ieh_frontend.main(..., review_source=...)` 或 `Frontend(..., review_source=...)` 明确注入 `ieh_workflow_review_view.ReviewEvidenceSource`：只读获取当前 pin 的结构化请求，分别独立验证证据和父 6 exact 终验回执。使用 `scope_sha256(scope)` 绑定当前候选和冻结规格；读中换目标、换轮、撤权、换候选或来源断开即不沿用旧状态。仅用命令行不能注册验证器，也没有从手填 JSON、目录扫描、工位聊天或渲染输出推断通过的入口。受信的 0 宿主可把同一个 `Frontend.review_status` 绑定为 `load_review_status`，保持普通进度读路径不变。回环页面与 0 只收到小型阶段/计数视图，不收到路径、检查名、证明原字节或权限。

### 接入已经获准展示的本机对话（宿主侧）

宿主保管一份私有、当前拥有者的 `0600` 绑定文件，置于 `0700` 目录。文件只允许 `schema`（`ieh.frontend.conversation-binding/v1`）、`goal_id`、`project_id`、私有已注册的 `feed_dir`、该 feed 当前的 `feed_epoch` 和 `viewer`（对该 feed 的单独只读口令）。其中 `feed_epoch` 是授权 feed 当前 cursor 的第一段。源文件不传给浏览器。每个获准发送的工位先通过已有发布接口发布确切的当前目标，再发布该受众被允许看到的消息；范围不确定时不显示。打开工作台不会注册发布者、收集任何旧会话或更改授权。宿主没有对应的可信发布接口时，对话不会自动接入。

## 独立对话源（已有兼容入口）

从**已集成**的仓库根目录运行（只有 UI 的独立补丁不能单独充当后端）：

~~~sh
# 请保留这个目录供两个终端共用；不要使用多人共享的状态目录。
D="$(mktemp -d)"
./ieh/bin/ieh-seat-feed --state-dir "$D" init
printf '状态目录：%s\n' "$D"
./ieh/bin/ieh-seat-feed --state-dir "$D" serve --port 18765
~~~

另一个本机终端：

~~~sh
D="/换成刚才打印的状态目录"
./ieh/bin/ieh-seat-feed --state-dir "$D" view-link --port 18765
~~~

在**同一台机器**的浏览器打开输出的私有链接。默认只监听回环地址；不要把链接或口令发给别人，也不要将端口转发到公网。看板使用 fragment 传入私有口令；读入后立即从地址栏删除，只保存在当前页内存。重新加载或离开页面后需要再次打开私有链接。例子请不要使用生产令牌或生产工位。

- 左侧：工位最近回复的**预览**；中间：选中工位的**原文**，包括换行和标点。不同工位没有共享对话记录。
- 桌面使用左栏，手机用顶部工位选择器；点“展开工位列表”能看到六个工位回复概览。按键盘方向键或 Home / End 可切换。
- 向上滚动看历史时，新回复不会打断阅读。点“有新消息 · 回到底部”返回最新位置。
- “实时连接”表示**看板连接正常**，不代表六个工位正在工作。只有未过期的可信同轮开工/进度回执能将状态设为“工作中”。
- “工作时间”是这个目标的**累计活动时间**，不是从创建项目或打开页面开始的时间。实时连接、工作中、有可信锚点、且租约尚有效时才逐秒计时；暂停或结束时显示最后确认的累计值，缺目标、断线、失去权限或无法确定准确计时时显示“未知”。中途接入可如实显示目标和“工作中”，但只看到接入时间，不算知道从什么时候起计。最后确认时间使用浏览器本地时区。
- 当前工作台的连接断开会清除原文、目标、计时和历史状态；兼容的独立对话源可以显示最后确认时间。重连重新授权和获取完整快照。撤销工位或轮换查看口令将移除相应内容，不会把旧回复拼回。
- 右上“使用说明”随时可打开，也能读取随包附带的完整手册。打开帮助本身不改状态，看板不会自动登记本机首次使用。Dot 在首次安装成功后主动发送使用说明，获准后把[完整中文使用说明书](../docs/ieh-user-guide.zh-CN.md)保存到你的个人文件库并附在原对话里。那是独立的交付流程。明确运行 `./ieh/bin/ieh-help --state "$IEH_STATE" start --offline`（解包后在插件目录则为 `./bin/...`）才记录本机首次使用。
- 常规运行不显示内置假数据。离线验收才创建带有“匿名演示数据”条幅的新本机样例；样例不是用户或云端工位活动。

## 读端协议

页面、CSS、JS 及说明文件来自同一服务的固定白名单。只读同源 `GET /api/ieh/seats` 及 `GET /api/ieh/seats/events`，不扫描私有聊天记录、推理、普通 stdout 或日志，无 CDN、数据库直连、上传、Cookie、缓存令牌或跨页浏览器存储。服务器负责注册具有正确范围的生产者。只有服务决定给当前受众的数据才传给前端；前端隐藏**不能**代替后端授权。

- 每条 `snapshot` 要与 SSE `id` 的 cursor 相符，模式为 `ieh.seats/v1`，包含工位 1–6 各一次。完整替换，而非累加旧内容。
- `conversation` 是有序且有界的对话，只有明确标识 `user/operator` 与 `assistant/seat` 的消息才显示。未授历史权限时只使用 `latest_reply`，不拼其他历史。给定的文本用文本节点原样呈现，不执行 HTML、Markdown 或代码。
- 目标来自 `goal.text`；`work_time.confirmed_ms` 是服务器累计的已确认活动时长。`complete=true` 且状态已确认的前提下，只有来源以 `timing:"begin"` 明确见证新目标边界，才可报告该目标的完整工时；只有 `working` 再加服务公布的 `running_since` 至当前时间；保活包不续工位租约。任何缺失或失效的已知条件都不会被补猜。
- `revoked`、401、403 清空访问能力；断线自动退避重连。只能用新的私有查看链接或口令重新取得撤销后的权限。生产代码未内置预设 token 或测试回复。

## 校验当前工作台

从包含外置 Goal、Plan 和 Training 的已集成插件目录运行：

~~~sh
python3 -I -B tests/test_ieh_frontend_dashboard.py -v
python3 -I -B tests/test_ieh_workspace.py -v
python3 -I -B tests/test_ieh_mode_progress_view.py -v
node --test ui/tests/wire.cjs ui/tests/turn-model-wire.cjs ui/tests/seat-checkpoint-wire.cjs
python3 -I -B tests/test_ieh_seat_checkpoint_view.py -v
python3 -I -B ui/tests/frontend_browser_e2e.py
# 或在 Linux 新建仅启用回环的隔离网命名空间，一次执行上面五项：
python3 -I -B ui/tests/frontend_loopback_qa.py
# 已集成自主 Training runner 和独立隔离建议账本时，另验真 idle、错误绑定及只读：
python3 -I -B ui/tests/frontend_loopback_qa.py --training-auto
# 已含实际续做/worker CLI 时，加验真后续轮、断链与自然回执过期：
python3 -I -B ui/tests/frontend_loopback_qa.py --goal-continuity
# 已集成工作流分类器时，加验匿名独立样例、真实父验和只读审片状态：
python3 -I -B ui/tests/frontend_loopback_qa.py --workflow-review
~~~

浏览器测试默认使用本机 Slicer 的 QtWebEngine（可用 `--slicer` 覆盖位置）。它自行建立匿名目标、授权发布者、运行 Plan/Training CLI，并通过真实回环 HTTP 和 Chromium 检查同页刷新、回执过期与撤销。没有原生 Dot 或用户聊天接入。这一测试依赖不随生产运行时引入。

## 独立对话源的旧版复核

单元验收只需 Node（不安装第三方前端包）：

~~~sh
node --test ieh/ui/tests/wire.cjs
~~~

真实浏览器验收使用 Python 3、PyQt6 / PyQt6-WebEngine 以及集成的 IEH 本机源。安装测试依赖是可选步骤；**生产服务和前端不依赖 Qt**。正常模式无需外网。可在独立虚拟环境安装 PyQt6-WebEngine 后：

~~~sh
python -B ieh/ui/tests/browser.py --artifacts /tmp/new-ieh-ui-check
~~~

如果分开验收生产者 / 帮助分支：

~~~sh
python -B ieh/ui/tests/browser.py --backend-root /path/to/ieh-with-seat-feed --help-root /path/to/ieh-with-help --artifacts /tmp/new-ieh-ui-check
~~~

只向**新的**输出目录写四张匿名截图及 `ui-verification.json`。测试在临时配置中启动真正 Chromium，在回环 HTTP 服务与两个已授权匿名工作子进程之间核验：两次计算原文、工位隔离、每秒计时 / 暂停、窄屏无溢出、历史滚动、热断线重连、租约到期、撤销与帮助。仅 test-only 的演示标签由测试包裹层加入，页面数据来自真实 IEH 注册和发布接口；没有接入用户会话、模拟模型身份或调用收费服务。停止 / 恢复测试操作的是真实 HTTP 监听器，不是用户的服务器或系统服务。
