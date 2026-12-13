# 匿名动作帧复盘对照

`ieh-frame-review-contrast` 是本机匿名合成证据工具，不判断真实成片是否合格，不训练模型权重，不更新正式规则或开 PR。

对照两种固定读法：只看事件帧，或同时看前、事件、后三帧。读取的是匿名 24×24 PGM 点阵；固定种子 `613409` 按匿名 ID 洗牌。开发集先锁定，预测不接收真值或旧片/修片标签，复核再由另一实现逐帧复算，核对预测顺序、结果和真实读帧次数。留出不得复用开发动作族、片 ID 或帧内容。

### 真验收结果

| 证据 | 漏判：事件→三帧 | 误报：事件→三帧 | 逐样退步 | 实际读帧：事件→三帧 |
| --- | --- | --- | --- | --- |
| 开发自测，8 个合成片 | 2→0 | 3→0 | 0 | 8→24 |
| 作者构造的分离测试，12 个合成片 | 3→0 | 3→0 | 0 | 12→36 |
| 父 6 独立封存盲样，16 个合成片 | 3→4 | 0→0 | 4 | 16→48 |

**评价引擎可用，这个三帧候选不获准推广。** 独立盲样实际返回 `rejected_no_safe_improvement`、退出码 4；自测的好结果不能覆盖独立结果。当前规则保持冻结，不用已揭晓的盲样调参。若试下一候选，用新开发数据和新的独立盲样。即使未来报告 `pending_review`，也只是待核证据，`promotion_allowed` 仍为 `false`。

工具次数只数程序实际打开并验证的本机 PGM 帧，不是外部调用次数或费用。三帧会多读两帧/片，不预先承诺画质改善。改变预测顺序、按旧片/修片分组、篡改测量、借用开发帧或添加真值字段均拒绝。

### 操作顺序

私有目录 `0700`、文件 `0600`；`*_sha` 是对应文件的原始 `sha256sum`。开发和留出素材各自有 `manifest.json` 和独立标签文件。先冻结开发，之后把留出标签留在预测进程拿不到的地方；先保存 `predictions.json` 和它的摘要，再打开标签复核：

```sh
umask 077
ieh/bin/ieh-frame-review-contrast freeze --dataset "$dev" \
  --manifest-sha256 "$dev_manifest_sha" --labels "$dev_labels" \
  --labels-sha256 "$dev_labels_sha" > "$freeze"
ieh/bin/ieh-frame-review-contrast predict --dataset "$holdout" \
  --manifest-sha256 "$holdout_sha" --development "$dev" \
  --freeze "$freeze" --freeze-sha256 "$freeze_sha" > "$predictions"
ieh/bin/ieh-frame-review-contrast verify --dataset "$holdout" \
  --manifest-sha256 "$holdout_sha" --development "$dev" \
  --freeze "$freeze" --freeze-sha256 "$freeze_sha" \
  --predictions "$predictions" --predictions-sha256 "$predictions_sha" \
  --labels "$blind_labels" --labels-sha256 "$blind_labels_sha"
```

输入格式和可复跑的全匿名示例在 `tests/test_ieh_frame_review_contrast.py`。本入口不读取用户制作复盘、实际画面、私有训练账或当前运行中的工位。

