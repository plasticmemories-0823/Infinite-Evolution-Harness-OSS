# IEH 训练：读取一张有来源的数据卡并验证是否进步

默认关闭。当前实际实现是**本机、固定数学范围、只接收数据**：学习一条有来源的公历闰年规则；与旧算法比较，只有改进且在两个独立评测中不退步，才保存签名成果。不会修改模型权重或线上工具，不会上传、创建 PR 或合并分支；不是全网任意知识都能自动训练。这个示例也不证明生成的代码或艺术作品更好。

适用于带 Python 3 和支持 Ed25519 的 `cryptography` 包的 Linux。本机缺依赖则关闭，不会尝试联网安装。系统 Python、依赖、IEH 安装目录和用户目录必须可信。以下假设当前目录在项目根。一次性验收无需任何账号、API key、网络或付费服务：

```sh
python3 -B qa/ieh_training_intake_acceptance.py
```

### 开启、运行、查看和关闭

只有操作者能显式选择独立的私有学习 / 接收目录；首次设置生成一把本机演示专用签名密钥。不要使用已有密钥，也不要将签名目录交给其他人、提交到 Git 或放进自己的成果包。

```sh
umask 077
D=$(mktemp -d)
./ieh/bin/ieh-training authority-init "$D/signer"
./ieh/bin/ieh-training trust-local --state "$D/receiver" --public-record "$D/signer/ieh-training-authority.json"
./ieh/bin/ieh-training source-card
./ieh/bin/ieh --state "$D/receiver" training-start --attempts 4 --seconds 180
./ieh/bin/ieh-training learn-once --state "$D/receiver" --authority "$D/signer"
./ieh/bin/ieh --state "$D/receiver" training-stop
```

`learn-once` 从注册数据卡提取三个数字。在同一台机器上，明确选择的签发方作公开校准，接收方验证签名并独立运行两套留出。输出中的 `candidate_sha256` 可供 `ieh-training staged --state "$D/receiver" <SHA>` 查看接收结果；`ieh-training export --state "$D/receiver" <SHA>` 会重建并验签原来的数据证明，不重新签名、不自动发布。`git_pr_created` 和 `runtime_changed` 均为 false。没有可验证的新资料时不会空转，重复内容不会再次收录。

需要分开验证签发方和接收方时：

```sh
./ieh/bin/ieh-training sample > "$D/candidate.json"
# RECEIVER_ID 来自接收方 trust-local 的输出；只把公开描述文件交给接收方，不交密钥。
./ieh/bin/ieh-training sign --authority "$D/signer" --receiver "$RECEIVER_ID" --candidate "$D/candidate.json" > "$D/envelope.json"
./ieh/bin/ieh-training receive --state "$D/receiver" --envelope "$D/envelope.json"
```

最后一条要求训练处于开启状态、接收方尚未收录该候选。主入口也可使用 `ieh --state PRIVATE_DIR training-submit SHA` 消费操作者明确放到 `PRIVATE_DIR/ieh-training-offer-SHA.json` 的同一已签名证明：文件须 0600、为当前用户所有且只有一个硬链接。SHA 是候选规范 JSON 的 SHA-256，不是信封文件哈希。没有扫描任意目录或自动导入附件的行为。

### 证据与边界

