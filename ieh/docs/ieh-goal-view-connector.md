# 把一份本机 Goal 接到一个工位

用 `ieh-goal-view` 可以把已经存在的单个 IEH 目标接到私有工位看板。它只负责**展示**，不会派工、控制提供者、调用模型、读取 Dot/Codex 原始会话或向外发送消息。另开浏览器也不会启动任务。

## 1. 只绑定你明确选中的 Goal 与工位

Linux / Python 3.10+。从仓库根目录使用一份自己所有的私有本机范围。此处演示用新目录和 2 号位；已经使用的正式看板和别人的任务不动。先按[目标模式说明](ieh-goal-loop.md)创建 Goal；把返回的那条 **goal_id** 赋到下面的 `GOAL_ID`，`RUN` 设为同一份目标状态目录。无需新增或重新领取目标。

```sh
umask 077
private="$(mktemp -d)"
feed="$private/view"
bridge="$private/bridge"
ieh/bin/ieh-seat-feed --state-dir "$feed" init --lease 6
ieh/bin/ieh-seat-bridge init --bridge-dir "$bridge" --feed-dir "$feed" --project local/my-project
ieh/bin/ieh-seat-bridge bind --bridge-dir "$bridge" 2 --source goal-seat-2 \
  --mode local-runner --allow-goal

ieh/bin/ieh-goal-view --bridge-dir "$bridge" --seat 2 link \
  --project local/my-project --goal-state "$RUN" --goal-id "$GOAL_ID" \
  --audience local-owner --share-goal
```

- `local-owner` 是唯一支持的受众：同一台电脑上的查看者，使用该私有看板的**当前**查看权限。不是团队权限，也不能借此转换成公开分享。桥和连接器都是同一系统帐号的可信组件，不能隔离这个帐号下运行的恶意程序。
- 每席只能绑定一个明确的 Goal；同一看板不能把同一 Goal 绑定到多个席位。需要新目标、改可见范围、准备将受众交给别人时，用新的专用范围。不要用 `ieh-seat-bridge apply` 或普通 feed 写入口给已经被连接器独占的工位另写一份序列。
- 不展示目标文字与回合阶段时，去掉 `--allow-goal` 与 `--share-goal`。**默认不展示回复**。若明确想显示同一查看者已经收到并批准的工作快报，在创建该范围时分别在 `bind` 增加 `--allow-replies`（可加 `--history` 保留最多 12 条），在 `link` 增加 `--share-replies`。这时也不会自动转发任何一条。
- 只使用新 v3 数据范围。此命令不会迁移旧目录、覆写已有数据或绑定未选中的 Goal。

打开看板，在两个本机终端分别运行：

```sh
ieh/bin/ieh-seat-feed --state-dir "$feed" serve --port 18765
ieh/bin/ieh-seat-feed --state-dir "$feed" view-link --port 18765
```

用自己的浏览器打开第二条命令生成的链接；片段中的私有查看口令不要发给别人。

## 2. 运行源只发送确实观察到的结构化事实

`ieh-goal-view --bridge-dir "$bridge" --seat 2 observe` 从私有 stdin 读取一个 JSON 对象。实际执行端的根适配器只提供以下字段：

```text
{
  "goal_id": "<已选定目标 ID>",
  "operation_id": "<此刻确实正在执行的操作 ID>",
  "at": "<观察时的 UTC 毫秒时间，YYYY-MM-DDTHH:mm:ss.sssZ>",
  "event": "work-started",
  "stage": "executing"
}
```

- 该适配器须直接观察到真实执行开始、恢复或再次观察到工作，才报 `work-started`、`work-resumed`、`work-observed`。只有确实看到独立验收在处理时，才给 `stage:"verifying"`。没有阶段证据省略 `stage`。纯领取/排队、连接还在或模型自述都不能发布成“工作中”。
- 真正观察到暂停时发 `work-paused`，失去确切运行证据时发 `evidence-lost`，两者不带 `stage`。IEH 控制器拒绝继续给任务本身不证明执行端已经暂停。过期（超过 3 秒）或未来回执不接受，不能改写观测时间再跑一次。没有可信续证，显示按 `init --lease` 退为未知。
- 同一份回执重试必须是原始 JSON 字段和值；重复不会延长工作状态。只有提前绑定、捕捉到第一轮真实新启动并开启目标显示时，才建立计时起点。中途接入只展示当前状态，累计时间未知。
- `sync` 只核对已经验收的完成结果、或清掉与当前操作不符的旧工作状态。它不发请求、不认领任务，重复调用也不会续租。“已完成”指这份 IEH 目标的持久独立验收通过，不表示模型退出或者用户已有其它工作也结束。

## 3. 每一条原话单独批准

只有公开用途、已经交付同一查看者、且获准在这个看板上原样展示的日常更新，才可使用 `release`。私有审批适配器从 stdin 送入这一个对象（这是结构，不是可发布的数据）：

```text
{
  "goal_id": "<同一个明确选择的目标>",
  "operation_id": "<这一轮的操作 ID>",
  "at": "<对该查看者确认公开的 UTC 毫秒时间>",
  "audience": "local-owner",
  "approval": "可公开给用户",
  "text": "<已单独批准、实际交付的原话>"
}
```

连接器只将 `text` 与 Goal 已持久提交的该轮回复逐字核对，绝不从命令输出/会话中找几句话自动发布，也不会转发工件、验收细节、ID 或记录。待提交、内容被改写、受众不符、显示未开启、明显凭证形状以及过期的新批准都会被拒绝。已明确批准的早期回复可在用户看到下一轮前发；较晚收到的旧轮不会覆盖更新的回复。同一操作和同一原文重试不会重复出现，也不会续工作状态。批准不影响真实验收结果。

## 4. 撤销与复验

```sh
ieh/bin/ieh-goal-view --bridge-dir "$bridge" --seat 2 status
ieh/bin/ieh-goal-view --bridge-dir "$bridge" --seat 2 sync
ieh/bin/ieh-goal-view --bridge-dir "$bridge" --seat 2 revoke
```

`revoke` 只撤下准确绑定的 2 号呈现和旧展示授权，不删源 Goal、工作区或其他席位，也不停止工作。查看口令轮换后原连接不能继续发布（即使得到了同一台电脑的新链接）；若需清除历史展示，先用 `revoke` 撤下，不只是换口令。这不能抹掉查看者已经保存的截图。重连以后只会加载当前授权的快照。

```sh
python3 -B -m unittest discover -s tests -p 'test_ieh_goal_view_connector.py' -v
```

测试会用匿名的临时目录和真实本机 CLI 写一轮或两轮，独立检查重复、错误受众、失鲜、未授权原话、口令轮换和撤销，默认不联网、不用实际 Dot。
