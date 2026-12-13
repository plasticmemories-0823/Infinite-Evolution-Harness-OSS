# IEH 接入一个已注册的 Workbench 生图入口

IEH 的 `ieh-workbench-image` 包装器挂接原样 Workbench `concept_image.py`（固定提交 `6a0d4ac234e79a4ddfac990bbfc8e879edfa6574`，校验脚本 SHA-256）。普通的 Workbench 入口没改。这个入口只覆盖一次显式获准的官方 Images API 云环境 `generate`，不读取 Dot/Codex 聊天、不创建新任务、不拦截内置生图、不扫描项目。此版不接参考图、编辑、计划多视图或自选 API 服务器。

确认是要发送给 Images API 的提示文件，并在已获准且配置好网络密钥的生成环境执行。`register` 和 `status` 不调用 API；下方 `run` 会执行原先那一次 Images API 请求，**可能计费**。真实密钥由已有 Workbench 云环境绑定处理，不放进命令、回执或 IEH 许可。`--actual-cloud-env` 要填本次宿主实际选定的环境标识；它只与本机登记值比对，不是原生宿主证明。

~~~sh
umask 077
# 已有 0700 的私有 IEH 状态目录；只初始化本地交付权限，不下载、不生图。
ieh/bin/ieh-image-deliver --state "$IEH_STATE" init

# 确认单张的脚本、提示、云环境；记录返回的 session_id。
ieh/bin/ieh-workbench-image --state "$IEH_STATE" register \
  --workbench-script "$WORKBENCH_CONCEPT_SCRIPT" --prompt-file "$APPROVED_BRIEF" \
  --expected-cloud-env "$EXPECTED_IMAGE_ENV"

# 仅在明确获准后执行，不额外传降噪命令或密钥。
ieh/bin/ieh-workbench-image --state "$IEH_STATE" run "$SESSION_ID" \
  --workbench-script "$WORKBENCH_CONCEPT_SCRIPT" --prompt-file "$APPROVED_BRIEF" \
  --actual-cloud-env "$ACTUAL_IMAGE_ENV"
~~~

`run` 要求 Linux 的私有文件描述符和已有 Workbench SDK；`--size` 默认 auto，`--lease` 默认 300 秒（1–900 秒内允许发起）。已有文件、改动过的提示、别的环境、旧许可均不发起。启动先记录一次尝试，成功返回并核对固定目录内 PNG 和 .source.json 后才进入 `ieh-image-deliver` 同一交付策略。

- 默认选 `delivery.deliver`。若 `outcome=processed`，它指独立处理版；原始文件按原字节保留。
- 缺少本地依赖/资源，或质量未通过，`outcome=original_fallback` 和 `reason` 说明退回原图；不会私自重新生图、装依赖或改走别的 API。明确要求原图就在 `register` 加 `--raw`；事后可以直接用 `ieh-image-deliver … deliver OUTPUT_ID --raw`。
- `status SESSION_ID` 纯查看；`reconcile SESSION_ID` 只复取已交付文件，或者完成在断开前已固定摘要的那一对原件和回执。上游请求未确认时保留现场，不信任后来放进去的文件，且同一注册不重发；若需重新生图，必须独立核对原请求后另行批准。
- `revoke SESSION_ID` 可撤销启动或晚到结果的交付授权，不能撤回已可能发出的 API 请求，也不会删除已交付文件。已生成但无验证的材料不会报告成功。

## 离线复验

~~~sh
umask 077
IEH_QA_WORKBENCH_CONCEPT="$WORKBENCH_CONCEPT_SCRIPT" \
  python3 -B -m unittest discover -s tests -p 'test_ieh_workbench_image.py' -v
~~~

真实旧脚本的复验在假 SDK 和 Linux 内核网络禁用下运行，只生成匿名夹具，不使用真实密钥或额度。五个真实进程争用同一授权，仅一个获得匿名发送和交付。它同时验证默认进入已有策略、缺资产时原件保真，以及普通旧入口毫无变化。透明 PNG 的成功去噪接力用离线替身，实际算法输出另有独立 CPU 验证；这里不声称已用付费 API 或更新线上插件。
