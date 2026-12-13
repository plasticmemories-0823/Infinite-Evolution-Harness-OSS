# 审片证据分流

先判断缺的是证据、局部确有问题，还是只缺一次对账。分流本身不采集、渲染、派工、重发、改片或关闭 Goal。

| 返回 | 下一步 |
| --- | --- |
| `sample_more` | 只补列出的独立检查；现有片段和证据都保留。技术解码通过不能代替动作、画面等另行检查。 |
| `rework_affected` | 独立证据确认的问题只涉及列出的片段。保留旧版和未受影响的片段，不需重做整片。 |
| `parent_reconcile` | 同一候选版本再遇到已验证的同类失败，或确有缺陷却无法限定范围，交父 6 对账，不自动返工。 |
| `reconcile_submission` | 上次交付结果不明，只查原 `operation_id` 和轮次。`查不到` 不等于未提交；此处无重发或新派权限。 |
| `await_parent_acceptance` | 所有冻结检查均有独立通过证据，等待父 6 对这同一个候选和这组证据明确验收。 |
| `complete` | 既有可信父 6 接受回执已核实，且精确绑定相同候选、同作用域及整组独立通过证据。 |
| `unverified` | 数据有异常、超范围或对不上。保留旧版，不作准许或完成判断。 |

## 上游接法

`ieh_workflow_review.classify(request, *, verify_independent=None, verify_parent=None)` 是无写入的数据门。输入版本为 `ieh.workflow-review-request/v1`。作用域固定 Goal、项目、控制 epoch、工位、操作、轮次、完整候选文件的 SHA-256 和冻结检查清单的 SHA-256。后者由 `review_spec_sha256(required_checks)` 计算；每项冻结检查绑定 `check_id`、判据摘要 `criterion_sha256` 和允许的片段 ID（`units`，大小写按原 ID 保留）。调整任何判据、片段范围或候选，就不能沿用不匹配的见证。

上游可信代码须分别核对独立证据（含其**实际字节摘要**和结果）以及原来已存在的父 6 接受回执。它从受授权的来源取证，不从传入 JSON 自认可信。进展、评估通过表、影响预览和用户读过不是父 6 接受。无可信来源的独立结果按缺证据处理；没有经过这道验证的父回执不能完成。提交结果未知时只给出原操作的对账位置。

`./bin/ieh-workflow-review < request.json` 是只读结构／建议入口：它没有可信校验器，不能通过填 JSON 使证据生效或获得返工、最终验收权限。完整工程测试使用匿名可信适配器和新建的本机外置账本；不接实际 Dot、真实素材、私聊或宿主。

## 隔网复验

从解包后的 `ieh/` 开始，需要可用的 Linux 用户／网络命名空间与 Python 3：

```sh
outer="$(readlink /proc/self/ns/net)"
unshare -Urn env -i PATH=/usr/bin:/bin LANG=C.UTF-8 \
  IEH_QA_OUTER_NETNS="$outer" /usr/bin/python3 -I -B \
  tests/test_ieh_workflow_review.py
```
