# 冷启动后工作台：训练是否仍有进程

基线：`9eaf2897bd527b1663e920534c69274f31ed83e6`。本次只改工作台读端，不改实际训练程序、不设自动重启或新服务。

授权的 `ieh_training_auto.read_status` 同时给出持久阶段、启用状态和真实进程锁观测。界面现在把三者分开：

- Goal 仍 ACTIVE 时保留「目标 已启用」。若该已启用训练没有进程锁，显示琥珀色「进程未连接，待恢复」，不复用等待、计算或完成文案。
- 确有进程锁且持久阶段为等待时，显示「进程在场，等待新来源」。锁仅证明进程在场，不证明正在计算。
- 显式停用仍为「已停止」；缺失、错误或复制的作用域仍「待确认」。看板不代用户启动、停止、派工或恢复，不显示 PID、私有目录、钥匙、候选正文或作用域令牌。
- 只读快照保留 `training_auto.phase` 作为原账历史，另加 `runner_state`：`present`、`recovery_pending` 或 `disconnected`。回执仍 `active_work_confirmed:false`。现有启动参数不变。

## 验收

新建仅有回环的 Linux 网络命名空间，完全匿名，未读取/启停实际训练：

~~~sh
python3 -I -B ui/tests/frontend_loopback_qa.py --training-auto --node /path/to/local/node
~~~

14 项 Python、10 项 JS、实际 Chromium 10 阶段通过；14 次可见更新最慢 0.973 秒。375px 匿名截图 SHA-256 `c5a51facdbb93095e098623e2d5267b91b20915221c08d55223f3fc4f6ba7026`。

实际匿名 runner 完成三源并持锁空等，同页显示「进程在场，等待新来源」。让这一个测试进程退出后，程序依然启用，锁不在，独立建议账仍是 3；同页切到「进程未连接，待恢复」，Goal 没停。暂时换成错目录的同库副本，同页改成「待确认」且该副本状态未变；放回原账并自测试 CLI 重开进程，在同一页面恢复在场等待，无重新评测三个来源。显式停止另外验到「已停止」，并未伪装成待恢复。正常观测前后工作台状态指纹一致，代码没有生产写入或调度路径。

这项验收测试的是实际匿名进程退出和重新接上旧账，不把它当成云机重启实证，也不承诺看板能恢复进程。

训练冻结源码未更改：`server/ieh_training_auto.py` `552298739d4a27c7d8dc87524c4dd3f6cb6fbfef2c122871d3ccaf939da296db`，`server/ieh_training_auto_promote.py` `939e43985a9f4b6a90a9706ca8c5e9d11afeb20f5b91a5a466ef1a6352a65bad`。
