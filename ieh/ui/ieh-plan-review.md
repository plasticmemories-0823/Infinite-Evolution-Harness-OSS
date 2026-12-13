# IEH 计划审阅（本机副本）

此页面是独立的只读审阅，不改主看板。面向今后在同一对话中用 Plan 先调查和拟案、经用户选择再实施的流程；它本身尚未接通聊天，不支持对话中的修订、确认或实施。

从仓库根目录启动仅本机可见的静态页：

\`\`\`sh
python3 -m http.server 18766 --bind 127.0.0.1 --directory ieh/ui
\`\`\`

在同一台机器打开 \`http://127.0.0.1:18766/ieh-plan-review.html\`。点「打开计划 JSON」选择本机文件，例如通过 \`./ieh/bin/ieh plan math > plan-preview.json\` 取得的模板。模板的「请求工位」只是配置，**没有**分派步骤、启动工位或自动申请模型。即使文件来自旧版本也不补造步骤。

如果安装包含 \`ieh-plan-draft\`，可在拥有者本机用 \`show\` 保存某一版本的只读快照，或者查看 \`export\` 生成的、不具备执行权限的提案。页面显示原有顺序、计划中指定的席位和副本记录的阶段（计划草稿、待确认、已确认的版本）；没有席位则写「未分配」。本机副本只代表保存时的信息，不能证明当前审批有效。确认或导出**不是**实施；本页没有写接口、发消息和运行控件。运行权限必须由用户在其他适当入口另行批准。

文件只保留在本页内存，不上传、不写浏览器存储；「关闭副本」只清空画面，不会修改或删除原文件。离开页面时也会清除。按 Tab 访问「打开计划 JSON」，Enter 或空格打开系统选择器。支持窄屏滚动查看长步骤。

浏览器验收（需要已有 PyQt6 / PyQt6-WebEngine）：

\`\`\`sh
node --test ieh/ui/tests/plan-review-wire.mjs
python3 -B ieh/ui/tests/plan_review_browser.py
# 有计划版本 CLI 时可另外测真实草稿、待确认、确认及历史版本：
python3 -B ieh/ui/tests/plan_review_browser.py --draft-root /path/to/ieh-with-draft
\`\`\`
