# IEH 工作台 R3：自主训练状态只读接入

**范围：**把经明确绑定的实际自主训练状态加到已验 R2 工作台。不是启动器、模型训练、正式部署或持续运行担保。

~~~sh
./bin/ieh-workspace open --state "$IEH_EXTERNAL_STATE" \
  --training-auto-state "$IEH_AUTO_STATE" --training-auto-scope-id "$IEH_AUTO_SCOPE"
~~~

原 `--training-state` / `--training-scope-id` 仍提供旧评测读数。显式选择 auto 后，缺库、错 scope、复制目录或字段无法确认会显示待确认，不回落旧评测。只从支持的 `ieh_training_auto.read_status(path, expected_scope_id=...)` 获取投影，核对当前私有目录，没有调 runner 或控制命令。未向看板返回 PID、目录、scope 原始 ID、证明、访问凭据、候选正文或源历史。

“等待新来源”沿用程序的持久阶段，即使独立 runner 在场或刚退出也不表示正在工作。“隔离建议已复验”和当前隔离建议数量只在独立本机隔离账已验证时显示。隔离库不见时数值未知，不把本机建议当成模型、部署或公共代码已改。

## 真实匿名验收

在父 6 冻结的 `integration/training-auto-final/ieh` 临时副本叠本轮工作台差分，运行：

~~~sh
python3 -I -B ui/tests/frontend_loopback_qa.py --training-auto --node /path/to/local/node
~~~

使用新的 Linux 网络命名空间，仅启用回环。固定实际依赖：
- `bin/ieh-training-auto` `b311fd07b49d29815a197d13c637a3d14e80c486a6d1d888ba4d0e6182fd9faa`
- `server/ieh_training_auto.py` `552298739d4a27c7d8dc87524c4dd3f6cb6fbfef2c122871d3ccaf939da296db`
- `server/ieh_training_auto_promote.py` `939e43985a9f4b6a90a9706ca8c5e9d11afeb20f5b91a5a466ef1a6352a65bad`

最后的 exact 运行：4 项前端 CLI、7 项高层与 Plan、3 项训练投影、10 项协议，以及真实 Chromium 8 段通过，10 次可见状态变化最慢 0.955 秒（非 SLA）。375px 匿名画面 SHA-256 `551458f154b45f9107722283cacbdb9248e6f545782548d3410fd364ce6d81a4`。

- 独立匿名 runner 真完成三个固定来源，`completed_pins=3`、`distinct_behaviors=3`；独立的隔离建议 CLI 确认 `active_count=3`。runner 仍在且有锁时，UI 真看到「自主训练 / 等待新来源」，没有“工作中”。
- 观察到匿名 runner 退出后，实际持久阶段仍可读、无进程工作推断。只有测试专门通过自己的停止入口才产生“已停止”；浏览没有调用停止、启动或调度。
- 错/缺/复制作用域不创建库、不用旧评测填空。模拟隔离建议目录缺失时不猜已启用数；还原后使用确切源。
- 实际浏览器每秒读期间 Goal、Plan、授权对话、训练目录的文件集合及相关指纹没变；旧 Goal/失效授权不会拼回旧内容。前端未对现用运行时、模型、用户会话或远端做任何操作。
