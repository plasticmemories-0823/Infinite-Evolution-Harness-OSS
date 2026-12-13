# 工作台的六个工位：本机授权数据接口

它让看板回答两个问题：**这份任务还在工作吗？它实际向我回复了什么？** 登记时还可单独允许展示目标和特定的用户发言。它不是任务调度器，不创建 Dot、Codex 或 API 任务，不消耗模型额度，也不会读取它们的历史记录。上游宿主没有提供已授权的数据接口时，六席就应该是“未知”，而不是示例回复冒充实况。

## 打开看板

从源码根目录运行（Linux，Python 3.10+ 标准库）。使用**新的专用目录**，不要选项目目录、聊天导出或已有 Goal 状态目录。

```sh
private="$(mktemp -d)"
feed="$private/seat-view"
ieh/bin/ieh-seat-feed --state-dir "$feed" init
ieh/bin/ieh-seat-feed --state-dir "$feed" serve --port 18765
```

在同一台电脑的另一个终端，把 `feed` 设为上面同一个目录的路径，再运行：

```sh
ieh/bin/ieh-seat-feed --state-dir "$feed" view-link --port 18765
```

只在自己的本机浏览器打开输出的私密网址。地址片段（`#token=…`）是查看凭据；**不粘贴到群聊、截图、工单或日志**。静态页可打开不代表能看数据。安装了同版 `ieh/ui/` 时 `/` 显示实际看板；只安装后端时前端路径返回 404，不退回样例。宿主云预览需另行接入和授权；此处不配置端口转发、远端地址或公开分享。本候选不迁移旧测试数据库；遇格式版本不符请用新目录，旧状态不动。一份目录只服务一个被授权的查看范围，不适合多个不互信的账户共用。

## 只接你明确选定的本地任务

1. 选一个受信的本地程序，它必须已经能区分**明确要向这位用户展示的最终/进度回复**和普通日志。具体数据的所有者必须已同意于此界面展示。不要用 `tail`、会话扫描、转储环境变量、代理内部通信或合并 stdout/stderr 当接口。
2. 在私有终端登记指定席位。用当前用户拥有、权限 `0700` 的目录放许可文件；不能覆盖已有许可文件。也不把许可随项目提交或发给网页。`--share-goal`、`--share-user-turns` 均非默认，只有对应内容**确实获准**才打开。例如，一份获准展示目标、但不获准展示用户输入的任务：

   ```sh
   permits="$(mktemp -d)"
   ieh/bin/ieh-seat-feed --state-dir "$feed" register 5 \
       --permit-out "$permits/seat5" --share-goal
   ```

   只需保留最新回复时，加 `--latest-only`。它不会保留历史，不能与 `--share-user-turns` 同用。新登记的工位即使有连接也仍显示未知，直到有实际工作状态回执。

3. 获准的生产者使用 `SeatFeed(feed).emit(5, permit, envelope)`；或者将**一条已经按下表构造好的公开 JSON** 从 stdin 交给以下本地命令。许可值不经 shell 参数、HTTP 或远端提交：

   ```sh
   ieh/bin/ieh-seat-feed --state-dir "$feed" emit 5 --permit-file "$permits/seat5"
   ```

| 回执 | 精确字段（另含 `seq` 和 `kind`） | 承诺 |
|---|---|---|
| `kind: "state"` | `evidence: "work-lifecycle"`、`state` | 来自执行方真实状态变化或明确重新观察到仍在工作，不是心跳、网页在线、任务已分配或 PID 存在。 |
| `kind: "reply"` | `visibility: "user-visible/work-output"`、`text` | 该任务**已经发出**且有权对当前查看者展示的原话。包括换行，原样保留；没有就不发。 |
| `kind: "goal"` | `visibility: "user-visible/goal"`、`text`；可选 `timing: "begin"` | 独立批准公开的实际目标；需 `--share-goal`。**只有执行方在目标真正开始时就观测到了这一边界**，才加 `timing: "begin"` 另起目标工作时钟。中途接入只知道目标文字时不要加，时间显示未知，不把接入时刻冒充开始时间。 |
| `kind: "user_turn"` | `visibility: "user-visible/authorized-user-turn"`、`text` | 用户**确有其言且明确允许展示的特定发言**；需 `--share-user-turns`。不得为了模仿聊天，拿目标、私聊或猜测的提示语充当用户发言。 |

按每次登记的一份实际任务分配连续的整数 `seq`，从 1 开始。相同序号同内容重试幂等；窗口 32 条以内的冲突会被拒绝；更老的序号只返回过期，不会复活；有空洞先补缺的原始回执，不可重新编造。字符串回复最多 16 KiB UTF‑8，目标最多 2 KiB；超过限制、带私有元数据/控制字符或常见凭据特征时，整条拒收，不用删改过的句子冒充原话。不能靠正则识别所有机密，决定哪些文字能公开是受信源的责任，**不可直接接入不可信的任意文本/聊天/测试数据**。同一 OS 账号控制状态文件，是本机的管理信任边界；工位许可用于防误投和撤回，并非对同账号恶意进程的隔离手段。

