# Infinite Evolution Harness (IEH)

IEH 是 Dot 的外置 Linux 工具，提供目标续做、计划审批、训练评测及本机工位看板。

**公开预览**：不是官方插件，不扩展账户权限或额度。不保证云主机整机离线后的自动唤醒。接入真实工位需要宿主支持和授权。

- [快速开始](ieh/README.md)
- [中文说明书](ieh/docs/ieh-manual.zh-CN.md)
- [English manual](ieh/docs/ieh-manual.en.md)
- [安装验证与回滚](ieh/docs/ieh-bundle.zh-CN.md)
- [已知限制和发布验收](ieh/docs/ieh-release-gates.zh-CN.md)

需要 Linux 和 Python 3.10 或更新版本。从仓库根目录执行：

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
