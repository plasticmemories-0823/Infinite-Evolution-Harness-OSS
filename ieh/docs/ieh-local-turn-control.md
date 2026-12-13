# IEH 本机回合请求实验

IEH 是原 Workbench 的新名字。此候选不连通正式宿主、不扫描会话、不发送用户提示或日志、不打开真实任务，也不调用模型。它与六工位看板的只读状态／回复源是两条不同的接口。

| 路径 | 已实测或已核 | 没有授予的能力 |
| --- | --- | --- |
| `local-fixture` | 由操作员逐回合对现有本机 Math／Format Goal 发请求。一份请求被一个领取者使用，成功时返回实际检查点及独立见证摘要。 | 不创建远端回合，不转派给代理。 |
| `codex-app-server` | 本机 stock CLI 在新、无账号、断外网的临时 App Server 上完成握手、临时盘 Thread 建立、只读元数据与 Goal 查询；idle、0 turns、无 Goal。 | 未发送 `turn/start`，没读或控制真实账号。无盘 ephemeral 线程能建立，但 Goal 查询实测被拒；不能把元数据读通当作宿主授权。 |
| `dot-native` | 当前未发现获准的原生回合派发路由。 | 没有宿主／会话访问或自动接入。 |
| `work-task` | 未配置用户授权、账号路由或用量预算。 | 不开 Work 或 Codex 任务，不试消费额度。 |

官方 [App Server 协议](https://developers.openai.com/codex/app-server) 将 `thread/goal/get`（Goal 元数据）与 `turn/start`（开始模型生成）分开；本机握手不能把前者当成后者。适用端、模型、计划与帐号权限都须单独核实，不由模型自报、版本名或诊断题推定。

## 可以运行的本机控制

```sh
state="$PWD/.ieh-local-turn"
./bin/ieh --state "$state" goal-start math --seconds 45 --pending
./bin/ieh --state "$state" turn-plan codex-app-server
./bin/ieh --state "$state" turn-plan local-fixture
./bin/ieh --state "$state" turn-request --seconds 12
# 将响应中的不透明 id 用于同一私有状态；不从工位回复或外部文本提取命令：
./bin/ieh --state "$state" turn-dispatch EXACT_REQUEST_ID
./bin/ieh --state "$state" turn-status
./bin/ieh --state "$state" goal-evidence
```

请求绑定到确切 Goal、授权纪元和下一检查点，最长 30 秒并受既有 Goal 期限限制。尚未领取或已领取的请求，在到期、撤销或有用户闸门时都不能跑，已经被领取的请求不会因为调度器死亡而重复派发。旧授权在重启后不复用。有宿主唤醒许可时显式回合通道不与它抢工作。`turn-revoke` 可阻止在途请求写新检查点；在同一个持久状态事务里核验授权、更新 Goal 并记下见证摘要。开始的第一轮可能故意发现基线不合格，真实结果为 `diagnose-reject`，不混成业务成功或 Goal 完成。后续回合需要新明确请求。

`turn-plan` 只读且不会创建请求。历史状态不会自动获得权限。测试范围限预先配置的匿名任务、固定命令及可信本机状态目录；不是跨账户或对同一 UID 恶意进程的隔离。既有 .04 Goal、防重复宿主许可和看板读取逻辑仍保留；本实验不是现用云预览的升级。请用新的私有目录做实验；不要把写入了新回合记录的状态目录交给旧二进制。

## 复验

```sh
python3 -B qa/ieh_local_dispatch_acceptance.py --plugin ieh --scratch PRIVATE_PARENT
python3 -B qa/ieh_app_server_probe.py --scratch PRIVATE_PARENT --disk-fixture
```

第二条从空的临时 HOME / CODEX_HOME 启动只监听 stdio 的本机测试进程，在独立网络命名空间里只发四种操作（另有初始化通知）；只读它自己刚创建的 Thread 元数据。测试中不发送模型输入、用户会话 ID、批准、终端命令或运行指令。退出后移除合成 Thread 的临时文件。未接通的真实宿主仍明示未接通。

未来的真实宿主派发须另有明确用户／工作区批准、有效预算和经认证的特定 Thread 或任务目的地；还需要证明宿主可持久重放同一 operation 而不会重复计费，并按实际 `turn/completed`／已验证证据确认，不把已送达当完成。没有这些前提不会提供真实派发开关。