状态可为 `working / waiting / paused / completed / failed / stopped / unknown`；终态之后不可把同一任务改回工作中。换任务先撤销再重新登记。没有可信退场回执就不能猜退出结果；未取得证据时允许主动发 `unknown`。耗时任务要在真实工作边界或实际观察到进展时续发状态证据，不要用盲定时器伪造进行中。

## 前端契约

- 只监听 `127.0.0.1`。同源只读 `GET /api/ieh/seats` 取得 `{schema:"ieh.seats/v1", cursor, seats:[…1..6]}`。请求用 `Authorization: Bearer …`，不接受 URL 查询参数、匿名数据读取、跨源请求或网络写入。生产者登记、发言、撤销只能在本机端进行。
- 同域 `GET /api/ieh/seats/events` 是带相同授权的 SSE。首次和每次重连均发 `event: snapshot`、`id: <cursor>`、`data: <完整的当前授权视图>`。客户端可带 `Last-Event-ID`；它是位置而不是凭据，无论新旧先**替换**全部视图，再按新 ID 更新。最多保留每席最近 12 条授权回复、12 条已授权对话消息，不是无限日志。断线期间超过窗口的旧项目、撤回的数据和中间状态可能不能回放；不能把它当审计日志。最多同时 8 条本机事件流。
- 每席包含 `id, source, state, observed_at, expires_at, goal, conversation, work_time, latest_reply, history, history_visible, history_truncated`。时间为可信本地适配器接纳回执时的 UTC，而非未经验证的宿主发言时间；同一时刻的顺序由登记序号决定。文本内的 HTML 只作文本，前端禁止执行。匿名消息 ID 可去重，不含真实线程/人员 ID。
- `latest_reply`/历史元素为 `{id,text,at}`；对话元素加 `role: "assistant"|"user"`、`source: "seat"|"operator"`。未开放用户侧就只显示实际回复。无获准目标时 `goal = null`；有则为 `{id,text,at}`。没有登记时 `source = "unavailable"`，`state = "unknown"`，对话为空。
- 工作时长来自明确的工作/暂停/结束边界，不是从记录创建到现在。完整时 `work_time.confirmed_ms` 为已确认段累计，`running_since` 为当前未结算段的计时锚点，`segment_started_at` 为连续工作段的开头，`complete=true`。只有连接正常、`state=working` 且在 `expires_at` 之前，前端才能每秒显示 `confirmed_ms + (当前时间 − running_since)`。暂停、结束不再走秒；断线立即停止本地累加并显示状态未知。从中途接入、不知道真实目标起点、缺状态、时钟异常、期间缺乏续证时，完整时长不可确认：`confirmed_ms=null, complete=false`，不要显示 `00:00:00` 冒充已知。默认 working/waiting/paused 回执 90 秒没有后续真实证据即失鲜；可在创建全新范围时 `init --lease 1..3600`。终态仅指这一份登记任务，不表示下一份任务也结束。
- 服务端周期检查本机存储并仅推送变化，空闲 SSE 心跳为注释，不是工作回执。撤销某席后下一快照会清空它；旧许可不能发布到重新登记的同席。`rotate-viewer` 使当前浏览器收到 `event: revoked` 后断开，旧凭据重连 HTTP 403。客户端要清掉已显示的敏感文本/缓存，不在本地持久化。已被人读过、截图或复制的文字，服务端无法事后收回。

## 撤下与复验

```sh
ieh/bin/ieh-seat-feed --state-dir "$feed" withdraw 5
ieh/bin/ieh-seat-feed --state-dir "$feed" rotate-viewer
python3 -B -m unittest discover -s tests -p test_ieh_seat_feed.py -v
python3 -B qa/ieh_seat_acceptance.py
```

撤销不停止任务本身；服务只读取已经授权的投影。旧许可文件失效，请在自己的私有目录里按需要处理。无需登录或模型 API 即可跑验收；它在**一次性的隔离目录和独立回环端口**启动真实本机子进程，核对阶段性原话、暂停冻结、真实退出码、SSE 重连、防重复、撤权、来源失联未知，不读取真实 Dot 或 Codex 会话，也不修改已在用的部署。采用同项目远端知识库 `job-backend` 的“只登记个别工作源、受限回放、撤回后重建快照”设计，扩展为受权的对话/目标文本和活动时钟；不导入第三方源码或运行远端内容。
