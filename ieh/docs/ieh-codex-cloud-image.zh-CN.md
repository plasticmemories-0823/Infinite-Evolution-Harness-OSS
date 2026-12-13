# IEH：沿用已经获准的 Codex 云生图环境

这条路线使用选中的 `dot-workbench` 已有云绑定 `VISUAL_DESIGN_IMAGE_KEY`，模型 `gpt-image-2.6-sunburst`。不读取或复制密钥到 IEH，不调用 Windows `OPENAI_API_KEY`，不改云配置和旧 Workbench。已实测的 640×1024、low 是来源示例；当前固定生成器只接受 auto 和已列的 1024 系列尺寸，使用其原有默认质量，不暗称复现了 low。

## 旧版保存配置：先登记并诊断（都不生图）

以下 CLI 只接受从可信环境列表选定且严格符合既有 `~asenvcfg_` 契约的完整 ID。从已包含 `ieh-workbench-image` 包装器和本接入口的 IEH checkout 运行。`IEH_STATE` 指现有仅本人可访问、权限 0700 的目录。不能填显示名、挑出尾部或替换格式。已有状态绑定不同配置时不会覆盖。

~~~sh
umask 077
python3 -I -B ieh/server/ieh_codex_cloud_image.py --state "$IEH_STATE" register-existing \
  --environment-config-id "$SELECTED_CONFIG_ID" --confirm-existing-configuration
python3 -I -B ieh/server/ieh_codex_cloud_image.py --state "$IEH_STATE" diagnose
python3 -I -B ieh/server/ieh_codex_cloud_image.py --state "$IEH_STATE" prepare-generation
~~~

上面只保存或读取配置选择。变量名即使存在也不是已连接的云实例，`generation_permitted:false` 始终表示此普通 CLI 不触发生图。`prepare-generation` 的工作环境指纹是稳定 ID 的可比较编码（旧包装器不接 `~`），不是签名或实例证明。

## 当前控制面的不透明选择器

- **保存层**：官方保存配置列表的 `environmentConfigId` 在验证的环境使用 `~asenvcfg_`。它提供配置名称和仓库元数据，不提供活动任务到当前运行时的归属。已获准的保存配置须完整匹配；另一个同名配置不能替换。
- **运行层**：具体执行任务的控制面返回包含 `~cecfg_` 的运行时标识。IEH 原样处理，不推断主体、后缀长度或拼写，不和保存 ID 作字面等同，也不根据尾段或前缀派生。普通 CLI 的 `register-existing` 收到运行时 ID 会按 `opaque_configuration_requires_trusted_live_codex_selection` 拒绝；这不是密钥无效。不要改 ID 或绕开到旧包装器直发；`diagnose` 和 `prepare-generation` 都不发请求。

### 已认证宿主的接线契约（不是外部 JSON 入口）

只有受信宿主自己的适配器可调用 `register_runtime_binding_on_verified_host`。这个只读入证明、不生图的回调必须从独立批准记录及**当前控制面**取得三份关联观察。下列是 IEH 适配层字段，不是供应商接口响应字段，也不是可手填的证明：

| 观察记录 | 必须取得并对齐的内容 |
| --- | --- |
| `approved_selection` | 已批准的任务 ID 和完整保存配置 ID |
| `actual_task` | 当前活动任务、实际选择的保存配置、此任务当前运行时及实例 |
| `actual_runtime` | 活动运行时、归属任务、来源保存配置、绑定实例、原网络密钥名称、模型、API 域名 |

先按任务与保存配置精确对齐，再要求任务当前指针与运行时记录及实例完全对齐；旧运行时、关联缺项、只取前缀或显示名均失败。内部包装标签绑定四元组（任务、保存配置、运行时、实例）的摘要，不能由任一种 ID 单独得到，也不能当作宿主认证或旧的包装标签。这个记录不可换绑。

实际请求另需一次新批准。受信宿主通过 `register_on_verified_host` 及 `run_on_verified_host` 重新从服务读取相同关联，并核对这次确切请求、原绑定、模型和域名。半途更换运行时或实例使同一授权不可用；不重发、不切环境。shell 自报、变量存在、先前试单、手编 JSON 或另一个环境均不替代这些证据。当前可读的保存列表没有关联字段，**真实原生宿主接线未验证**；无经核对的连接时仍只做零费用预检。

