# 审片工作流：从成片证据到独立验收

顺序是**锁定成片 → 核对技术参数 → 独立看画面和声音 → 判断影响范围 → 只读对账**。想改进审片方法，再跑独立留出。不把技术参数正确、局部改动或程序自测通过当成整片通过。

## 1. 锁定原文件，先核技术

保留同一份成片和第一次输出的报告，记录两个原始文件的完整 SHA-256。替换过的成片要当新版，不能覆盖旧证据。从解包后的 `ieh/` 目录，在隔网 Linux 上执行：

```sh
unshare -Urn -- ./bin/ieh-media-witness \
  --artifact "$MP4" --artifact-sha256 "$MP4_SHA" \
  --report "$ORIGINAL_REPORT" --report-sha256 "$REPORT_SHA"
```

[报告格式、依赖和匿名样例](ieh-media-witness.zh-CN.md)。见证复核真实解码、帧率、声画时长和审片窗；不覆盖原文件。不支持的媒体或解析失败先保留原版，不能报通过。

## 2. 看画面和声音，缺证据就补

打开同一成片，按验收点核对关键帧及其前后变化，试听声音。记录确切版本、片段和独立判断。技术见证不评动作、画面或听感；没实际看过就保持视觉待核。只想检查或补一段证据，不必推倒已经过关的片段。

## 3. 改稿时，只定位影响范围

已有外置 Plan 时，先核当前修订，再对照基准和候选的**索引清单**：

```sh
./bin/ieh-plan-impact preview --plan-state "$PLAN_STATE" --expect-revision "$REV" \
  --baseline "$BASE_MANIFEST" --baseline-sha256 "$BASE_MANIFEST_SHA" \
  --candidate "$CANDIDATE_MANIFEST" --candidate-sha256 "$CANDIDATE_MANIFEST_SHA"
```

这里两个摘要是清单文件的 SHA-256，清单内另有整片 SHA。见[范围预览与旧证据](ieh-plan-impact.zh-CN.md)。命中只表示需要复查；确认缺陷才返工受影响片段。改稿须重新确认当前版，旧审批不是新版的授权。范围不清、同一版本同一失败再次出现，先保留旧片并交父 6 对账。

## 4. 只读查状态，不替人验收

`./bin/ieh-workflow-review < "$REVIEW_REQUEST"` 是[结构和分流检查](ieh-workflow-review.zh-CN.md)，不能凭输入的 JSON 判成片通过。没有可核实的独立来源就保持待确认。提交结果不明，只核原操作和轮次，不重做、不重发；当前候选的全部独立证据和同范围父 6 接受回执都核实后，才报整体验收。发布包未因此注册 Dot 原生聊天或接入正式审片源。[0 号既有入口](ieh-chat0.zh-CN.md)只读获准状态，不接触工位、不派工。

## 5. 改进方法，先过独立留出

用[匿名动作帧对照](ieh-frame-review-contrast.zh-CN.md)的 `ieh-frame-review-contrast freeze → predict → verify`：先冻结开发策略，盲预测时不给留出真值，最后独立复算漏判、误报、逐例退步和实际读帧次数。条件不满足就保留原法，不拿开发自测覆盖留出，也不用揭晓的数据调参。留出通过也只产生待审证据，不训练模型权重、不修改现用规则、不自动发布。
