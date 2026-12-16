# Infinite Evolution Harness (IEH)

> [!IMPORTANT]
> **安装前：平台存在模型路由。** 按维护者实测，过去用 Persistent 思考模式挡住路由的方法已经被修复，现已失效。不要再把 Persistent 当作锁定路由或避免降档的措施。IEH 只能提交模型和思考档位请求。实际模型与路由以同一回合的平台回执为准；缺少回执就将实际模型、路由或档位标为「未知」。
>
> Dot 必须在任何自动安装或初始化动作之前，先在原对话向本人明确告知上述限制。无法在该对话告知，就不要执行。

## 路由警告：三张降智证据图

维护者将这三张图记录为输出质量下降的证据。图一和图二是同一电车任务的输出，可以直接对照。

| 图一：Dot 降智后 | 图二：Codex 本地未降智 |
| --- | --- |
| ![图一：Dot 降智后，电车渲染](ieh/assets/readme-output-examples/01-dot-tram.webp) | ![图二：Codex 本地未降智，电车渲染](ieh/assets/readme-output-examples/02-codex-local-tram.webp) |

**图三：Dot 降智前。** 图三是不同任务的历史对照，来自更早的 Dot 迈阿密海岸场景。

![图三：Dot 降智前，迈阿密海岸渲染](ieh/assets/readme-output-examples/03-earlier-dot-miami.webp)

三张图记录输出质量的差异；实际模型与路由以同一回合的平台回执为准。对照图经授权展示，不包含在本仓库的 MIT 许可授权内。

**简体中文** · [English](ieh/docs/i18n/README.en.md) · [日本語](ieh/docs/i18n/README.ja.md) · [Español](ieh/docs/i18n/README.es.md) · [Français](ieh/docs/i18n/README.fr.md)

## 把这句话发给 Dot

> 请先在本对话告诉我：IEH 只请求模型和思考档位，不能锁定路由、独立核实实际模型或档位，也不保证不降档；无可信平台回执就标「未知」。告知后，请按这份仓库安装 IEH。 https://github.com/plasticmemories-0823/Infinite-Evolution-Harness-OSS

选一个能访问目标 Linux 工作环境的 Dot。**首次安装成功后，Dot 应主动在原对话告诉你怎么用。** 有权限时，它还会把[完整中文使用说明书](ieh/docs/ieh-user-guide.zh-CN.md)存入你的个人文件库，并把同一份手册作为附件发回。缺少权限则说明哪一步没完成，给出本机手册位置。你不用敲命令、配 MCP 或另跑 `start`。

**只安装不会开工。** 本机安装器和说明功能不派工、不唤醒工位、不调用模型。想同时接通，改发下面这句：

> 请先在本对话告诉我：IEH 只请求模型和思考档位，不能锁定路由、独立核实实际模型或档位，也不保证不降档；无可信平台回执就标「未知」。告知后，请按仓库接入手册安装 IEH，接通 6 个外置工位，逐席验证并告诉我结果： https://github.com/plasticmemories-0823/Infinite-Evolution-Harness-OSS

接入需要宿主授权，启动真实工位可能消耗账户额度。`0/6` 表示尚无工位通过验证；六席逐一核实并由原 6 号验收后，`external_verified` 才表示本次外置接入通过。它不证明实时在线，也不启动你的项目。

### 已经安装？一句话原地更新

> 请把本机已有的 IEH 原地更新到官方最新正式版，保留原连接、工位、Goal 和队列。https://github.com/plasticmemories-0823/Infinite-Evolution-Harness-OSS

把它发给能访问原安装环境的 Dot。更新只切换本机已核验的代码，不重装、不重新接入或派工，不重启在跑的进程。Dot 会核对原安装、正式发行版本和摘要，给出更新结果。[原地更新与回滚](ieh/docs/ieh-update.zh-CN.md)。

### 接通后怎么说

- **交工作：**「6：对照两版日程，列出冲突，不改原件。」已授权给 IEH 的工作默认由 0 号 Dot 按原话交给 6 号，再由 6 号分给直属 1–5 号。
- **看进度和图：**「0：进度，有新预览图也发我。」0 号只读记录，不联系工位。工作期间默认约每 5 分钟检查，有实质变化才汇报，只附与当前任务匹配的新阶段性成品图。需要宿主支持调度、授权和实际登记；安装不会创建定时任务。
- **排队：**「0：先别打断手头的事。排队两件：春游，整理集合时间；雨天备选，核对室内场地。」名字随你取。0 号先存下原文，当前工作确认完成后只交“春游”，等它完成才交“雨天备选”。
- **重启：**「重启所有工位，接着做原目标。」仅在你明确要求时换新会话，不带旧聊天。保留请求的模型和思考档位、父子关系、原目标和队列；在途结果不明先核对，不重复派工。取消要明确指定目标。

[查进度和阶段图](ieh/docs/ieh-user-guide.zh-CN.md#progress) · [队列](ieh/docs/ieh-user-guide.zh-CN.md#queue) · [重启与断线恢复](ieh/docs/ieh-user-guide.zh-CN.md#restart) · [完整使用说明书](ieh/docs/ieh-user-guide.zh-CN.md)

**给 Dot：** 先按[安装前告知](ieh/docs/ieh-connect.zh-CN.md#before-install) · [English](ieh/docs/ieh-connect.en.md#before-install)在原对话通知本人，再按接入手册核验安装，向用户交付教程和完整手册。仅在明确要求接通时，由宿主先接 6 号，再由同一个 6 号接直属 1–5。开始工作后遵循[进度、队列与重启规程](ieh/docs/ieh-dot-continuity.zh-CN.md)。

## 关于公开版

IEH 是 Dot 的外置 Linux 工具，提供目标续做、计划审批、训练评测及本机工位看板。

**公开预览**：不是官方插件，不扩展账户权限或额度。不保证云主机整机离线后的自动唤醒。接入真实工位需要宿主支持和授权。

- [快速开始](ieh/README.md)
- [中文使用说明书](ieh/docs/ieh-user-guide.zh-CN.md) · [本机命令手册](ieh/docs/ieh-manual.zh-CN.md)
- [English manual](ieh/docs/ieh-manual.en.md)
- [安装验证与回滚](ieh/docs/ieh-bundle.zh-CN.md)
- [已知限制和发布验收](ieh/docs/ieh-release-gates.zh-CN.md)

需要 Linux 和 Python 3.10 或更新版本。以下是给维护者的可选检查；在核验过的仓库根目录执行：

```sh
./ieh/bin/ieh-help
./ieh/bin/ieh-help manual
```

以上是离线只读操作，不需要密钥，不启动工位。

## License

IEH original code and documentation: [MIT](LICENSE). External projects and
downloaded assets keep their upstream licenses. No upstream denoising code,
model weights, live state, credentials or private repository history are
distributed in this preview.