## 旧版路线实际由 IEH 发一张（人工核验后在原现有云任务内）

在受支持的 Codex 任务界面或可信任务元数据中，核对**当前执行的已有云任务**确实选中那个环境，配置选择与本次昂贵操作各有明确批准。做不到核验就停止：不要在普通 Dot/Linux、Windows、启动器外或只有同名变量的壳里运行下面的生成命令。不自动创建任务。只有最后一条可能调用 API 并计费，做过就不重发。

~~~sh
set -eu
: "${VERIFIED_ACTUAL_CONFIG_ID:?须由操作者从当前真实 Codex 宿主独立核验}"
test "$SELECTED_CONFIG_ID" = "$VERIFIED_ACTUAL_CONFIG_ID"
test -n "${IEH_STATE:?}" && test -n "${WORKBENCH_CONCEPT_SCRIPT:?}" && test -n "${APPROVED_BRIEF:?}"
umask 077
python3 -I -B ieh/server/ieh_codex_cloud_image.py --state "$IEH_STATE" register-existing \
  --environment-config-id "$SELECTED_CONFIG_ID" --confirm-existing-configuration
./ieh/bin/ieh-image-deliver --state "$IEH_STATE" init
envref=$(python3 -I -B -c 'import hashlib,sys; print("codex-config-"+hashlib.sha256(sys.argv[1].encode("ascii")).hexdigest())' "$VERIFIED_ACTUAL_CONFIG_ID")
# 固定的原样脚本只允许提交 6a0d4ac（脚本 SHA256 见包装器）；不要改脚本或传其他密钥。
registration=$(./ieh/bin/ieh-workbench-image --state "$IEH_STATE" register \
  --workbench-script "$WORKBENCH_CONCEPT_SCRIPT" --prompt-file "$APPROVED_BRIEF" \
  --expected-cloud-env "$envref" --size auto)
session=$(printf '%s' "$registration" | python3 -I -B -c 'import json,sys; print(json.load(sys.stdin)["session_id"])')
VISUAL_DESIGN_IMAGE_MODEL=gpt-image-2.6-sunburst ./ieh/bin/ieh-workbench-image --state "$IEH_STATE" run "$session" \
  --workbench-script "$WORKBENCH_CONCEPT_SCRIPT" --prompt-file "$APPROVED_BRIEF" --actual-cloud-env "$envref"
~~~

例子中的两个 ID 是人的可信双重核对，不是 shell 参数变成了机器认证；应用不能替操作者把预期值抄到实际值。现有包装器通过已选环境的安全网络绑定提交一张，禁重试和改路线，收到确切原 PNG＋配对回执后按现有 IEH 默认去噪交付。`delivery.deliver` 是所选文件，`delivery.original` 始终保留；若本机去噪不可用，`original_fallback` 原样返回并给原因。结果不明只对账，不再登记同一张。

## 一张已真实生成的原图（不重新调接口）

下列人工导入只适用原有保存配置路径。用 `~cecfg_` 的现有结果不可用这个 CLI 手工自报来源；需可信宿主的原回执进入默认交付。只从已批准的实际云任务中选择这次的原始 PNG，并独立核对任务公布的 SHA-256 和模型。不要用待交文件自行算一个自说自话的摘要代替任务证据，也不要捏造原 Workbench `.source.json`。

~~~sh
./ieh/bin/ieh-image-deliver --state "$IEH_STATE" init
python3 -I -B ieh/server/ieh_codex_cloud_image.py --state "$IEH_STATE" accept-existing \
  --image "$EXACT_APPROVED_PNG" --expected-sha256 "$OBSERVED_ORIGINAL_SHA256" \
  --source-config-id "$SELECTED_CONFIG_ID" --source-model gpt-image-2.6-sunburst --confirm-existing-result
~~~

这是受信操作者对既有原始产物的交付，不是远程实例证明。默认走现有离线去噪；明确要原图加 `--raw`。Windows 路线、额外生图、付费测试及公开部署均不在本候选中。
