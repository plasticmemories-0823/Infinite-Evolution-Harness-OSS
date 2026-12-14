# Infinite Evolution Harness (IEH)

## 把这句话发给 Dot

> 请按这个仓库安装 IEH。 https://github.com/plasticmemories-0823/Infinite-Evolution-Harness-OSS

选一个能访问目标 Linux 工作环境的 Dot。**首次安装成功后，Dot 应主动在原对话告诉你怎么用。** 有权限时，它还会把[完整中文使用说明书](ieh/docs/ieh-user-guide.zh-CN.md)存入你的个人文件库，并把同一份手册作为附件发回。缺少权限则说明哪一步没完成，给出本机手册位置。你不用敲命令、配 MCP 或另跑 `start`。

**只安装不会开工。** 本机安装器和说明功能不派工、不唤醒工位、不调用模型。想同时接通，改发下面这句：

> 请按仓库里的接入手册，在这台电脑上安装 IEH，接通 6 个外置工位，逐席验证并告诉我结果： https://github.com/plasticmemories-0823/Infinite-Evolution-Harness-OSS

接入需要宿主授权，启动真实工位可能消耗账户额度。`0/6` 表示尚无工位通过验证；六席逐一核实并由原 6 号验收后，`external_verified` 才表示本次外置接入通过。它不证明实时在线，也不启动你的项目。

### 接通后怎么说

- **做事：** 在已明确授权交给 IEH 的工作范围内，默认由 0 号 Dot 把你的原话交给 6 号，再由 6 号分给直属子代理 1–5 号。明确转达可发「6：对照这两版日程，列出时间冲突，不改原件。」
- **只查进度：** 发「0：进度」。0 号是聊天入口，只读现有证据，不打扰工位。可另请 0 号每 5 分钟逐席汇报；不默认开启，需宿主支持并确认设置成功。
- **再找说明：** 发「0：给我 IEH 完整使用说明书」，或查[安装与手册](ieh/docs/ieh-user-guide.zh-CN.md#install)、[目标模式](ieh/docs/ieh-user-guide.zh-CN.md#goal)、[断线恢复](ieh/docs/ieh-user-guide.zh-CN.md#recovery)。

**给 Dot：** 先读[接入手册](ieh/docs/ieh-connect.zh-CN.md) · [English](ieh/docs/ieh-connect.en.md)。先核验安装，向用户交付教程和完整手册。仅在明确要求接通时，由宿主先接 6 号，再由同一个 6 号接直属 1–5。不要把安装、模型预设或说明送达报成已接通。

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
