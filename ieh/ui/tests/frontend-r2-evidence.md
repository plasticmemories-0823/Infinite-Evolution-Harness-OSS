# IEH 工作台第二轮核验

**范围：**本机外置目标的高层启动/自动打开，及通用 Plan 的真实只读状态。不是 Dot 原生前端、原对话真人试验、Training 自主循环或发布验收。

## 产品入口

在已保存当前 Goal 后：
```sh
./bin/ieh-workspace open --state "$IEH_EXTERNAL_STATE"
(
  exec 3< "$IEH_PRIVATE_PARENT_CAPABILITY_FILE"
  ./bin/ieh-workspace start --state "$IEH_EXTERNAL_STATE" \
    --parent-key-fd 3 --rules "$IEH_PRIVATE_GOAL_RULES"
)
```

已有 ACTIVE 用 `open`，只读且不带父能力。明确初始化外置状态用 `start`。它在独立短寿命 setup 进程确认当前 Goal、目录派生项目及有效规则；不是配置即工作。没有冻结规则、目标或目录变更、暂停或无源，都不打开。进前端前不继承父 FD、工作端环境或 API 凭据；有桌面请求默认浏览器，无桌面只在同机回环或选 `--snapshot` / `--watch`。父 6 或 1–5 自己的任务并不会被启动或打断。

通用 Plan 用 `--plan-state "$IEH_PLAN_STATE" --plan-id "$IEH_PLAN_REVISION"`，接受当前同项目、Goal、原席原操作的修订。等待批准、已批等原席、完成、失败和对账分别呈现；只有 exact 领取/开工/终态三道回执才显示完成。计划仍需原会话明确审批。当前 Training 只看已有本机评测源，并不替代或代表新的自主 training runner。

## 实际回环检查

```sh
python3 -I -B ui/tests/frontend_loopback_qa.py --node /path/to/local/node
```

用全新临时集成目录及 Linux 隔离网络命名空间（仅 lo），没有外网、真实用户数据或模型调用。使用以下 4 号固定通用 Plan 代码：

- `server/ieh_plan_work.py` `7fbda2a1039deba9d05fcaa0cdc0490c64eb8ad2991be434cfa89f93321d3b45`
- `server/ieh_plan_work_ledger.py` `34390dee2f510ec8242853fe5e311c821229ff8e48a9f2f97aa2db401683612c`
- `server/ieh_plan_work_recipe.py` `e2affe60a92679d94c89ad0ad20e94a8f33f372067677fed6806c286cb7a3dc3`
- `bin/ieh-plan-work` `a8ec951157577b6f307632be029a648131814afff096da00928bb93f67ed0894`

实测通过 4 项前端 CLI 回归、7 项高层/通用 Plan 黑盒、10 项前端协议、7 段 Chromium。10 次浏览器变化的最大观察延迟 0.965 秒；这不是 SLA。匿名窄屏截图 SHA-256 `1103cbe602b456a322ca9dd35350ac53aee0c89bc9dc6ecb5c5b4e6e7c280877`。

- 真实新本机 Goal setup 后，确切调用配置中的本机 `xdg-open` 一次。匿名探针即时拿到自己的 ACTIVE 快照，六个工位都没有开工。检查父文件描述符 inode 和私有环境均未传到浏览器。实际 Chromium另经高层 `open` 看同一类真实台账。
- 显式错 Goal/项目、setup 调用边界处切换当前 Goal/目录、无状态、未冻结规则、暂停：不打开，不在错误作用域生成库。复制同一 Goal 的目录也不能作为原项目重开。
- 通用 Plan 用真实 CLI 注册匿名卡、收到匿名同一所有者选择、再由原工位主动运行；批准并没有 STARTED。三条精确 Plan 回执持久化后跳转到「已完成」，跨项目或改修订、撤销不复用。4 号原始黑盒独立执行另有 8/8。
- 浏览、切换工位、每秒读、看授权原话、源撤开与重连不会写台账或唤醒。快照只显示经授权原话及证据，没有凭据。
- 原有机器命令和 `server/ieh_parent6_external.py` 保持冻结字节（`2a281ada14c8e373e9e64342bae368970a7eceb961b41a9a6c800119bc3d69ea`）。CAS 放在新高层私有 setup 子进程；既有训练复验不会因为这个改动失去来源固定摘要。
