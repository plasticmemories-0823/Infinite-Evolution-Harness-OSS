# IEH 前端第一轮核验

**范围：**已完成可复验的本机读端；正式高层开目标时的自动打开和通用 Plan 接入另留第二轮，当前不是发布验收。

## 怎么复跑

进入已经集成外置 Goal、Training 和 Plan 只读模块的 IEH 目录：

```sh
python3 -I -B ui/tests/frontend_loopback_qa.py
```

脚本用新 Linux 网络命名空间，只启用回环。默认使用已安装 Node 和 Slicer QtWebEngine，可用 `--node`、`--slicer` 提供本机路径。不下载依赖、不登录、不调用模型。可选 `--screenshot` 只能写一个新的匿名 QA 截图。

实测把 5 号候选复制到新临时目录，只叠加 4 号以下固定 Plan 文件：

- `server/ieh_plan_external.py`: `2bb94ede5d976573dee8951912ce0f2bc4de3bab989b025e6cdff4517c6eea90`
- `bin/ieh-plan-external`: `c7f00e7ebdbc37a9036800010a0e017e61b0f0fe7655f4389f09b5c4c0fb4839`

## 真实本机证据

- Python 4/4，约 4.282 秒；Node 协议 10/10。
- 真实 Chromium 375 px，7 个阶段：当轮 Goal、真实本机 Plan 和 Training 台账；同 Goal 授权 feed 原话；取票/开工/同 Goal 续轮/结算；Plan 原站点本机探针回执；不同工位的对话隔离及四个目录无写；过期终态仅显示历史；断开及权限失效清除后按当前授权恢复。
- 9 次可见刷新样本最大 0.969 秒，非固定 SLA。过期开工不再显示工作中；过期同轮验收显示「最后一次已验收」，当前仍未知。跨目录、授权撤销或源断开不保留。
- 同页切工位、自动刷新、HTTP 拒绝 403/405、看条款均不派发、不改造 ledger。真实外置状态、Plan、Training 和发布 feed 的目录内容、文件 inode/ctime/SHA 测前后相同（匿名测试显式创建新任务、入账、轮换权限和模拟源缺失的操作另行进行）。
- 无桌面真实进入私有回环/终端 fallback；桌面 open 请求在注入的本地测试 opener 中核对。未声称 Dot 原生聊天、原生工作站、真实用户 Plan 会话、桌面应用自动注入或发布完成。
- 本轮 Plan 为已有 `ieh-plan-external` 固定本机探针的投影，不是新通用 `ieh-plan-work`。正式人工用户授权及跨云设备连接未使用。
- Chrome 截图匿名证据 SHA-256 `b62fafdbad2e728a702ad8f68726e5994be3824445f80ce58c19a2d7dd258bef`。当前快照仅给经授权的使用者，不含链接口令或源路径。

## 启动

```sh
./bin/ieh-frontend --state "$IEH_EXTERNAL_STATE" \
  --goal-id "$IEH_GOAL_ID" --project-id "$IEH_PROJECT_ID"
```

`--snapshot`、`--watch` 只在终端读取；不要分享私有回环浏览器链接。独立证据只支持上面的本机读端功能。
