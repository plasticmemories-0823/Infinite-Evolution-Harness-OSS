# Infinite Evolution Harness (IEH)

## 把这句话发给 Dot

> 请按仓库里的接入手册，在这台电脑上安装 IEH，接通 6 个外置工位，逐席验证并告诉我结果： https://github.com/plasticmemories-0823/Infinite-Evolution-Harness-OSS

公开仓库可直接阅读。请选择能访问目标 Linux 工作区的 Dot。你不用敲命令或手动配置 MCP。启动真实工位可能消耗当前账户额度；需要授权时由宿主提示。

**给 Dot：先读[接入手册](ieh/docs/ieh-connect.zh-CN.md) · [English](ieh/docs/ieh-connect.en.md)。** 用宿主的真实协作工具先接 6 号，再由同一个 6 号接直属 1–5。不要把安装或 `init` 预置报成已接通。

`0/6` 只表示尚无工位通过验证，Dot 会告诉你卡在哪一步。只有六席都验证通过、6 号完成验收，才报告 `external_verified`。这证明本次外置连接测试通过，不代表已装官方插件，也不是实时在线人数。

## 关于公开版

IEH 是 Dot 的外置 Linux 工具，提供目标续做、计划审批、训练评测及本机工位看板。

**公开预览**：不是官方插件，不扩展账户权限或额度。不保证云主机整机离线后的自动唤醒。接入真实工位需要宿主支持和授权。

- [快速开始](ieh/README.md)
- [中文说明书](ieh/docs/ieh-manual.zh-CN.md)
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