- 固定资料：取自 [CPython v3.13.5 的 calendar.isleap](https://github.com/python/cpython/blob/v3.13.5/Lib/calendar.py)，[Python 软件许可](https://docs.python.org/3.13/license.html)。登记项目、版本、符号、PSF-2.0 许可及三个数值事实。所示 SHA-256 是**本地规范化事实卡**摘要，不是上游源文件哈希；没有打包或执行上游源码。不能由投稿者声明一个网络地址或许可证来替代本地登记记录。
- 旧规则只检查四的倍数。公开校准检验 10 个年份；接收方独立校验 300 个年份，另由独立工位使用日期跨度检查 7200–9999 年共 2,800 个年份。均要求相对基线准确率提高、**没有一项已正确的结果变错**。这些范围是公开可复验的，不是保密盲测或任意泛化保证。
- 接收时自动核对来源、签名、选定接收方、完整候选、校准结果、当前规则版本和 5 分钟有效期。参与训练的源文件或入口有变化（哪怕一个字节），旧版本不能通过此接收通道；需要在可信发布者确认新版后重新设置独立状态。零人工逐条审核不等于信任任何自报“更好”的结果。
- 拒绝未知来源、改动的许可或摘要、额外字段、来自别处的证明、指标不达标、重复候选、过期发放与超出时限/尝试额度的工作。暂停/关闭训练会使正在评估的票据失效；恢复时必须显式再次开启。已落地的收录不会因进程重启而重复生成。
- 这个本机演示不是远端认证服务；本机操作者能控制私钥和程序，同一主机里的状态不是硬件隔离。不能拿这里的密钥、时间戳或公开评测当作无条件写入公共仓库的凭据。发布机器人仍需独立信任根、受保护的代码与测试、配额和权限界限。

### 有限批次：从上次确认的位置接着收

对一批已有的本机签名证明，接收方可以先列出 **1–16 个不同的候选 SHA-256**。把签名证明分别放到私有的 `$D/receiver/ieh-training-offer-<SHA>.json`（权限 0600）；只处理命令行明确列出的摘要，不搜索文件系统，不接收网址或任意路径。规划不启用训练，执行仍需要有效的 `training-start` 时间与次数额度：

```sh
./ieh/bin/ieh-training batch-plan --state "$D/receiver" "$SHA1" "$SHA2"
./ieh/bin/ieh-training batch-run --state "$D/receiver"
./ieh/bin/ieh-training batch-status --state "$D/receiver"
```

一条 `batch-run` 会逐项验证并记录结果，拒绝一条不合格数据仍可继续后面的独立项目；`--one` 只结算下一项。不会因重复运行重新收录已接受的候选。如果进程在接收成功后、进度表保存前被杀，重启时从真实收录凭据对账，不重复执行。若进程在未知提交点失联、尚无收录凭据，则停住等待：操作者显式 `training-stop` 后开启新的 `training-start` 窗口，才允许重试。预算耗尽、关闭、缺文件或不安全的文件权限也会等待，不会默默扩大范围或永久轮询。补文件或重新显式授权后用同一 `batch-run` 继续。这里不包括机器关机后的后台唤醒与远端 Git 上传。

若原清单已经不需要，先 `training-stop`，再运行 `ieh-training batch-abandon --state "$D/receiver"`，仅退掉原清单中尚未入库的项目；已收录的项目保留。之后才能明确指定另一份清单。

### 同一个知识不算两次：按公历行为判断真正的进步

在支持的完整整数年份域 **1–9999** 上，不仅比较参数的 SHA，还比较它们的实际数值行为。每次用真实日期跨度当答案，而不是信任贡献者报分。原算法把 75 个本来不是闰年的年份判错（9924/9999）；标准规则全对（9999/9999）。只有有新增的正确答案，且不破坏基线和每条已收录规则原本正确的答案，才会再收录。此结论只覆盖所声明的有限公历范围，不是对其他日期体系或任意学习任务的保证。

例如每四年一次的前提下，设置「每 25 年例外」与「每 100 年例外」会产生相同效果。新旧参数哈希不同，也只算**一项行为**。验签属实的重复投稿不占新的训练尝试，批次标为 `already_known`，不新建收录凭据；伪造签名仍然会被拒绝并记一次失败尝试。旧记录已经满分时，即使另一候选能做对全部公开例题，也不能因为胜过很早以前的弱基线而再贡献。不同 SHA 的等价候选即便由两个进程同时送到，同一私有状态也只收一份。

```sh
./ieh/bin/ieh-training knowledge-status --state "$D/receiver"
python3 -B -m unittest discover -s tests -p 'test_ieh_training*.py'
```

状态区分 `retained_receipts`（实际历史收据）和 `unique_behaviors`（唯一已验行为）；升级不会删除历史上语义重复的收据，也不会将它们假称为两次知识增长。签名、来源和历史绑定有一项不对，就不接受该历史作为进步基线。

**从旧版本迁移（可选的显式本机操作）**。新版不会自动信任改变过的程序，旧包、本机结果和原签名也不应被覆盖。先 `training-stop`、结清或取消旧批次，使用 `knowledge-status` 查看 `pinned_release` 及旧收录。在操作者已核实新版本的前提下，新建独立签发目录，再用上次的确切版本摘要变更**这个接收方**的本机信任：

```sh
./ieh/bin/ieh-training authority-init "$D/new-signer"
./ieh/bin/ieh-training trust-new-release --state "$D/receiver" --previous-release "$OLD_SHA" --public-record "$D/new-signer/ieh-training-authority.json"
```

操作会先验每一份登记过的历史原签名；保留旧公钥、旧凭据和接收方标识，只切换后续允许的公开签发者与版本。它不重新签发，不打开训练，不触发批次或远端操作。同一接收方最多保留八个历史信任版本；达到上限或旧凭据有损坏时应停下核查，不要自动删除旧数据、静默扩权或清库重来。
