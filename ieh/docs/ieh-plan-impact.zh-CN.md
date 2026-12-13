# Plan 候选影响预览：只复查能定位的位置

`ieh-plan-impact` 不制作、不渲染、不重派。它回答：**如果改这版，哪些已有片段、调用点和验收证据可能受影响；哪些已经过关且没变。** 这是现有外置 Plan 的只读视图，不是获准运行工具，不给原生 Dot 或其他宿主派任务。

## 制作索引与验收证据

从本机可信制作/审查入口输出两个规范化清单：已通过的基准、当前候选。助手不要从私聊猜制作关系；没有调用清单，就把相应的 `inventory` 标记为不完整。

每个清单是 `ieh.plan-impact-manifest/v1` JSON：
- `timeline_id` 表示同一条时间线；`candidate_sha256` 是完整候选输出的独立 SHA-256，区别于清单文件本身的 SHA-256。
- `duration_ms`、`segments:[{id,start_ms,end_ms,content_sha256}]`：定义待审片段。时间为整数毫秒，区间左闭右开。片段不可重叠；声明完整却缺一段会被标为未知。片段实际内容变了，提供新内容摘要。
- `windows:[{id,start_ms,end_ms,content_sha256}]`：剪辑、动作、特效等有时间窗的更改。可以重叠。移动窗口时只检查旧窗和新窗覆盖的片段，**不会把两窗之间的空档扫进去**。
- `dependencies:[{id,content_sha256,depends_on:[id,...]}]` 与 `callsites:[{id,segment_id,dependency_id}]`：可复用参数、素材、过程等的直接依赖与明确调用点。反向影响包含传递闭包；移动、删除和加入调用点都会对照旧、新两版。当前不能确认的动态/外部引用要明确标未知，不能假设不存在。
- `inventory:{segments,windows,dependencies,callsites}` 每项为 JSON 布尔值。它记录制作者对索引覆盖率的声明，程序也会检查空档、缺依赖、缺被调片段；它不会扫仓库推测潜在调用点，也不能从数组没写某项推出「没有」。

所有本机输入均为宿主明确选定的绝对 0600 普通文件，放在私有 0700 目录里，使用可信预先保存的 SHA-256；不读工程文件正文、历史、附件或密钥。未获得真实候选 SHA 或完整依赖图，应保留待审，而不是写一个假摘要。

```sh
./bin/ieh-plan-impact scopes --manifest "$BASELINE" --manifest-sha256 "$BASELINE_SHA"
```

`scopes` 计算单位片段的 scope SHA；它绑定片段 ID、位置、内容、与其重叠的局部窗、已知直接调用与传递依赖，不是通过验收。独立审核后再由可信宿主选定 **既有** `ieh.plan-impact-accepted/v1` 文件：
`{schema,timeline_id,candidate_sha256,manifest_sha256,accepted:[{id,segment_scope_sha256,output_sha256,evidence_sha256}]}`。
其中 `candidate_sha256`、`manifest_sha256` 必须指向基准，scope 和输出、审核证据都必须真实。程序检查结构、范围和绑定摘要，不代替审核签名，也不接收普通消息声称的「已过」。未提供经过核准的旧证据时，可以算影响，但不能称某段已有可复用验收。

## 现有修订的独立范围复算

在当前目标的真实 `ieh-plan-work` 草案目录下，对其精确当前修订执行：

```sh
./bin/ieh-plan-impact preview --plan-state "$PLAN_STATE" --expect-revision "$REV" \
  --baseline "$BASELINE" --baseline-sha256 "$BASELINE_SHA" \
  --candidate "$CANDIDATE" --candidate-sha256 "$CANDIDATE_MANIFEST_SHA" \
  --accepted "$PRIOR_EVIDENCE" --accepted-sha256 "$PRIOR_EVIDENCE_SHA"
```

没旧验收证据时省去两个 `--accepted` 选项。独立复核用同一组输入加 `--verify-preview-sha256 "$EXPECTED_PREVIEW_SHA"`。报告里的 `impact_sha256` 是对基/候选身份、变更、命中、保留与未知的稳定摘要；`preview_sha256` 另外绑定当前 Plan 修订及原 Goal、项目、工位和原工位操作。复核失败不会产生调度动作。计划改版了，必须用新修订重新验证；当前 Goal 或原工位范围不匹配也不会借用历史状态。

- `known_recheck_segments` 是明确变更命中的候选区段，逐段列半开区间和原因；`known_impacted_callsites` 给每个已知旧/新调用点及相关依赖。列表不是已确认缺陷。
- `preserved_segments` 只列无命中、范围仍一字不变、旧有效证据精确绑定的段。它们不因新局部改动而自动推倒。`held_prior_outputs` 是暂留旧输出（包括影响到或已移除的旧段），不是认为它们已通过新版，也不删除任何文件。
- `manual_scope_review` 表示清单不完整或不能追清影响来源。仍供人核对已知命中，旧输出先留着；不能当作全部已通过、漏掉未知、或给整片重演授权。
- `review_reference` 给同候选的 `candidate_sha256`、范围准则 `criterion_sha256` 和潜在 `potential_units`，可对接独立审核。只有审核才创建确定缺陷的证据；这里 `is_defect_evidence:false`。

### 和实际审批的边界

如果要把预览带进用户审阅，将报告的 `[IEH-IMPACT-SHA256:...]` 标记加到计划目的，再通过原 `ieh-plan-work revise` 生成新修订，重新从上面的 `preview` 验证。标记和审核题目是可核对的承诺，不是授权。真正使用任何获准宿主制作工具前，仍需同一原对话的用户明确批准**新修订和其明确工具/制作用途**，并另有对应的宿主权限。不会因有摘要、旧版批准、已展示、排队、离线没收回执或承接了开发工件而显示开工。现有外置受限 recipe 并没有获得真实渲染权限，`ieh-plan-impact` 始终返回 `execution_authorized:false`，没有允许任意命令的接口。

## 复跑

```sh
unshare -Urn -- python3 -B -W error::ResourceWarning tests/test_ieh_plan_impact.py
```

匿名样例用真实本机外置 Goal、原工位和 `ieh-plan-work` 修订承接，独立复算摘要；断网、只读前后文件字节和 mtime 不变。本测试不读实际制作复盘，不执行作品、命令或真实 Plan，也不涉及现用安装。
