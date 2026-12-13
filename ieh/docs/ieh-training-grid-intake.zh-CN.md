# IEH 训练：签名收录一个确有进步的卡片布局参数

这是**独立的本机 Grid 参数训练通道**。它只收一个明确登记的一手合成数据类型：卡片最小宽度、间距、内边距和列数上限四个整数。不接收 CSS、选择器、脚本、网页、源代码、其他项目数据或自己填的评分。通过后只暂存签名证据，不更新正在使用的界面、不运行新任务、不联网、不上传或创建 PR。公历训练仍用原来的入口和状态目录；本通道不读取或改动它的收据。

`ieh-training-grid evaluate` 仍是快速、只读的数值评测，评测输出不是投稿凭据。真实签发和接收用下面单独的 `ieh-training-grid-intake`。

## 本机运行

需要可信 Linux、Python 以及已有的 Ed25519 `cryptography` 依赖。不会尝试安装依赖。不要用原有项目目录、普通共享目录或公历状态当接收位置。以下从项目根目录开始，仅使用新建的专用私有状态：

```sh
umask 077
D=$(mktemp -d)
./ieh/bin/ieh-training-grid-intake source-card
./ieh/bin/ieh-training-grid-intake authority-init "$D/signer"
./ieh/bin/ieh-training-grid-intake trust-local --state "$D/grid" --public-record "$D/signer/ieh-grid-authority.json"
./ieh/bin/ieh-training-grid-intake start --state "$D/grid" --attempts 4 --seconds 180
./ieh/bin/ieh-training-grid-intake sample > "$D/profile.json"
./ieh/bin/ieh-training-grid-intake sign --authority "$D/signer" --receiver "$RECEIVER_ID" --candidate "$D/profile.json" > "$D/envelope.json"
./ieh/bin/ieh-training-grid-intake receive --state "$D/grid" --envelope "$D/envelope.json"
./ieh/bin/ieh-training-grid-intake stop --state "$D/grid"
```

在签发前把 `RECEIVER_ID` 设为 `trust-local` 的输出值。签发私钥只放在签发者的私有目录，不要共享。接收方默认关闭，只信操作者固定的公开签发者。本机系统用户可控制自己的文件，这不是生产服务的账户隔离，也不是公共仓库写入权限。

`status --state "$D/grid"` 显示本通道时间、尝试与暂存计数；`staged --state "$D/grid" SHA` 读一份已收录证据；`export --state "$D/grid" SHA` 按原样重建、验签同一投稿证明。SHA 是返回的 `candidate_sha256`。读回证明不会再收录，也不延长签名有效期。

## 哪些能通过

- **来源固定**：版本化来源卡绑定 IEH 自写的合成样本、固定评测说明和留出摘要。其本机来源标识 `LicenseRef-IEH-FirstParty-Local-Only` 不是向外授予许可证；声明别的许可、来源、评测或签发者均不能覆盖它。
- **签发不等于收录**：签发只确认四个公开点。接收方验 Ed25519、严格窗口、接收方、来源、候选与发行代码摘要，重做公开评测，再用独立数值见证在 200–1280px、1/3/6/7/13 张卡的范围核对；固定的移动、平板、桌面留出组没有公开校准组合。少一组、来源被篡改或夹具字节变化均不继续收录。
- **承认实际进步**：168px 方案使留出通过数从 3,584/5,401 提高到 5,401/5,401，零退步。170px 公开题同样 4/4，却让 130 个原来正确的组合变错，因此即使已签发也必须拒收。后续候选必须不损害已经收录的布局，还能新增正确场景。高均分和模型自称「更好」都不够。
- **一个行为只算一次**：把 168px 方案的列上限从 6 改成 7 会改变参数摘要，但 7 列在此宽度域未启用，所以行为等价，不占新尝试、不写第二张收据。不能把等价外推到更宽屏幕。这个固定域已经满分时，不会靠反复上传参数制造「进步」；扩展目标需要发行一套新的独立评测。
- **保留原证据**：采用本机有限收录窗口，撤销后在途候选不能占用新窗口重新落地。候选已经暂存也不会因进程重启重复；改动发行码或夹具不自动换信任根，历史本机凭据原样保留。当前不提供跨设备同步、生产入口或远端合并。

浏览器真实布局的独立验证仍是 QA（不是这个本机数值签发者逐条打开浏览器，也不是生产 UI 效果证明）：

```sh
python3 -I -B qa/ieh_grid_quality_acceptance.py --plugin ieh
python3 -B -m unittest discover -s tests -p 'test_ieh_training_grid_intake.py'
```
