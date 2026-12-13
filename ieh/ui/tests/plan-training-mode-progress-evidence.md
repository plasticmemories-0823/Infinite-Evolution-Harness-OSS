# Plan / Training 工作台阶段验收

基线 `3698ff701bbfae4d83e2c1811bc9d40ea5a516c7`。这次只补两种模式的只读显示与证据，不增加新的控制功能、部署或看板。

## 可复现的缺口

旧前端真实读表：Plan CLI 已持久化 1 道领取回执，以及 2 道领取/开工回执，`start_observed` 分别 false、true，旧前端却都只有 `reconcile_only`。原 browser 测试直接由批准切为完成，没有检查中间两步。Training 的独立隔离建议数已进入只读 JSON，但在「等待新来源」时未显示给使用者。

## 改动与边界

- Plan 控制状态继续读取确切修订、同 Goal 同项目同原工位的正式 `ieh-plan-work`；原 `plan_phase` 不改。只读增 `plan_evidence=null|claim|start|terminal`，依受信回执数量、确切操作和开始时间。页面依次显示待在原会话展示、待本人确认、已批准等原工位、已领取开工待核、已见开工等终态、已完成。开工历史不是当前仍在跑，未收到可信终态不显示成功。错修订、撤权和不同项目仍待确认，页面不提交任何计划。
- Training 的进程在场、未连接、待来源等判断不变。独立隔离账验证后单列「隔离建议 N 条」，和当前等来源/进程状态分别显示。错作用域或没有证据时清除；没有因此启动训练、修改库、部署或应用建议。
- 正式新 Goal 专属 HOME 的 `ieh-workspace open --expect-goal ... --snapshot` 实测 ACTIVE，未给明确绑定时 Plan、Training 均待确认，目录元数据未变，也不默认复用旧项目的源。

## 实跑

~~~sh
python3 -I -B ui/tests/frontend_loopback_qa.py --training-auto --node /path/to/local/node
~~~

新建独立只回环网络与匿名账本：15 项 Python、10 项 JS、真实 Chromium 11 阶段通过。17 个可见刷新样本最慢 **0.991 秒**，不是 SLA。375px 匿名截图 SHA-256 `c8d9db06876ec65b0d638eb887e4f4efe8cee4cd638f0ef6d23608cc7ac6b0fc`。

Plan 测试用真正 CLI 准备匿名计划、当前原工位和批准；只在测试进程里延迟两处观察窗口，使真正领取、已核对独立子进程开工与最后结算能被同一个页面看到。测试闸不制造、不改写任何 Plan 回执；进程、Plan 原账和原工位 Goal 账本按原产品逻辑提交。三段证据均经实际 `ieh-plan-work status` 和 `ieh-workspace open` 独立核对；切换/刷新不写，错修订、撤权无假证据。

训练使用真实匿名 runner 和独立建议账，真三源确认 3 条隔离建议；浏览器在等待来源且在场时亦显示 3 条，错挂同库副本立即清除，恢复原匿名账后重现。这个验收没有进行真实用户房间批准或启停用户训练，也没有把本机成果称为线上状态。

核心提供者保持原字节：`ieh_plan_work.py` `7fbda2a1039deba9d05fcaa0cdc0490c64eb8ad2991be434cfa89f93321d3b45`；`ieh_training_auto.py` `552298739d4a27c7d8dc87524c4dd3f6cb6fbfef2c122871d3ccaf939da296db`；`ieh_training_auto_promote.py` `939e43985a9f4b6a90a9706ca8c5e9d11afeb20f5b91a5a466ef1a6352a65bad`。
