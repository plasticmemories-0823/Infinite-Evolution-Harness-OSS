# 6 号前台续做守望

`ieh-parent6-continuity-watch` 只在已在线的本机前台运行。它定时读取原 Goal 的外置账本，在一项工作已经核实达标且有另一项明确批准的新工作时，本地排入后继。排入不等于开工；原工位要真实领取并发回同一操作的开工回执。

先用只读入口核对范围和清单。它不读父钥，显示 `pinned_unverified_parent` 只说明这份清单和范围对得上，不是已经批准排工：

```sh
plan_sha=$(sha256sum "$plan" | cut -d " " -f1)
ieh/bin/ieh-parent6-continuity --state "$state" --goal-id "$goal" \
  --project-id "$project" --plan "$plan" --plan-sha256 "$plan_sha" status
```

由已经获准的父 6 对这份确切内容启动一次守望。目录应为私有绝对路径，清单和父钥文件应为 `0600`，由父 6 保管，不交给工位。下例把父能力通过继承 FD 传入一次；不把密钥值写在命令、环境变量、日志或计划里：

```sh
ieh/bin/ieh-parent6-continuity-watch --state "$state" --goal-id "$goal" \
  --project-id "$project" --plan "$plan" --plan-sha256 "$plan_sha" \
  --parent-key-fd 9 9<"$parent_key_file"
```

`--poll-seconds` 默认 1 秒（0.1 至 120 秒）；它是观察间隔，不是总轮数或时长。一次前台进程固定已验证的 Goal、project、epoch、账本身份和计划字节摘要。清单 schema 是 `ieh.parent6-continuity-plan/v1`，每席按 `lanes[].items` 原顺序；`ready` 必须带真正的新 `work`（`work_id`、任务正文和独立的可验证 `acceptance`），不能只换名字重发已做事项。`waiting_approval`、`waiting_material` 和 `waiting_host` 不会被当成任务，也不阻塞其他已批准席位。

每行是 JSON。`continuity_changed` 只在实际状态变化或有新排入回执时输出；`observation` 中的 `queued` 表示可领取但还没开工，`working` 只以仍新鲜的同操作外置 `STARTED/PROGRESS` 为依据，旧开工单列 `stale_receipt`。同一范围和授权下，已确切领取但未开工、或真开工后回执失鲜的工作，守望会继续只读等结算，即使当前清单没有下一项。两者都不证明仍在运行，也不续回执期限、不授权重派；撤销工位授权后不再替该席等。没有新鲜回执时，不把 Goal `ACTIVE` 显示成工位正忙。

`watch_stopped` 表示守望结束。目标暂停、取消、已接受或 epoch/账本/清单失配，以及没有可继续的批准工作时会退出；也可用 Ctrl+C 或 SIGTERM 停掉。正在提交的原子本地排工可能已经完成；退出不会撤销已排项、暂停总 Goal 或停掉现有工位。修改工作清单需要重新核范围和原始摘要，再由父 6 明确启动。

这不是系统服务或原生宿主接入，不创建账号或工作进程，不联系、派送或唤醒工位，不保证关闭电脑或宿主断开时续做。它推进的是授权过的不同真实工作，不是为了显示忙而循环旧任务。

## 从已排入到实际开工

父 6 只在启动时验证过的同一账本、工位绑定和授权代次上排入工作，不会把旧清单自动交给后来换上的人。已有工位可以用[按摘要连续领取](ieh-parent6-worker-handoff.zh-CN.md)在同一进程中等候后继；没有在线且已授权的接收程序时，排队本身不会开工。

- 原工件的 `MET` 已入账、文件尚未发布时，该席显示 `waiting_material / committed_artifacts_not_published`。守望只等原文件落盘，不重发操作；经原 `result --restore-from` 恢复相同摘要后可继续。已落盘但摘要不符则停止为这席排入，先对账。
- `observe_until_settled` 表示仍需等原回执或原工件，**不等于工作中**。迟到的开始或提交即使恰好落在一次检查结束时，也会在下一轮按原操作号核对。
- 原授权、工位绑定或账本身份变化，先重新核对。新的工位不会继承旧守望对该席的排工许可。暂时没有新工作时，不用重复提交旧结果维持在线显示。
