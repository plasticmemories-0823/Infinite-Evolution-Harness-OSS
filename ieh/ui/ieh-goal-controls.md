# 可选的匿名目标控制栏

放在目标及计时栏的旁边或下方，不替换现有会话、计时、工位名或模型/思考等级。打开 `ieh-goal-controls.html` 总是**未连接、只读**。从本机静态 HTTP 服务打开可执行 ES 模块；没有安装或域名要求。这个组件没有写路由，不会自动查找工位、调用 API、使用查看口令或存储飞行中的请求。

```js
import { mountGoalControls, projectLoopStatus } from "./ieh-goal-controls.mjs";
const widget = mountGoalControls(container);
const source = widget.attach({ scope, request: authorizedLocalCommand }); // 不传 request 即只读
// 只由拥有此匿名实验项目授权的本机接入器执行；不要从 URL/聊天/查看令牌创建控制权限。
const frame = projectLoopStatus(verifiedLocalStatus, localEnvelope);
if (frame) source.observe(frame);
source.disconnect(); // 切工位、断线、撤权时；旧 source 无法复活
widget.destroy();    // 卸载时
```

`scope` 为 `{kind:"anonymous-local", session, goal, run, seat}`；`seat` 只允许 1–6，其余是隔离实验的标识。组件强制来源、目标、工位相符，但**不是**签名验证器或服务端访问控制。不得把它接在没有服务端校验的写接口上；生产及真人工位未开放。接入器发送随可信观察更新的递增 `sequence`、实际 `observedAt`、`expiresAt`（毫秒，最多 90 秒），及仅在同一目标中单调的 `controlRevision`。心跳不代表状态改变。独立回执若缺失，目标已结束也不会显示「已验收达标」。

- 控制仅支持暂停或继续；需有另行授予的对应 `allowed` 权限、有效观察、明确二次确认。可按 Esc/返回取消；确认前状态改变则重选。
- 请求携带唯一 ID、目标范围和期望版本。接入器必须再次检查范围、操作授权、时效、目标 ID 和版本，并持久去重（例如把已授权操作映射为本机 Goal CLI 的 `--if-goal` 与 `--if-revision`）；由接入器 **而非** 浏览器持有写权限。成功送出不是成功执行：直到新观察中的已处理回执匹配该 ID、版本递增、目标状态相符，才确认。断线、传输错误不自动重发。不提供跨域控制或把已收回的权限恢复。
- `projectLoopStatus` 只接受 `ieh.goal-loop-status/v1` 的匿名脱敏对象。最新回合通过、总目标独立通过，且接入器提供同范围的可信验收证据（`{kind:"independent", result:"pass", scope, sha256}`）才显示达标。仅有模型回复或产物摘要不能产生该证据。不可据普通 worker 完成、看板在线或按钮点击得出达标。
- `queued` 表示等待领取；`waiting_reply` 表示已领取等待结果，不代表模型仍在工作。一旦暂停，该目标不再接受领取或结果，但外部模型不一定停止。没有恢复受阻/过期目标的捷径。

浏览器验收命令见 `ieh/ui/tests/goal_controls_browser.py --help`。测试在隔离临时目录中执行本机匿名 Goal 并在离线 Qt Chromium 核验组件；不会操作任何真实工位。

离线浏览器验收（已安装 Python/PyQt6 WebEngine 且同一发行包包含 Goal-loop 时，从仓库根目录执行）：

```sh
python3 -B ieh/ui/tests/goal_controls_browser.py --backend-root .
```

若仅要看组件的未连接外观，可以在仓库根目录运行 `python3 -m http.server 8701 --bind 127.0.0.1 --directory ieh/ui`，在本机打开 `http://127.0.0.1:8701/ieh-goal-controls.html`；退出该命令即可关闭。该预览不读 Goal 状态或模型凭据，不提供写接口。

### 窄屏：工位列表与目标详情交替展开

可在私有本机预览中用折叠层包住可选目标栏。默认保留原来的目标和计时，额外的「目标详情」收起，不会增加完整卡片的高度，或为查看者提供控制权限。

\`\`\`js
import {mountGoalDisclosure} from "./ieh-goal-disclosure.mjs";
let controls;
const details = mountGoalDisclosure(footerMount, {
  seatToggle: document.getElementById("rail-toggle"),
  onClose: () => controls.dismissConfirmation()
});
controls = mountGoalControls(details.content); // 默认只读
\`\`\`

加载 \`ieh-goal-disclosure.css\` 和原有控件样式；\`footerMount\` 应在原有目标和计时条旁边或下方。610px 及更窄时，打开详情会先合起工位列表；打开工位列表会关闭详情，避免挤掉对话。桌面两块可以同时展开。支持 Tab、Enter 和空格切换，Esc 收起时焦点回到「目标详情」。收起只取消未发出的确认，不撤销已发出的请求，不改变计时，也不授予查看用户发送任何控制命令的权限。标准只读看板未自动加载这个可选组件。
