# IEH 本机训练贡献包与审核

这一步把**已暂存、可验签**的公历或卡片网格数据导出成一份确定的 JSON，并可用同一个只读入口独立复验。它不读取其他项目、不开工、不联网、不上传、不建 PR、不运行 CI，也不修改或合并仓库。包中只有注册的数字参数、版本化来源/许可、签名收据、基线、评测标识和可复算的改进证据。不含脚本、媒体、凭据、账户数据或用户给出的 URL。相同收据与评测版本重复导出得到相同字节。

## 本机导出与复验

已通过该类型的本机训练入口后，使用返回的候选摘要。将 `PROFILE` 设为 `gregorian` 或 `grid`，将 `TRAINING_STATE` 设为相应接收方的专用目录：

```sh
umask 077
./ieh/bin/ieh-training-contribution export --profile "$PROFILE" --state "$TRAINING_STATE" "$CANDIDATE_SHA" > contribution.json
./ieh/bin/ieh-training-contribution policy-template > reviewer-policy.json
./ieh/bin/ieh-training-contribution review --policy reviewer-policy.json --artifact contribution.json
```

空政策故意不能通过：审核者必须先从**独立认可的**本机接收方读取并核对明确的来源签发者、接收方、发行和评测，才把该信任锚录入私有政策的 `anchors`。以下可读取一行已知可信的本机锚，里面是**公钥和摘要，不是私钥**。不能把投稿者随包给的公钥自行视为信任依据：

```sh
./ieh/bin/ieh-training-contribution anchor --profile "$PROFILE" --state "$KNOWN_TRUSTED_STATE" "$CANDIDATE_SHA"
```

政策的 `revoked_receipts` 接收已明确撤销的收据摘要；信任锚本身也可以改成 `status: "revoked"`。旧收据仍可保存，审核会拒绝使用被撤销的记录。旧收据的签名时限是**原收录**的保护，离线复核不能重启时限、重新签发或授权再次收录。

若本机评审者已经采纳一份经过验证的结果，可以将通过输出中的 `known_record` 原样加入其私有政策的 `known`，作为下次去重和进步比较的依据；评审命令自己不保存这个字段。相同候选摘要为重复；不同参数但在所声明域内产生同一行为也拒绝。任何机器指标必须由已固定的独立评测重新算出，不能信包中的自报分数。冻结域以外没有保证。

## 剩余边界

- 审核要求原稿为规范 JSON（可带一行结尾换行）、大小有界、字段完全匹配；未知资料、许可、发行、签名者、评测摘要和破损或伪造的证据都拒绝。
- 本机政策默认 `local`。单独选择 `policy-template --audience public` 只是额外检查公开贡献的资格，不构成任何公开授权。Grid 的 `LicenseRef-IEH-FirstParty-Local-Only` 联机或公开贡献均不适用，在 public 一律拒绝；公历只检查已登记的 `PSF-2.0` 数字事实来源、固定版本和许可标签，不额外授予许可。
- 当前缺少受保护的分布式评审状态和原子去重，两个无共享状态的审核器不能互斥。因此这不是能处理真实远端 PR 的机器人，不能把 `eligible_data_only` 当作已合并、可部署、已公开或可以绕过审批。
- 只有 Grid 留出声明范围内的固定数值行为可复验。公开校准高度拟合但几何退步仍然失败；更广泛场景或其他资料需另立有来源的独立评测。导出时不会实际打开浏览器或变更界面。

复验入口：

```sh
python3 -B -m unittest discover -s tests -p 'test_ieh_training_contribution.py'
```
