# 父 6 Goal 工位状态（私有候选）

只显示 6 号父工位和 1–5 号子工位。组件不建立新会话、不发送消息、不派工、不续授权、不读聊天或其他 Goal。宿主必须先验证当前查看者有权查看这一 Goal，不能用“知道 Goal ID”当作查看授权，也不能把状态接口暴露到公共网络。内部绑定、Goal 正文、证明/摘要、令牌、聊天或转达正文不进返回值或 DOM。

| 状态 | 条件 |
| --- | --- |
| 工作中 | 同一活跃 Goal/epoch、工位、绑定、当前轮和操作仍有授权；状态库验证过本轮独立 STARTED，第 1 序号；同来源最新 STARTED 或 PROGRESS 未过期。仅排队/认领/派发不算。 |
| 空闲 | 无新操作且本轮同来源真实终结回执新鲜；当前操作已闭合。未绑定、刚绑定或没有证据不能推断为待命。 |
| 无法确认 | 未授权、缺失、过期、断开、错范围、仅有 fixture、撤销/逻辑中止无宿主终态回执。 |

状态观察租期为 15 秒，从**经验证的观察时间**而不是读库、刷新或到达时间计算。每份视图最多可显示 3 秒。无新证明时，即便状态库仍可打开也会挂起当轮显示；这不是工位停止的证明。离线通知、错误响应和请求超时立即清掉上次回执。1 秒只表示打开页面时刷新视图的频率，不是心跳生成、后台续跑或保证在线。可信连接监视器可将已知断开的工位传给 `offline_seats`，或对整源设置 `source_online=False`；没有独立的宿主连接证据时不会猜测。fixture 来源不显示为真实。若台账允许 6 号验证的结构化转达，回执标明该来源，不冒称原生宿主。

## 宿主装配（不修改现有入口）

1. 在私有、同源并受当前查看者授权保护的读接口，使用 `ieh_parent6_status.read_state_file(当前库路径, 当前 Goal ID)`。路径只能来自宿主配置；不要接收前端传入的数据库路径。接口发送 `Cache-Control: no-store`，不接受写操作。
2. 加载 `ieh/ui/ieh-parent6-status.css`。用下列接口装配；`loadStatus` 必须返回 Promise 或状态对象，不要把令牌、私聊正文或原始数据库对象给组件。

```js
import {mountParent6Status} from "./ieh-parent6-status.mjs";

const view = mountParent6Status(container, {
  goalId, // 当前本人已经授权查看的 24 或 64 位十六进制 Goal ID
  loadStatus: ({goalId, signal}) => ownerScopedRead(goalId, {signal, cache: "no-store"}),
});
// 切换 Goal 时 view.attach({goalId: nextGoalId, loadStatus})；撤销时 view.disconnect()。
```

同一云机时钟用于读取 UTC 毫秒；明显超前的证据或失效帧不会延长显示。打开页面当前活动时每秒请求，用掉线/销毁/换 Goal 的取消信号防止晚到回执回填旧视图。回执仅有允许的 `receipt_ref, operation_id, round, sequence, kind, at_ms, source`，无任意正文。`receipt_ref` 由 Goal、生成的操作号和原始回执 ID 派生，方便核对但不传递原始回执 ID 或宿主会话标识；轮次和序号用十进制字符串无损传输。状态/回执并未提供给共享聊天或自动遥测。

私有候选只读检查（在候选根目录，自己提供新创建的专属库）：

```sh
python3 -B ieh/server/ieh_parent6_status.py --database /path/to/private/state.sqlite --goal-id "$GOAL_ID"
```

本组件不会自行打开、部署到现用 IEH 前端，也不提供原生 Dot 数据权限或唤醒宿主。测试使用当次临时库和本机 Chromium，既不会导入生产状态，也不会发外网请求。
